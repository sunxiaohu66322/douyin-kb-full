# -*- coding: utf-8 -*-
"""流水线台账 —— knowledge_pipeline.db（抖音视频处理流水线的唯一状态真源）

主人 2026-10-10 的诉求：
  「他这个下没下载？有没有转字幕？有没有转好字幕？有没有纳入知识库？
    有没有做图片理解的状态？这个好像对不上，是不是应该先建一个数据库？然后来分类处理啊？」

以前的状态是**每次请求现算**（扫磁盘 + 扫字幕 + 扫知识库 + 扫理解目录），
四处证据各自为政 → 屏幕上说「没下载」，可磁盘上文件明明在。

本模块把状态落成**一张表**，成为唯一真源：
  · 磁盘是证据，数据库是结论 —— `rescan()` 用磁盘校正数据库
  · 前端只读数据库，不再自己拼状态
  · 每个阶段 0=未处理 1=处理中 2=已完成 3=失败

流程（主人原话）：
  读取收藏 → 下载 → 若连带字幕就直接转知识库；没有字幕就先转字幕
  → 视频理解 + 字幕对照 → 转知识库
"""
import os
import json
import sqlite3
import threading
from datetime import datetime

# ── 路径 ────────────────────────────────────────────────────────────────
HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "数据", "knowledge_pipeline.db")
VIDEO_DIR = r"J:\抖音视频"
# 视频理解的产物在「视频知识库」里，不在产物目录下（2026-10-10 实测更正）
VLM_DIR = (r"G:\Users\Administrator\Documents\deepseek-harness"
           r"\default-workspace\视频知识库\数据\vlm")
FAV_DB = (r"G:\Users\Administrator\Documents\抖音收藏转知识库"
          r"\db\douyin_kb.sqlite")
KB_DB = r"D:\SimonApp\douyin-downloader\collection.db"          # 老采集器库（仅兜底）
# 真源：知识入库实际写入的向量库（2026-10-22 实测确认，别再用 KB_DB 判状态）
VEC_DB = r"I:\DSHHome\douyin_kb\kb_vec.sqlite"

_LOCK = threading.RLock()

# 阶段定义：(列名, 中文名, 缺省排序权重)
STAGES = (
    ("download_status", "下载"),
    ("subtitle_status", "字幕"),
    ("vlm_status", "理解"),
    ("knowledge_status", "知识库"),
)

DDL = """
CREATE TABLE IF NOT EXISTS videos (
    aweme_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT,
    publish_time TEXT,
    category_tags TEXT,

    download_status  INTEGER DEFAULT 0,
    subtitle_status  INTEGER DEFAULT 0,
    vlm_status       INTEGER DEFAULT 0,
    knowledge_status INTEGER DEFAULT 0,

    video_path TEXT,
    has_builtin_subtitle BOOLEAN DEFAULT 0,
    subtitle_path TEXT,
    vlm_path TEXT,
    knowledge_path TEXT,

    folder_name TEXT,
    page_index INTEGER,
    found_at TEXT,
    note TEXT,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_videos_folder ON videos(folder_name);
CREATE INDEX IF NOT EXISTS idx_videos_dl     ON videos(download_status);
CREATE INDEX IF NOT EXISTS idx_videos_srt    ON videos(subtitle_status);
CREATE TABLE IF NOT EXISTS scan_meta (
    k TEXT PRIMARY KEY, v TEXT
);
"""


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    """开一个连接（调用方负责关）。表不存在就建。"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    c.executescript(DDL)
    return c


def init():
    with _LOCK:
        c = connect()
        n = c.execute("SELECT COUNT(*) AS n FROM videos").fetchone()["n"]
        c.close()
    return {"ok": True, "db": DB_PATH, "rows": int(n)}


# ── 文件名指纹（与下载器 / 面板 / 知识库共用同一份口径）─────────────────
# 2026-10-10 起统一到 标题指纹.py —— 以前这里取前 24 字、面板取前 20 字，
# 且都先跑 os.path.splitext()（把标题里的 '.4万Star' 当扩展名切掉），
# 于是同一个视频两边算出两个 key，「磁盘上有文件、页面说没下载」。
try:
    from 标题指纹 import key as norm
except ImportError:  # 单独被拷走运行时的兜底
    import re as _re

    def norm(s):
        s = os.path.basename(str(s or ""))
        for _e in (".mp4", ".srt", ".txt", ".json", ".md", ".mp3", ".wav"):
            if s.lower().endswith(_e):
                s = s[: -len(_e)]
                break
        s = _re.sub(r"^\d{4}-\d{2}-\d{2}[_\-\s]*", "", s)
        s = _re.sub(r"_20\d{12}_[0-9a-f]{6,}$", "", s, flags=_re.I)
        for _ch in " \t\r\n-—_·,，.。:：!！?？\"'“”‘’()（）[]【】/\\|#@$%^&*+=<>~`":
            s = s.replace(_ch, "")
        return s[:32].lower()


# ── 磁盘证据 ────────────────────────────────────────────────────────────
def _scan_disk(out_dir=None):
    """扫产物目录（**含各层子目录**）→ {指纹: {mp4, srt, mb, mtime}}

    2026-10-22 事故（今天所有「点了没反应/一条都没成」的总根因）：
    原实现是 `os.listdir(out)` —— **只看顶层，不递归**。
    而下载目录当天改成了 `J:\\抖音视频\\9123` 这个子目录，
    于是 rescan 一个文件都扫不到 →
      · videos.download_status 恒为 0
      · 一键流水 4 条全部下载成功（磁盘有 mp4+srt、日志 new=4）
        却报 `still_missing=4` / 「⚠ 一条都没成：要做 4 条，仍缺 4 条」
      · 面板永远显示灰的，主人看到的就是"它根本不运行"
    改为 os.walk 递归；跳过 `_理解`（那是理解产物，不是视频）。
    """
    out = out_dir or VIDEO_DIR
    idx = {}
    if not os.path.isdir(out):
        return idx
    files = []
    for root, dirs, fns in os.walk(out):
        if os.path.basename(root) == "_理解":
            dirs[:] = []
            continue
        for fn in fns:
            files.append((root, fn))
    for root, fn in files:
        low = fn.lower()
        if not (low.endswith(".mp4") or low.endswith(".srt")):
            continue
        k = norm(fn)
        if not k:
            continue
        e = idx.setdefault(k, {"mp4": "", "srt": "", "mb": 0})
        p = os.path.join(root, fn)
        try:
            sz = os.path.getsize(p)
        except OSError:
            sz = 0
        if low.endswith(".mp4"):
            e["mp4"] = p
            e["mb"] = round(sz / 1048576.0, 1)
        else:
            e["srt"] = p
    return idx


def _scan_kb():
    """知识库索引 → {指纹: {path, status, at}}

    2026-10-22 修（真实现场：点「一键执行」永远报「一条都没成」）：
      旧实现只读 KB_DB = 老采集器 collection.db 的 videos 表（13 行陈年数据），
      而知识入库真实写入的是 VEC_DB 的 kb_docs（实测 521 行、1029 篇笔记）。
      扫错库 → 每条都判「没入库」→ knowledge_status 恒 0 →
      面板永远显示待入库、每点一次都重灌一遍、跑完又被自己判失败。
    现在以 VEC_DB.kb_docs 为真源（srt_path / note_path / video_path / title 四个键
    都建索引，任一命中即算已入库），旧 collection.db 仅作兜底。
    """
    idx = {}

    def _put(k, path, status="", at=""):
        if k:
            idx[k] = {"path": str(path or ""),
                      "status": str(status or ""), "at": str(at or "")}

    # ① 真源：向量库 kb_docs
    if os.path.exists(VEC_DB):
        try:
            c = sqlite3.connect(VEC_DB, timeout=10)
            c.row_factory = sqlite3.Row
            cols = [r["name"] for r in
                    c.execute("PRAGMA table_info(kb_docs)").fetchall()]
            if cols:
                for r in c.execute("SELECT * FROM kb_docs").fetchall():
                    d = dict(r)
                    st = d.get("verification_status")
                    at = d.get("updated")
                    for key in ("srt_path", "note_path", "video_path", "title"):
                        if d.get(key):
                            _put(norm(d[key]), d.get(key), st, at)
            c.close()
        except Exception:
            pass

    # ② 兜底：老采集器库（保持原行为，读不到就走空）
    if os.path.exists(KB_DB):
        try:
            c = sqlite3.connect(KB_DB, timeout=10)
            c.row_factory = sqlite3.Row
            cols = [r["name"] for r in
                    c.execute("PRAGMA table_info(videos)").fetchall()]
            if cols:
                for r in c.execute("SELECT * FROM videos").fetchall():
                    d = dict(r)
                    for key in ("file_path", "path", "video_path", "srt_path",
                                "title", "name"):
                        if d.get(key):
                            _put(norm(d[key]), d.get(key),
                                 d.get("status"),
                                 d.get("analyzed_at") or d.get("updated_at"))
                            break
            c.close()
        except Exception:
            pass
    return idx


def _scan_vlm(out_dir=None):
    """理解产物 → {指纹: 文件路径}。

    ⚠️ 真实产出目录是 `视频知识库\\数据\\vlm\\`，**不是** 产物目录下的 `_理解\\`。
    2026-10-10 实测踩到：台账一直报 vlm=0，而磁盘上明明有 289 个画面描述文件 ——
    因为我按旧设计的 `J:\\抖音视频\\_理解\\` 去找，那个目录根本不存在。
    两个都扫（新家 + 旧家），谁有算谁。
    """
    out = out_dir or VIDEO_DIR
    idx = {}
    dirs = [VLM_DIR]
    for sub in ("_理解", "_vlm", "_理解输出"):
        dirs.append(os.path.join(out, sub))
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.lower().endswith((".json", ".md", ".txt")):
                continue
            p = os.path.join(d, fn)
            # 只认「真的有画面描述」的：空结果不算完成
            if fn.lower().endswith(".json"):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        j = json.load(f)
                    r = j.get("result") if isinstance(j, dict) else None
                    r = r if isinstance(r, dict) else j
                    # 看画面.py 的产物：ok 为真且至少一帧有描述
                    # 帧字段是 `desc`（不是 text）—— 2026-10-10 实测确认结构：
                    #   {"video":..., "result":{"ok":true,"model":"qwen3-vl:2b",
                    #     "frames":[{"idx":1,"desc":"...","ok":true}]}}
                    if isinstance(r, dict) and "ok" in r:
                        if not r.get("ok"):
                            continue
                        fr = r.get("frames")
                        if isinstance(fr, list):
                            has = any((x or {}).get("desc") for x in fr)
                            if not has:
                                continue
                except Exception:
                    pass
            k = norm(fn)
            if k:
                idx.setdefault(k, p)
    return idx


# ── 回填 / 校正 ─────────────────────────────────────────────────────────
def _fav_rows(folder=None):
    """从收藏夹库取全量（只读）。"""
    if not os.path.exists(FAV_DB):
        return []
    c = sqlite3.connect(FAV_DB, timeout=15)
    c.row_factory = sqlite3.Row
    sql = ("SELECT video_id,title,author,found_at,folder_name,page_index "
           "FROM favorite_page_items")
    try:
        if folder and folder != "all":
            rows = c.execute(sql + " WHERE folder_name=?", (folder,)).fetchall()
        else:
            rows = c.execute(sql).fetchall()
    finally:
        c.close()
    return [dict(r) for r in rows]


def rescan(folder=None, out_dir=None):
    """★ 用磁盘校正数据库 —— 这是修「显示灰的但文件在」的唯一入口。

    对每条收藏：查磁盘 mp4/srt、查知识库、查理解产物，
    与数据库现有状态比，不一致就更新（并记 note 说明来源）。
    """
    out = out_dir or VIDEO_DIR
    disk = _scan_disk(out)
    kbi = _scan_kb()
    vdi = _scan_vlm(out)
    rows = _fav_rows(folder)
    if not rows:
        return {"ok": False, "error": "收藏夹库里没有数据（或库不存在）",
                "fav_db": FAV_DB}

    fixed = {"download": 0, "subtitle": 0, "vlm": 0, "knowledge": 0}
    added = 0
    with _LOCK:
        c = connect()
        old = {}
        for r in c.execute("SELECT aweme_id,download_status,subtitle_status,"
                           "vlm_status,knowledge_status,video_path,"
                           "subtitle_path,vlm_path,knowledge_path,"
                           "page_index FROM videos"):
            old[r["aweme_id"]] = dict(r)
        for r in rows:
            vid = r.get("video_id") or ""
            if not vid:
                continue
            k = norm(r.get("title") or "")
            d = disk.get(k, {}) if k else {}
            kd = kbi.get(k, {}) if k else {}
            vdf = vdi.get(k, "") if k else ""

            # 目标状态：有证据 = 2（已完成），没有 = 0
            want = {
                "download_status": 2 if d.get("mp4") else 0,
                "subtitle_status": 2 if d.get("srt") else 0,
                "vlm_status": 2 if vdf else 0,
                "knowledge_status": 2 if kd else 0,
            }
            paths = {
                "video_path": d.get("mp4", ""),
                "subtitle_path": d.get("srt", ""),
                "vlm_path": vdf,
                "knowledge_path": kd.get("path", ""),
            }
            o = old.get(vid)
            if o is None:
                _pts = _ts_from_aid(vid)
                c.execute(
                    "INSERT INTO videos (aweme_id,title,author,publish_time,"
                    "category_tags,download_status,subtitle_status,vlm_status,"
                    "knowledge_status,video_path,subtitle_path,vlm_path,"
                    "knowledge_path,folder_name,page_index,found_at,updated_at,"
                    "publish_ts,publish_src)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (vid, r.get("title") or "", r.get("author") or "",
                     (r.get("found_at") or "")[:10],
                     json.dumps([r.get("folder_name") or ""], ensure_ascii=False),
                     want["download_status"], want["subtitle_status"],
                     want["vlm_status"], want["knowledge_status"],
                     paths["video_path"], paths["subtitle_path"],
                     paths["vlm_path"], paths["knowledge_path"],
                     r.get("folder_name") or "", r.get("page_index") or 0,
                     r.get("found_at") or "", _now(),
                     _pts, "aid" if _pts else ""))
                added += 1
                continue

            sets, vals = [], []
            for col, ws in (("download_status", "download"),
                            ("subtitle_status", "subtitle"),
                            ("vlm_status", "vlm"),
                            ("knowledge_status", "knowledge")):
                cur = int(o.get(col) or 0)
                # 只有「磁盘有证据」和「磁盘没证据且当前不是处理中」才改 ——
                # 处理中(1) 不动，否则会把正在跑的活抹掉
                if want[col] == 2 and cur != 2:
                    sets.append(col + "=?"); vals.append(2); fixed[ws] += 1
                elif want[col] == 0 and cur == 2:
                    # ★2026-10-26 修：不许把「文件真在磁盘上」的下载状态降级。
                    #   本函数 L328 是按【标题 norm】匹配磁盘：
                    #       k = norm(r.get("title") or "")
                    #       d = disk.get(k, {})
                    #   而 _scan_disk 从【磁盘文件名】反解析标题。三类对不上：
                    #     ① .mp3 文件（_scan_disk 可能只收 mp4）
                    #     ② 标题含 # @ 落盘被清成 _
                    #     ③ 长标题落盘被截断，截断点两边不同
                    #   后果：已下的被抹回 0 —— 实测冲掉了 26 条回填（336 → 334）
                    #   判据：库里存着 video_path 且该文件真在磁盘 → 保留 =2
                    if col == "download_status":
                        _vp = (o.get("video_path") or "").strip()
                        if _vp and os.path.exists(_vp):
                            continue
                    sets.append(col + "=?"); vals.append(0); fixed[ws] += 1
            for col in ("video_path", "subtitle_path", "vlm_path",
                        "knowledge_path"):
                if paths[col] and paths[col] != (o.get(col) or ""):
                    sets.append(col + "=?"); vals.append(paths[col])
            # ★2026-11-09：同步把 favorite_page_items.page_index 刷成「夹内
            #   收藏顺序」后，videos 表也要跟着更新 —— 否则 rescan 只对新插入
            #   行写 page_index，老行仍是发布时间，媒体库顺序永远对不上。
            _po = int(r.get("page_index") or 0)
            if _po != int(o.get("page_index") or 0):
                sets.append("page_index=?"); vals.append(_po)
            if sets:
                sets.append("updated_at=?"); vals.append(_now())
                vals.append(vid)
                c.execute("UPDATE videos SET %s WHERE aweme_id=?" %
                          ",".join(sets), vals)
        c.execute("INSERT OR REPLACE INTO scan_meta(k,v) VALUES('last_scan',?)",
                  (_now(),))
        c.commit()
        n = c.execute("SELECT COUNT(*) AS n FROM videos").fetchone()["n"]
        c.close()

    return {"ok": True, "db": DB_PATH, "rows": int(n), "added": added,
            "fixed": fixed, "last_scan": _now()}


# ── 查询 ────────────────────────────────────────────────────────────────
def _ts_from_aid(aid):
    """aweme_id >> 32 = 秒级发布时间戳（雪花算法）。不合理返回 0。

    2026-11-03：新入库的行原来不写 publish_ts，变成 NULL 后排序全乱，
    所以插入时直接用这个函数补上，不许再依赖一次性回填脚本。
    """
    try:
        s = int(aid) >> 32
    except Exception:
        return 0
    return s if 1000000000 < s < 2200000000 else 0


def query(folder="all", q="", limit=1500, stage=None, status=None):
    """读数据库出清单（前端只吃这个）。"""
    one = bool(folder) and folder != "all"
    sql = "SELECT * FROM videos"
    where, args = [], []
    if one:
        where.append("folder_name=?"); args.append(folder)
    if q:
        where.append("(title LIKE ? OR aweme_id LIKE ? OR author LIKE ?)")
        args += ["%" + q + "%"] * 3
    if stage and status is not None:
        col = dict(STAGES).get(stage)
        if col:
            where.append("%s=?" % col); args.append(int(status))
    if where:
        sql += " WHERE " + " AND ".join(where)
    # 2026-10-19 修「同步成功但列表看不到新收藏」：旧排序 ORDER BY folder_name,
    # page_index ASC —— page_index 是发布时间戳，ai 夹 3003 条 > LIMIT 1500 时
    # 返回的是最老的 1500 条，最新收藏（page_index 最大）永远排在末尾被截掉。
    # 改为：收藏时间（found_at）最新在前，同一收藏时间再按 page_index 兜底。
    #
    # ★2026-10-26 改「时效性排序」：主人说「信息越靠近现在时效性越高，评分要往前排，
    #   默认的加分就是时间；但主要还是靠手工（鼠标移上去点上/下箭头）」。
    #   排序改为三级：
    #     ① manual_rank DESC —— 手工 ↑ = +1、↓ = -1，可以累加，★主排序键
    #     ② publish_ts  DESC —— ★真实发布时间（不是采集时间），越新越前
    #     ③ found_at    DESC —— 兜底，保证顺序稳定
    #   publish_ts 来源：aweme_id>>32（雪花算法，全 5460 条可算）
    #   + raw_favorites.extra_json.create_time 精确值覆盖 267 条
    # ★2026-11-03 修「同步了很多次，AI 夹顶上还是几天前的视频」：
    #   本机实测根因 —— 新入库的行 publish_ts 是 NULL（回填脚本只跑过一次，
    #   同步/回填新插入时不写这个字段），而 SQLite 的 DESC 把 NULL 排在最后，
    #   于是「最近收藏的」全沉到列表末尾，屏幕顶上永远是最早算出 publish_ts 的那批。
    #   改：主排序键换成 found_at（= 收藏入库时间，就是「最近收藏」），
    #       publish_ts 降为同一天的次级键，且用 COALESCE 防 NULL 再破坏顺序。
    # ★2026-11-04：主排序键换成 page_index（抖音收藏时间 epoch 秒）——
    #   found_at 是「同步抓取时间」，一次同步会把几百条压成同一秒（实测 107 条
    #   挤在 '2026-10-19 14:55:17'），按它排等于按「哪天被扫到」排，再用发布时间
    #   兜底 ⇒ 结果就是主人说的「今天看到的视频是我三个月以前收藏的」。
    #   page_index 逐条不同、且与收藏夹页面顺序一致，才是真·收藏时间。
    # ★2026-11-09：page_index 语义收敛为「夹内收藏顺序（0=最新）」后，
    #   旧的 DESC（把大数当更新）会把「已推后的历史条目」全排到首屏。
    #   改为两段：① 本轮真实 DOM 同步刷出的序号（0..9999）按 ASC = 最新在前；
    #             ② 其余历史条目（推成 -1 / 作品发布时间戳）按采集时间与
    #                发布时间兜底，绝不抢占首屏。manual_rank 仍是手工置顶主键。
    sql += (" ORDER BY folder_name ASC, manual_rank DESC,"
            " CASE WHEN COALESCE(page_index,0) BETWEEN 0 AND 9999"
            "      THEN 0 ELSE 1 END ASC,"
            " CASE WHEN COALESCE(page_index,0) BETWEEN 0 AND 9999"
            "      THEN COALESCE(page_index,0) ELSE 0 END ASC,"
            " found_at DESC, COALESCE(publish_ts,0) DESC LIMIT ?")
    args.append(max(1, min(int(limit), 20000)))

    c = connect()
    rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    tot = c.execute("SELECT COUNT(*) AS n FROM videos").fetchone()["n"]
    per = [dict(r) for r in c.execute(
        "SELECT folder_name AS folder, COUNT(*) AS total,"
        " SUM(download_status=2) AS mp4,"
        " SUM(subtitle_status=2) AS srt,"
        " SUM(knowledge_status=2) AS kb,"
        " SUM(vlm_status=2) AS vlm"
        " FROM videos GROUP BY folder_name ORDER BY COUNT(*) DESC").fetchall()]
    meta = {r["k"]: r["v"] for r in c.execute("SELECT k,v FROM scan_meta")}
    c.close()
    return {"rows": rows, "total": int(tot), "per_folder": per, "meta": meta}


def counts():
    c = connect()
    d = dict(c.execute(
        "SELECT COUNT(*) AS total,"
        " SUM(download_status=2) AS mp4,"
        " SUM(download_status=1) AS mp4_doing,"
        " SUM(subtitle_status=2) AS srt,"
        " SUM(knowledge_status=2) AS kb,"
        " SUM(vlm_status=2) AS vlm,"
        " SUM(vlm_status=1) AS vlm_doing FROM videos").fetchone())
    c.close()
    return {k: int(v or 0) for k, v in d.items()}


def set_status(aweme_id, stage, status, path=None, note=None):
    """写单个阶段状态（下载器/STT/理解跑完后回调这里）。"""
    col = dict(STAGES).get(stage)
    if not col:
        return {"ok": False, "error": "未知阶段: %s" % stage}
    sets = ["%s=?" % col, "updated_at=?"]
    vals = [int(status), _now()]
    pmap = {"download": "video_path", "subtitle": "subtitle_path",
            "vlm": "vlm_path", "knowledge": "knowledge_path"}
    if path:
        sets.append("%s=?" % pmap[stage]); vals.append(path)
    if note:
        sets.append("note=?"); vals.append(note)
    vals.append(aweme_id)
    with _LOCK:
        c = connect()
        cur = c.execute("UPDATE videos SET %s WHERE aweme_id=?" %
                        ",".join(sets), vals)
        n = cur.rowcount
        c.commit()
        c.close()
    return {"ok": bool(n), "changed": n}


def get(aweme_id):
    c = connect()
    r = c.execute("SELECT * FROM videos WHERE aweme_id=?",
                  (aweme_id,)).fetchone()
    c.close()
    return dict(r) if r else None
