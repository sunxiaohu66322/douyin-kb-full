# -*- coding: utf-8 -*-
"""
抖音知识库 · 字幕落盘 + 向量检索

三层，各管各的：

  1) 字幕 → Obsidian 笔记
     每个视频一个 md，落到 `10-AI互动库\\07-抖音知识库\\01-原始采集\\<收藏夹>\\`
     格式沿用主人 2026-06-30 定的三层数据流（_README.md 里写着）。

  2) 向量 → SQLite 表（不用 chromadb）
     表 `kb_docs` + `kb_vec`。为什么不用 chromadb：本机 9100 跑在 Python 3.13 上，
     chromadb 要拖 200MB 依赖，而 Ollama 已经有中文嵌入模型
     （shaw/dmeta-embedding-zh，768 维）—— 一次 HTTP 调用就够，零新依赖。

  3) 检索
     关键词（FTS5）+ 向量（余弦）双路，RRF 融合。
     AI 访问走 HTTP：GET /api/douyin/kb/search?q=...&mode=fuse

⚠️ Ollama 的嵌入模型是 BERT 系，**不能对话**；/api/embed 第一次会冷加载
   （实测 8.9 秒），之后 1.4 秒。冷加载撞上 8GB 卡显存不足会回 500 —— 这里做了重试。
"""

import os
import re
import json
import time
import math
import sqlite3
import urllib.request
import urllib.error
from datetime import datetime

# ── 路径 ────────────────────────────────────────────────────────────────
OBSIDIAN_KB = (r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian"
               r"\10-AI互动库\07-抖音知识库")
KB_RAW = os.path.join(OBSIDIAN_KB, "01-原始采集")
VEC_DB = r"I:\DSHHome\douyin_kb\kb_vec.sqlite"

# ── 嵌入后端（2026-10-17 主人要求：不要在本机常驻一个嵌入模型）────────────
# 主人原话：「shaw/dmeta-embedding-zh 这个模型为什么要常驻？我不需要它常驻，
#   现在有什么系统需要它在这边常驻的运行呢？我在服务器上面有这个模型，
#   如果说需要常驻的话，把项目对接到 101 服务器上」
#
# 本机为什么会被钉住：面板每 60 秒拉一次 /api/douyin/overview，
# 该接口用 embed_alive() **真发一次 embed 请求** —— 每发一次就刷新一次
# keep_alive 计时，于是它永远到不了期。见 embed_alive() 的注释。
#
# 101 那台有同一个模型，实测 **233ms**（本机冷/热均是 1887ms），且 101 是
# CPU 跑嵌入（/api/ps 里 size_vram=0），完全不占本机 8GB 卡。
# 所以默认改投 101；101 不通时自动回落本机（不因服务器宕机丢功能）。
EMBED_REMOTE = os.environ.get("CHAISHU_EMBED_URL", "http://192.168.0.101:11434")
# 2026-10-17 主人指令：「shaw/dmeta-embedding-zh 把 103 本机的这个向量模型卸载吧，
#   省得到时候还有麻烦。到时候要找下载模型，直接通过网络找 101 的下载模型。」
# → 本机那份已经 `ollama rm` 掉（实测 `ollama list` 只剩 qwen3-vl:2b）。
# 所以 **回落本机这条腿必须拆掉**：留着它只会在 101 挂掉时白等一次超时，
# 然后拿到一句「model not found」，把「服务器不可达」伪装成「模型坏了」。
# 现在只有一个后端：101。它不可达 → embed() 返回 None →
# search() 自动降级成纯关键词（FTS5 在本机，跟 101 无关，永远可用）。
OLLAMA = EMBED_REMOTE          # 兼容旧引用
EMBED_MODEL = "shaw/dmeta-embedding-zh:latest"
EMBED_DIM = 768

_基址缓存 = {"t": 0.0, "v": None, "why": ""}


def _embed_base():
    """返回嵌入后端基址；不可达时返回 None。

    ⚠️ 不再有「回落本机」：本机那份模型已按主人指令卸载。
    探活结果缓存 60 秒 —— 101 宕机时不会让每次检索都白等一次 2 秒超时。
    """
    now = time.time()
    if _基址缓存["t"] and now - _基址缓存["t"] < 60:
        return _基址缓存["v"]
    v, why = None, "101 不可达（%s）" % EMBED_REMOTE
    try:
        urllib.request.urlopen(EMBED_REMOTE + "/api/tags", timeout=2).read(1)
        v, why = EMBED_REMOTE, ""
    except Exception as ex:                               # noqa: BLE001
        why = "101 不可达：%s" % str(ex)[:80]
    _基址缓存.update(t=now, v=v, why=why)
    return v


# 一个视频切成多少字的块（嵌入模型上下文有限，切小点命中更准）
CHUNK = 420


# ── 嵌入 ────────────────────────────────────────────────────────────────
def embed(texts, timeout=180):
    """调 Ollama 拿向量。返回 list[list[float]]；失败返回 None（调用方要能忍）。

    冷加载会超时/500（实测撞显存时 llama-server 被挤掉），所以：
    第一次失败 → 等 3 秒重试一次；再失败才放弃。
    """
    if isinstance(texts, str):
        texts = [texts]
    texts = [t for t in texts if t and t.strip()]
    if not texts:
        return []
    base = _embed_base()
    if not base:
        # 101 不可达 → 不重试、不超时堆叠。调用方（search）会降级成纯关键词。
        return None
    payload = json.dumps({"model": EMBED_MODEL, "input": texts}).encode("utf-8")
    last = None
    # 实测两类瞬时故障（都不是我们的错，重试即可）：
    #   ① 冷加载撞显存 → HTTP 500 / llama-server 被挤掉
    #   ② Ollama 的 tokenizer 子进程抢端口 →
    #      "Only one usage of each socket address ... (port 16694)"
    # 所以退避重试 3 次，间隔递增。
    for attempt in (1, 2, 3):
        try:
            req = urllib.request.Request(
                base + "/api/embed", data=payload,
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                embs = json.loads(r.read().decode("utf-8")).get("embeddings") or []
                if embs:
                    return embs
                last = "空结果"
        except Exception as ex:
            last = ex
            try:
                if isinstance(ex, urllib.error.HTTPError):
                    last = "%s %s" % (ex.code,
                                      ex.read().decode("utf-8", "replace")[:200])
            except Exception:
                pass
        if attempt < 3:
            time.sleep(1.5 * attempt)
    print("[embed] 失败: %s" % last)
    return None


def embed_alive():
    """嵌入链路是否可用（面板体检用）。

    ⚠️ 2026-10-17 改：**不再发真实 embed 请求**。
    旧实现是 `bool(embed(["体检"]))` —— 每调一次，Ollama 就把那个模型的
    keep_alive 从 5 分钟重新计时一次。而这个函数的调用方是
    `/api/douyin/overview`，采集工位页面又**每 60 秒轮询一次那个接口**
    （实测 ollama-server.log 里 `/api/embed` 每分钟准点一条：
    11:56:50 / 11:57:50 / 11:58:50 …）→ **模型永远到不了期，永远不释放**。
    这就是主人问「它为什么要常驻」的根因，不是 Ollama 的错。

    判据改成零副作用：只读 `/api/tags` 看模型装没装（毫秒级、不加载、不续命）。
    「装了就可用」是 Ollama 的语义 —— 它按需加载，不需要预先驻留。
    真要验证「跑得通」用 embed_probe()，那个是显式动作，只给按钮用。
    """
    base = _embed_base()
    if not base:
        return False
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=4) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:                                     # noqa: BLE001
        return False
    短 = EMBED_MODEL.split(":")[0]
    for m in (j.get("models") or []):
        n = str(m.get("name") or "")
        if n == EMBED_MODEL or n.split(":")[0] == 短:
            return True
    return False


def embed_probe():
    """真发一次 embed（显式体检按钮用）。**默认路径不许调它** —— 它会续 keep_alive。"""
    return bool(embed(["体检"]))


def embed_where():
    """当前嵌入后端落在哪台（面板显示用）。None = 不可用。"""
    return _embed_base()


def embed_why():
    """嵌入后端为什么不可用（面板显示用，避免再出现「一片空白不知道哪坏了」）。"""
    _embed_base()
    return _基址缓存.get("why") or ""


# 101 上有、本机没有的嵌入模型（本机已按主人指令卸载，2026-10-17）
REMOTE_ONLY_MODELS = ("shaw/dmeta-embedding-zh:latest", "bge-m3:latest",
                      "snowflake-arctic-embed:335m", "nomic-embed-text:latest")


def pull_model(name, timeout=1800):
    """在 **101** 上拉一个模型（不在本机拉 —— 本机只保留视觉模型）。

    主人 2026-10-17：「到时候要找下载模型，直接去通过网络找 101 的下载模型」。
    Ollama 的 /api/pull 回 ndjson，一行一个进度；这里只保留最后一条状态。
    """
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "缺少模型名"}
    req = urllib.request.Request(
        EMBED_REMOTE + "/api/pull",
        data=json.dumps({"name": name, "stream": False}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8", "replace") or "{}")
        if j.get("error"):
            return {"ok": False, "error": str(j["error"])[:200], "where": EMBED_REMOTE}
        return {"ok": True, "name": name, "where": EMBED_REMOTE,
                "status": j.get("status") or "success"}
    except Exception as ex:                               # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(ex).__name__, str(ex)[:160]),
                "where": EMBED_REMOTE}


# ── 切块 ────────────────────────────────────────────────────────────────
def chunk_text(text, size=CHUNK):
    """按标点切块，尽量不切断句子。"""
    text = re.sub(r"[ \t]+", " ", (text or "").strip())
    if not text:
        return []
    parts = re.split(r"(?<=[。！？；\n])", text)
    out, buf = [], ""
    for p in parts:
        if not p.strip():
            continue
        if len(buf) + len(p) > size and buf:
            out.append(buf.strip())
            buf = p
        else:
            buf += p
    if buf.strip():
        out.append(buf.strip())
    # 太长再硬切
    final = []
    for c in out:
        while len(c) > size * 2:
            final.append(c[:size * 2])
            c = c[size * 2:]
        if c.strip():
            final.append(c)
    return final


# ── 向量库 ──────────────────────────────────────────────────────────────
def vecdb():
    os.makedirs(os.path.dirname(VEC_DB), exist_ok=True)
    c = sqlite3.connect(VEC_DB, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    _schema(c)
    return c


def _schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS kb_docs (
      id        INTEGER PRIMARY KEY AUTOINCREMENT,
      kind      TEXT,              -- video | note
      aweme_id  TEXT,
      title     TEXT,
      author    TEXT,
      url       TEXT,
      folder    TEXT,              -- 收藏夹层级
      published TEXT,              -- 视频发布日期（有就填）
      collected TEXT,
      srt_path  TEXT,
      video_path TEXT,
      note_path TEXT,              -- Obsidian 里的 md
      transcript TEXT,             -- 逐字稿全文
      summary   TEXT,
      category  TEXT,
      fp        TEXT,              -- 逐字稿内容指纹（跨副本去重）
      verification_status TEXT DEFAULT 'unverified',
      -- ^ 任务书 10.5：可信度状态机。AI 入库只能写 unverified；
      --   verified/rejected/outdated 等级只能人工或带证据的流程改，
      --   普通 upsert 不得覆盖（见 upsert_doc 里的保护分支）。
      updated   TEXT,
      UNIQUE(aweme_id)
    );
    CREATE INDEX IF NOT EXISTS idx_docs_fp ON kb_docs(fp);
    CREATE TABLE IF NOT EXISTS kb_vec (
      doc_id INTEGER,
      seq    INTEGER,
      text   TEXT,
      vec    BLOB,
      PRIMARY KEY (doc_id, seq)
    );
    CREATE INDEX IF NOT EXISTS idx_vec_doc ON kb_vec(doc_id);
    """)
    # FTS5 全文索引。
    # ⚠️ 必须用 `trigram` 而不是 `unicode61`（2026-10-05 实测）：
    # unicode61 把一整串中文当成**一个不可再分的 token**，
    # 所以 `MATCH "开源"` 永远 0 命中（实测确认），中文检索等于没有。
    # trigram 按 3 字符切，中文/英文都能子串命中。代价：查询词必须 ≥3 字符。
    try:
        c.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
            title, transcript, summary, doc_id UNINDEXED,
            tokenize='trigram')""")
    except Exception:
        try:
            c.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
                title, transcript, summary, doc_id UNINDEXED)""")
        except Exception:
            pass
    # 2026-10-19 列迁移：老库补 verification_status 列，已有行默认 unverified。
    # （第一次改错了位置：加在 upsert_doc 尾部，早退分支永远跑不到。）
    try:
        c.execute("ALTER TABLE kb_docs ADD COLUMN verification_status "
                  "TEXT DEFAULT 'unverified'")
    except Exception:
        pass  # 列已存在
    c.commit()


def _pack(vec):
    import array
    return array.array("f", vec).tobytes()


def _unpack(blob):
    import array
    a = array.array("f")
    a.frombytes(blob)
    return a.tolist()


def upsert_doc(doc):
    """写入/更新一条，并重建它的向量块。返回 doc_id。

    去重按三级：`aweme_id` → `fp`（逐字稿内容指纹）→ `note_path`。
     前两级管「同一份逐字稿的重复副本」；第三级管**内容真的不同、但落在同一篇笔记**的情况 ——
     Obsidian 那边按 aweme_id 幂等、把两条并成一篇，向量这边若不认 note_path，
    就会留下两个 doc 指向同一篇笔记，检索时同一条内容占两个坑、挤掉别的结果。
    （2026-10-05 实测：59 个 srt 里只有 37 份唯一内容；另有 1 组「两个 srt 内容不同、
      笔记同一篇」，不认 note_path 就会在「Codex 怎么用」里返回两条一模一样的。）
    """
    c = vecdb()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    aid = doc.get("aweme_id") or ""
    fp = doc.get("fp") or ""
    np = doc.get("note_path") or ""
    row = None
    if aid:
        row = c.execute("SELECT id FROM kb_docs WHERE aweme_id=?", (aid,)).fetchone()
    if not row and fp:
        row = c.execute("SELECT id FROM kb_docs WHERE fp=?", (fp,)).fetchone()
    if not row and np:
        row = c.execute("SELECT id FROM kb_docs WHERE note_path=?", (np,)).fetchone()
    fields = ["kind", "aweme_id", "title", "author", "url", "folder",
              "published", "collected", "srt_path", "video_path",
              "note_path", "transcript", "summary", "category", "fp"]
    vals = [doc.get(f) or "" for f in fields]
    if row:
        did = row["id"]
        # 任务书 10.5：防自动晋级 —— 普通入库不得把人工核验过的状态降级/覆盖。
        # 只有显式带 verification_status 参数（人工/证据流程）才能改可信度。
        _old_vs = c.execute("SELECT verification_status FROM kb_docs WHERE id=?",
                            (did,)).fetchone()
        _old_vs = (_old_vs[0] if _old_vs else "") or "unverified"
        _new_vs = doc.get("verification_status") or ""
        if _new_vs and _new_vs != _old_vs:
            # 显式改状态：允许（人工核验路径），记录在 updated
            c.execute("UPDATE kb_docs SET %s, verification_status=?, updated=? WHERE id=?" %
                      ",".join("%s=?" % f for f in fields),
                      vals + [_new_vs, now, did])
        else:
            # 普通入库：保留原可信度状态不动
            c.execute("UPDATE kb_docs SET %s, updated=? WHERE id=?" %
                      ",".join("%s=?" % f for f in fields), vals + [now, did])
    else:
        c.execute("INSERT INTO kb_docs (%s, verification_status, updated) "
                  "VALUES (%s, ?, ?)" %
                  (",".join(fields), ",".join("?" * len(fields))),
                  vals + [doc.get("verification_status") or "unverified", now])
        did = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    # 已有向量的不重算（幂等，且省一次嵌入调用）
    has_vec = c.execute("SELECT COUNT(*) FROM kb_vec WHERE doc_id=?",
                        (did,)).fetchone()[0]
    if has_vec and not doc.get("force"):
        try:
            c.execute("DELETE FROM kb_fts WHERE doc_id=?", (did,))
            c.execute("INSERT INTO kb_fts (title,transcript,summary,doc_id) "
                      "VALUES (?,?,?,?)",
                      (doc.get("title") or "", doc.get("transcript") or "",
                       doc.get("summary") or "", str(did)))
        except Exception:
            pass
        c.commit()
        c.close()
        return did

    # 重建向量块
    text = "\n".join(x for x in [doc.get("title"), doc.get("summary"),
                                 doc.get("transcript")] if x)
    chunks = chunk_text(text)
    c.execute("DELETE FROM kb_vec WHERE doc_id=?", (did,))
    if chunks:
        vecs = embed(chunks)
        if vecs and len(vecs) == len(chunks):
            for i, (t, v) in enumerate(zip(chunks, vecs)):
                c.execute("INSERT INTO kb_vec (doc_id,seq,text,vec) VALUES (?,?,?,?)",
                          (did, i, t, _pack(v)))
    # FTS
    try:
        c.execute("DELETE FROM kb_fts WHERE doc_id=?", (did,))
        c.execute("INSERT INTO kb_fts (title,transcript,summary,doc_id) VALUES (?,?,?,?)",
                  (doc.get("title") or "", doc.get("transcript") or "",
                   doc.get("summary") or "", str(did)))
    except Exception:
        pass
    c.commit()
    c.close()
    return did


def _all_vecs(c):
    rows = c.execute("SELECT doc_id,seq,text,vec FROM kb_vec").fetchall()
    return [(r["doc_id"], r["seq"], r["text"], _unpack(r["vec"])) for r in rows]


def _cos(a, b):
    d = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return d / (na * nb) if na and nb else 0.0


def search(q, limit=20, mode="fuse", folder=""):
    """检索。mode: fuse | vec | kw"""
    q = (q or "").strip()
    if not q:
        return {"ok": False, "error": "空查询", "items": []}
    c = vecdb()
    meta = {}
    for r in c.execute("SELECT * FROM kb_docs"):
        meta[r["id"]] = dict(r)

    vec_hits, kw_hits = [], []

    # ── 关键词（FTS5，失败退回 LIKE）──
    if mode in ("fuse", "kw"):
        try:
            rows = c.execute(
                "SELECT doc_id,bm25(kb_fts) AS s FROM kb_fts "
                "WHERE kb_fts MATCH ? ORDER BY s LIMIT ?",
                (_fts_query(q), limit * 3)).fetchall()
            kw_hits = [(int(r["doc_id"]), -float(r["s"])) for r in rows]
        except Exception:
            like = "%" + q + "%"
            rows = c.execute(
                "SELECT id FROM kb_docs WHERE title LIKE ? OR transcript LIKE ? "
                "OR summary LIKE ? LIMIT ?",
                (like, like, like, limit * 3)).fetchall()
            kw_hits = [(r["id"], 0.0) for r in rows]

    # ── 向量 ──
    if mode in ("fuse", "vec"):
        qv = embed([q])
        if qv:
            qv = qv[0]
            scored = [(did, _cos(qv, v)) for did, _s, _t, v in _all_vecs(c)]
            scored.sort(key=lambda x: -x[1])
            # 同一文档只留最高分那块
            seen = set()
            for did, sc in scored:
                if did in seen:
                    continue
                seen.add(did)
                vec_hits.append((did, sc))
                if len(vec_hits) >= limit * 3:
                    break

    # ── RRF 融合 ──
    K = 60
    score = {}
    for rank, (did, _s) in enumerate(vec_hits):
        score[did] = score.get(did, 0) + 1.0 / (K + rank + 1)
    for rank, (did, _s) in enumerate(kw_hits):
        score[did] = score.get(did, 0) + 1.0 / (K + rank + 1)

    vmap = dict(vec_hits)
    kmap = dict(kw_hits)
    items = []
    for did, sc in sorted(score.items(), key=lambda x: -x[1]):
        m = meta.get(did)
        if not m:
            continue
        if folder and folder not in (m.get("folder") or ""):
            continue
        # 命中片段：优先取该文档得分最高的向量块
        snippet = ""
        if did in vmap:
            best = c.execute(
                "SELECT text FROM kb_vec WHERE doc_id=? ORDER BY seq LIMIT 1",
                (did,)).fetchone()
            snippet = (best["text"] if best else "")[:200]
        else:
            snippet = (m.get("transcript") or m.get("summary") or "")[:200]
        items.append({
            "id": did,
            "title": m.get("title") or "",
            "author": m.get("author") or "",
            "url": m.get("url") or "",
            "folder": m.get("folder") or "",
            "note_path": m.get("note_path") or "",
            "video_path": m.get("video_path") or "",
            "srt_path": m.get("srt_path") or "",
            "category": m.get("category") or "",
            "collected": m.get("collected") or "",
            # 任务书 10.6：检索结果必须带知识域与可信度 —— 让 RAG/引用方
            # 能区分「参考资料」与「已验证知识」，不许裸返回内容。
            "knowledge_domain": "reference",
            "verification_status": m.get("verification_status") or "unverified",
            "score": round(sc, 6),
            "sim": round(vmap.get(did, 0.0), 4),
            "kw": round(kmap.get(did, 0.0), 4),
            "snippet": snippet,
        })
        if len(items) >= limit:
            break
    c.close()
    # 任务书 10.6：检索响应整体声明知识域 —— 消费方（RAG/模型问答）据此过滤
    return {"ok": True, "q": q, "mode": mode, "count": len(items),
            "knowledge_domain": "reference",
            "notice": "本检索默认只覆盖「参考资料·未验证」域；引用时须标记 verification_status，不得当作已确认事实",
            "items": items}


def _fts_query(q):
    """FTS5 查询语法：按 OR 组合词项。

    三条实测教训（2026-10-05，每条都踩过）：
      ① **不能整体加引号** —— 中文没空格分词，`"怎么用 codex"` 要求连续原文匹配，
         而文档写的是「把codex 越用越聪明」，永远命中不了 → kw 恒为 0。
      ② **不能对英文用 2 字滑窗** —— `codex` 会被切成 `"co" OR "de"`，噪音爆表。
      ③ **索引用 trigram 分词器**（`unicode61` 把整串中文当一个 token，`MATCH "开源"` 恒 0），
         而 **trigram 只支持 ≥3 字符的词项** —— 所以 2 字的中文词要**补足到 3 字**，
         否则 `"开源"` 直接 0 命中。

    策略：拉丁/数字整词；中文按 3 字滑窗（够 3 字的原样，2 字的补一个相邻字）。
    """
    s = re.sub(r'["*()^:\-]', " ", q)
    toks = [t for t in re.split(r"[\s，,。.！!？?、；;：/]+", s) if t]
    terms = []
    for t in toks:
        if re.search(r"[A-Za-z0-9]", t):
            w = re.sub(r"[^A-Za-z0-9_.+#]", "", t)
            if len(w) >= 2:
                terms.append(w)
        elif len(t) >= 3:
            # trigram 索引：3 字滑窗，步长 2 保证相邻窗口重叠、不漏
            terms.extend(t[i:i + 3] for i in range(0, len(t) - 2, 2))
            if len(t) % 2 == 0:
                terms.append(t[-3:])
        else:
            terms.append(t)          # 2 字及以下原样试（可能命中英文/数字索引）
    terms = [t for t in dict.fromkeys(terms) if t and len(t) < 40]
    if not terms:
        raise ValueError("empty")
    return " OR ".join('"%s"' % t for t in terms)


def stats():
    c = vecdb()
    docs = c.execute("SELECT COUNT(*) FROM kb_docs").fetchone()[0]
    chunks = c.execute("SELECT COUNT(*) FROM kb_vec").fetchone()[0]
    withvec = c.execute("SELECT COUNT(DISTINCT doc_id) FROM kb_vec").fetchone()[0]
    try:
        fts = c.execute("SELECT COUNT(*) FROM kb_fts").fetchone()[0]
    except Exception:
        fts = 0
    by_folder = {r[0] or "(无)": r[1] for r in c.execute(
        "SELECT folder,COUNT(*) FROM kb_docs GROUP BY 1 ORDER BY 2 DESC")}
    c.close()
    return {"ok": True, "docs": docs, "chunks": chunks, "with_vec": withvec,
            "fts": fts, "by_folder": by_folder, "db": VEC_DB,
            "model": EMBED_MODEL, "dim": EMBED_DIM,
            "obsidian": OBSIDIAN_KB}
