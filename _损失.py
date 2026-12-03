# -*- coding: utf-8 -*-
"""量化教程类损失：对比 第1阶段旧稿(10条) 与 本轮新稿 的具体信息密度。"""
import os,re,sys,json,glob
sys.path.insert(0,".")
import _事实校验 as V, 流水线台账 as L
def safe(n): return re.sub(r'[\\/:*?"<>|\n\r\t]',"_",n).strip()[:60] or "untitled"
# 第1阶段 10 条旧稿
old_dir=r"_闭环测试\2-知识稿"
rows=[]
for f in os.listdir(old_dir):
    t=open(os.path.join(old_dir,f),encoding="utf-8").read()
    t=re.sub(r"^---.*?---\s*","",t,flags=re.S).split("## 附：字幕逐字稿")[0]
    stem=f[:-3]
    # 找对应的新稿缓存（若有）
    np_=os.path.join(r"_第三阶段\_知识稿缓存",stem+".md")
    new=open(np_,encoding="utf-8").read() if os.path.exists(np_) else ""
    rows.append({"file":f[:36],"old_ent":len(V.extract_entities(t)),"old_len":len(t),
                 "new_ent":len(V.extract_entities(new)) if new else None,
                 "new_len":len(new) if new else None})
print("%-38s %6s %6s %6s %6s"%("文件","旧实体","旧字数","新实体","新字数"))
for r in rows:
    print("%-38s %6d %6d %6s %6s"%(r["file"],r["old_ent"],r["old_len"],
          r["new_ent"] if r["new_ent"] is not None else "-",
          r["new_len"] if r["new_len"] is not None else "-"))
