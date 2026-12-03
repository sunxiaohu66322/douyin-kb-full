# -*- coding: utf-8 -*-
"""按 _搬进9123.py 产出的映射，把台账 video_path / subtitle_path 改到新位置。

为什么要改：理解库的 scope=own 是靠「台账 video_path 前缀是否在 9123 目录下」判定的
（抖音面板路由._vlm_lib / 视频理解._queue_from_disk）。只搬文件不改台账 → 理解库瞬间变空。

默认 dry-run；--apply 才写库。调用前请先手工备份 knowledge_pipeline.db。
"""
import argparse
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MAP_PATH = os.path.join(HERE, "数据", "搬进9123-映射.json")
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")


def load_map():
    with open(MAP_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    if not os.path.exists(MAP_PATH):
        print("映射不存在，先跑 _搬进9123.py --apply")
        return 2
    m = load_map()
    moved = m.get("moved") or []
    print("映射共 %d 条（%s）" % (len(moved), m.get("at")))

    con = sqlite3.connect(DB, timeout=20)
    cur = con.cursor()
    n_vid = n_sub = n_miss = 0
    for it in moved:
        old_v, new_v = it["src"], it["dst"]
        cur.execute("UPDATE videos SET video_path=? WHERE video_path=?", (new_v, old_v))
        n_vid += cur.rowcount
        old_s, new_s = it.get("srt_src"), it.get("srt_dst")
        if old_s and new_s:
            cur.execute("UPDATE videos SET subtitle_path=? WHERE subtitle_path=?", (new_s, old_s))
            n_sub += cur.rowcount
            # 有些行 subtitle_path 记的是别的写法（相对/旧名），按视频行兜底对齐
            if cur.rowcount == 0:
                cur.execute("UPDATE videos SET subtitle_path=? WHERE video_path=? AND "
                            "(subtitle_path IS NULL OR subtitle_path='')", (new_s, new_v))
        if not os.path.exists(new_v):
            n_miss += 1
    print("将更新 video_path 行数 = %d ｜ subtitle_path 行数 = %d ｜ 目标缺失 %d"
          % (n_vid, n_sub, n_miss))
    if not args.apply:
        con.rollback()
        print("[DRY-RUN] 已回滚，未写库。加 --apply 执行。")
        return 0
    con.commit()
    left = cur.execute("SELECT COUNT(*) FROM videos WHERE video_path LIKE '%9123%'").fetchone()[0]
    print("已提交。台账中指向 9123 的行数 = %d" % left)
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
