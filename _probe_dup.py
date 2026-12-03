# -*- coding: utf-8 -*-
"""查：为什么同一标题出现两次？是不同视频还是重复条目。"""
import sqlite3, json
c = sqlite3.connect(r"I:\DSHHome\douyin_kb\kb_vec.sqlite")
c.row_factory = sqlite3.Row
rows = c.execute("SELECT id,aweme_id,fp,title,length(transcript) L,srt_path,"
                 "collected FROM kb_docs ORDER BY title").fetchall()
print("共 %d 条\n" % len(rows))
seen = {}
for r in rows:
    key = r["title"][:40]
    seen.setdefault(key, []).append(r)

for k, v in seen.items():
    if len(v) > 1:
        print("★ 标题重复 %d 次: %s" % (len(v), k))
        for r in v:
            print("    id=%s fp=%s L=%s srt=%s" % (
                r["id"], (r["fp"] or "")[:12], r["L"],
                (r["srt_path"] or "")[-55:]))
        print()

print("=== 内容指纹重复检查 ===")
dupfp = c.execute("SELECT fp,COUNT(*) n FROM kb_docs WHERE fp<>'' "
                  "GROUP BY fp HAVING n>1").fetchall()
print("指纹重复:", [(r[0][:10], r[1]) for r in dupfp] or "无 ✓")

print("\n=== 全部条目 ===")
for r in rows:
    print("  %-3s %-62s %6s字" % (r["id"], r["title"][:60], r["L"]))
c.close()
