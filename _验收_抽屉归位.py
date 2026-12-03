# -*- coding: utf-8 -*-
"""验收（2026-10-22）：① 三个抽屉只属于「收藏视频」页 ② 博主批量表头不透明

主人原话：
「这三行功能其实只需要在收藏视频那个 Table 页里面下方有就可以。现在其他的 Table 页，
  快速处理、博主批量和视频理解。这三行功能都不需要，都帮我把它关了」
「采集页面里面这个顺序处理标题这一行的背景是透明的，滚动列表的时候会和它重叠」
"""
import json
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9123"
ok = fail = 0
ERRS, PERR = [], []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("OK   %-46s %s" % (name, extra))
    else:
        fail += 1
        print("FAIL %-46s %s" % (name, extra))


SUM = ["按分享口令批量下载", "进度 · 队列 · 字幕服务", "环境 · 浏览器与登录"]


def visible(pg, text):
    return pg.evaluate(
        """(t)=>{
          const ds=[...document.querySelectorAll('details.fold')];
          for(const d of ds){
            const s=d.querySelector('summary');
            if(s && s.textContent.indexOf(t)>=0){
              const r=d.getBoundingClientRect();
              const cs=getComputedStyle(d);
              return r.height>0 && cs.display!=='none' && r.width>0;
            }
          }
          return null;
        }""",
        text,
    )


with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    pg.on("console", lambda m: ERRS.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: PERR.append(str(e)))

    r = urllib.request.urlopen(BASE + "/douyin", timeout=10)
    chk("9123 /douyin 可达", r.status == 200, "HTTP %s" % r.status)

    pg.goto(BASE + "/douyin", wait_until="domcontentloaded")
    pg.wait_for_timeout(1500)

    # ── ① 结构：三个抽屉必须是 #p-pipe 的后代（p-vlm 自带的那一个不算） ──
    owners = pg.evaluate(
        """()=>[...document.querySelectorAll('details.fold')].map(d=>{
             const s=d.querySelector('summary');
             const p=d.closest('.pane-body');
             return {t:(s?s.textContent.trim().slice(0,18):'?'), pane:(p?p.id:'(无)')};
           })"""
    )
    inpipe = [o for o in owners if o["pane"] == "p-pipe"]
    # p-pipe 里本来还有「状态校正」那个抽屉，只要求目标三个都在 p-pipe 内
    hit = [t for t in SUM if any(t in o["t"] for o in inpipe)]
    chk("三个目标抽屉都在 p-pipe 内", len(hit) == 3, "命中=%s（p-pipe 共 %d 个抽屉）" % (len(hit), len(inpipe)))
    bad = [o for o in owners if o["pane"] not in ("p-pipe", "p-vlm")]
    chk("没有抽屉漏在任何 pane 之外", not bad, "越界=%s" % (bad,))

    # ── ② 逐页签：只有「收藏视频」能看到，另三页一个都看不到 ──
    for tab, want in [("pipe", 3), ("quick", 0), ("blog", 0), ("vlm", 0)]:
        pg.evaluate("(t)=>go(t)", tab)
        pg.wait_for_timeout(700)
        vis = [t for t in SUM if visible(pg, t) is True]
        chk("页签 %-5s 可见抽屉数 = %d" % (tab, want), len(vis) == want, "实际=%d %s" % (len(vis), vis))

    # ── ③ 收藏视频页里三个抽屉内容仍在、能展开 ──
    pg.evaluate("()=>go('pipe')")
    pg.wait_for_timeout(900)
    inner = pg.evaluate(
        """()=>{
          const ids=['wf-items','qlist','dl-items','tb-box','dl-folders','wf-jobs'];
          const miss=ids.filter(i=>!document.getElementById(i));
          const d=[...document.querySelectorAll('details.fold')].filter(x=>{
            const p=x.closest('.pane-body'); return p && p.id==='p-pipe';});
          return {miss:miss, n:d.length, opens:d.map(x=>{x.open=true;return x.open})};
        }"""
    )
    chk("抽屉内 6 个容器都还在", inner["miss"] == [], "缺=%s" % (inner["miss"],))
    chk("p-pipe 里所有抽屉都能展开", inner.get("n", 0) >= 3 and all(inner["opens"]), "n=%s" % inner.get("n"))

    # ── ④ 博主批量表头不透明 + 盖在行之上 ──
    pg.evaluate("()=>go('blog')")
    pg.wait_for_timeout(2500)
    st = pg.evaluate("async()=>await(await fetch('/api/douyin/blog/state')).json()")
    bl = [x for x in (st.get("batches") or []) if x.get("state") == "preview"]
    bid = bl[0]["bid"] if bl else ""
    if bid:
        pg.evaluate("(b)=>bgTabGo(b)", bid)
        pg.wait_for_timeout(900)

    hdr = pg.evaluate(
        """()=>{
          _bgStyle();
          const th=document.querySelector('.bgtab thead th');
          if(!th) return null;
          const cs=getComputedStyle(th);
          const r=th.getBoundingClientRect();
          const top=document.elementFromPoint(r.left+30, r.top+r.height/2);
          return {bg:cs.backgroundColor, z:cs.zIndex, pos:cs.position,
                  hit:top?top.tagName+'.'+(top.className||''):'', w:r.width, h:r.height};
        }"""
    )
    if hdr is None:
        chk("博主批量有表格表头", False, "当前没有 preview 批次，无法测表头")
    else:
        col = hdr["bg"]
        alpha = 1.0
        if "/" in col:                      # oklab(... / 0.06) 这类带 alpha 的写法
            try:
                alpha = float(col.split("/")[1].strip(" )"))
            except Exception:
                alpha = -1
        if col.startswith("rgba("):
            alpha = float(col.rsplit(",", 1)[1].strip(" )"))
        chk("表头背景不透明（alpha=1）", alpha == 1, "%s → alpha=%s" % (col, alpha))
        chk("表头 sticky + z-index≥3", hdr["pos"] == "sticky" and int(hdr["z"]) >= 3,
            "pos=%s z=%s" % (hdr["pos"], hdr["z"]))
        chk("表头命中测试 = TH（盖在行上）", hdr["hit"].startswith("TH"), hdr["hit"])

    # 收藏视频表头同样不能透明
    fh = pg.evaluate(
        """()=>{
          const h=document.querySelector('.flhead');
          if(!h) return null;
          const cs=getComputedStyle(h);
          return {bg:cs.backgroundColor, z:cs.zIndex};
        }"""
    )
    if fh:
        a = 1.0
        if "/" in fh["bg"]:
            try:
                a = float(fh["bg"].split("/")[1].strip(" )"))
            except Exception:
                a = -1
        if fh["bg"].startswith("rgba("):
            a = float(fh["bg"].rsplit(",", 1)[1].strip(" )"))
        chk("收藏视频表头也不透明", a == 1, "%s → alpha=%s" % (fh["bg"], a))

    # ── ⑤ 全局体检：重复 id、控制台错误 ──
    dup = pg.evaluate(
        """()=>{const m={};document.querySelectorAll('[id]').forEach(e=>m[e.id]=(m[e.id]||0)+1);
               return Object.keys(m).filter(k=>m[k]>1);}"""
    )
    chk("无重复 id", dup == [], str(dup[:5]))
    chk("console error = 0", len(ERRS) == 0, str(ERRS[:3]))
    chk("pageerror = 0", len(PERR) == 0, str(PERR[:2]))

    pg.evaluate("()=>go('blog')")
    pg.wait_for_timeout(600)
    pg.screenshot(path=r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\_面板截图-抽屉归位-9123.png")

    b.close()

print("\n==== %d OK / %d FAIL ====" % (ok, fail))
