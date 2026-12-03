# -*- coding: utf-8 -*-
"""免做判据 —— 「这条视频不需要转写 / 不需要视频理解」的唯一判定处。

主人 2026-10-22 定的口径：
  1) 纯音乐 / 纯舞蹈 / 没声音的视频 —— 转写出来是空的，理解也理解不出话，
     那就**不要做**，而且**直接当"已经做了"**，别在进度板上永远挂着「未做」。
  2) 图文类视频 —— 有文字的话文字就是内容，**不需要做视频理解**。
  3) 只有真正有人说话的视频才需要转写与理解。

判据来源（从强到弱，命中一条即算）：
  A. 台账/下载结果显式标了 media_type=image 或带图片目录   → kind=image_text
  B. 下载器的 no_speech 标记（STT 回「空内容」→ 纯 BGM 类）  → kind=no_speech
  C. 字幕文件存在但**有效字数太少**（中文/字母 < MIN_CHARS 或段数 < MIN_SEGS）
     → 说明转过了、确实没人说话                          → kind=no_speech
  D. 文件名/备注里带「图集 / 图文 / 纯音乐 / 舞蹈」等字样     → 弱证据，仅当 C 也成立采用

**绝不因为"没字幕"就直接免做** —— 没字幕可能只是还没转，那是「未做」，不是「免做」。
这是本条判据最容易写错的地方：只有「转过了、结果是空」才叫免做（A/B/C 都是这个语义）。

落盘：数据\\免做清单.json  {aweme_id: {kind, why, at}} —— 给进度板/流水/清理共用，
避免每次重新猜。db 不写（只读，减少风险）。
"""
from __future__ import annotations

import json
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
MARKS = os.path.join(DATA, "免做清单.json")

MIN_CHARS = 20      # 有效字数下限（中文字 + 字母 + 数字）
MIN_SEGS = 3        # 字幕段数下限

# 弱字面证据（只用于给 why 加一句人话，不单独构成判定）
_HINT = ("图集", "图文", "纯音乐", "舞蹈", "background music", "纯BGM", "纯字幕")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ── 字幕统计 ──────────────────────────────────────────────────────────────
def srt_stats(path):
    """返回 (有效字数, 段数)。文件不存在返回 (0, 0)。"""
    if not path or not os.path.exists(path):
        return 0, 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception:
        return 0, 0
    segs = len(re.findall(r"^\s*\d+\s*$", raw, re.M))
    body = re.sub(r"^\s*\d+\s*$", "", raw, flags=re.M)         # 序号行
    body = re.sub(r"\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->\s*"
                  r"\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}", "", body)   # 时间轴
    body = re.sub(r"<[^>]+>", "", body)                        # html 标签
    chars = len(re.sub(r"[^\w\u4e00-\u9fff]", "", body))
    if segs == 0 and chars:
        segs = 1
    return chars, segs


def _hint_of(*texts):
    blob = " ".join(t for t in texts if t).lower()
    for h in _HINT:
        if h.lower() in blob:
            return h
    return ""


# ── 主判定 ────────────────────────────────────────────────────────────────
def classify(mp4="", srt="", note="", media_type="", images_dir="",
             title="", audio=""):
    """判这条视频要不要做转写 / 理解。

    返回 {"skip_srt":bool, "skip_vlm":bool, "kind":..., "why":str}
      kind: speech | no_speech | image_text | unknown
    """
    note = note or ""
    mt = (media_type or "").lower()

    # A. 图文 / 图集 —— 文字即内容，不做理解；也没有音轨就顺带不做转写
    if mt in ("image", "images", "album", "图文", "图集") or images_dir:
        return {"skip_srt": not audio, "skip_vlm": True, "kind": "image_text",
                "why": "图文/图集：文字即内容，不需要视频理解"}

    # B. 下载器显式判过「STT 空内容 = 纯 BGM」
    if "no_speech" in note.lower() or "无语音" in note or "纯 BGM" in note.upper() \
            or "纯BGM" in note:
        return {"skip_srt": True, "skip_vlm": True, "kind": "no_speech",
                "why": "无语音（纯音乐/纯字幕）：转写必为空，理解也无话可解"}

    # C. 字幕转过了，但内容几乎为空 —— 这才是「确实没人说话」的铁证
    chars, segs = srt_stats(srt)
    if srt and os.path.exists(srt) and chars < MIN_CHARS:
        return {"skip_srt": False, "skip_vlm": True, "kind": "no_speech",
                "why": "转写只出 %d 字 / %d 段：实际没有语音，豁免理解" % (chars, segs)}

    hint = _hint_of(title, note, os.path.basename(mp4 or ""))
    # D. 字面线索只做补充说明 —— 单独不构成免做（否则「舞蹈」二字会误杀有人声的视频）
    if hint and chars and chars < MIN_CHARS * 3:
        return {"skip_srt": False, "skip_vlm": True, "kind": "no_speech",
                "why": "含「%s」且转写仅 %d 字：按无语音处理" % (hint, chars)}

    return {"skip_srt": False, "skip_vlm": False, "kind": "speech", "why": ""}


# ── 落盘清单（给进度板/流水/清理共用）────────────────────────────────────
def load_marks():
    m = _read_json(MARKS, {})
    return m if isinstance(m, dict) else {}


def save_mark(aid, kind, why=""):
    if not aid:
        return
    m = load_marks()
    prev = m.get(str(aid)) or {}
    if prev.get("kind") == kind and prev.get("why") == why:
        return
    m[str(aid)] = {"kind": kind, "why": why,
                   "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        _write_json(MARKS, m)
    except Exception:
        pass


def mark_row(row):
    """按台账一行（含 video_path/subtitle_path/note/…）判定并落盘，返回判定结果。"""
    r = row or {}
    res = classify(mp4=r.get("video_path") or "", srt=r.get("subtitle_path") or "",
                   note=r.get("note") or "", media_type=r.get("media_type") or "",
                   images_dir=r.get("images_dir") or "", title=r.get("title") or "",
                   audio=r.get("audio") or "")
    if res["kind"] in ("no_speech", "image_text"):
        save_mark(r.get("aweme_id") or r.get("video_id"), res["kind"], res["why"])
    return res


DB = os.path.join(DATA, "knowledge_pipeline.db")


def exempt_map():
    """一次性算出「哪些条目免做」：{aweme_id: (skip_srt, skip_vlm, why)}。

    直接只读查台账，不依赖调用方传进来的字段形状 —— 流水/进度板/清理都可能
    拿不到 note / subtitle_path，这里统一给真值。命中即落盘免做清单，下次免算。
    """
    out = {}
    marks = load_marks()
    try:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        cur = con.execute(
            "SELECT aweme_id,title,video_path,subtitle_path,vlm_path,"
            "knowledge_status,subtitle_status,vlm_status,note FROM videos")
        for r in cur:
            aid = str(r["aweme_id"])
            mk = marks.get(aid) or {}
            if mk.get("kind") in ("no_speech", "image_text"):
                out[aid] = (mk["kind"] == "no_speech", True,
                            mk.get("why") or mk["kind"])
                continue
            res = classify(mp4=r["video_path"] or "", srt=r["subtitle_path"] or "",
                           note=r["note"] or "", title=r["title"] or "")
            if res["kind"] in ("no_speech", "image_text"):
                save_mark(aid, res["kind"], res["why"])
                out[aid] = (res["skip_srt"], res["skip_vlm"], res["why"])
        con.close()
    except Exception:
        pass
    return out


def exempt_for_ledger(aid, has=None, row=None):
    """给流水/进度板用：返回 (skip_srt, skip_vlm, why)。先看清单，再现场判一次。"""
    aid = str(aid or "")
    m = load_marks().get(aid)
    if m and m.get("kind") in ("no_speech", "image_text"):
        k = m["kind"]
        return (k == "no_speech"), True, m.get("why") or k
    if row:
        res = classify(mp4=row.get("video_path") or "", srt=row.get("subtitle_path") or "",
                       note=row.get("note") or "", media_type=row.get("media_type") or "",
                       images_dir=row.get("images_dir") or "", title=row.get("title") or "")
        return res["skip_srt"], res["skip_vlm"], res["why"]
    has = has or {}
    if has.get("srt"):        # 有字幕就别免（除非内容为空，那要 row 才能判）
        return False, False, ""
    return False, False, ""


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        srt = p
        if p.lower().endswith(".mp4"):
            srt = os.path.splitext(p)[0] + ".srt"
        res = classify(mp4=p, srt=srt, title=os.path.basename(p))
        print(json.dumps({"path": p, "srt_stats": srt_stats(srt), **res},
                         ensure_ascii=False))
