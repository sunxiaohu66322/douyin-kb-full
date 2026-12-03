import sqlite3,os,json,re
c=sqlite3.connect(r"数据\knowledge_pipeline.db"); c.row_factory=sqlite3.Row
rows=[dict(r) for r in c.execute("select * from videos")]
ok=[r for r in rows if r["video_path"] and os.path.exists(r["video_path"]) and r["subtitle_path"] and os.path.exists(r["subtitle_path"])]
# 判类型：字幕里是否命令密集
cmdpat=re.compile(r"(pip install|npm |git |python |docker |--[a-z]|curl |apt )",re.I)
buckets={"教程命令类":[], "一般知识类":[]}
for r in ok:
    try:
        t=open(r["subtitle_path"],encoding="utf-8",errors="replace").read()
    except Exception: t=""
    (buckets["教程命令类"] if len(cmdpat.findall(t))>=3 else buckets["一般知识类"]).append(r)
print("总数",len(ok),"命令类",len(buckets["教程命令类"]),"一般类",len(buckets["一般知识类"]))
print("folder:",{})
from collections import Counter
print(Counter(r["folder_name"] for r in ok).most_common())
