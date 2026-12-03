# -*- coding: utf-8 -*-
"""对照实验：同一条视频，旧提示词 vs 新提示词，看实体密度。"""
import sys,json,os,re
sys.path.insert(0,".")
import _三级校验 as T, _事实校验 as V, 流水线台账 as L
q=json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))
rec=[r for r in q if "3GB 显存微调" in r["title"]][0]
stem=T.safe(L.norm(rec["title"]) or rec["aweme_id"])
vis=T.load_vision(stem,rec); srt=T.read_srt(rec["srt_path"])
OLD=("你是知识编辑。下面是一条短视频的【画面理解】与【字幕逐字稿】。\n"
     "请把两者**合并**成一份可复用的知识稿。要求：\n"
     "1. 标题；2. 核心要点 3-6 条，必须具体（有工具名/参数/步骤/命令就写出来）；\n"
     "3. 可照做步骤 1.2.3.；4. 适用场景。")
# 复用已产出的新稿
import glob
p=[f for f in glob.glob(r"_第三阶段\_知识稿缓存\*.md") if "3gb" in f.lower()]
new=open(p[0],encoding="utf-8").read() if p else ""
old=T.ask(OLD+"\n\n【画面理解】\n"+vis[:3000]+"\n\n【字幕逐字稿】\n"+srt[:3000],"qwen3-vl:2b")
print("新提示词 实体数:",len(V.extract_entities(new)),"字数",len(new))
print("旧提示词 实体数:",len(V.extract_entities(old)),"字数",len(old))
print("\n旧稿抽出的实体:",[t for k,t in V.extract_entities(old)][:25])
