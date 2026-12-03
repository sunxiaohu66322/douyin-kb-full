# -*- coding: utf-8 -*-
import sys,json,os,re
sys.path.insert(0,".")
import _事实校验 as V
import _三级校验 as T
q=json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))
rec=[r for r in q if "三种工程形态" in r["title"]][0]
stem=T.safe(__import__("流水线台账").norm(rec["title"]) or rec["aweme_id"])
vis=T.load_vision(stem,rec)
srt=T.read_srt(rec["srt_path"])
print("vision字数",len(vis),"srt字数",len(srt))
d=T.make_draft(rec,stem,"qwen3-vl:2b")
print("draft字数",len(d) if d else 0)
print(repr(d[:300]))
