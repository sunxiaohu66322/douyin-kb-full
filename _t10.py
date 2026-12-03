import os,json,sys,re
sys.path.insert(0,".")
import _事实校验 as V
d=r"_第三阶段\2A-正式稿"
tot=0
for f in os.listdir(d):
    t=open(os.path.join(d,f),encoding="utf-8").read()
    t=re.sub(r"^---.*?---\s*","",t,flags=re.S)
    sents=[s for s in re.split(r"[。！？\n]",t) if len(s.strip())>=8]
    tot+=len(sents)
print("A类文件 %d 个，实质句子约 %d"% (len(os.listdir(d)), tot))
# 检查 B 类内容
d2=r"_第三阶段\2B-待验证"
for f in os.listdir(d2)[:3]:
    t=open(os.path.join(d2,f),encoding="utf-8").read()
    if "待验证" in t and len(t)>400:
        print("\n---",f,"---")
        print(t[:500])
        break
