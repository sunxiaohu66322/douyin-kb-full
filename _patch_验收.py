# -*- coding: utf-8 -*-
P = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\_验收_抽屉归位.py'
t = open(P, encoding='utf-8').read()
old_doc = """          const d=[...document.querySelectorAll('details.fold')];
          return {miss:miss, opens:d.map(x=>{x.open=true;return x.open;})};"""
new_doc = """          const d=[...document.querySelectorAll('details.fold')].filter(x=>{
            const p=x.closest('.pane-body'); return p && p.id==='p-pipe';});
          return {miss:miss, n:d.length, opens:d.map(x=>{x.open=true;return x.open;})};"""
assert t.count(old_doc) == 1
t = t.replace(old_doc, new_doc)
old_chk = '''    chk("3 个抽屉都能展开", all(inner["opens"]) and len(inner["opens"]) == 3, "")'''
new_chk = '''    chk("p-pipe 的 3 个抽屉都能展开", inner.get("n") == 3 and all(inner["opens"]), str(inner["opens"]))'''
assert t.count(old_chk) == 1
t = t.replace(old_chk, new_chk)
open(P, 'w', encoding='utf-8').write(t)
print('patched')
