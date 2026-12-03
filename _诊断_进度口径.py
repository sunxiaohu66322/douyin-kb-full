# -*- coding: utf-8 -*-
"""只读：查清进度口径的数据底盘。不改任何东西。"""
import sqlite3, os, json, datetime

DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db'
print('DB exists', os.path.exists(DB), 'size', os.path.getsize(DB) if os.path.exists(DB) else 0, '\n')

c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table' order by 1")]
print('TABLES:', tabs, '\n')

for t in tabs:
    try:
        n = c.execute('select count(*) from "%s"' % t).fetchone()[0]
        cols = [r[1] for r in c.execute('pragma table_info("%s")' % t)]
        print('== %s: rows=%d' % (t, n))
        print('   cols:', ','.join(cols))
    except Exception as e:
        print('   ERR', e)
print()

# ---- 关键表逐个看状态分布 ----
def dist(table, col):
    try:
        rows = c.execute('select "%s", count(*) from "%s" group by 1 order by 2 desc' % (col, table)).fetchall()
        print('  %s.%s:' % (table, col), [(r[0], r[1]) for r in rows][:20])
    except Exception as e:
        pass

for t, cols in [('videos', ['download_status', 'subtitle_status', 'vlm_status', 'knowledge_status']),
                ('video', ['download_status', 'subtitle_status', 'vlm_status', 'knowledge_status'])]:
    if t in tabs:
        print('---- %s 状态分布 ----' % t)
        real = [r[1] for r in c.execute('pragma table_info("%s")' % t)]
        for col in cols:
            if col in real:
                dist(t, col)
        # 时间字段
        for tc in ['found_at', 'created_at', 'updated_at', 'collected_at']:
            if tc in real:
                try:
                    rows = c.execute('select substr("%s",1,10) d, count(*) from "%s" group by 1 order by 1 desc limit 8' % (tc, t)).fetchall()
                    print('  %s 按日(近8天):' % tc, [(r[0], r[1]) for r in rows])
                except Exception:
                    pass
print()

# 收藏夹表
for t in tabs:
    if 'favorite' in t.lower() or 'folder' in t.lower() or 'collect' in t.lower():
        n = c.execute('select count(*) from "%s"' % t).fetchone()[0]
        print('收藏相关表 %s rows=%d' % (t, n))
        try:
            rows = c.execute('select folder_name, count(*) from "%s" group by 1 order by 2 desc limit 8' % t).fetchall()
            print('  按夹:', [(r[0], r[1]) for r in rows])
        except Exception:
            pass
print()

# 台账
LED = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\挂机下载台账.json'
RES = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\挂机下载结果.json'
for p, name in [(LED, '台账'), (RES, '本批结果')]:
    print('%s %s exists=%s' % (name, p, os.path.exists(p)))
    if os.path.exists(p):
        try:
            d = json.load(open(p, encoding='utf-8'))
            if isinstance(d, dict):
                print('  keys=%d' % len(d), list(d.keys())[:3])
                # 按日期统计
                from collections import Counter
                cnt = Counter()
                for k, v in d.items():
                    if isinstance(v, dict):
                        at = (v.get('at') or '')[:10]
                        cnt[at] += 1
                print('  按 at 日期:', cnt.most_common(8))
        except Exception as e:
            print('  ERR', e)
print()

# 磁盘实况
OUT = r'J:\抖音视频\9123'
if os.path.isdir(OUT):
    mp4 = srt = 0
    for root, _, files in os.walk(OUT):
        for f in files:
            if f.lower().endswith('.mp4'):
                mp4 += 1
            elif f.lower().endswith('.srt'):
                srt += 1
    print('磁盘 %s : mp4=%d srt=%d (递归)' % (OUT, mp4, srt))
else:
    print('磁盘目录不存在', OUT)

# 今天新增
try:
    today = datetime.date.today().isoformat()
    n_today = 0
    for root, _, files in os.walk(OUT):
        for f in files:
            if f.lower().endswith('.mp4'):
                p = os.path.join(root, f)
                if datetime.date.fromtimestamp(os.path.getmtime(p)).isoformat() == today:
                    n_today += 1
    print('今日新增 mp4 (按 mtime %s): %d' % (today, n_today))
except Exception as e:
    print('今日统计 ERR', e)
