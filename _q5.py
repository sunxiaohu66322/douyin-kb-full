import sqlite3,os,re,json
c=sqlite3.connect(r"数据\knowledge_pipeline.db"); c.row_factory=sqlite3.Row
rows=[dict(r) for r in c.execute("select * from videos")]
ok=[r for r in rows if r["video_path"] and os.path.exists(r["video_path"]) and r["subtitle_path"] and os.path.exists(r["subtitle_path"])]
# 去重标题前缀，统计真实分布
def body(p):
    try: t=open(p,encoding="utf-8",errors="replace").read()
    except Exception: return ""
    return "".join(l.strip() for l in t.splitlines() if l.strip() and not l.strip().isdigit() and "-->" not in l)
tech=re.compile(r"(安装|配置|部署|命令|参数|终端|命令行|输入|运行|设置|文件夹|路径|脚本|代码|插件|下载|版本|模型|接口|API|工具|教程|教你|步骤|方法|怎么)")
hi=re.compile(r"(安装|部署|命令行|终端|运行|命令|脚本|参数|配置|文件夹|路径)")
n_hi=n_mid=0
for r in ok:
    t=body(r["subtitle_path"])
    r["_len"]=len(t); r["_hi"]=len(hi.findall(t)); r["_tech"]=len(tech.findall(t))
    if r["_hi"]>=5: n_hi+=1
    elif r["_tech"]>=8: n_mid+=1
print("总数",len(ok),"高命令密度(教程类)",n_hi,"中等技术类",n_mid,"其余",len(ok)-n_hi-n_mid)
ln=[r["_len"] for r in ok]; ln.sort()
print("字幕字数 最小%d 中位%d 最大%d"%(ln[0],ln[len(ln)//2],ln[-1]))
json.dump([{k:v for k,v in r.items() if k in("aweme_id","title","video_path","subtitle_path","folder_name","publish_time")} for r in ok],open(r"数据\_候选246.json","w",encoding="utf-8"),ensure_ascii=False,indent=1)
print("已写 数据\\_候选246.json")
