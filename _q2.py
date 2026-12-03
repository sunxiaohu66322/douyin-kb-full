import sqlite3,os,json
c=sqlite3.connect(r"数据\knowledge_pipeline.db"); c.row_factory=sqlite3.Row
rows=c.execute("select aweme_id,title,video_path,subtitle_path,folder_name,publish_time,vlm_status,knowledge_status from videos").fetchall()
ok=[]
for r in rows:
    v=r["video_path"]; s=r["subtitle_path"]
    if v and os.path.exists(v) and s and os.path.exists(s):
        ok.append(dict(r))
print("有视频+字幕:",len(ok))
from collections import Counter
print("folder分布:",Counter(x["folder_name"] for x in ok).most_common(30))
print("vlm_status:",Counter(str(x["vlm_status"]) for x in ok))
print("knowledge_status:",Counter(str(x["knowledge_status"]) for x in ok))
