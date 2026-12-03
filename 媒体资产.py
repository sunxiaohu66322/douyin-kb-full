# -*- coding: utf-8 -*-
"""媒体资产层 —— V2.1 新增能力，**不改 `videos` 表结构**。

设计理由（2026-10-24）：
  `videos` 表 22 列、5437 行，是主数据；直接加列要全表迁移、风险高。
  这里用**旁挂表**（`媒体资产.db`）承载 V2.1 新增的六类字段：
    ① 封面   cover_path / cover_source / cover_status / cover_updated_at
    ② 排序   priority / sort_order
    ③ 访问   access_count / last_access
    ④ 隐藏   hidden
    ⑤ 排除   media_excluded（彻底清理后防止同步补回）
    ⑥ 收藏夹 media_folder（一个作品可属多个收藏夹）

  旁挂的好处：本文件坏了删掉即可重建，`videos` 一行不动。

契约（所有函数返回 dict，永不抛异常）：
  ok=True  成功
  ok=False error=<原因>   —— 调用方必须把它当"没做成"，不许当默认值
"""
import os
import sqlite3
import datetime
import json

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "数据", "媒体资产.db")


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    return c


SCHEMA = """
CREATE TABLE IF NOT EXISTS media_extra (
  aweme_id        TEXT PRIMARY KEY,
  cover_path      TEXT    DEFAULT '',
  cover_source    TEXT    DEFAULT '',   -- platform / first_image / video_frame / manual
  cover_status    INTEGER DEFAULT 0,    -- 0 未获取 1 已获取 2 失败
  cover_updated_at TEXT   DEFAULT '',
  priority        INTEGER DEFAULT 0,    -- 0 普通 1 置顶
  sort_order      REAL    DEFAULT 0,    -- 手动拖动排序，小的在前
  access_count    INTEGER DEFAULT 0,
  last_access     TEXT    DEFAULT '',
  hidden          INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS media_excluded (
  aweme_id   TEXT PRIMARY KEY,
  title      TEXT DEFAULT '',
  reason     TEXT DEFAULT '',
  origin     TEXT DEFAULT '',           -- user_delete / batch_clean
  at         TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS media_folder (
  aweme_id   TEXT NOT NULL,
  folder_id  TEXT NOT NULL,
  folder_name TEXT DEFAULT '',
  at         TEXT DEFAULT '',
  PRIMARY KEY (aweme_id, folder_id)
);
CREATE INDEX IF NOT EXISTS ix_folder ON media_folder(folder_id);
CREATE TABLE IF NOT EXISTS wiki_task (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  aweme_id   TEXT NOT NULL,
  title      TEXT DEFAULT '',
  srt_path   TEXT DEFAULT '',
  vlm_path   TEXT DEFAULT '',
  reason     TEXT DEFAULT '',
  status     INTEGER DEFAULT 0,         -- 0 待处理 1 处理中 2 成功 3 失败
  retries    INTEGER DEFAULT 0,
  err        TEXT DEFAULT '',
  created_at TEXT DEFAULT '',
  updated_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_wiki_aweme ON wiki_task(aweme_id);
CREATE INDEX IF NOT EXISTS ix_wiki_status ON wiki_task(status);
CREATE TABLE IF NOT EXISTS vlm_manual (
  aweme_id  TEXT PRIMARY KEY,
  at        TEXT DEFAULT '',
  note      TEXT DEFAULT ''
);
"""


def ensure():
    """建表。幂等，每次调用开销 <1ms。"""
    try:
        c = conn()
        c.executescript(SCHEMA)
        c.commit()
        c.close()
        return {"ok": True, "db": DB_PATH}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


# ───────────────────────── ① 资源附加属性 ─────────────────────────

def get_all():
    """aweme_id → 属性 dict。一次读全表，调用方别在循环里查。"""
    out = {}
    try:
        ensure()
        c = conn()
        for r in c.execute("SELECT * FROM media_extra"):
            out[r["aweme_id"]] = dict(r)
        c.close()
    except Exception:
        pass
    return out


def get(aweme_id):
    try:
        ensure()
        c = conn()
        r = c.execute("SELECT * FROM media_extra WHERE aweme_id=?",
                      (str(aweme_id),)).fetchone()
        c.close()
        if not r:
            return {"ok": True, "item": None}
        return {"ok": True, "item": dict(r)}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


UPSERT_FIELDS = ("cover_path", "cover_source", "cover_status", "cover_updated_at",
                 "priority", "sort_order", "access_count", "last_access", "hidden")


def upsert(aweme_id, **kw):
    """只更新传进来的字段；不传的不动（避免把别的值刷成 0）。"""
    aweme_id = str(aweme_id or "").strip()
    if not aweme_id:
        return {"ok": False, "error": "aweme_id 为空"}
    fields = [(k, kw[k]) for k in UPSERT_FIELDS if k in kw]
    if not fields:
        return {"ok": False, "error": "没有可更新字段"}
    try:
        ensure()
        c = conn()
        c.execute("INSERT OR IGNORE INTO media_extra(aweme_id) VALUES(?)", (aweme_id,))
        sets = ", ".join("%s=?" % k for k, _ in fields)
        vals = [v for _, v in fields] + [aweme_id]
        c.execute("UPDATE media_extra SET %s WHERE aweme_id=?" % sets, vals)
        c.commit()
        r = c.execute("SELECT * FROM media_extra WHERE aweme_id=?", (aweme_id,)).fetchone()
        c.close()
        return {"ok": True, "item": dict(r) if r else None}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def bump_access(aweme_id):
    """记一次访问（详情被打开）。"""
    aweme_id = str(aweme_id or "").strip()
    if not aweme_id:
        return {"ok": False, "error": "aweme_id 为空"}
    try:
        ensure()
        c = conn()
        c.execute("INSERT OR IGNORE INTO media_extra(aweme_id) VALUES(?)", (aweme_id,))
        c.execute("UPDATE media_extra SET access_count=COALESCE(access_count,0)+1, "
                  "last_access=? WHERE aweme_id=?", (_now(), aweme_id))
        c.commit()
        n = c.execute("SELECT access_count FROM media_extra WHERE aweme_id=?",
                      (aweme_id,)).fetchone()
        c.close()
        return {"ok": True, "access_count": int(n[0] if n else 0)}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def set_order(pairs):
    """[{"aweme_id":x,"sort_order":1.5}, ...] 批量写手动排序。"""
    if not pairs:
        return {"ok": False, "error": "空列表"}
    try:
        ensure()
        c = conn()
        n = 0
        for p in pairs:
            a = str(p.get("aweme_id") or "").strip()
            if not a:
                continue
            c.execute("INSERT OR IGNORE INTO media_extra(aweme_id) VALUES(?)", (a,))
            c.execute("UPDATE media_extra SET sort_order=? WHERE aweme_id=?",
                      (float(p.get("sort_order") or 0), a))
            n += 1
        c.commit()
        c.close()
        return {"ok": True, "updated": n}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


# ───────────────────────── ② 排除记录 ─────────────────────────

def exclude(aweme_id, title="", reason="", origin="user_delete"):
    """彻底清理后写一条，防止下一次同步把作品补回待下载。"""
    aweme_id = str(aweme_id or "").strip()
    if not aweme_id:
        return {"ok": False, "error": "aweme_id 为空"}
    try:
        ensure()
        c = conn()
        c.execute("INSERT OR REPLACE INTO media_excluded"
                  "(aweme_id,title,reason,origin,at) VALUES(?,?,?,?,?)",
                  (aweme_id, title or "", reason or "", origin or "", _now()))
        c.commit()
        c.close()
        return {"ok": True}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def unexclude(aweme_id):
    try:
        ensure()
        c = conn()
        c.execute("DELETE FROM media_excluded WHERE aweme_id=?", (str(aweme_id),))
        c.commit()
        c.close()
        return {"ok": True}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def excluded_ids():
    """set(aweme_id)。同步/待下载列表必须减掉这一集合。"""
    out = set()
    try:
        ensure()
        c = conn()
        for r in c.execute("SELECT aweme_id FROM media_excluded"):
            out.add(str(r[0]))
        c.close()
    except Exception:
        pass
    return out


def excluded_list(limit=2000):
    out = []
    try:
        ensure()
        c = conn()
        for r in c.execute("SELECT * FROM media_excluded ORDER BY at DESC LIMIT ?",
                           (int(limit),)):
            out.append(dict(r))
        c.close()
    except Exception:
        pass
    return out


# ───────────────────────── ③ 收藏夹归属（多对多）─────────────────────────

def set_folders(aweme_id, folders):
    """folders = [{"id":..,"name":..}]。一个作品可属多个收藏夹。"""
    aweme_id = str(aweme_id or "").strip()
    if not aweme_id:
        return {"ok": False, "error": "aweme_id 为空"}
    try:
        ensure()
        c = conn()
        for f in (folders or []):
            fid = str(f.get("id") or f.get("name") or "").strip()
            if not fid:
                continue
            c.execute("INSERT OR REPLACE INTO media_folder"
                      "(aweme_id,folder_id,folder_name,at) VALUES(?,?,?,?)",
                      (aweme_id, fid, f.get("name") or "", _now()))
        c.commit()
        c.close()
        return {"ok": True}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def folder_map():
    """aweme_id → [{folder_id, folder_name}]"""
    out = {}
    try:
        ensure()
        c = conn()
        for r in c.execute("SELECT * FROM media_folder"):
            out.setdefault(r["aweme_id"], []).append(
                {"folder_id": r["folder_id"], "folder_name": r["folder_name"]})
        c.close()
    except Exception:
        pass
    return out


# ───────────────────────── ④ 图文作品扫描 ─────────────────────────

IMG_EXTS = (".jpeg", ".jpg", ".png", ".webp")

# 图文封面体检缓存：目录 mtime 变了才重算（637 张图全 md5 约 0.3s，没必要每次请求都算）
_TRUST_CACHE = os.path.join(HERE, "数据", "图文封面体检.json")


def _md5(path):
    import hashlib
    h = hashlib.md5()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def image_trust(out_dir, refresh=False):
    """每个图文目录的**可信度**：封面到底是不是这个作品的。

    为什么要这个（2026-10-24 P0）：
      实测 60 个图文目录 / 637 张图只有 499 张唯一 —— **6 个目录的首图与其他
      作品共用**（字节级同一文件），13 个目录 ≥50% 图片与他人重复。
      历史下载器把图片混存了，库里 `video_path` 为空、`download_status` 还是 0。
      这些目录里的图**不能当封面用**，否则海报墙会张冠李戴。

    返回 {aweme_id: {trust, count, shared, shared_with}}
      verified —— 目录内无一张图与其他作品重复
      partial  —— 部分重复（0 < 比例 < 50%），封面可能对但不可断言
      dirty    —— ≥50% 重复，整目录不可信
      suspect  —— 首图与他人共用，**封面必然错配**
    """
    base = os.path.join(out_dir, "图文")
    if not os.path.isdir(base):
        return {}
    try:
        dirs = sorted(d for d in os.listdir(base)
                      if os.path.isdir(os.path.join(base, d)))
    except OSError:
        return {}

    # 缓存键：目录名 + mtime
    stamp = {}
    for d in dirs:
        try:
            stamp[d] = int(os.path.getmtime(os.path.join(base, d)))
        except OSError:
            stamp[d] = 0
    if not refresh and os.path.isfile(_TRUST_CACHE):
        try:
            c0 = json.load(open(_TRUST_CACHE, encoding="utf-8"))
            if c0.get("stamp") == stamp:
                return c0.get("res") or {}
        except Exception:
            pass

    import re as _re
    owner = {}          # hash -> set(dir)
    files_of = {}       # dir -> [(file, hash)]
    for d in dirs:
        p = os.path.join(base, d)
        try:
            fs = sorted(f for f in os.listdir(p) if f.lower().endswith(IMG_EXTS))
        except OSError:
            continue
        hs = []
        for f in fs:
            h = _md5(os.path.join(p, f))
            if not h:
                continue
            hs.append((f, h))
            owner.setdefault(h, set()).add(d)
        if hs:
            files_of[d] = hs

    res = {}
    for d, hs in files_of.items():
        m = _re.search(r"(\d{19})\s*$", d) or _re.search(r"搜索_(\d+)", d)
        aid = m.group(1) if m else d
        first = hs[0][1]
        shared_with = sorted(owner.get(first, set()) - {d})
        n_shared = sum(1 for _f, h in hs if len(owner.get(h, ())) > 1)
        ratio = n_shared / len(hs)
        if shared_with:
            trust = "suspect"
        elif ratio >= 0.5:
            trust = "dirty"
        elif ratio > 0:
            trust = "partial"
        else:
            trust = "verified"
        res[aid] = {"trust": trust, "count": len(hs), "shared": n_shared,
                    "shared_with": shared_with, "dir": d}
    try:
        os.makedirs(os.path.dirname(_TRUST_CACHE), exist_ok=True)
        json.dump({"stamp": stamp, "res": res},
                  open(_TRUST_CACHE, "w", encoding="utf-8"),
                  ensure_ascii=False)
    except Exception:
        pass
    return res



def scan_image_posts(out_dir):
    """扫 `<产物目录>/图文/*` 得到 {aweme_id: {dir, count, first, name}}。

    目录名两种形态（实测）：
      2025-12-16_<标题>_<aweme_id>      ← 带日期和标题
      搜索_<aweme_id>                    ← 下载时用的临时名
    aweme_id = 末尾 19 位纯数字，或 `搜索_` 后面那串数字。
    """
    base = os.path.join(out_dir, "图文")
    res = {}
    if not os.path.isdir(base):
        return res
    try:
        for d in os.listdir(base):
            p = os.path.join(base, d)
            if not os.path.isdir(p):
                continue
            import re as _re
            m = _re.search(r"(\d{19})\s*$", d) or _re.search(r"搜索_(\d+)", d)
            if not m:
                continue
            aid = m.group(1)
            try:
                imgs = sorted(f for f in os.listdir(p) if f.lower().endswith(IMG_EXTS))
            except OSError:
                continue
            if not imgs:
                continue
            res[aid] = {"dir": p, "count": len(imgs),
                        "first": os.path.join(p, imgs[0]),
                        "images": [os.path.join(p, x) for x in imgs],
                        "name": d}
    except Exception:
        pass
    return res


# ───────────────────────── ⑤ Wiki 更新任务 ─────────────────────────

def wiki_push(aweme_id, title="", srt_path="", vlm_path="", reason=""):
    """产生一条 Wiki 更新任务（幂等：同 aweme_id 同内容已有待处理/成功记录则跳过）。"""
    aweme_id = str(aweme_id or "").strip()
    if not aweme_id:
        return {"ok": False, "error": "aweme_id 为空"}
    try:
        ensure()
        c = conn()
        r = c.execute("SELECT id,status FROM wiki_task WHERE aweme_id=? "
                      "AND srt_path=? AND vlm_path=? ORDER BY id DESC LIMIT 1",
                      (aweme_id, srt_path or "", vlm_path or "")).fetchone()
        if r and int(r["status"]) in (0, 1, 2):
            c.close()
            return {"ok": True, "id": r["id"], "dedup": True}
        c.execute("INSERT INTO wiki_task(aweme_id,title,srt_path,vlm_path,reason,"
                  "status,retries,created_at,updated_at) VALUES(?,?,?,?,?,0,0,?,?)",
                  (aweme_id, title or "", srt_path or "", vlm_path or "",
                   reason or "", _now(), _now()))
        tid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
        c.commit()
        c.close()
        return {"ok": True, "id": tid}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def wiki_tasks(status=None, limit=200):
    out = []
    try:
        ensure()
        c = conn()
        sql = "SELECT * FROM wiki_task"
        args = []
        if status is not None and str(status) != "":
            sql += " WHERE status=?"
            args.append(int(status))
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        for r in c.execute(sql, args):
            out.append(dict(r))
        c.close()
    except Exception:
        pass
    return out


def wiki_update(tid, status=None, err="", bump_retry=False):
    try:
        ensure()
        c = conn()
        sets, vals = ["updated_at=?"], [_now()]
        if status is not None:
            sets.append("status=?")
            vals.append(int(status))
        if err:
            sets.append("err=?")
            vals.append(str(err)[:500])
        if bump_retry:
            sets.append("retries=COALESCE(retries,0)+1")
        vals.append(int(tid))
        c.execute("UPDATE wiki_task SET %s WHERE id=?" % ", ".join(sets), vals)
        c.commit()
        r = c.execute("SELECT * FROM wiki_task WHERE id=?", (int(tid),)).fetchone()
        c.close()
        return {"ok": True, "item": dict(r) if r else None}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def manual_add(ids, note=""):
    """用户手动把作品加入「理解待办」——**绕过 5 秒有效语音规则**。

    为什么需要它：「加入理解待办」在界面上原是个假按钮（只改前端 state，刷新即丢）。
    纯视觉类作品没有有效语音，按自动规则永远进不了待办，但主人明确要求
    「没有有效字幕的纯视觉作品默认不自动进入，**但允许手动加入**」（任务书第六节）。
    所以这里单独记一张表，_vlm_lib 的 todo 分支会把它并进来。
    """
    ids = [str(i).strip() for i in (ids or []) if str(i).strip()]
    if not ids:
        return {"ok": False, "error": "没有有效 id"}
    try:
        ensure()
        c = conn()
        n = 0
        for a in ids:
            c.execute("INSERT OR REPLACE INTO vlm_manual(aweme_id,at,note) VALUES(?,?,?)",
                      (a, _now(), note or "手动加入"))
            n += 1
        c.commit()
        c.close()
        return {"ok": True, "added": n}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def manual_remove(ids):
    ids = [str(i).strip() for i in (ids or []) if str(i).strip()]
    if not ids:
        return {"ok": False, "error": "没有有效 id"}
    try:
        ensure()
        c = conn()
        q = ",".join("?" * len(ids))
        c.execute("DELETE FROM vlm_manual WHERE aweme_id IN (%s)" % q, ids)
        n = c.total_changes
        c.commit()
        c.close()
        return {"ok": True, "removed": n}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def manual_ids():
    out = set()
    try:
        ensure()
        c = conn()
        for r in c.execute("SELECT aweme_id FROM vlm_manual"):
            out.add(str(r[0]))
        c.close()
    except Exception:
        pass
    return out


if __name__ == "__main__":
    print(json.dumps(ensure(), ensure_ascii=False, indent=2))
    print("db:", DB_PATH)
