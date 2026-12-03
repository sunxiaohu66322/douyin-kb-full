# -*- coding: utf-8 -*-
"""V2 改版 · 只读核查 第二批：路径搬家 / 收藏夹表 / 状态错位"""
import sqlite3, os, json, re
from collections import Counter, defaultdict

D = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据'
KP = os.path.join(D, 'knowledge_pipeline.db')
LED = os.path.join(D, '挂机下载台账.json')
ROOT = r'J:\抖音视频'

print('=' * 70)
print('A. FAV_DB 到底指向哪个文件（路由里的常量）')
print('=' * 70)
r = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音面板路由.py'
for line in open(r, encoding='utf-8'):
    if re.search(r'^(FAV_DB|LEDGER|HERE|DATA|OUT_DIR|DL_DIR)\s*=', line):
        print('  ', line.rstrip()[:160])

print()
print('=' * 70)
print('B. 全盘找 favorite_page_items 表存在于哪个 .db')
print('=' * 70)
cands = []
for base in [r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间',
             D,
             r'J:\抖音视频']:
    for dp, dn, fn in os.walk(base):
        if '_backup' in dp or '\\_backup' in dp:
            continue
        for f in fn:
            if f.lower().endswith(('.db', '.sqlite', '.sqlite3')):
                cands.append(os.path.join(dp, f))
for p in cands:
    try:
        c = sqlite3.connect('file:%s?mode=ro' % p.replace('\\', '/'), uri=True)
        ts = [x[0] for x in c.execute("select name from sqlite_master where type='table'")]
        if 'favorite_page_items' in ts:
            n = c.execute('select count(*) from favorite_page_items').fetchone()[0]
            print('  HIT %s  rows=%s  size=%s' % (p, n, os.path.getsize(p)))
        c.close()
    except Exception:
        pass
print('  共扫描 db 文件:', len(cands))

print()
print('=' * 70)
print('C. 台账路径 vs 磁盘真实文件（按 basename 在 9123 下找）')
print('=' * 70)
led = json.load(open(LED, encoding='utf-8'))
disk = {}
for dp, dn, fn in os.walk(ROOT):
    for f in fn:
        disk.setdefault(f.lower(), os.path.join(dp, f))
print('  磁盘文件索引:', len(disk))

direct = byname = nowhere = 0
sample_moved = []
sample_nowhere = []
for vid, rec in led.items():
    v = rec.get('video') or ''
    if not v:
        continue
    if os.path.exists(v):
        direct += 1
        continue
    b = os.path.basename(v).lower()
    if b in disk:
        byname += 1
        if len(sample_moved) < 6:
            sample_moved.append((vid, v, disk[b]))
    else:
        nowhere += 1
        if len(sample_nowhere) < 4:
            sample_nowhere.append((vid, os.path.basename(v)[:80]))

print('  台账 video 总数:', sum(1 for x in led.values() if x.get('video')))
print('  路径直接存在  :', direct)
print('  路径失效但同名文件在别处（已搬家）:', byname)
print('  完全找不到    :', nowhere)
print('\n  -- 搬家样例 --')
for vid, old, new in sample_moved:
    print('    %s' % vid)
    print('      旧: %s' % old[:110])
    print('      新: %s' % new[:110])
print('\n  -- 彻底缺失样例 --')
for vid, b in sample_nowhere:
    print('    %s  %s' % (vid, b))

print()
print('=' * 70)
print('D. knowledge_pipeline.videos 状态分布（5437 条）')
print('=' * 70)
c = sqlite3.connect(KP); c.row_factory = sqlite3.Row
for col in ['download_status', 'subtitle_status', 'vlm_status', 'knowledge_status', 'frames_status']:
    rs = c.execute('select %s s, count(*) n from videos group by 1 order by 2 desc' % col)
    print('  %-18s %s' % (col, {r['s']: r['n'] for r in rs}))

print()
print('=' * 70)
print('E. videos 表按收藏夹 × 下载状态')
print('=' * 70)
for r in c.execute("""
    select folder_name, count(*) n,
           sum(case when download_status='1' then 1 else 0 end) dl1,
           sum(case when video_path<>'' then 1 else 0 end) haspath
    from videos group by folder_name order by n desc"""):
    print('  %-16s 总=%-6s download_status=1: %-6s 有video_path: %s' % (
        (r['folder_name'] or '(空)')[:16], r['n'], r['dl1'], r['haspath']))

print()
print('=' * 70)
print('F. 状态错位：videos 说没下完，但台账/磁盘其实已经有的')
print('=' * 70)
vids = {r['aweme_id']: dict(r) for r in c.execute('select * from videos')}
print('  videos 表 aweme_id 命中台账的:', sum(1 for k in vids if k in led))
mismatch = []
for k, v in vids.items():
    if k in led:
        rec = led[k]
        has_media = bool(rec.get('video') or rec.get('image_dir') or rec.get('audio'))
        if has_media and str(v.get('download_status')) != '1':
            mismatch.append((k, v.get('folder_name'), v.get('download_status'),
                             rec.get('media_type'), rec.get('how')))
print('  台账有产物 但 videos.download_status != 1 :', len(mismatch))
for m in mismatch[:10]:
    print('    %s 夹=%s status=%s type=%s how=%s' % m)

print()
print('=' * 70)
print('G. 图文产物目录命名（搜索_ 前缀问题）')
print('=' * 70)
imgdir = os.path.join(ROOT, '9123', '图文')
if os.path.isdir(imgdir):
    ds = os.listdir(imgdir)
    print('  图文目录数:', len(ds))
    pref = Counter()
    for d in ds:
        if d.startswith('搜索_'):
            pref['搜索_<ID>'] += 1
        elif d.startswith('2026-') or d.startswith('2025-'):
            pref['日期_标题'] += 1
        else:
            pref['其他: ' + d[:20]] += 1
    for k, v in pref.most_common(8):
        print('    %-30s %s' % (k, v))
    print('  样例:', ds[:4])

print()
print('=' * 70)
print('H. 收藏夹目录现状（J:\\抖音视频 顶层）')
print('=' * 70)
for d in sorted(os.listdir(ROOT)):
    p = os.path.join(ROOT, d)
    if os.path.isdir(p):
        n = sum(len(fn) for _, _, fn in os.walk(p))
        c2 = sqlite3.connect(KP)
        vn = c2.execute('select count(*) from videos where folder_name=?', (d,)).fetchone()[0]
        c2.close()
        print('  %-18s 文件数=%-6s  videos表条数=%s' % (d, n, vn))
