import os,json,sys
sys.path.insert(0,".")
import _事实校验 as V
d=r"_第三阶段\2A-正式稿"
fs=os.listdir(d)
print("文件数",len(fs))
f=fs[0]
t=open(os.path.join(d,f),encoding="utf-8").read()
print("样本文件:",f,"字数",len(t))
print("实体数:",len(V.extract_entities(t)))
print(t[:400])
