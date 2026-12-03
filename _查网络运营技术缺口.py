# -*- coding: utf-8 -*-
"""查「网络运营技术」收藏夹 379 - 已下 - 失败 = 缺口在哪。

用法：python _查网络运营技术缺口.py
"""
import json
import os
import sqlite3
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
MIX = os.path.join(HERE, "数据", "批下_网络运营技术.json")
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")
FOLDER = "网络运营技术"

d = json.load(open(MIX, encoding="utf-8"))
ok = set(d.get("ok", {}))
fail = set(d.get("fail", {}))
print("清单 ok=%d  fail=%d  合计=%d" % (len(ok), len(fail), len(ok) + len(fail)))

c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
cols = [r[1] for r in c.execute("PRAGMA table_info(videos)")]
print("videos 列: %s" % ", ".join(cols[:24]))

# 找收藏夹列的字段名
fcol = None
for cand in ("folder_name", "folder", "folder_id"):
    if cand in cols:
        fcol = cand
        break
print("用收藏夹列: %s" % fcol)

if fcol:
    rows = c.execute(
        "select aweme_id, download_status, video_path, %s as fd from videos where %s = ?" % (fcol, fcol),
        (FOLDER,),
    ).fetchall()
else:
    rows = []
print("库内该夹 %d 条" % len(rows))

print("状态分布: %s" % dict(Counter(r["download_status"] for r in rows)))
dl = [r for r in rows if r["download_status"] == 2]
nd = [r for r in rows if r["download_status"] != 2]
print("download_status=2 : %d" % len(dl))
print("未下             : %d" % len(nd))

nd_aids = {r["aweme_id"] for r in nd}
print()
print("★ 未下 且 在 ok 清单里 : %d   ← 下了但 rescan 没认" % len(nd_aids & ok))
print("★ 未下 且 在 fail 清单里: %d" % len(nd_aids & fail))
print("★ 未下 且 两清单都没有 : %d   ← 本轮没被处理" % len(nd_aids - ok - fail))

print()
print("--- 未下 且 两清单都没有（前 40 条） ---")
n = 0
for r in nd:
    a = r["aweme_id"]
    if a not in ok and a not in fail:
        print("  %s  ds=%s" % (a, r["download_status"]))
        n += 1
        if n >= 40:
            break
if n == 0:
    print("  （没有）")

print()
print("--- 未下 但 在 ok 清单里（前 30 条，看路径对不对） ---")
n = 0
for r in nd:
    a = r["aweme_id"]
    if a in ok:
        v = d["ok"][a]
        print("  %s  db_path=%s" % (a, (r["video_path"] or "")[:70]))
        print("      清单 mb=%s  path=%s" % (v.get("mb"), (v.get("path") or "")[:70]))
        n += 1
        if n >= 30:
            break
if n == 0:
    print("  （没有）")

