# -*- coding: utf-8 -*-
"""验收：分享短链 / 整段分享文案 → 博主批量清单是否真的渲染出来（真浏览器）。

2026-10-22 主人报障：贴 https://v.douyin.com/GFDW6QQr3FQ/ 后点「抓取清单」，
底下没有出现一条条视频。根因两个：① 分享文案被整段当 URL；② v.douyin.com
跨域，浏览器内 fetch = ERR:Failed to fetch。修完后必须用真浏览器验一遍。
"""
import json
import sys
import time

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9123"
ok = 0
fail = 0


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("OK   %-34s %s" % (name, extra))
    else:
        fail += 1
        print("FAIL %-34s %s" % (name, extra))


with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    errs, perr = [], []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: perr.append(str(e)))

    pg.goto(BASE + "/douyin", wait_until="domcontentloaded")
    pg.wait_for_timeout(1200)

    # 切到「博主批量」页签
    pg.click("text=博主批量")
    pg.wait_for_timeout(2600)

    vis = pg.evaluate("!!document.querySelector('#p-blog') && "
                      "getComputedStyle(document.querySelector('#p-blog')).display!=='none'")
    chk("博主批量页签可见", bool(vis))

    box = pg.evaluate("""() => {
      const p = document.querySelector('#bg-pending');
      if (!p) return null;
      const rows = p.querySelectorAll('input[type=checkbox]').length;
      const cards = p.querySelectorAll('.card').length;
      const txt = p.innerText || '';
      return {rows, cards, txt: txt.slice(0, 600), html: p.innerHTML.length};
    }""")
    chk("清单区有卡片", bool(box and box["cards"] >= 1), "cards=%s" % (box and box["cards"]))
    chk("勾选框=30 行", bool(box and box["rows"] == 30), "rows=%s" % (box and box["rows"]))
    chk("显示博主昵称", bool(box and "小狸说漫" in box["txt"]))
    chk("置顶标记在", bool(box and "置顶" in box["txt"]))
    chk("有视频标题", bool(box and "绍宋" in box["txt"]))
    chk("有 ② 开始处理 按钮", pg.evaluate(
        "(document.querySelector('#bg-pending')||{innerText:''}).innerText.includes('开始处理')"))

    # 截图（清单区）
    try:
        pg.locator("#bg-pending").screenshot(path="_面板截图-短链清单-9123.png")
        print("     截图 -> _面板截图-短链清单-9123.png")
    except Exception as e:
        print("     截图失败：%s" % e)

    chk("控制台无 error", len(errs) == 0, str(errs[:2]))
    chk("无未捕获异常", len(perr) == 0, str(perr[:2]))

    # 失败态：贴一条坏短链，必须在清单区显示红色失败卡（不能悄悄消失）
    print("\n--- 失败态验证（坏短链）---")
    r = pg.evaluate("""async () => {
      const r = await fetch('/api/douyin/blog/preview', {method:'POST',
        headers:{'Content-Type':'application/json'},
        body: JSON.stringify({link:'https://v.douyin.com/ThisIsNotARealCode9/', limit:20})});
      return await r.json();
    }""")
    bid = r.get("bid")
    for _ in range(12):
        pg.wait_for_timeout(1200)
        st = pg.evaluate("""async () => (await (await fetch('/api/douyin/blog/state')).json())""")
        bb = [x for x in st.get("batches", []) if x.get("bid") == bid]
        if bb and bb[0].get("state") in ("failed", "preview"):
            break
    pg.wait_for_timeout(3500)
    txt = pg.evaluate("(document.querySelector('#bg-pending')||{innerText:''}).innerText")
    chk("坏链接显示失败卡", "抓取失败" in txt, ("bid=%s" % bid))
    chk("失败原因可见", ("没跳到博主主页" in txt) or ("认不出" in txt) or ("连不上浏览器" in txt),
        [l for l in txt.split("\n") if "http" not in l][:2])
    # 清理这条失败批次（不留垃圾在主人界面）
    try:
        pg.evaluate("""async (bid) => { await fetch('/api/douyin/blog/drop', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({bid})}); }""", bid)
        print("     已删掉这条失败批次")
    except Exception:
        pass
    pg.wait_for_timeout(1200)
    txt2 = pg.evaluate("(document.querySelector('#bg-pending')||{innerText:''}).innerText")
    chk("删掉后失败卡消失", "抓取失败" not in txt2)
    chk("成功清单仍在", "小狸说漫" in txt2)

    b.close()

print("\n合计: OK %d / FAIL %d" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
