# -*- coding: utf-8 -*-
"""查：新下的视频有没有字幕（STT），以及没字幕的该怎么补。

用法：python _查字幕覆盖.py
"""
import os
import sqlite3
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")

c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row

print("════ 全库 ════")
tot = c.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
dl = c.execute("SELECT COUNT(*) FROM videos WHERE download_status=2").fetchone()[0]
has_srt = c.execute("SELECT COUNT(*) FROM videos WHERE subtitle_status=2").fetchone()[0]
no_srt = c.execute("SELECT COUNT(*) FROM videos WHERE download_status=2 AND subtitle_status!=2").fetchone()[0]
print("总 %d ｜ 已下 %d ｜ 有字幕 %d ｜ ★已下但没字幕 %d" % (tot, dl, has_srt, no_srt))

print()
print("════ 收藏夹「网络运营技术」 ════")
rows = c.execute("SELECT aweme_id,video_path,subtitle_path,subtitle_status,"
                 "has_builtin_subtitle FROM videos WHERE folder_name=?",
                 ("网络运营技术",)).fetchall()
print("总 %d 条" % len(rows))
st = Counter(r["subtitle_status"] for r in rows)
print("subtitle_status 分布: %s" % dict(st))
dl_rows = [r for r in rows if (r["video_path"] or "").strip() and os.path.exists(r["video_path"])]
print("★ 磁盘上有视频文件: %d" % len(dl_rows))
# 逐个查 srt 真实存在
real_srt = 0
missing = []
for r in dl_rows:
    sp = (r["subtitle_path"] or "").strip()
    if sp and os.path.exists(sp):
        real_srt += 1
    else:
        # 试同名 .srt
        cand = os.path.splitext(r["video_path"])[0] + ".srt"
        if os.path.exists(cand):
            real_srt += 1
        else:
            missing.append(r)
print("★ 磁盘上真有 .srt        : %d" % real_srt)
print("★ 有视频但没 srt         : %d   ← 要补" % len(missing))

print()
print("--- 没字幕的前 12 条（看是视频还是音频）---")
for r in missing[:12]:
    p = r["video_path"]
    ext = os.path.splitext(p)[1].lower()
    sz = os.path.getsize(p) / 1048576.0
    print("  %s  %6.2f MB  %-6s  %s"
          % (r["aweme_id"], sz, ext, os.path.basename(p)[:44]))

print()
print("════ 补字幕待办（全库）════")
todo = c.execute("SELECT COUNT(*) FROM videos WHERE download_status=2 "
                 "AND subtitle_status!=2").fetchone()[0]
print("已下但没字幕: %d 条" % todo)
