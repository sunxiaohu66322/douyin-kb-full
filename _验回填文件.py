# -*- coding: utf-8 -*-
"""检查「可回填」的文件是否真的是正常视频（只读）。

判据：
  ① 文件头第 4~8 字节 == b'ftyp'（mp4/m4a 都符合）
     mp3 则看开头是否 == b'ID3' 或 0xFFFB/0xFFF3
  ② 大小 >= 100 KB（30 KB 的 mp4 几乎肯定是下载失败的碎片）

用法：python _验回填文件.py
"""
import os
import sqlite3

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "数据", "knowledge_pipeline.db")
MIN = 100 * 1024


def kind(path):
    with open(path, "rb") as f:
        h = f.read(12)
    ext = os.path.splitext(path)[1].lower()
    if len(h) >= 8 and h[4:8] == b"ftyp":
        return "mp4", True
    if h[:3] == b"ID3" or (len(h) >= 2 and h[0] == 0xFF and (h[1] & 0xE0) == 0xE0):
        return "mp3", True
    if h[:4] == b"\x1a\x45\xdf\xa3":
        return "webm", True
    return "?", False


c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
cand = []
for r in c.execute("SELECT aweme_id,folder_name,video_path,title FROM videos "
                   "WHERE download_status != 2"):
    p = (r["video_path"] or "").strip()
    if p and os.path.exists(p) and os.path.getsize(p) >= 1024:
        cand.append(dict(r))

print("候选 %d 条" % len(cand))
print()

ok, small, badhdr = [], [], []
for r in cand:
    p = r["video_path"].strip()
    sz = os.path.getsize(p)
    k, good = kind(p)
    if not good:
        badhdr.append((r, sz, k))
    elif sz < MIN:
        small.append((r, sz, k))
    else:
        ok.append((r, sz, k))

print("★ 正常（有正确文件头 且 >=100KB）: %d" % len(ok))
print("  偏小（有正确文件头 但 <100KB）  : %d" % len(small))
print("  坏头（文件头不对）              : %d" % len(badhdr))
print()

if ok:
    from collections import Counter
    ex = Counter(x[2] for x in ok)
    print("正常文件按类型: %s" % dict(ex))
    print("最小 %d B ｜ 最大 %d B ｜ 合计 %.1f MB"
          % (min(x[1] for x in ok), max(x[1] for x in ok),
             sum(x[1] for x in ok) / 1048576.0))
    print()
    print("--- 正常的前 15 条 ---")
    for r, sz, k in sorted(ok, key=lambda x: -x[1])[:15]:
        print("  %s  %7.2f MB [%s] %s | %s"
              % (r["aweme_id"], sz / 1048576.0, (r["folder_name"] or "")[:10],
                 k, (r["title"] or "")[:36]))

if small:
    print()
    print("--- 偏小的前 10 条（可能是碎片，建议不认） ---")
    for r, sz, k in small[:10]:
        print("  %s  %8d B [%s] %s"
              % (r["aweme_id"], sz, (r["folder_name"] or "")[:10],
                 os.path.basename(r["video_path"])[:40]))

if badhdr:
    print()
    print("--- 坏头的前 10 条 ---")
    for r, sz, k in badhdr[:10]:
        print("  %s  %8d B %s" % (r["aweme_id"], sz, os.path.basename(r["video_path"])[:40]))
