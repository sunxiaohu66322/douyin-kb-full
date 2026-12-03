# -*- coding: utf-8 -*-
import sys,json,os
sys.path.insert(0,".")
import _三级校验 as T
q=json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))
rec=[r for r in q if "三种工程形态" in r["title"]][0]
import 流水线台账 as L
stem=T.safe(L.norm(rec["title"]) or rec["aweme_id"])
vis=T.load_vision(stem,rec)
ocr=T.ocr_only(vis)
print("vision全长",len(vis),"→ OCR子集",len(ocr))
print("OCR内容:"); print(ocr[:600])
