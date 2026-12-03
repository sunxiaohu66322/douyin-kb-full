import json,os,re
q=json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))
import sys; sys.path.insert(0,".")
import 流水线台账 as L
def safe(n): return re.sub(r'[\\/:*?"<>|\n\r\t]',"_",n).strip()[:60] or "untitled"
for r in q:
    if "Hermes Agent Team五角色" in r["title"] or "三种工程形态" in r["title"] or "让它从硬盘流进来" in r["title"]:
        stem=safe(L.norm(r["title"]) or r["aweme_id"])
        v=r["video_path"]
        print("TITLE:",r["title"][:40])
        print("  video exists:",os.path.exists(v), os.path.getsize(v) if os.path.exists(v) else "-")
        print("  srt len:",os.path.getsize(r["srt_path"]) if os.path.exists(r["srt_path"]) else "NO")
        print("  VLM cache:",os.path.exists(os.path.join(r"J:\抖音视频\_理解",stem+".json")))
        print()
