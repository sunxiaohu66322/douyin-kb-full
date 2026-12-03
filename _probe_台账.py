# -*- coding: utf-8 -*-
"""只读探针：台账 5377 是什么、磁盘上真实 mp4 有多少、分别在哪。"""
import os, sqlite3, collections

DB = r"G:\\Users\\Administrator\\Documents\\deepseek-harness\\default-workspace\\重建车间\\数据\\knowledge_pipeline.db"
con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
con.row_factory = sqlite3.Row

print("=" * 60)
print("台账 total videos =", con.execute("SELECT COUNT(*) FROM videos").fetchone()[0])
for col in ("download_status", "subtitle_status", "vlm_status", "knowledge_status"):
    try:
        rows = con.execute("SELECT %s s, COUNT(*) n FROM videos GROUP BY s ORDER BY n DESC" % col).fetchall()
        print("  %-17s %s" % (col, [(r["s"], r["n"]) for r in rows]))
    except Exception as e:
        print("  %-17s ERR %s" % (col, e))

rows = con.execute("SELECT video_path FROM videos WHERE video_path IS NOT NULL AND video_path<>''").fetchall()
print("\n有 video_path 的行 =", len(rows))
dirs = collections.Counter()
exist = 0
for r in rows:
    p = r[0]
    dirs[os.path.dirname(p)] += 1
    if os.path.exists(p):
        exist += 1
print("  其中路径真实存在 =", exist)
print("  目录分布：")
for d, c in dirs.most_common(10):
    print("    %-45s %d" % (d, c))

print("\n" + "=" * 60)
for d in (r"J:\抖音视频", r"J:\抖音视频\_理解", r"J:\抖音视频\9123"):
    if not os.path.isdir(d):
        print("%-30s 不存在" % d)
        continue
    n = 0
    mb = 0
    for f in os.scandir(d):
        if f.is_file() and f.name.lower().endswith((".mp4", ".flv", ".mkv", ".webm", ".mov", ".m4v")):
            n += 1
            mb += f.stat().st_size / 1048576
    print("%-30s mp4=%d  %.1f MB" % (d, n, mb))

print("\n" + "=" * 60)
print("vlm 产物目录：")
for d in (r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\视频知识库\数据\vlm",
          r"J:\抖音视频\_理解"):
    if os.path.isdir(d):
        n = sum(1 for f in os.scandir(d) if f.name.lower().endswith(".json"))
        print("  %-70s %d json" % (d, n))
    else:
        print("  %-70s 不存在" % d)

