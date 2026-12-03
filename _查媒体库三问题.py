# -*- coding: utf-8 -*-
"""查媒体库三个问题的真实分布：cover 空 / play 空 / has 字段名。

用法：python _查媒体库三问题.py
"""
import json
import os
import sqlite3
import urllib.request

BASE = "http://127.0.0.1:9123"
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")
FOLDER = "网络运营技术"


def get(p):
    with urllib.request.urlopen(BASE + p, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


print("=" * 60)
print("一、outlist 单条完整字段（看 has 到底是什么结构）")
print("=" * 60)
d = get("/api/douyin/outlist?folder=%s&limit=2" % urllib.parse.quote(FOLDER))
items = d.get("items") or []
print("count=%s  total=%s" % (len(items), d.get("count")))
if items:
    print(json.dumps(items[0], ensure_ascii=False, indent=1)[:2000])

print()
print("=" * 60)
print("二、全量统计：cover 空 / play 空 的比例")
print("=" * 60)
d = get("/api/douyin/outlist?folder=%s&limit=5000" % urllib.parse.quote(FOLDER))
items = d.get("items") or []
n = len(items)
no_cover = [x for x in items if not (x.get("cover") or "").strip()]
no_play = [x for x in items if not (x.get("play") or "").strip()]
print("总数        : %d" % n)
print("cover 空    : %d  (%.1f%%)" % (len(no_cover), 100.0 * len(no_cover) / max(1, n)))
print("play  空    : %d  (%.1f%%)" % (len(no_play), 100.0 * len(no_play) / max(1, n)))

print()
print("--- 有 play 的抽样：文件是否真存在 ---")
ok = 0
miss = 0
for x in items[:80]:
    p = x.get("play") or ""
    if not p:
        continue
    from urllib.parse import unquote, parse_qs, urlparse
    q = parse_qs(urlparse(p).query)
    fp = (q.get("p") or [""])[0]
    if not fp:
        continue
    if os.path.exists(fp):
        ok += 1
    else:
        miss += 1
        if miss <= 3:
            print("   缺失: %s" % fp[:80])
print("  前 80 条里：文件存在 %d ｜ 文件不存在 %d" % (ok, miss))

print()
print("=" * 60)
print("三、数据库侧：cover_path 列存在吗？")
print("=" * 60)
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
cols = [r[1] for r in c.execute("PRAGMA table_info(videos)")]
print("videos 列: %s" % ", ".join(cols))
print("有 cover 相关列吗: %s" % [x for x in cols if "cover" in x.lower() or "img" in x.lower()] or "★没有")

print()
print("=" * 60)
print("四、磁盘上到底有没有封面图")
print("=" * 60)
VID = r"J:\抖音视频\9123"
exts = {}
for root, dirs, files in os.walk(VID):
    for f in files:
        e = os.path.splitext(f)[1].lower()
        exts[e] = exts.get(e, 0) + 1
for e, k in sorted(exts.items(), key=lambda z: -z[1])[:12]:
    print("  %-8s %d" % (e or "(无)", k))

