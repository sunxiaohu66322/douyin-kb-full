# -*- coding: utf-8 -*-
"""只读统计 knowledge_pipeline.db 里 srt/video 文件的真实分布，不写任何数据。"""
import sqlite3, os, collections

DB = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db"
con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
con.row_factory = sqlite3.Row

def stat(col):
    rows = con.execute(f"SELECT {col} FROM videos WHERE {col} IS NOT NULL AND {col} != ''").fetchall()
    dirs = collections.Counter()
    exists = missing = 0
    for r in rows:
        p = r[col]
        dirs[os.path.dirname(p)] += 1
        if os.path.exists(p):
            exists += 1
        else:
            missing += 1
    return len(rows), exists, missing, dirs

print("=== videos 表总量 ===")
print(con.execute("SELECT COUNT(*) FROM videos").fetchone()[0])

for col in ("srt_path", "video_path", "knowledge_path"):
    n, ex, mi, dirs = stat(col)
    print(f"\n=== {col}: 非空 {n} / 存在 {ex} / 缺失 {mi} ===")
    for d, c in dirs.most_common(8):
        print(f"  {c:5d}  {d}")

print("\n=== knowledge_status 分布 ===")
for r in con.execute("SELECT knowledge_status, COUNT(*) c FROM videos GROUP BY knowledge_status ORDER BY c DESC"):
    print(f"  status={r[0]}: {r[1]}")

con.close()
