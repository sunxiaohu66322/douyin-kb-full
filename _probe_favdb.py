# -*- coding: utf-8 -*-
import sqlite3
DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
tabs = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
print("表:", tabs)
for t in tabs:
    try:
        n = c.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
        print("  %-26s %d 行" % (t, n))
    except Exception as e:
        print("  ", t, "err", e)

print()
try:
    cols = [r[1] for r in c.execute("PRAGMA table_info(favorite_page_items)")]
    print("favorite_page_items 列:", cols)
    rows = c.execute("SELECT folder_name,COUNT(*) FROM favorite_page_items "
                     "GROUP BY 1 ORDER BY 2 DESC LIMIT 8").fetchall()
    print("按文件夹:", {r[0]: r[1] for r in rows})
    # 有没有时间
    sample = c.execute("SELECT * FROM favorite_page_items LIMIT 1").fetchone()
    if sample:
        print("样本:", {k: str(sample[k])[:60] for k in sample.keys()})
except Exception as e:
    print("err", e)

print()
try:
    cols = [r[1] for r in c.execute("PRAGMA table_info(raw_favorites)")]
    print("raw_favorites 列:", cols)
    rows = c.execute("SELECT favorite_folder,COUNT(*) FROM raw_favorites "
                     "GROUP BY 1 ORDER BY 2 DESC LIMIT 8").fetchall()
    print("按文件夹:", {r[0]: r[1] for r in rows})
except Exception as e:
    print("err", e)

c.close()
