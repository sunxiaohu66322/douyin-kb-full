# -*- coding: utf-8 -*-
"""一次性验收：_try_ego_path 真跑一条（A 方案）
不写库、不改文件，只验证「ego 取直链 → download_video → 文件名用真标题」这条路通不通。
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WS = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, r"D:\SimonApp\douyin-downloader")

DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")

con = sqlite3.connect(DB)
con.row_factory = sqlite3.Row
rows = con.execute(
    "select aweme_id, title, video_path from videos "
    "where (video_path is null or video_path='') and title<>'' "
    "order by rowid desc limit 5"
).fetchall()
con.close()

print("未下载候选 %d 条：" % len(rows))
for r in rows:
    print("  %s | %s" % (r["aweme_id"], (r["title"] or "")[:44]))

if not rows:
    print("没有未下载的候选，换条件再试")
    sys.exit(0)

aid = rows[0]["aweme_id"]
url = "https://www.douyin.com/video/%s" % aid
print("\n=== 真跑：%s ===" % url)

import importlib.util
spec = importlib.util.spec_from_file_location("dldrv", os.path.join(HERE, "抖音挂机下载.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

print("_EGO_FIRST =", m._EGO_FIRST)
res = m._try_ego_path(url, True)   # no_stt=True：这轮只验下载，不占 GPU
print("\n--- 结果 ---")
if res is None:
    print("FAIL  退回原通道（ego 这条路没走通）")
    sys.exit(1)

for k in ("success", "partial", "_via", "aweme_id", "desc", "video_path", "error"):
    print("  %-12s %s" % (k, res.get(k)))
vp = res.get("video_path") or ""
if vp and os.path.exists(vp):
    print("  %-12s %d 字节  真实存在" % ("磁盘", os.path.getsize(vp)))
else:
    print("  %-12s 不存在！" % "磁盘")
    sys.exit(2)
print("\nOK")
