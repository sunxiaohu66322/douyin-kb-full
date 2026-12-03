# -*- coding: utf-8 -*-
"""一次性探针：看 collection.db 里到底有什么，以及有没有向量列。"""
import sqlite3, os, json

DB = r"D:\SimonApp\douyin-downloader\collection.db"
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row

tabs = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
print("表:", tabs)
for t in tabs:
    n = c.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
    cols = [r[1] for r in c.execute("PRAGMA table_info(%s)" % t)]
    print("\n== %s  (%d 行)" % (t, n))
    print("   列:", cols)

# 有没有向量/嵌入相关的列或表
hits = []
for t in tabs:
    for r in c.execute("PRAGMA table_info(%s)" % t):
        nm = r[1].lower()
        if any(k in nm for k in ("embed", "vector", "vec", "dim")):
            hits.append("%s.%s" % (t, r[1]))
print("\n向量/嵌入相关列:", hits or "（无）")

# videos 表样本
try:
    rows = c.execute("SELECT * FROM videos ORDER BY rowid DESC LIMIT 3").fetchall()
    print("\nvideos 最新 3 行（截断）:")
    for r in rows:
        d = dict(r)
        for k, v in d.items():
            s = str(v)
            d[k] = s[:70] + ("…" if len(s) > 70 else "")
        print("  ", json.dumps(d, ensure_ascii=False))
except Exception as ex:
    print("videos 读取失败:", ex)

# status 分布
try:
    print("\nstatus 分布:", dict(c.execute(
        "SELECT COALESCE(status,'(空)'),COUNT(*) FROM videos GROUP BY 1").fetchall()))
except Exception as ex:
    print("status 失败:", ex)

c.close()

# 产物统计
out = r"J:\抖音视频"
mp4 = [f for f in os.listdir(out) if f.lower().endswith(".mp4")]
srt = [f for f in os.listdir(out) if f.lower().endswith(".srt")]
print("\n产物目录 %s: mp4 %d, srt %d" % (out, len(mp4), len(srt)))

# 内容指纹：找重复视频
import hashlib
def h(p):
    with open(p, "rb") as f:
        return hashlib.md5(f.read(1 << 20)).hexdigest()
sig = {}
for f in mp4:
    p = os.path.join(out, f)
    try:
        sig.setdefault(h(p), []).append((f, os.path.getsize(p)))
    except Exception:
        pass
dups = {k: v for k, v in sig.items() if len(v) > 1}
print("内容相同的视频组: %d 组，冗余副本 %d 个，浪费 %.1f MB" % (
    len(dups), sum(len(v) - 1 for v in dups.values()),
    sum(v[0][1] for v in dups.values()) * (1) / 1048576 * 0 + 0))
waste = sum(sum(x[1] for x in v[1:]) for v in dups.values()) / 1048576
print("   实测浪费: %.1f MB" % waste)
for k, v in list(dups.items())[:5]:
    print("   [%s] %d 份: %s" % (k[:8], len(v), v[0][0][:60]))
