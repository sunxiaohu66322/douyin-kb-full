# -*- coding: utf-8 -*-
import _事实校验 as F
srt="用 pip install requests 安装，然后运行 python 脚本.py --limit 10"
txt="""1. 安装依赖
运行 `pip install requests` 完成安装。

2. 执行脚本
用 `python 脚本.py --limit 10` 跑起来。

3. 高级玩法
用 `fake_tool --magic-flag` 可以加速。
"""
r=F.grade_sections(txt,srt,"","")
print("节数",r["sections"],"A",len(r["A"]),"B",len(r["B"]),"C",len(r["C"]))
for x in r["B"]: print("  B:",x["suspect"],"|",x["text"][:30])
for x in r["A"]: print("  A:",x["sources"],"|",x["text"][:30])
