# -*- coding: utf-8 -*-
"""修完 _scan_disk（改递归）后，跑一次 rescan 并复查这 4 条是否变「已下载」。"""
import os
import sys
import importlib.util as iu

W = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间"
sys.path.insert(0, W)

spec = iu.spec_from_file_location("流水线台账", os.path.join(W, "流水线台账.py"))
L = iu.module_from_spec(spec)
sys.modules["流水线台账"] = L
spec.loader.exec_module(L)

print("VIDEO_DIR =", L.VIDEO_DIR)
idx = L._scan_disk()
print("磁盘索引条数 =", len(idx))

r = L.rescan(None)
print("rescan 结果 =", r)

IDS = ["7698395289014852770", "7698405786234667940",
       "7698210748900198577", "7698688025655512363"]
c = L.connect()
q = ("select aweme_id,download_status,subtitle_status,knowledge_status,"
     "vlm_status from videos where aweme_id in (%s)"
     % ",".join("?" * len(IDS)))
print("\n=== 这 4 条复查 ===")
for row in c.execute(q, IDS):
    print("  %s  dl=%s srt=%s kb=%s vlm=%s" % tuple(row))
tot = list(c.execute(
    "select count(*), sum(download_status=2), sum(subtitle_status=2), "
    "sum(knowledge_status=2) from videos"))[0]
print("全库: 总=%s 已下=%s 已字幕=%s 已入库=%s" % tot)
