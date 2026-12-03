# -*- coding: utf-8 -*-
"""把「连接类失败」被误记为终态(vlm_status=3)的条目放回待理解(0)。

背景：2026-10-22 02:24，模型还没加载完就开跑，176 条全部
`llamacpp 连不上或超时: WinError 10061`，并被写成 vlm_status=3。
连接类失败不是「这条视频理解不了」，只是「当时后端没起来」——
应当回到待理解，而不是判死。
"""
import os
import sqlite3

DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "数据",
                  "knowledge_pipeline.db")

c = sqlite3.connect(DB)
print("before:", list(c.execute("select vlm_status,count(*) from videos group by 1")))
n = c.execute(
    "update videos set vlm_status=0 "
    "where vlm_status=3 and ifnull(vlm_path,'')=''").rowcount
c.commit()
print("reset 3->0:", n)
print("after :", list(c.execute("select vlm_status,count(*) from videos group by 1")))
print("候选(有视频无理解稿):",
      list(c.execute("select count(*) from videos "
                     "where ifnull(video_path,'')<>'' and ifnull(vlm_path,'')=''"))[0][0])
c.close()
