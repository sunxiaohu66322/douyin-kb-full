# -*- coding: utf-8 -*-
"""一次性诊断：下载队列里的 id 到底能不能在收藏夹库里找到。"""
import sqlite3, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 抖音挂机下载 as D

qf = os.path.join(HERE, "数据", "下载队列.json")
ids = [str(x) for x in json.load(open(qf, encoding="utf-8"))]
print("[1] 下载队列 =", len(ids), "条")

print("[2] FAV_DB =", D.FAV_DB, "存在=", os.path.exists(D.FAV_DB))
c = sqlite3.connect(D.FAV_DB, timeout=15)
print("[3] 收藏夹分布:")
for r in c.execute("select folder_name, count(*) from favorite_page_items group by 1 order by 2 desc").fetchall():
    print("     ", r)

ph = ",".join("?" * len(ids))
n = c.execute("select count(*) from favorite_page_items where video_id in (%s)" % ph, ids).fetchone()[0]
print("[4] 这 %d 条在收藏夹库里命中 = %d" % (len(ids), n))

# 台账（knowledge_pipeline.db）
kp = os.path.join(HERE, "数据", "knowledge_pipeline.db")
print("[5] 台账 =", kp, "存在=", os.path.exists(kp))
k = sqlite3.connect(kp, timeout=15)
tabs = [r[0] for r in k.execute("select name from sqlite_master where type='table'").fetchall()]
print("     表:", tabs)
for t in tabs:
    cols = [r[1] for r in k.execute("pragma table_info(%s)" % t).fetchall()]
    if "video_id" in cols:
        try:
            m = k.execute("select count(*) from %s where video_id in (%s)" % (t, ph), ids).fetchone()[0]
            print("     %s: 命中 %d / %d" % (t, m, len(ids)))
        except Exception as e:
            print("     %s: 查询失败 %s" % (t, e))

# 台账里这些 id 的 mp4 状态
for t in tabs:
    cols = [r[1] for r in k.execute("pragma table_info(%s)" % t).fetchall()]
    if "video_id" in cols and "video_path" in cols:
        rows = k.execute(
            "select count(*) total, sum(case when coalesce(video_path,'')='' then 0 else 1 end) withpath "
            "from %s where video_id in (%s)" % (t, ph), ids).fetchone()
        print("     %s: 记录 %s 条，其中 video_path 非空 %s" % (t, rows[0], rows[1]))
        break
