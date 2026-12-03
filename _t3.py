import json
q=json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))
import sys,os
sys.path.insert(0,".")
import 流水线台账 as L
import re
def safe(n): return re.sub(r'[\\/:*?"<>|\n\r\t]',"_",n).strip()[:60] or "untitled"
hit=0
for r in q:
    stem=safe(L.norm(r["title"]) or r["aweme_id"])
    if os.path.exists(os.path.join(r"J:\抖音视频\_理解",stem+".json")): hit+=1
print("队列50条中有VLM产物的:",hit)
