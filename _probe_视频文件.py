# -*- coding: utf-8 -*-
"""只读探查：视频文件落盘情况。不改任何数据。"""
import sqlite3, os, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db'
c = sqlite3.connect('file:' + DB + '?mode=ro', uri=True)

rows = c.execute("select aweme_id, video_path from videos where coalesce(video_path,'')<>''").fetchall()
ex = [p for _, p in rows if os.path.exists(p)]
print('video_path 非空 %d 条 | 文件真实存在 %d | 缺失 %d' % (len(rows), len(ex), len(rows) - len(ex)))
if ex:
    sz = sum(os.path.getsize(p) for p in ex)
    print('已落盘视频总体积 %.2f GB | 单个均值 %.1f MB' % (sz / 1024**3, sz / len(ex) / 1024**2))

n = c.execute("select count(*) from videos where coalesce(subtitle_path,'')<>'' and coalesce(video_path,'')=''").fetchone()[0]
print('有字幕但无 video_path: %d 条  ← 说明字幕不是从本地视频转的' % n)

# 可直接转写池 = 有真实视频文件 且 无字幕
have_video_no_sub = [(a, p) for a, p in rows if os.path.exists(p)]
sub_ids = set(r[0] for r in c.execute("select aweme_id from videos where coalesce(subtitle_path,'')<>''"))
pool = [(a, p) for a, p in have_video_no_sub if a not in sub_ids]
print('可直接转写池（有视频·无字幕）: %d 条' % len(pool))
for a, p in pool[:5]:
    t = c.execute('select substr(title,1,30) from videos where aweme_id=?', (a,)).fetchone()[0]
    print('   ', a, '|', t)

# 字幕文件抽样看是什么格式
print('\n=== 字幕文件格式抽样 ===')
for (sp,) in c.execute("select subtitle_path from videos where coalesce(subtitle_path,'')<>'' limit 3"):
    if os.path.exists(sp):
        print('  ', os.path.basename(sp), '| %d B | %s' % (os.path.getsize(sp), os.path.splitext(sp)[1]))
        with open(sp, encoding='utf-8', errors='replace') as f:
            head = f.read(220).replace('\n', ' / ')
        print('     ', head)
