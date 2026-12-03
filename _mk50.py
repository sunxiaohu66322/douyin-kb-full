# -*- coding: utf-8 -*-
import sqlite3,os,re,json
c=sqlite3.connect(r"数据\knowledge_pipeline.db"); c.row_factory=sqlite3.Row
rows=[dict(r) for r in c.execute("select * from videos")]
ok=[r for r in rows if r["video_path"] and os.path.exists(r["video_path"]) and r["subtitle_path"] and os.path.exists(r["subtitle_path"])]
def body(p):
    try: t=open(p,encoding="utf-8",errors="replace").read()
    except Exception: return ""
    return "".join(l.strip() for l in t.splitlines() if l.strip() and not l.strip().isdigit() and "-->" not in l)
hi=re.compile(r"(安装|部署|命令行|终端|运行|命令|脚本|参数|配置|文件夹|路径)")
tech=re.compile(r"(安装|配置|部署|命令|参数|终端|输入|运行|设置|文件夹|路径|脚本|代码|插件|下载|版本|模型|接口|API|工具|教程|教你|步骤|方法|怎么)")
for r in ok:
    t=body(r["subtitle_path"])
    r["_len"]=len(t); r["_hi"]=len(hi.findall(t)); r["_tech"]=len(tech.findall(t))
    r["_kind"]="教程" if r["_hi"]>=5 else ("技术" if r["_tech"]>=8 else "一般")
# 排除第2轮10条，避免重复
done=set(x["aweme_id"] for x in json.load(open(r"_闭环测试\_报告.json",encoding="utf-8"))["items"])
pool=[r for r in ok if r["aweme_id"] not in done and r["_len"]>=80]
tut=[r for r in pool if r["_kind"]=="教程"]
mid=[r for r in pool if r["_kind"]=="技术"]
gen=[r for r in pool if r["_kind"]=="一般"]
print("可用池:",len(pool),"教程",len(tut),"技术",len(mid),"一般",len(gen))
# 盘点：50条 = 25教程 + 15技术 + 10一般（故意超采教程类）
def take(lst,n):
    lst=sorted(lst,key=lambda r:r["_len"],reverse=True)  # 取信息量大的
    return lst[:n]
sel=take(tut,25)+take(mid,15)+take(gen,10)
print("选中:",len(sel),{k:sum(1 for r in sel if r["_kind"]==k) for k in("教程","技术","一般")})
out=[{"aweme_id":r["aweme_id"],"title":r["title"],"video_path":r["video_path"],
      "srt_path":r["subtitle_path"],"folder":r["folder_name"],"publish":(r["publish_time"] or "")[:10],
      "_kind":r["_kind"],"_len":r["_len"]} for r in sel]
json.dump(out,open(r"数据\_闭环测试队列50.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("已写 数据\\_闭环测试队列50.json")
