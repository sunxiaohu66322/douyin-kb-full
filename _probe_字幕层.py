# -*- coding: utf-8 -*-
"""只读探查：videos 表字幕层覆盖情况。不改任何数据。"""
import sqlite3, sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db'
c = sqlite3.connect('file:' + DB + '?mode=ro', uri=True)

print('=== tables ===')
for (n,) in c.execute("select name from sqlite_master where type='table' order by name"):
    cnt = c.execute('select count(*) from "%s"' % n).fetchone()[0]
    print('  %-24s %d' % (n, cnt))

cols = [r[1] for r in c.execute('PRAGMA table_info(videos)')]
print('\n=== videos columns (%d) ===' % len(cols))
print('  ' + ', '.join(cols))

print('\n=== 覆盖统计 ===')
tot = c.execute('select count(*) from videos').fetchone()[0]
print('  总收藏                %d' % tot)

def cnt(sql):
    try:
        return c.execute(sql).fetchone()[0]
    except Exception as e:
        return 'ERR:%s' % e

print('  subtitle_path 非空    %s' % cnt("select count(*) from videos where coalesce(subtitle_path,'')<>''"))
print('  video_path 非空       %s' % cnt("select count(*) from videos where coalesce(video_path,'')<>''"))
print('  knowledge_path 非空   %s' % cnt("select count(*) from videos where coalesce(knowledge_path,'')<>''"))
print('  有视频无字幕          %s' % cnt("select count(*) from videos where coalesce(subtitle_path,'')='' and coalesce(video_path,'')<>''"))
print('  无视频无字幕          %s' % cnt("select count(*) from videos where coalesce(subtitle_path,'')='' and coalesce(video_path,'')=''"))

if 'subtitle_text' in cols:
    print('  subtitle_text 非空    %s' % cnt("select count(*) from videos where length(coalesce(subtitle_text,''))>0"))

print('\n=== 字幕文件是否真实存在（抽 200 条）===')
rows = c.execute("select aweme_id, subtitle_path from videos where coalesce(subtitle_path,'')<>'' limit 200").fetchall()
exist = miss = 0
misses = []
for aid, sp in rows:
    if sp and os.path.exists(sp):
        exist += 1
    else:
        miss += 1
        if len(misses) < 3:
            misses.append((aid, sp))
print('  存在 %d / 缺失 %d' % (exist, miss))
for m in misses:
    print('    缺失样本:', m)

print('\n=== 有字幕的收藏夹分布 ===')
for r in c.execute("select coalesce(folder_name,'(空)'), count(*) from videos where coalesce(subtitle_path,'')<>'' group by 1 order by 2 desc limit 10"):
    print('  %-16s %d' % r)

print('\n=== 无字幕的收藏夹分布 top10 ===')
for r in c.execute("select coalesce(folder_name,'(空)'), count(*) from videos where coalesce(subtitle_path,'')='' group by 1 order by 2 desc limit 10"):
    print('  %-16s %d' % r)

print('\n=== 字幕来源：has_builtin_subtitle ===')
try:
    print(' ', dict(c.execute('select has_builtin_subtitle, count(*) from videos group by 1')))
except Exception as e:
    print('  ERR', e)

print('\n=== 有视频但无字幕的 40 条（前 10）===')
for r in c.execute("select aweme_id, substr(title,1,34), subtitle_status, video_path from videos where coalesce(subtitle_path,'')='' and coalesce(video_path,'')<>'' limit 10"):
    print('  ', r[0], '|', r[1], '| sub_st=', r[2], '|', 'video ok' if r[3] else 'no video')

print('\n=== 下载状态列分布 ===')
for col in ('download_status', 'subtitle_status', 'vlm_status', 'knowledge_status'):
    if col in cols:
        try:
            print('  %s:' % col, dict(c.execute('select %s, count(*) from videos group by 1' % col)))
        except Exception as e:
            print('  %s: ERR %s' % (col, e))
