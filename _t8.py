# -*- coding: utf-8 -*-
import sys,json,os
sys.path.insert(0,".")
import _三级校验 as T, 流水线台账 as L
q=json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))
rec=[r for r in q if "GrokBot终极教程" in r["title"]][0]
stem=T.safe(L.norm(rec["title"]) or rec["aweme_id"])
vis=T.load_vision(stem,rec)
print("stem:",stem)
print("vision存在:",bool(vis),"len",len(vis))
d,v,o=T.make_draft(rec,stem,"qwen3-vl:2b")
print("draft len:",len(d))
print("draft前200:",repr(d[:200]))
