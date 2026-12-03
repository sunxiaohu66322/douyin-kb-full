# -*- coding: utf-8 -*-
"""像素级取证：表头带（滚动 220px 后、行已在其下方）里有没有行文字透上来。
做法：取截图最上方 29px 的表头带，比较「现在是实色」与「临时改回半透明」两种状态的像素差。
"""
import io
import subprocess
import sys

from PIL import Image
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9123"


def strip(png_bytes):
    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    w, h = im.size
    band = im.crop((0, 0, w, 29))            # 表头带
    px = list(band.getdata())
    dark = sum(1 for p in px if sum(p) / 3 < 150)   # 明显深色像素（文字）
    mn = min(sum(p) / 3 for p in px)
    return {"w": w, "h": h, "dark": dark, "min": round(mn, 1), "n": len(px)}


with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    pg.goto(BASE + "/douyin", wait_until="domcontentloaded")
    pg.wait_for_timeout(1500)
    pg.evaluate("()=>go('blog')")
    pg.wait_for_timeout(2200)
    st = pg.evaluate("""async()=>await(await fetch('/api/douyin/blog/state')).json()""")
    bl = [x for x in (st.get("batches") or []) if x.get("state") == "preview"]
    if bl:
        pg.evaluate("(b)=>bgTabGo(b)", bl[0]["bid"])
        pg.wait_for_timeout(800)
    pg.evaluate("()=>{const w=document.querySelector('.bgtabwrap'); w.scrollTop=220;}")
    pg.wait_for_timeout(400)

    el = pg.query_selector(".bgtabwrap")
    now = el.screenshot()

    # 临时把表头改回原来的半透明（--fg-soft），证明「透明就会叠字」
    pg.evaluate(
        """()=>{
          const th=document.querySelector('.bgtab thead th');
          th.style.background='color-mix(in oklch, var(--fg) 6%, transparent)';
        }"""
    )
    pg.wait_for_timeout(300)
    old = el.screenshot()

    a, c = strip(now), strip(old)
    print("实色表头 :", a)
    print("半透明  :", c)
    print("深色像素差 = %d （半透明更多说明行字透上来了）" % (c["dark"] - a["dark"]))
    b.close()
