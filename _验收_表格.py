# -*- coding: utf-8 -*-
"""验收：博主批量清单改成 Excel 式表格 + 点行不处理 + 拖拽改顺序 + 批次页签。

2026-10-22 主人报障：「标题一个字一行，竖成一列了」+「要能拖顺序」。
"""
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9123"
ok = fail = 0
BID = ""


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("OK   %-40s %s" % (name, extra))
    else:
        fail += 1
        print("FAIL %-40s %s" % (name, extra))


with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    errs, perr = [], []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: perr.append(str(e)))

    pg.goto(BASE + "/douyin", wait_until="domcontentloaded")
    pg.wait_for_timeout(1200)
    pg.click("text=博主批量")
    pg.wait_for_timeout(3000)

    # 选中「小狸说漫」那个批次（30 条）
    st = pg.evaluate("async()=>await(await fetch('/api/douyin/blog/state')).json()")
    b4 = [x for x in st["batches"] if (x.get("name") or "") == "小狸说漫" and x.get("state") == "preview"]
    BID = b4[0]["bid"] if b4 else ""
    print("     批次：%s  条数 %s" % (BID, (b4[0].get("items") or []).__len__() if b4 else 0))
    pg.evaluate("(bid)=>bgTabGo(bid)", BID)
    pg.wait_for_timeout(900)

    # —— 表格结构 ——
    tab = pg.evaluate("""(bid) => {
      const t = document.querySelector('.bgtab');
      if (!t) return null;
      const ths = t.querySelectorAll('thead th').length;
      const trs = t.querySelectorAll('tbody tr').length;
      const tds = t.querySelectorAll('tbody tr:first-child td').length;
      const first = t.querySelector('tbody tr');
      const title = first ? first.querySelector('td.t') : null;
      const r = title ? title.getBoundingClientRect() : {width:0, height:0};
      const tabW = t.getBoundingClientRect().width;
      const wrap = document.querySelector('.bgtabwrap');
      return {ths, trs, tds, titleW: Math.round(r.width), titleH: Math.round(r.height),
              tabW: Math.round(tabW), wrapH: Math.round(wrap? wrap.getBoundingClientRect().height:0),
              titleText: title ? title.innerText.slice(0,50) : '',
              headText: Array.from(t.querySelectorAll('thead th')).map(x=>x.innerText).join('|')};
    }""", BID)
    print("     表格：", tab)
    chk("表格存在", bool(tab))
    chk("表头 8 列", bool(tab and tab["ths"] == 8), "ths=%s" % (tab and tab["ths"]))
    chk("30 行数据", bool(tab and tab["trs"] == 30), "trs=%s" % (tab and tab["trs"]))
    chk("每行 8 格", bool(tab and tab["tds"] == 8), "tds=%s" % (tab and tab["tds"]))
    chk("标题列够宽(>240px)", bool(tab and tab["titleW"] > 240), "w=%s" % (tab and tab["titleW"]))
    chk("标题单行(高<32px)", bool(tab and tab["titleH"] < 32), "h=%s" % (tab and tab["titleH"]))
    chk("标题不是一字一行", bool(tab and len(tab["titleText"]) > 8), (tab or {}).get("titleText", "")[:30])

    # —— 点一行 = 不处理 ——
    aids0 = [x["aid"] for x in b4[0]["items"]]
    row3 = aids0[2]
    pg.locator("#bgtb-%s tr" % BID).nth(2).click()
    pg.wait_for_timeout(1500)
    st2 = pg.evaluate("async()=>await(await fetch('/api/douyin/blog/state')).json()")
    bb = [x for x in st2["batches"] if x["bid"] == BID][0]
    off_cls = pg.evaluate("(a)=>document.querySelector('#bgtb-%s tr[data-aid=\"'+a+'\"]').classList.contains('off')" % BID, row3)
    chk("点一行后该行灰掉", bool(off_cls))
    chk("服务端 pick 已变 0", bb["picked"] == 29, "picked=%s" % bb["picked"])
    chk("不处理的行序号显示 —",
        pg.evaluate("(a)=>document.querySelector('#bgtb-%s tr[data-aid=\"'+a+'\"] td.n').innerText" % BID, row3) == "—")

    # —— 拖拽改顺序：把第 9 行拖到第 1 行前面 ——
    drag_aid = aids0[8]
    pg.evaluate("""(bid) => {
      const tb = document.querySelector('#bgtb-' + bid);
      const trs = tb.querySelectorAll('tr');
      const src = trs[8], dst = trs[0];
      const dt = new DataTransfer();
      src.dispatchEvent(new DragEvent('dragstart', {bubbles:true, dataTransfer:dt}));
      const r = dst.getBoundingClientRect();
      dst.dispatchEvent(new DragEvent('dragover', {bubbles:true, dataTransfer:dt, clientY: r.top + 2}));
      src.dispatchEvent(new DragEvent('dragend', {bubbles:true, dataTransfer:dt}));
    }""", BID)
    pg.wait_for_timeout(2000)
    st3 = pg.evaluate("async()=>await(await fetch('/api/douyin/blog/state')).json()")
    bb3 = [x for x in st3["batches"] if x["bid"] == BID][0]
    aids3 = [x["aid"] for x in bb3["items"]]
    chk("拖拽后第 1 条 = 原第 9 条", aids3[0] == drag_aid, "now#1=%s 原#9=%s" % (aids3[0], drag_aid))
    chk("别的条目没丢", sorted(aids3) == sorted(aids0), "%d 条" % len(aids3))
    # 恢复原顺序，把页面还原给主人
    pg.evaluate("""async (o) => { await fetch('/api/douyin/blog/reorder', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({bid:o.bid, aids:o.aids})}); }""",
                {"bid": BID, "aids": aids0})
    # 复原那条勾选
    pg.evaluate("""async (o) => { await fetch('/api/douyin/blog/pick', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({bid:o.bid, aid:o.aid, on:1})}); }""",
                {"bid": BID, "aid": row3})
    pg.wait_for_timeout(1200)

    # —— 批次页签 ——
    tabs = pg.evaluate("()=>Array.from(document.querySelectorAll('#bg-pending button.btn')).map(x=>x.innerText)")
    chk("批次用页签切(2 个)", len([t for t in tabs if "条" in t]) >= 2, str(tabs[:4]))

    # —— 没有自动开跑 ——
    qs = pg.evaluate("async()=>await(await fetch('/api/douyin/quick/state')).json()")
    blog_tasks = [t for t in (qs.get("tasks") or []) if t.get("blog")]
    states = {}
    for t in blog_tasks:
        states[t.get("state")] = states.get(t.get("state"), 0) + 1
    chk("没有自动下载/解析", all(k in ("done", "skipped", "failed") for k in states), str(states))

    chk("控制台无 error", not errs, str(errs[:2]))
    chk("无未捕获异常", not perr, str(perr[:2]))

    pg.locator("#bg-pending").screenshot(path="_面板截图-表格-9123.png")
    print("     截图 -> _面板截图-表格-9123.png")
    b.close()

print("\n合计: OK %d / FAIL %d" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
