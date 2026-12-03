# -*- coding: utf-8 -*-
"""探库：找分享文案（带口令那种）到底存在哪张表哪一列。"""
import sqlite3
import sys

DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
c = sqlite3.connect(DB)
cur = c.cursor()
print("== TABLES ==", flush=True)
tabs = [r[0] for r in cur.execute(
    "select name from sqlite_master where type='table' order by name")]
for n in tabs:
    try:
        cnt = cur.execute("select count(*) from [%s]" % n).fetchone()[0]
    except Exception:
        cnt = -1
    cols = [r[1] for r in cur.execute("PRAGMA table_info([%s])" % n)]
    print("%-34s %8d  %s" % (n, cnt, cols), flush=True)

print("\n== 找含抖音口令/短链的列 ==", flush=True)
for n in tabs:
    cols = [r[1] for r in cur.execute("PRAGMA table_info([%s])" % n)]
    for col in cols:
        try:
            q = ("select count(*) from [%s] where [%s] like '%%v.douyin.com%%' "
                 "or [%s] like '%%复制此链接%%' or [%s] like '%%抖音%%'"
                 % (n, col, col, col))
            k = cur.execute(q).fetchone()[0]
        except Exception:
            continue
        if k:
            print("  %s.%s -> %d 行" % (n, col, k), flush=True)

print("\n== 取样（favorite_page_items 前 3 条）==", flush=True)
cur.execute("select video_id,title,folder_name,has_share_text,found_at "
            "from favorite_page_items order by page_index asc limit 3")
for r in cur.fetchall():
    print(" ", r, flush=True)

c.close()
