# -*- coding: utf-8 -*-
"""查发布时间到底存不存在：extra_json / found_at 的真实语义。"""
import json
import sqlite3

DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row

print("=" * 60)
print("一、raw_favorites.extra_json 里有没有发布时间")
print("=" * 60)
q = ("select count(*) from raw_favorites "
     "where extra_json is not null and extra_json<>''")
n = c.execute(q).fetchone()[0]
print("有 extra_json 的行数:", n, "/ 1617")

for r in c.execute("select video_id, extra_json from raw_favorites "
                   "where extra_json is not null and extra_json<>'' limit 3"):
    print()
    print(" aid", r["video_id"], " 长度", len(r["extra_json"]))
    try:
        j = json.loads(r["extra_json"])
        if isinstance(j, dict):
            print(" 键:", list(j.keys()))
            print(" 内容:", json.dumps(j, ensure_ascii=False)[:700])
        else:
            print(" 类型:", type(j).__name__)
            print(" 内容:", str(j)[:400])
    except Exception as e:
        print(" 非 JSON:", r["extra_json"][:300])

print()
print("=" * 60)
print("二、raw_favorites 各时间列样本")
print("=" * 60)
for r in c.execute("select video_id,favorite_folder,collected_at,created_at,"
                   "updated_at from raw_favorites limit 5"):
    print(" %s | %s | collected=%s | created=%s | updated=%s"
          % (r["video_id"], r["favorite_folder"], r["collected_at"],
             r["created_at"], r["updated_at"]))

print()
print("=" * 60)
print("三、favorite_page_items.found_at 是什么")
print("=" * 60)
for r in c.execute("select video_id,found_at,updated_at from favorite_page_items "
                   "limit 5"):
    print(" %s  found_at=%r  updated_at=%r"
          % (r["video_id"], r["found_at"], r["updated_at"]))
d = c.execute("select count(distinct substr(found_at,1,10)) from favorite_page_items"
              ).fetchone()[0]
print(" distinct found_at 日期数:", d)

print()
print("=" * 60)
print("四、两表交集：有多少 raw_favorites 能对上 favorite_page_items")
print("=" * 60)
a = {r[0] for r in c.execute("select video_id from raw_favorites")}
b = {r[0] for r in c.execute("select video_id from favorite_page_items")}
print(" raw_favorites    :", len(a))
print(" favorite_page    :", len(b))
print(" 交集             :", len(a & b))
print(" 只在 raw         :", len(a - b))
print(" 只在 page_items  :", len(b - a))
