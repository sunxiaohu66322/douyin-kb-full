# -*- coding: utf-8 -*-
"""清理后校验：台账路径有效性 + 剩余重复扫描（只报数）"""
import sqlite3, sys, os, hashlib
sys.stdout.reconfigure(encoding='utf-8')
D = r'J:\抖音视频\9123'
DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db'
con = sqlite3.connect(DB); cur = con.cursor()
rows = cur.execute("select aweme_id,video_path,subtitle_path,vlm_path from videos where video_path is not null and video_path<>''").fetchall()
miss_v = [r for r in rows if not os.path.exists(r[1])]
miss_s = [r for r in rows if r[2] and not os.path.exists(r[2])]
miss_l = [r for r in rows if r[3] and not os.path.exists(r[3])]
print('台账有路径行数', len(rows))
print('video_path 指向不存在文件', len(miss_v))
print('subtitle_path 指向不存在文件', len(miss_s))
print('vlm_path 指向不存在文件', len(miss_l))
for r in miss_v[:8]:
    print('   MISS VIDEO', r[0], os.path.basename(r[1])[:80])
con.close()

files = [f for f in os.listdir(D) if f.lower().endswith('.mp4')]
sz = {}
for f in files:
    sz.setdefault(os.stat(os.path.join(D, f)).st_size, []).append(f)
dup = {k: v for k, v in sz.items() if len(v) > 1}
print()
print('剩余 mp4', len(files), 'srt', len([f for f in os.listdir(D) if f.lower().endswith('.srt')]))
print('仍有同大小组', len(dup), '涉及', sum(len(v) for v in dup.values()))
# 有 mp4 无 srt 的数量
nosrt = [f for f in files if not os.path.exists(os.path.join(D, os.path.splitext(f)[0] + '.srt'))]
print('无字幕 mp4', len(nosrt))
