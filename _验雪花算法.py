# -*- coding: utf-8 -*-
"""验证：抖音 aweme_id 能不能推出发布时间（雪花算法）。

判据：拿已知 create_time 的样本（extra_json 里 270 条）反推，
      看 aweme_id >> 32 是否等于 create_time（秒）或 /1000（毫秒）。
"""
import json
import sqlite3
from datetime import datetime, timezone, timedelta

DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
CN = timezone(timedelta(hours=8))


def fmt(ts):
    return datetime.fromtimestamp(ts, CN).strftime("%Y-%m-%d %H:%M:%S")


print("=" * 72)
print("一、样本对照（只取 extra_json 里确实带 create_time 的）")
print("=" * 72)
rows = []
for r in c.execute("select video_id, extra_json from raw_favorites "
                   "where extra_json is not null and extra_json<>''"):
    try:
        j = json.loads(r["extra_json"])
    except Exception:
        continue
    ct = j.get("create_time")
    if not ct:
        continue
    rows.append((r["video_id"], int(ct)))

print("可用样本:", len(rows))
print()
print("%-22s %-12s %-20s %-20s %-6s" %
      ("aweme_id", "create_time", "id>>32", "id>>22(毫秒/1024)", "一致?"))
ok32 = ok22 = 0
for aid, ct in rows[:12]:
    a = int(aid)
    s32 = a >> 32
    s22 = a >> 22
    print("%-22s %-12d %-20d %-20d %s/%s" %
          (aid, ct, s32, s22, s32 == ct, s22 == ct))
for aid, ct in rows:
    a = int(aid)
    if a >> 32 == ct:
        ok32 += 1
    if a >> 22 == ct:
        ok22 += 1
print()
print("★ id>>32 == create_time : %d / %d (%.1f%%)" % (ok32, len(rows), 100.0 * ok32 / max(len(rows), 1)))
print("★ id>>22 == create_time : %d / %d (%.1f%%)" % (ok22, len(rows), 100.0 * ok22 / max(len(rows), 1)))

print()
print("=" * 72)
print("二、若成立，全库 5460 条能算出什么范围")
print("=" * 72)
kb = sqlite3.connect(
    r"G:\Users\Administrator\Documents\deepseek-harness"
    r"\default-workspace\重建车间\数据\knowledge_pipeline.db")
kb.row_factory = sqlite3.Row
aids = [r["aweme_id"] for r in kb.execute("select aweme_id from videos")]
print("全库条数:", len(aids))
ts = []
bad = 0
for aid in aids:
    try:
        s = int(aid) >> 32
        # 合理范围：(2020-01-01, 2030-01-01)
        if 1577808000 < s < 1893456000:
            ts.append(s)
        else:
            bad += 1
    except Exception:
        bad += 1
print("可推算出发布时间的:", len(ts))
print("超出合理范围/解析失败:", bad)
if ts:
    ts.sort()
    print("最早:", fmt(ts[0]), "  最晚:", fmt(ts[-1]))
    from collections import Counter
    cnt = Counter(fmt(x)[:7] for x in ts)
    print("按月分布（前 12）:")
    for k, v in sorted(cnt.items(), reverse=True)[:12]:
        print("   %s  %5d" % (k, v))
