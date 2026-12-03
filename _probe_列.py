# -*- coding: utf-8 -*-
"""看 videos 表有哪些列、能否区分「谁下的」。"""
import sqlite3, os
DB = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db"
con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
con.row_factory = sqlite3.Row
cols = [r[1] for r in con.execute("PRAGMA table_info(videos)")]
print("columns:", cols)
print()
for c in cols:
    try:
        n = con.execute("SELECT COUNT(*) FROM videos WHERE %s IS NOT NULL AND %s<>''" % (c, c)).fetchone()[0]
    except Exception:
        n = -1
    if n:
        print("  %-18s 非空 %d" % (c, n))
print()
print("--- 有 video_path 的按 folder_name 分 ---")
for r in con.execute("SELECT folder_name, COUNT(*) FROM videos WHERE video_path IS NOT NULL AND video_path<>'' GROUP BY folder_name ORDER BY 2 DESC"):
    print("   %-20s %d" % (r[0], r[1]))
