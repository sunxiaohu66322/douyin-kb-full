import sqlite3,os
c=sqlite3.connect(r"数据\knowledge_pipeline.db"); c.row_factory=sqlite3.Row
rows=[dict(r) for r in c.execute("select * from videos")]
ok=[r for r in rows if r["video_path"] and os.path.exists(r["video_path"]) and r["subtitle_path"] and os.path.exists(r["subtitle_path"])]
sizes=[os.path.getsize(r["subtitle_path"]) for r in ok]
sizes.sort()
print("srt条数",len(sizes),"最小",sizes[0],"中位",sizes[len(sizes)//2],"最大",sizes[-1])
r=ok[0]
print("样本:",r["subtitle_path"])
print(repr(open(r["subtitle_path"],encoding="utf-8",errors="replace").read()[:600]))
