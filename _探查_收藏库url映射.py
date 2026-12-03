# 一次性探查：收藏夹库里有没有 aweme_id -> 分享链接/短链 的映射，用于存量笔记补可点时间戳
import sqlite3, json, os

db = r'G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite'
c = sqlite3.connect(db)
tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
print('tables=', tabs)
for t in tabs:
    cols = [r[1] for r in c.execute('pragma table_info("%s")' % t)]
    try:
        n = c.execute('select count(*) from "%s"' % t).fetchone()[0]
    except Exception as e:
        n = 'ERR %s' % e
    print('---', t, 'rows=', n)
    print('    cols=', cols)
    if n not in ('ERR', 0) and isinstance(n, int):
        try:
            row = c.execute('select * from "%s" limit 1' % t).fetchone()
            print('    sample=', str(row)[:400])
        except Exception as e:
            print('    sample err', e)
