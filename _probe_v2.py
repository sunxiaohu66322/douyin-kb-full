# -*- coding: utf-8 -*-
"""V2 改版 · 第一阶段只读核查探针（不改任何数据）"""
import sqlite3, os, json, sys

D = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据'
FAV = os.path.join(D, '抖音收藏.db')
KP  = os.path.join(D, 'knowledge_pipeline.db')
ASSET = os.path.join(D, '抖音资产.db')
LED = os.path.join(D, '挂机下载台账.json')

def tables(p):
    if not os.path.exists(p):
        return None, 'missing'
    c = sqlite3.connect(p)
    c.row_factory = sqlite3.Row
    ts = [r[0] for r in c.execute("select name from sqlite_master where type='table' order by name")]
    out = {}
    for n in ts:
        try:
            cnt = c.execute('select count(*) from "%s"' % n).fetchone()[0]
        except Exception as e:
            cnt = 'ERR:' + str(e)
        cols = [r[1] for r in c.execute('PRAGMA table_info("%s")' % n)]
        out[n] = (cnt, cols)
    c.close()
    return out, 'ok'

print('=' * 70)
print('A. 数据库表结构')
print('=' * 70)
for label, p in [('抖音收藏.db', FAV), ('knowledge_pipeline.db', KP), ('抖音资产.db', ASSET)]:
    t, st = tables(p)
    print('\n### %s  [%s]  size=%s' % (label, st, os.path.getsize(p) if os.path.exists(p) else 0))
    if not t:
        continue
    for n, (cnt, cols) in t.items():
        print('  - %-28s rows=%-8s  cols: %s' % (n, cnt, ', '.join(cols)))

print()
print('=' * 70)
print('B. 收藏夹清单（含 platform folder_id？）')
print('=' * 70)
try:
    c = sqlite3.connect(FAV); c.row_factory = sqlite3.Row
    rows = c.execute("""
        SELECT folder_name, folder_id, COUNT(*) n,
               SUM(CASE WHEN has_share_text=1 THEN 1 ELSE 0 END) got
        FROM favorite_page_items GROUP BY folder_name, folder_id
        ORDER BY n DESC""").fetchall()
    for r in rows:
        print('  %-28s id=%-22s 条数=%-6s 有口令=%s' % (
            (r['folder_name'] or '(空)')[:28], r['folder_id'], r['n'], r['got']))
    c.close()
except Exception as e:
    print('  ERR', e)

print()
print('=' * 70)
print('C. 目标作品 7699436915137148145 在所有库/台账中的状态')
print('=' * 70)
TARGET = '7699436915137148145'
for label, p in [('抖音收藏.db', FAV), ('knowledge_pipeline.db', KP), ('抖音资产.db', ASSET)]:
    if not os.path.exists(p):
        continue
    c = sqlite3.connect(p); c.row_factory = sqlite3.Row
    ts = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
    for n in ts:
        cols = [r[1] for r in c.execute('PRAGMA table_info("%s")' % n)]
        hit_cols = [x for x in cols if x.lower() in
                    ('vid', 'aweme_id', 'video_id', 'item_id', 'work_id', 'id', 'share_url', 'title', 'desc')]
        if not hit_cols:
            continue
        where = ' OR '.join('CAST("%s" AS TEXT) LIKE ?' % x for x in hit_cols)
        try:
            rs = c.execute('select * from "%s" where %s limit 3' % (n, where),
                           ['%' + TARGET + '%'] * len(hit_cols)).fetchall()
        except Exception:
            continue
        for r in rs:
            d = dict(r)
            keep = {k: (str(v)[:120] if v is not None else None) for k, v in d.items()}
            print('  [%s.%s] %s' % (label, n, json.dumps(keep, ensure_ascii=False)))
    c.close()

led = json.load(open(LED, encoding='utf-8'))
print('  [挂机下载台账.json] %s' % ('HIT' if TARGET in led else 'MISS'))
if TARGET in led:
    print('   ', json.dumps(led[TARGET], ensure_ascii=False)[:400])

print()
print('=' * 70)
print('D. 台账 folder 分布（1225 条按收藏夹归属）')
print('=' * 70)
from collections import Counter
cnt_folder = Counter()
cnt_how = Counter()
cnt_type = Counter()
for vid, rec in led.items():
    cnt_folder[rec.get('folder') or '(空)'] += 1
    cnt_how[rec.get('how') or '(空)'] += 1
    cnt_type[rec.get('media_type') or '(空)'] += 1
print('  folder:', dict(cnt_folder.most_common(20)))
print('  how   :', dict(cnt_how.most_common(10)))
print('  type  :', dict(cnt_type.most_common(10)))

print()
print('=' * 70)
print('E. 台账里 video 路径的落点分布（前 15 个父目录）')
print('=' * 70)
par = Counter()
no_path = 0
for vid, rec in led.items():
    v = rec.get('video') or rec.get('image_dir') or rec.get('audio')
    if not v:
        no_path += 1
        continue
    par[os.path.dirname(v)] += 1
for k, v in par.most_common(15):
    print('  %-60s %s' % (k, v))
print('  无任何产物路径的记录:', no_path)

print()
print('=' * 70)
print('F. 台账记录完整度（video/srt/image 有无）')
print('=' * 70)
has_video = sum(1 for r in led.values() if r.get('video'))
has_srt   = sum(1 for r in led.values() if r.get('srt'))
has_image = sum(1 for r in led.values() if r.get('image_dir') or r.get('image_zip'))
print('  有 video 路径: %s / %s' % (has_video, len(led)))
print('  有 srt 路径  : %s / %s' % (has_srt, len(led)))
print('  有 image     : %s / %s' % (has_image, len(led)))

print()
print('=' * 70)
print('G. 台账路径真实性抽查（前 200 条，文件是否真的存在）')
print('=' * 70)
ok = miss = 0
miss_samples = []
for i, (vid, rec) in enumerate(led.items()):
    if i >= 200:
        break
    v = rec.get('video')
    if not v:
        continue
    if os.path.exists(v):
        ok += 1
    else:
        miss += 1
        if len(miss_samples) < 5:
            miss_samples.append((vid, v))
print('  抽查 %s 条 video 路径：存在 %s / 缺失 %s' % (ok + miss, ok, miss))
for vid, v in miss_samples:
    print('    缺:', vid, v[:110])
