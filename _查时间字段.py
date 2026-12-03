# -*- coding: utf-8 -*-
"""查 douyin_kb 各表有没有时间字段（采集时间/发布时间）。"""
import os
import sqlite3

DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
if not os.path.exists(DB):
    print("缺失", DB)
    raise SystemExit(0)

c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
tabs = [r[0] for r in c.execute(
    "select name from sqlite_master where type='table' order by name")]
print("表:", tabs)
print()

CANDS = ("create_time", "collect_time", "publish_time", "create_ts",
         "collect_ts", "add_time", "fav_time", "collect_at", "created_at",
         "publish_ts", "ts", "time", "date", "aweme_create_time",
         "collect_epoch", "create_epoch")
for t in tabs:
    cols = [r[1] for r in c.execute("PRAGMA table_info(%s)" % t)]
    hit = [x for x in CANDS if x in cols]
    n = c.execute("select count(*) from %s" % t).fetchone()[0]
    if n == 0:
        continue
    print("== %s  行数 %d" % (t, n))
    print("   列:", cols)
    if hit:
        for cand in hit:
            m = c.execute(
                "select count(*) from %s where %s is not null and %s<>0 and %s<>''"
                % (t, cand, cand, cand)).fetchone()[0]
            print("   ★字段 %-18s 有值 %d (%.1f%%)" % (cand, m, 100.0 * m / n))
        # 打印样本
        for cand in hit[:2]:
            rows = list(c.execute(
                "select %s v from %s where %s is not null and %s<>0 limit 3"
                % (cand, t, cand, cand)))
            for r in rows:
                print("      样本 %s = %r" % (cand, r["v"]))
    print()
