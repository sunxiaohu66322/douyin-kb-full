# -*- coding: utf-8 -*-
"""抖音作品资产管理（2026-10-20 主令）。

三个入口共用（分享链接快速处理 / 收藏视频 / 未来其他）：同一套
「记录资产 → 归档移动 → 安全删除」逻辑，任务状态各归各 owner，互不掺和。

真源分三层：
  · 生成物本体      —— J:\抖音视频\（mp4/srt）与 J:\抖音视频\图文\<作品>\（图/zip/音频）
  · 归档目的地      —— J:\抖音视频\影片、J:\抖音视频\零散知识（没有就建）
  · 资产索引        —— 数据\\抖音资产.db（本模块独占写；按 aweme_id 一行）

共享判定：一条文件路径被判为「共享」当且仅当它被**不同 aweme_id** 的两处引用
（快速任务记录 / 资产索引 / 拆书台账 videos / 挂机下载台账任何一处都算）。
共享文件删除预览里标「共享不动」，绝不自动删；归属不明的（已归档区里的）
一律拒绝，须在归档页签里人工处理。
"""

import os
import re
import sys
import json
import time
import shutil
import sqlite3

_HERE = os.path.dirname(os.path.abspath(__file__))
ASSET_DB = os.path.join(_HERE, "数据", "抖音资产.db")
LEDGER_DB = os.path.join(_HERE, "数据", "knowledge_pipeline.db")
HANGJI_LEDGER = os.path.join(_HERE, "数据", "挂机下载台账.json")
QUICK_STATE = os.path.join(_HERE, "数据", "快速处理任务.json")
VIDEO_ROOT = r"J:\抖音视频"
DEST_DIRS = {
    "影片": os.path.join(VIDEO_ROOT, "影片"),
    "零散知识": os.path.join(VIDEO_ROOT, "零散知识"),
}

_DDL = """
CREATE TABLE IF NOT EXISTS assets (
  aweme_id    TEXT PRIMARY KEY,
  media_type  TEXT DEFAULT 'video',
  title       TEXT DEFAULT '',
  share_url   TEXT DEFAULT '',
  video_path  TEXT DEFAULT '',
  srt_path    TEXT DEFAULT '',
  image_dir   TEXT DEFAULT '',
  image_zip   TEXT DEFAULT '',
  audio_path  TEXT DEFAULT '',
  image_total INTEGER DEFAULT 0,
  image_ok    INTEGER DEFAULT 0,
  category    TEXT DEFAULT '未归档',
  source      TEXT DEFAULT '',
  updated_at  TEXT DEFAULT ''
)
"""


def _conn():
    os.makedirs(os.path.dirname(ASSET_DB), exist_ok=True)
    con = sqlite3.connect(ASSET_DB)
    con.execute(_DDL)
    return con


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _norm(p):
    return os.path.normpath(p or "")


# ── 登记 ─────────────────────────────────────────────────────────────────
def upsert_from_result(r, title="", source="quick"):
    """把一次 pipeline RESULT 落成/更新资产行。r 至少要有 aweme_id。"""
    aid = str(r.get("aweme_id") or "")
    if not aid:
        return False
    con = _conn()
    con.execute("""
        INSERT INTO assets (aweme_id, media_type, title, video_path, srt_path,
            image_dir, image_zip, audio_path, image_total, image_ok,
            category, source, updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,COALESCE(
            (SELECT category FROM assets WHERE aweme_id=?),'未归档'),?,?)
        ON CONFLICT(aweme_id) DO UPDATE SET
          media_type=excluded.media_type, title=excluded.title,
          video_path=excluded.video_path, srt_path=excluded.srt_path,
          image_dir=excluded.image_dir, image_zip=excluded.image_zip,
          audio_path=excluded.audio_path, image_total=excluded.image_total,
          image_ok=excluded.image_ok, source=excluded.source,
          updated_at=excluded.updated_at
    """, (aid, r.get("media_type") or "video", title,
          r.get("video") or "", r.get("srt") or "",
          r.get("image_dir") or "", r.get("image_zip") or "",
          r.get("audio_path") or "", r.get("image_total") or 0,
          r.get("image_ok") or 0, aid, source, _now()))
    con.commit()
    con.close()
    return True


def get_asset(aid):
    con = _conn()
    row = con.execute("select * from assets where aweme_id=?", (str(aid),)).fetchone()
    con.close()
    if not row:
        return None
    cols = ["aweme_id", "media_type", "title", "share_url", "video_path", "srt_path",
            "image_dir", "image_zip", "audio_path", "image_total", "image_ok",
            "category", "source", "updated_at"]
    return dict(zip(cols, row))


def set_category(aid, category):
    con = _conn()
    con.execute("UPDATE assets SET category=?, updated_at=? WHERE aweme_id=?",
                (category, _now(), str(aid)))
    con.commit()
    con.close()


def get_category(aid):
    a = get_asset(aid)
    return (a or {}).get("category") or "未归档"


# ── 引用与共享判定 ───────────────────────────────────────────────────────
def _quick_tasks():
    try:
        with open(QUICK_STATE, encoding="utf-8") as f:
            st = json.load(f)
        return st.get("tasks") or []
    except Exception:
        return []


def _ledger_rows():
    """台账 videos：{aweme_id: (video_path, subtitle_path)}。读失败不挡删除预览。"""
    out = {}
    try:
        con = sqlite3.connect(LEDGER_DB)
        for aid, vp, sp in con.execute("select aweme_id, video_path, subtitle_path from videos"):
            out[str(aid)] = (vp or "", sp or "")
        con.close()
    except Exception:
        pass
    return out


def _hangji_items():
    try:
        with open(HANGJI_LEDGER, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _refs_by_path(exclude_aid="", include_ledger=True):
    """path_norm -> set(aweme_id 引用方)。共享 = 引用方 ≥ 2（或含别的 aid）。

    include_ledger=False：归档场景用 —— 台账行会随移动被 sync_paths_after_move
    同步更新，台账引用不应挡住归档；删除场景仍要算台账（删除不同步引用）。"""
    refs = {}

    def add(path, aid):
        p = _norm(path)
        if not p:
            return
        refs.setdefault(p, set()).add(str(aid))

    ex = str(exclude_aid or "")
    for t in _quick_tasks():
        aid = str(t.get("aid") or "")
        if aid and aid == ex:
            continue
        # 无 aid 的任务用任务 id 做引用方键 —— 两条无 aid 任务引同一文件也能互相算共享
        rkey = aid or ("qid:" + str(t.get("id") or "?"))
        for k in ("video", "srt", "image_dir", "images_dir", "image_zip", "audio"):
            add(t.get(k) or "", rkey)
    if include_ledger:
        for aid, (vp, sp) in _ledger_rows().items():
            if aid == ex:
                continue
            add(vp, aid)
            add(sp, aid)
    for vid, item in _hangji_items().items():
        if str(vid) == ex:
            continue
        add((item or {}).get("video") or "", vid)
        add((item or {}).get("srt") or "", vid)
    # 资产索引本身也算引用方（删除自当前 aid 的要排除自己）
    try:
        con = _conn()
        for row in con.execute("select aweme_id, video_path, srt_path, image_dir,"
                               " image_zip, audio_path from assets"):
            r_aid = str(row[0])
            if r_aid == ex:
                continue
            for p in row[1:]:
                add(p or "", r_aid)
        con.close()
    except Exception:
        pass
    return refs


def _is_shared(p, refs):
    s = refs.get(_norm(p)) or set()
    return len(s - {""}) >= 2 or (len(s) == 1 and "" not in s)


def collect_assets(t, exclude_aid=""):
    """从一条快速任务记录里收集资产清单（含共享标记与字节数）。"""
    refs = _refs_by_path(exclude_aid=str(t.get("aid") or ""))
    aid = str(t.get("aid") or "")
    out = []

    def _stat(p, kind):
        p = p or ""
        if not p:
            return None
        pn = _norm(p)
        if not os.path.exists(pn):
            return {"path": pn, "kind": kind, "size": 0, "missing": True}
        if os.path.isdir(pn):
            size = sum(os.path.getsize(os.path.join(r, f))
                       for r, _d, fs in os.walk(pn) for f in fs)
        else:
            size = os.path.getsize(pn)
        return {"path": pn, "kind": kind, "size": size}

    for key, kind in (("video", "视频"), ("srt", "字幕"), ("image_zip", "图片包"),
                      ("audio", "音频")):
        it = _stat(t.get(key) or "", kind)
        if it:
            out.append(it)
    # image_dir 整目录（快速任务字段名是 images_dir，两键兼容）
    d = t.get("image_dir") or t.get("images_dir") or ""
    if d and os.path.isdir(_norm(d)):
        size = sum(os.path.getsize(os.path.join(r, f))
                   for r, _dd, fs in os.walk(_norm(d)) for f in fs)
        out.append({"path": _norm(d), "kind": "图片目录", "size": size})
    for it in out:
        it["shared"] = len((refs.get(it["path"]) or set()) - {""}) >= 2
        # 已归档区的文件不许被「删除任务」顺手清掉 —— 归属已转入归档体系
        it["in_archive"] = any(
            it["path"].startswith(_norm(DEST_DIRS[target]) + os.sep)
            for target in DEST_DIRS)
    return out


# ── 归档 ─────────────────────────────────────────────────────────────────
def _unique_dest(dest):
    """目标已存在 → 追加 -2/-3…，绝不合并也绝不覆盖。"""
    if not os.path.exists(dest):
        return dest
    base, ext = (os.path.splitext(dest) if os.path.isfile(dest) else (dest, ""))
    for i in range(2, 999):
        cand = "%s-%d%s" % (base, i, ext)
        if not os.path.exists(cand):
            return cand
    return None


def archive_asset(t, target):
    """把一条任务的全部专属产物真实移动到「影片 / 零散知识」。

    返回 (ok, 移动清单, 新 task 字段映射, err)。幂等：已归档且文件都在 → 直接 ok。
    """
    if target not in DEST_DIRS:
        return False, [], {}, "归档目标只支持 影片 / 零散知识"
    dest_root = DEST_DIRS[target]
    os.makedirs(dest_root, exist_ok=True)
    aid = str(t.get("aid") or "")
    refs = _refs_by_path(exclude_aid=aid, include_ledger=False)
    moves, patch = [], {}

    def patch_key(k):
        return {"video": "video", "srt": "srt", "image_zip": "image_zip",
                "audio": "audio", "image_dir": "image_dir"}.get(k)

    def move_file_pair(src, kind, folder):
        if not src or not os.path.exists(_norm(src)):
            return
        dest = _unique_dest(os.path.join(folder, os.path.basename(src)))
        shutil.move(_norm(src), dest)
        moves.append({"from": _norm(src), "to": dest, "kind": kind})
        patch[patch_key(kind)] = dest

    is_gallery = bool((t.get("image_dir") or t.get("images_dir"))
                      and os.path.isdir(_norm(t.get("image_dir") or t.get("images_dir"))))
    if is_gallery:
        _img_dir = _norm(t.get("image_dir") or t.get("images_dir"))
        base = os.path.basename(_img_dir)
        dest_dir = _unique_dest(os.path.join(dest_root, "图文", base))
        if dest_dir is None:
            return False, moves, patch, "目标目录生成失败（重名次数用尽）"
        os.makedirs(os.path.dirname(dest_dir), exist_ok=True)
        shutil.move(_img_dir, dest_dir)
        moves.append({"from": _img_dir, "to": dest_dir, "kind": "图片目录"})
        patch["image_dir"] = dest_dir
        patch["images_dir"] = dest_dir
        for k in ("image_zip", "audio", "srt"):
            p = t.get(k) or ""
            if p and _norm(p).startswith(_img_dir + os.sep):
                np = _norm(dest_dir) + _norm(p)[len(_img_dir):]
                moves.append({"from": _norm(p), "to": np, "kind": k + "（随目录）"})
                patch[patch_key(k)] = np
        # 散落在别处的字幕/附件也归档
        for k in ("srt",):
            p = t.get(k) or ""
            if p and os.path.exists(_norm(p)) and not _norm(p).startswith(_norm(dest_dir)):
                move_file_pair(p, k, dest_dir)
        # 图文如另有视频本体（罕见），一并带走
        p = t.get("video") or ""
        if p and os.path.exists(_norm(p)) and not _norm(p).startswith(_norm(dest_dir)):
            move_file_pair(p, "video", os.path.join(dest_root, "图文"))
    else:
        v = t.get("video") or ""
        if v and os.path.exists(_norm(v)):
            if len((refs.get(_norm(v)) or set()) - {""}) >= 2:
                pass  # 共享视频不移动 —— 移走会弄断别人的引用
            else:
                move_file_pair(v, "video", dest_root)
        s = t.get("srt") or ""
        if s and os.path.exists(_norm(s)):
            if len((refs.get(_norm(s)) or set()) - {""}) >= 2:
                pass
            else:
                move_file_pair(s, "srt", dest_root)
        if not moves:
            return False, moves, patch, "这条任务没有可移动的产物（文件不存在或为共享件）"

    return True, moves, patch, ""


def drop_asset(aid):
    con = _conn()
    con.execute("DELETE FROM assets WHERE aweme_id=?", (str(aid),))
    con.commit()
    con.close()


def sync_paths_after_move(aid, video="", srt="", image_dir="", image_zip="", audio="",
                          old_video="", old_srt=""):
    """归档移动后同步所有同 aweme_id 的引用：拆书台账 videos + 挂机下载台账 + 资产行。

    aid 为空（老任务没记 aweme_id）时按旧路径反查台账行补出 aid。"""
    aid = str(aid or "")
    if not aid and (old_video or old_srt):
        try:
            con = sqlite3.connect(LEDGER_DB)
            row = con.execute(
                "select aweme_id from videos where video_path=? or subtitle_path=?",
                (old_video or "\x00", old_srt or "\x00")).fetchone()
            con.close()
            if row:
                aid = str(row[0])
        except Exception:
            pass
    if not aid:
        return
    try:
        con = sqlite3.connect(LEDGER_DB)
        if video:
            con.execute("UPDATE videos SET video_path=? WHERE aweme_id=?", (video, aid))
        if srt:
            con.execute("UPDATE videos SET subtitle_path=? WHERE aweme_id=?", (srt, aid))
        con.commit()
        con.close()
    except Exception:
        pass
    try:
        with open(HANGJI_LEDGER, encoding="utf-8") as f:
            hj = json.load(f) or {}
        item = hj.get(aid)
        if isinstance(item, dict):
            if video:
                item["video"] = video
            if srt:
                item["srt"] = srt
            tmp = HANGJI_LEDGER + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(hj, f, ensure_ascii=False, indent=1)
            os.replace(tmp, HANGJI_LEDGER)
    except Exception:
        pass
    set_category(aid, get_category(aid))


def delete_preview(t):
    """删除预览：清单 + 空间 + 共享/已归档标记。只读，不动文件。"""
    items = collect_assets(t)
    for it in items:
        it["cwd_ok"] = True
    return items


def delete_execute(t):
    """按预览结论真删：删作品所有专属资源（含已归档区里的 —— 主令：跟这条链接
    相关的资料都可以删）；跨 aweme 共享的文件绝不自动删。"""
    removed, kept = [], []
    for it in collect_assets(t):
        path = it["path"]
        if it.get("shared"):
            kept.append({**it, "reason": "共享件（被其他作品引用），没动"})
            continue
        if it.get("missing"):
            kept.append({**it, "reason": "文件已不存在"})
            continue
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
            removed.append({**it, "reason": "已删除"})
        except Exception as e:
            kept.append({**it, "reason": "删除失败：%s" % e})
    # 盘上可能还有该图文目录里未列附件（如 part 残片）——目录级删除已整树收走
    return removed, kept
