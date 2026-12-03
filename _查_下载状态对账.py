# -*- coding: utf-8 -*-
"""一次性排查：流水判据库(knowledge_pipeline.db) 与下载器台账 是否对账。

2026-10-22 现象：一键流水 4 条全下成功（磁盘有 mp4+srt、日志 new=4），
但流水状态报 still_missing=4 / 「⚠ 一条都没成」。
"""
import os
import glob
import sqlite3

W = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间"
IDS = ["7698395289014852770", "7698405786234667940",
       "7698210748900198577", "7698688025655512363"]

cands = sorted(set(glob.glob(os.path.join(W, "数据", "*.db")) +
                   glob.glob(os.path.join(W, "数据", "**", "*.db"), recursive=True)))
print("=== 候选库 ===")
for c in cands:
    print("  %-34s %d" % (os.path.basename(c), os.path.getsize(c)))

for db in cands:
    try:
        cn = sqlite3.connect(db)
        cur = cn.cursor()
        t = [r[0] for r in cur.execute(
            "select name from sqlite_master where type='table'")]
        if "videos" not in t:
            cn.close()
            continue
        cols = [r[1] for r in cur.execute("PRAGMA table_info(videos)")]
        print("\n=== %s · videos ===" % os.path.basename(db))
        print("  状态列:", [c for c in cols if "status" in c])
        q = ("select aweme_id, download_status, subtitle_status, "
             "knowledge_status, vlm_status, video_path from videos "
             "where aweme_id in (%s)" % ",".join("?" * len(IDS)))
        rows = list(cur.execute(q, IDS))
        print("  命中 %d / 4" % len(rows))
        for r in rows:
            print("    %s  dl=%s srt=%s kb=%s vlm=%s  path=...%s"
                  % (r[0], r[1], r[2], r[3], r[4], (r[5] or "")[-42:]))
        tot = list(cur.execute(
            "select count(*), sum(download_status=2), sum(subtitle_status=2), "
            "sum(knowledge_status=2) from videos"))[0]
        print("  全库: 总=%s 已下=%s 已字幕=%s 已入库=%s" % tot)
        cn.close()
    except Exception as e:
        print("  ERR", db, e)
