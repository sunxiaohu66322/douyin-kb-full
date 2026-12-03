# -*- coding: utf-8 -*-
"""定位：为什么 16:xx 已存在的视频，18:14 启动的进程又在 19:0x 重下一遍。"""
import sqlite3, sys, os, re, json
sys.stdout.reconfigure(encoding='utf-8')
FAV = r'G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite'
LEDGER = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\挂机下载台账.json'
OUT = r'J:\抖音视频\9123'

print('台账文件存在:', os.path.exists(LEDGER), '条数:', len(json.load(open(LEDGER, encoding='utf-8'))) if os.path.exists(LEDGER) else 0)

# 目标：19:0x 新下的那几个文件名里的标题
targets = [
    '2026-06-08_普通人也能写出韩式质感网文！ _写作技巧 _Ai写小说 _写小说干货_妙笔神书_Ai写小说',
    '2026-09-12_玩流放2不会筛选地图 石板？我帮你啊 自制正则工具 免费分享 _流放之路2 _流放之路 _流放之路降临 _流放之路国服',
]


def dkey(nm):
    nm = re.sub(r"_20\d{12}_[0-9a-f]{6,}$", "", nm)
    nm = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", nm)
    return re.sub(r"\s+", "", nm)[:24]


con = sqlite3.connect(FAV)
cur = con.cursor()
print('收藏库表:', [r[0] for r in cur.execute("select name from sqlite_master where type='table'")])
for t in targets:
    k = dkey(t)
    print('\n磁盘侧 key:', repr(k), 'len', len(k))
    # 用前 10 个字去库里找
    like = '%' + t.split('_', 1)[1][:8] + '%'
    rows = cur.execute("select video_id, title, folder_name from videos where title like ? limit 3", (like,)).fetchall()
    for vid, title, folder in rows:
        tk = re.sub(r"\s+", "", title)[:24]
        print('  收藏库 vid', vid, 'folder', folder)
        print('    title :', title[:70])
        print('    title_key(去空白前24):', repr(tk))
        print('    与磁盘 key 相同?', tk == k)
    if not rows:
        print('  库里没找到 like', like)
con.close()

# 磁盘上两批文件的 mtime 对比
for t in targets:
    for f in os.listdir(OUT):
        if f.startswith(t):
            p = os.path.join(OUT, f)
            print('%s  %s  %d' % (os.path.getmtime(p), f[-40:], os.path.getsize(p)))
