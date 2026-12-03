import json,os,re,sys
sys.path.insert(0,".")
import 流水线台账 as L
def safe(n): return re.sub(r'[\\/:*?"<>|\n\r\t]',"_",n).strip()[:60] or "untitled"
q=json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))
vlm=set(os.listdir(r"J:\抖音视频\_理解"))
n_match=0
for r in q:
    stem=safe(L.norm(r["title"]) or r["aweme_id"])
    hit=stem+".json" in vlm
    if hit: n_match+=1
print("队列50条 stem 能在VLM目录命中的:",n_match)
# 看跳过那三条的 stem
for r in q:
    if "三种工程形态" in r["title"]:
        stem=safe(L.norm(r["title"]) or r["aweme_id"])
        print("计算stem:",stem)
        cand=[f for f in vlm if f.startswith("agent")][:8]
        print("目录里相近的:",cand)
