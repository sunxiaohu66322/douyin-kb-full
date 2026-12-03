# -*- coding: utf-8 -*-
"""只读探查：STT 可用性 + 待下载候选池规模。不改任何数据。"""
import sqlite3, os, sys, io, json, urllib.request, collections
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db'
c = sqlite3.connect('file:' + DB + '?mode=ro', uri=True)

print('=== 560 条视频存放目录分布 ===')
rows = c.execute("select video_path from videos where coalesce(video_path,'')<>''").fetchall()
dirs = collections.Counter(os.path.dirname(p) for (p,) in rows)
for d, n in dirs.most_common(6):
    print('  %3d  %s' % (n, d))

print('\n=== 本地 STT 服务 9977 ===')
def probe(url, t=3):
    try:
        with urllib.request.urlopen(url, timeout=t) as r:
            return r.status, r.read()[:300].decode('utf-8', 'replace')
    except Exception as e:
        return None, '%s: %s' % (type(e).__name__, e)
st, body = probe('http://127.0.0.1:9977/v1/models')
print('  /v1/models ->', st)
print('  ', body)

print('\n=== 待下载候选池：从 4802 条无视频里按标题筛 ===')
# 目标视频主题：AI 电商商品图 / 白底 / 换背景 / 换角度
groups = {
    'A 电商+图（最严）': ['电商图', '商品图', '商品主图', '主图', '白底'],
    'B 电商泛指':        ['电商', '淘宝', '拼多多', '抖店', '亚马逊', '上货', '详情页'],
    'C AI+图':           ['AI图', 'AI绘图', 'AI画图', 'AI生图', 'AI摄影', '出图'],
    'D 商业可用AI工具':   ['商用', '变现', '接单', '赚钱'],
}
base_sql = ("from videos where coalesce(video_path,'')='' and coalesce(subtitle_path,'')=''")
total_nosub = c.execute('select count(*) ' + base_sql).fetchone()[0]
print('  无视频无字幕总数: %d' % total_nosub)

seen = set()
for gname, kws in groups.items():
    where = ' or '.join(['title like ?'] * len(kws))
    sql = 'select aweme_id, substr(title,1,44) ' + base_sql + ' and (' + where + ')'
    rs = c.execute(sql, ['%' + k + '%' for k in kws]).fetchall()
    ids = set(a for a, _ in rs)
    new = ids - seen
    print('\n  [%s] 命中 %d 条（其中新增 %d 条）' % (gname, len(ids), len(new)))
    for a, t in rs[:6]:
        print('     ', a, '|', t)
    seen |= ids

print('\n  >>> 三组并集（去重）: %d 条 <<<' % len(seen))

print('\n=== 并集中「电商+图」核心候选（A组全部）===')
where = ' or '.join(['title like ?'] * len(groups['A 电商+图（最严）']))
sql = 'select aweme_id, substr(title,1,50), author, coalesce(folder_name,\'\') ' + base_sql + ' and (' + where + ') order by aweme_id'
for a, t, au, fo in c.execute(sql, ['%' + k + '%' for k in groups['A 电商+图（最严）']]):
    print('  %s | %-50s | %-12s | %s' % (a, t, au, fo))
