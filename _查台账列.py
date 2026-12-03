# -*- coding: utf-8 -*-
import sqlite3, sys, os, json
sys.stdout.reconfigure(encoding='utf-8')
DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db'
con = sqlite3.connect(DB); cur = con.cursor()
print('vlm_status 分布:', cur.execute("select vlm_status,count(*) from videos where video_path like '%9123%' group by 1").fetchall())
print('subtitle_status 分布:', cur.execute("select subtitle_status,count(*) from videos where video_path like '%9123%' group by 1").fetchall())
print()
rows = cur.execute("select aweme_id,video_path,vlm_path,subtitle_path,frames_dir from videos where video_path like '%9123%' and vlm_path is not null and vlm_path<>'' limit 6").fetchall()
for r in rows:
    print('aweme', r[0])
    print('  video ', os.path.basename(r[1]))
    print('  vlm   ', r[2])
    print('  srt   ', r[3])
    print('  frames', r[4])
print()
# vlm 文件是否真实存在
alive = dead = 0
for vp, vlm in cur.execute("select video_path,vlm_path from videos where video_path like '%9123%' and vlm_path is not null and vlm_path<>''"):
    if os.path.exists(vlm):
        alive += 1
    else:
        dead += 1
print('vlm 文件存在', alive, ' 不存在', dead)
alive = dead = 0
for vp, sp in cur.execute("select video_path,subtitle_path from videos where video_path like '%9123%' and subtitle_path is not null and subtitle_path<>''"):
    if os.path.exists(sp): alive += 1
    else: dead += 1
print('字幕文件存在', alive, ' 不存在', dead)
con.close()

# 重复清单里有多少是已理解的
p = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\清理重复9123.json'
d = json.load(open(p, encoding='utf-8'))
drop = set(d['drop'])
print()
print('清单可删', len(drop))
