# -*- coding: utf-8 -*-
"""查收藏夹分层 + 已采集情况。"""
import sqlite3

DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
c = sqlite3.connect(DB)
print("=== 表 ===")
tabs = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
for t in tabs:
    n = list(c.execute("SELECT COUNT(*) FROM %s" % t))[0][0]
    cols = [x[1] for x in c.execute("PRAGMA table_info(%s)" % t)]
    print("  %-24s %6d 行" % (t, n))
    print("      列: %s" % ", ".join(cols[:14]))

print()
print("=== 收藏夹分布（favorite_page_items）===")
try:
    for r in c.execute("""SELECT folder_name, COUNT(*) n, MIN(found_at), MAX(found_at)
                          FROM favorite_page_items GROUP BY folder_name
                          ORDER BY n DESC"""):
        print("  %-22s %5d 条   %s ~ %s" % (r[0] or "(空)", r[1], r[2], r[3]))
except Exception as e:
    print("  ", e)

print()
print("=== favorites_list（收藏夹清单本身）===")
for r in c.execute("SELECT * FROM favorites_list LIMIT 40"):
    print("  ", r)
c.close()
