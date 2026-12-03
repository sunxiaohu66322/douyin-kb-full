# -*- coding: utf-8 -*-
"""截图取证：博主批量表头滚动后仍盖住列表行（不透明）。"""
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9123"
OUT = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\_面板截图-表头不透明-9123.png"

with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    pg.goto(BASE + "/douyin", wait_until="domcontentloaded")
    pg.wait_for_timeout(1500)
    pg.evaluate("()=>go('blog')")
    pg.wait_for_timeout(2500)
    st = pg.evaluate("async()=>await(await fetch('/api/douyin/blog/state')).json()") if False else None
    st = pg.evaluate("""async()=>await(await fetch('/api/douyin/blog/state')).json()""")
    bl = [x for x in (st.get("batches") or []) if x.get("state") == "preview"]
    if bl:
        pg.evaluate("(b)=>bgTabGo(b)", bl[0]["bid"])
        pg.wait_for_timeout(800)
    info = pg.evaluate(
        """()=>{
          const w=document.querySelector('.bgtabwrap');
          if(!w) return {ok:false};
          w.scrollTop = 220;                        // 让行滚到表头底下
          const th=document.querySelector('.bgtab thead th');
          const r=th.getBoundingClientRect();
          return {ok:true, scrollTop:w.scrollTop, bg:getComputedStyle(th).backgroundColor,
                  thTop:Math.round(r.top), thH:Math.round(r.height)};
        }"""
    )
    print(info)
    pg.wait_for_timeout(400)
    el = pg.query_selector(".bgtabwrap")
    if el:
        el.screenshot(path=OUT)
        print("shot ->", OUT)
    b.close()
