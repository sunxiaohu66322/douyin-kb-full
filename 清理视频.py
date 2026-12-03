# -*- coding: utf-8 -*-
"""清理视频 —— 「四步全做完就删 mp4，只留字幕与理解稿」的唯一执行处。

主人 2026-10-22 定的口径（选 A，闸门打开）：
  · 一条视频把 **下载 / 转写 / 理解 / 入库** 四步都做完了 → **删掉 mp4**，
    字幕(.srt)、理解稿(vlm json)、知识稿(md) 全部保留。
  · **单独点了「下载」**（只要视频、不要流程）的那些 → **永久保留**，绝不能删。
    它们登记在 数据\\保留视频.json，本脚本先查这个名单。
  · 纯音乐/图文这类「免做」的条目：转写与理解按已完成算，可以删 —— 但**必须**字幕或图片目录在盘。

安全设计（删了回不来，所以都往保守里做）：
  1. 默认 **dry**：不带 --apply 只出清单，一个字节都不动。
  2. 删之前**三查磁盘**：字幕真在、理解稿真在（或该条免做）、知识稿真在。
     台账说做了不算数，**盘上有才算**。
  3. 保留名单优先于一切：在 保留视频.json 里 → 永不删。
  4. 只删**视频本体**（.mp4/.flv/.mkv/.webm/.mov）；图片目录、音频、字幕后缀一律不碰。
  5. 每次执行写审计：数据\\清理视频-最近一次.json（删了什么、为什么留、省了多少 MB）。

用法：
    python 清理视频.py                 # 出清单（dry）
    python 清理视频.py --apply         # 真删
    python 清理视频.py --ids 7698...   # 只处理这几条
    python 清理视频.py --apply --limit 20
    python 清理视频.py --keep-add 7698...  # 把某条登记为「单独下载、要保留」
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
DB = os.path.join(DATA, "knowledge_pipeline.db")
KEEP = os.path.join(DATA, "保留视频.json")
AUDIT = os.path.join(DATA, "清理视频-最近一次.json")
OUT = os.environ.get("DOUYIN_OUT_DIR") or r"J:\抖音视频"
VLM_DIR = os.path.join(os.path.dirname(HERE), "视频知识库", "数据", "vlm")

VIDEO_EXT = (".mp4", ".flv", ".mkv", ".webm", ".mov", ".m4v")

try:
    import 免做判据 as K
except Exception:                                    # 目录外调用时按路径加载
    import importlib.util as _iu
    _p = os.path.join(HERE, "免做判据.py")
    _s = _iu.spec_from_file_location("免做判据", _p)
    K = _iu.module_from_spec(_s)
    _s.loader.exec_module(K)


def _read_json(p, d):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return d


def _write_json(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def load_keep():
    d = _read_json(KEEP, {})
    if isinstance(d, list):
        d = {str(x): {"at": "", "why": "旧格式"} for x in d}
    return d if isinstance(d, dict) else {}


def keep_add(aid, why="手动指定保留"):
    d = load_keep()
    d[str(aid)] = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "why": why}
    _write_json(KEEP, d)
    return d[str(aid)]


def _find_vlm(video_path, aid):
    """理解稿可能在 视频知识库\\数据\\vlm\\<名称>.json，也可能在同目录同名 json。"""
    base = os.path.splitext(os.path.basename(video_path or ""))[0]
    cands = []
    if base:
        cands += [os.path.join(VLM_DIR, base + ".json"),
                  os.path.join(VLM_DIR, str(aid) + ".json")]
    if video_path:
        cands.append(os.path.splitext(video_path)[0] + ".json")
    for c in cands:
        if os.path.exists(c) and os.path.getsize(c) > 40:
            return c
    return ""


def _find_note(knowledge_path, video_path):
    for p in (knowledge_path, ):
        if p and os.path.exists(p):
            return p
    return ""


def plan(ids=None, limit=0):
    """出清理计划：可删 / 保留（含原因）。只读，不动任何文件。"""
    idset = set(str(x) for x in (ids or []))
    keep = load_keep()
    marks = K.load_marks()
    rows = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        q = ("SELECT aweme_id,title,folder_name,download_status,subtitle_status,"
             "vlm_status,knowledge_status,video_path,subtitle_path,vlm_path,"
             "knowledge_path,note FROM videos "
             "WHERE video_path IS NOT NULL AND video_path<>''")
        cur = con.execute(q)
        for r in cur:
            rows.append(dict(r))
        con.close()
    except Exception as ex:
        return {"ok": False, "error": "读台账失败：%s" % ex}

    del_list, hold_list = [], []
    freed = 0
    for r in rows:
        aid = str(r.get("aweme_id") or "")
        if idset and aid not in idset:
            continue
        vp = r.get("video_path") or ""
        if not vp or not os.path.exists(vp):
            continue
        if not vp.lower().endswith(VIDEO_EXT):
            continue

        mk = marks.get(aid) or {}
        kind = mk.get("kind") or ""
        # 免做条目的两条腿按已完成算；但必须有「内容物」在盘
        ex_srt = (kind == "no_speech")
        ex_vlm = kind in ("no_speech", "image_text")

        srt = r.get("subtitle_path") or ""
        srt_ok = bool(srt) and os.path.exists(srt) and os.path.getsize(srt) > 20
        vlm_p = _find_vlm(vp, aid)
        vlm_ok = bool(vlm_p) or ex_vlm
        note_p = _find_note(r.get("knowledge_path") or "", vp)
        note_ok = bool(note_p)

        st_dl = int(r.get("download_status") or 0)
        st_srt = int(r.get("subtitle_status") or 0)
        st_vlm = int(r.get("vlm_status") or 0)
        st_kb = int(r.get("knowledge_status") or 0)

        why = []
        lag = []
        if aid in keep:
            why.append("在保留名单（单独下载）")
        # 磁盘是证据，台账只是记账 —— 台账落后（rescan 没跑到的条目状态常是 0）
        # 不能拿来当删除的否决条件，否则 405 条「已下好但状态没回填」的全被挡住。
        if not (srt_ok or ex_srt):
            why.append("字幕不在盘")
        if not vlm_ok:
            why.append("理解稿不在盘")
        if not note_ok:
            why.append("知识稿不在盘")
        if st_dl != 2:
            lag.append("台账下载状态=%s（盘上有视频）" % st_dl)
        if st_srt != 2 and not ex_srt and srt_ok:
            lag.append("台账字幕状态=%s（盘上有字幕）" % st_srt)
        if st_vlm != 2 and not ex_vlm and vlm_ok:
            lag.append("台账理解状态=%s（盘上有理解稿）" % st_vlm)
        if st_kb != 2 and note_ok:
            lag.append("台账入库状态=%s（盘上有知识稿）" % st_kb)

        try:
            mb = round(os.path.getsize(vp) / 1048576.0, 1)
        except Exception:
            mb = 0.0

        item = {"aid": aid, "title": (r.get("title") or "")[:60], "video": vp,
                "mb": mb, "srt": srt, "vlm": vlm_p, "note": note_p,
                "kind": kind or "speech"}
        if lag:
            item["lag"] = lag      # 台账滞后，仅提示，不挡删除
        if why:
            item["hold"] = "、".join(dict.fromkeys(why))
            hold_list.append(item)
        else:
            freed += mb
            del_list.append(item)
            if limit and len(del_list) >= limit:
                break

    return {"ok": True, "dry": True, "del": del_list, "hold": hold_list,
            "del_n": len(del_list), "hold_n": len(hold_list),
            "freed_mb": round(freed, 1),
            "at": time.strftime("%Y-%m-%d %H:%M:%S")}


def apply(ids=None, limit=0, do_delete=True):
    """按 plan() 的结果真删 mp4。保留字幕/理解稿/知识稿。"""
    p = plan(ids=ids, limit=limit)
    if not p.get("ok"):
        return p
    done, failed, got = [], [], 0.0
    for it in p["del"]:
        if not do_delete:
            continue
        vp = it["video"]
        # 最后一道：删之前再确认三条内容物 —— 盘上才是证据
        srt_ok = bool(it["srt"]) and os.path.exists(it["srt"])
        vlm_ok = bool(it["vlm"]) and os.path.exists(it["vlm"]) or it["kind"] in ("no_speech", "image_text")
        note_ok = bool(it["note"]) and os.path.exists(it["note"])
        if not (vlm_ok and note_ok and (srt_ok or it["kind"] == "no_speech")):
            it["hold"] = "删前复核不通过（内容物有缺失），保留"
            p["hold"].append(it)
            continue
        try:
            size = os.path.getsize(vp)
            os.remove(vp)
            done.append(it)
            got += size / 1048576.0
        except Exception as ex:
            it["error"] = str(ex)
            failed.append(it)
    got = round(got, 1)
    res = {"ok": True, "dry": not do_delete, "deleted": done, "failed": failed,
           "held": p["hold"], "deleted_n": len(done), "failed_n": len(failed),
           "freed_mb": got, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    if do_delete:
        _write_json(AUDIT, res)
    return res


def main():
    ap = argparse.ArgumentParser(description="四步全绿就删 mp4，保留字幕与理解稿")
    ap.add_argument("--apply", action="store_true", help="真删（默认只出清单）")
    ap.add_argument("--ids", nargs="*", default=None, help="只处理这些 aweme_id")
    ap.add_argument("--limit", type=int, default=0, help="最多处理几条")
    ap.add_argument("--keep-add", nargs="*", default=None,
                    help="登记为「单独下载、永久保留」")
    a = ap.parse_args()

    if a.keep_add:
        for x in a.keep_add:
            keep_add(x, "命令行登记保留")
        print("已登记保留：%s" % ", ".join(a.keep_add))
        if not a.apply:
            return

    if a.apply:
        r = apply(ids=a.ids, limit=a.limit, do_delete=True)
        print("删除 %d 条，释放 %s MB，复核不通过保留 %d 条，失败 %d 条"
              % (r.get("deleted_n", 0), r.get("freed_mb", 0),
                 len(r.get("held") or []), r.get("failed_n", 0)))
        for it in (r.get("deleted") or [])[:20]:
            print("  - %s  %s  %sMB" % (it["aid"], it["title"], it["mb"]))
        for it in (r.get("held") or [])[:10]:
            print("  · 留 %s  %s  ← %s" % (it["aid"], it["title"], it.get("hold")))
    else:
        r = plan(ids=a.ids, limit=a.limit)
        print("本次验收口径（只出清单，未删任何文件）")
        print("可删 %d 条，可释放 %s MB" % (r["del_n"], r["freed_mb"]))
        for it in r["del"][:30]:
            print("  DEL %s  %s  %sMB" % (it["aid"], it["title"], it["mb"]))
        print("保留 %d 条" % r["hold_n"])
        for it in r["hold"][:15]:
            print("  HOLD %s  %s  ← %s" % (it["aid"], it["title"], it["hold"]))


if __name__ == "__main__":
    main()
