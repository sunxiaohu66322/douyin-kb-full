# -*- coding: utf-8 -*-
"""诊断：为什么 B 很少 —— 是过滤有效，还是模型本来就很少编造？"""
import os,re,sys,json
sys.path.insert(0,".")
import _事实校验 as V
d=r"_第三阶段\2A-正式稿"
# 统计正式稿里出现的英文标识符总量（含量）
tot_id=0
for f in os.listdir(d):
    t=re.sub(r"^---.*?---\s*","",open(os.path.join(d,f),encoding="utf-8").read(),flags=re.S)
    tot_id+=len(V.extract_entities(t))
print("A类46文件 抽出实体总数:",tot_id)
# 对比第1阶段（无约束提示词）的幻觉数
h=json.load(open(r"_闭环测试\_幻觉检查.json",encoding="utf-8"))
print("第1阶段(旧提示词)可疑标识符:",sum(x["frags"] for x in h),"条")
# 检查本轮的 DRAFT_PROMPT 是否真的加了硬约束
import _三级校验 as T
print("本轮DRAFT_PROMPT含硬约束:", "必须能在" in T.DRAFT_PROMPT)
print("VLM_PROMPT含禁止推测:", "禁止" in T.VLM_PROMPT)
