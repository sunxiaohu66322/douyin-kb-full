# -*- coding: utf-8 -*-
"""给 videos 表加「真实发布时间 + 手工重要度」四个字段，并回填。

背景（2026-10-26 实测）：
  ① videos.publish_time 现在是假的 —— 流水线台账.py:355 填的是 found_at（采集时间）
     证据：publish_time 与 found_at 的日期分布逐项相同（4015/956/253/…）
  ② 真实发布时间有两个来源：
     · extra_json.create_time —— 精确，但只有 270/1617 条有（raw_favorites）
     · aweme_id >> 32        —— 雪花算法时间戳，★全库 5460 条都能算
       与 create_time 对比：多数差几秒~几十秒，少数差几小时（审核跨时段）
       判据：270 条样本里 id>>32 全部落在 create_time 的合理邻域内
  ③ 「重要度排序」需求：
     · 默认加分靠时间（越新越前）
     · 主要靠手工 ↑↓ 调整

新增字段：
  publish_ts   INTEGER  真实发布 Unix 秒（用于排序）
  publish_src  TEXT     来源：extra_json / aid / manual
  manual_rank  INTEGER  手工偏移（默认 0，↑=+1，↓=-1，可累加）
  rank_score   REAL     综合分 = 时间分 + 手工分×权重（查询时算，这里只存基准）

用法：
  python _加时间与重要度.py --dry
  python _加时间与重要度.py
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")
RAW_DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
CN = timezone(timedelta(hours=8))

# 合理范围：2020-01-01 ~ 2030-01-01
TS_MIN, TS_MAX = 1577808000, 1893456000


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def fmt(ts):
    try:
        return datetime.fromtimestamp(ts, CN).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def ts_from_aid(aid):
    """aweme_id >> 32 = 秒级时间戳（雪花算法）。不合理返回 0。"""
    try:
        s = int(aid) >> 32
    except Exception:
        return 0
    return s if TS_MIN < s < TS_MAX else 0


def load_precise():
    """从 raw_favorites.extra_json 取精确 create_time → {aid: ts}"""
    out = {}
    if not os.path.exists(RAW_DB):
        return out
    try:
        c = sqlite3.connect(RAW_DB)
        for vid, ej in c.execute(
                "select video_id, extra_json from raw_favorites "
                "where extra_json is not null and extra_json<>''"):
            try:
                j = json.loads(ej)
                ct = int(j.get("create_time") or 0)
            except Exception:
                continue
            if TS_MIN < ct < TS_MAX:
                out[str(vid)] = ct
        c.close()
    except Exception as ex:
        print("读 raw_favorites 失败：%s" % ex)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    if not os.path.exists(DB):
        print("FAIL 库不存在：%s" % DB)
        return 1

    precise = load_precise()
    print("精确发布时间（extra_json.create_time）: %d 条" % len(precise))

    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    cols = [r[1] for r in c.execute("PRAGMA table_info(videos)")]
    print("videos 现有列数: %d" % len(cols))

    want_cols = {
        "publish_ts": "INTEGER",
        "publish_src": "TEXT",
        "manual_rank": "INTEGER DEFAULT 0",
    }
    todo = [(k, v) for k, v in want_cols.items() if k not in cols]
    print("需要新增的列: %s" % ([k for k, _ in todo] or "无"))

    rows = list(c.execute("select aweme_id, title, publish_time, found_at from videos"))
    print("videos 行数: %d" % len(rows))

    plan = []
    hit_precise = hit_aid = hit_none = 0
    for r in rows:
        aid = r["aweme_id"]
        if aid in precise:
            ts, src = precise[aid], "extra_json"
            hit_precise += 1
        else:
            ts = ts_from_aid(aid)
            src = "aid" if ts else ""
            hit_aid += 1 if ts else 0
            hit_none += 0 if ts else 1
        plan.append((aid, ts, src))

    print()
    print("回填计划：")
    print("  extra_json 精确 : %5d" % hit_precise)
    print("  aid 推算        : %5d" % hit_aid)
    print("  算不出          : %5d" % hit_none)
    print()
    good = [p for p in plan if p[1]]
    if good:
        ts_sorted = sorted(p[1] for p in good)
        print("  时间跨度: %s → %s" % (fmt(ts_sorted[0]), fmt(ts_sorted[-1])))
    print()
    print("前 8 条对照（新 publish_ts vs 旧 publish_time）：")
    for aid, ts, src in plan[:8]:
        old = next((r["publish_time"] for r in rows if r["aweme_id"] == aid), "")
        print("  %s  新=%-20s (%-10s)  旧=%s" % (aid, fmt(ts) or "-", src, old))

    if a.dry:
        print()
        print("[dry] 未写入。")
        return 0

    # 备份
    bak = os.path.join(HERE, "数据", "knowledge_pipeline.db.bak-时间重要度-%s"
                       % datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(DB, bak)
    print()
    print("备份 → %s" % bak)

    with c:
        for k, t in todo:
            c.execute("ALTER TABLE videos ADD COLUMN %s %s" % (k, t))
            print("已加列 %s %s" % (k, t))
        n = 0
        for aid, ts, src in plan:
            if not ts:
                continue
            c.execute(
                "UPDATE videos SET publish_ts=?, publish_src=?, "
                "publish_time=? WHERE aweme_id=?",
                (ts, src, fmt(ts)[:10], aid))
            n += 1
        c.execute("UPDATE videos SET manual_rank=0 WHERE manual_rank IS NULL")
    print("已回填 %d 条" % n)

    # 复核
    c.row_factory = sqlite3.Row
    tot = c.execute("select count(*) from videos").fetchone()[0]
    have = c.execute("select count(*) from videos where publish_ts>0").fetchone()[0]
    print()
    print("复核：publish_ts 有值 %d / %d" % (have, tot))
    print("来源分布：")
    for r in c.execute("select publish_src,count(*) n from videos group by publish_src"):
        print("   %-12s %5d" % (r["publish_src"] or "(空)", r["n"]))
    print()
    print("最新 5 条（按 publish_ts）：")
    for r in c.execute("select aweme_id,publish_time,title from videos "
                       "where publish_ts>0 order by publish_ts desc limit 5"):
        print("   %s  %s  %s" % (r["aweme_id"], r["publish_time"],
                                 (r["title"] or "")[:34]))
    print("最旧 3 条：")
    for r in c.execute("select aweme_id,publish_time,title from videos "
                       "where publish_ts>0 order by publish_ts asc limit 3"):
        print("   %s  %s  %s" % (r["aweme_id"], r["publish_time"],
                                 (r["title"] or "")[:34]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
