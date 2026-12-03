# -*- coding: utf-8 -*-
"""句级复算：把 A 类正式稿按句子重切，重新验一遍，看真实漏网率。"""
import os,re,sys,json
sys.path.insert(0,".")
import _事实校验 as V, 流水线台账 as L
q={r["aweme_id"]:r for r in json.load(open(r"数据\_闭环测试队列50.json",encoding="utf-8"))}
def safe(n): return re.sub(r'[\\/:*?"<>|\n\r\t]',"_",n).strip()[:60] or "untitled"
def rsrt(p):
    if not p or not os.path.exists(p): return ""
    return "\n".join(l.strip() for l in open(p,encoding="utf-8",errors="replace")
                     if l.strip() and not l.strip().isdigit() and "-->" not in l)
kb=[]
for dd in ["_闭环测试/6-分类归档","_闭环测试/4-Wiki词条","_闭环测试/3-知识卡"]:
    if os.path.isdir(dd):
        for r_,_,fs in os.walk(dd):
            for f in fs:
                if f.endswith((".md",".txt",".json")):
                    kb.append(open(os.path.join(r_,f),encoding="utf-8",errors="replace").read()[:4000])
kbt="\n".join(kb)
d=r"_第三阶段\2A-正式稿"
n_sent=0; n_bad=0; files_bad=[]
for f in sorted(os.listdir(d)):
    stem=f[:-3]
    t=re.sub(r"^---.*?---\s*","",open(os.path.join(d,f),encoding="utf-8").read(),flags=re.S)
    # 找回素材
    rec=None
    for r in q.values():
        if safe(L.norm(r["title"]) or r["aweme_id"])==stem: rec=r;break
    srt=rsrt(rec["srt_path"]) if rec else ""
    vis=""
    p=os.path.join(r"J:\抖音视频\_理解",stem+".json")
    if os.path.exists(p):
        vis=json.load(open(p,encoding="utf-8")).get("vision") or ""
    ocr=V.__dict__ and __import__("_三级校验").ocr_only(vis)
    hs,ho,hk=V._norm(srt),V._norm(ocr),V._norm(kbt)
    bad=[]
    for s in re.split(r"[。！？\n]",t):
        s=s.strip()
        if len(s)<8: continue
        n_sent+=1
        miss=[]
        for kind,tok in V.extract_entities(s):
            if not (V._hit(tok,hs) or V._hit(tok,ho) or V._hit(tok,hk)):
                miss.append(tok)
        if miss:
            n_bad+=1; bad+=miss
    if bad: files_bad.append((f[:50],bad[:6]))
print("句级复算：总句 %d，含无来源实体的句 %d（%.1f%%）"%(n_sent,n_bad,100.0*n_bad/n_sent if n_sent else 0))
print("涉及文件 %d / %d"%(len(files_bad),len(os.listdir(d))))
for x in files_bad[:12]: print("  ",x[0],"→",x[1])
