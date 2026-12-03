import sqlite3,json,os
c=sqlite3.connect(r"数据\knowledge_pipeline.db"); c.row_factory=sqlite3.Row
tabs=[r[0] for r in c.execute("select name from sqlite_master where type='table'")]
print("TABLES:",tabs)
for t in tabs:
    cols=[d[1] for d in c.execute("PRAGMA table_info(%s)"%t)]
    n=c.execute("select count(*) from %s"%t).fetchone()[0]
    print(" -",t,n,cols)
