# -*- coding: utf-8 -*-
"""修重名 id：顶栏「理解模型」指示灯与视频理解库面板都叫 p-vlm
（getElementById 先命中 pill —— 与当年 p-kb 那个坑同源）。"""
P = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音面板.html'
raw = open(P, 'rb').read()
bom = raw.startswith(b'\xef\xbb\xbf')
t = raw.decode('utf-8-sig')

OLD1 = '<span class="pill" id="p-vlm"><i class="dot"></i>理解模型 —</span>'
NEW1 = '<span class="pill" id="p-vlm-pill"><i class="dot"></i>理解模型 —</span>'
OLD2 = "const pv = $('p-vlm');"
NEW2 = ("const pv = $('p-vlm-pill');   /* 2026-10-22 改名断开重名：原来 pill 与 pane 都叫 p-vlm */")

assert t.count(OLD1) == 1, ('OLD1', t.count(OLD1))
assert t.count(OLD2) == 1, ('OLD2', t.count(OLD2))
t = t.replace(OLD1, NEW1).replace(OLD2, NEW2)
data = t.encode('utf-8')
open(P, 'wb').write((b'\xef\xbb\xbf' if bom else b'') + data)
print('ok, bom=%s' % bom)
