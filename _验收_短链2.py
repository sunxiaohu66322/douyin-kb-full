# -*- coding: utf-8 -*-
"""端到端验收：像主人那样操作 —— 输入框贴短链、点「① 抓取清单」、看清单出不出来。

用主人原话里的形态 https://v.douyin.com/GFDW6QQr3FQ（不带尾部斜杠）。
"""
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:9123"
LINK = "https://v.douyin.com/GFDW6QQr3FQ"      # 主人给的原样（无斜杠）
ok = fail = 0


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("OK   %-36s %s" % (name, extra))
    else:
        fail += 1
        print("FAIL %-36s %s" % (name, extra))


with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    errs, perr = [], []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: perr.append(str(e)))

    pg.goto(BASE + "/douyin", wait_until="domcontentloaded")
    pg.wait_for_timeout(1200)
    pg.click("text=博主批量")
    pg.wait_for_timeout(1500)

    before = pg.evaluate(
        "Array.from(document.querySelectorAll('#bg-pending .card h2')).map(x=>x.innerText)")
    print("     操作前清单区卡片：%s" % before)

    # —— 主人的操作：填地址、点抓取 ——
    pg.fill("#bg-link", LINK)
    pg.click("#bg-fetch")
    print("     已点「① 抓取清单」，等清单…")

    found, bid, txt = False, "", ""
    for i in range(30):
        pg.wait_for_timeout(1000)
        st = pg.evaluate("async()=>await(await fetch('/api/douyin/blog/state')).json()")
        latest = (st.get("batches") or [{}])[0]
        bid = latest.get("bid") or ""
        txt = pg.evaluate("(document.querySelector('#bg-pending')||{innerText:''}).innerText")
        if latest.get("state") == "preview" and latest.get("items"):
            found = True
            print("     %ds 后出清单：bid=%s n=%d" % (i + 1, bid, len(latest["items"])))
            break
        if latest.get("state") == "failed":
            print("     %ds 后失败：%s" % (i + 1, latest.get("err")))
            break
    pg.wait_for_timeout(1200)
    txt = pg.evaluate("(document.querySelector('#bg-pending')||{innerText:''}).innerText")

    chk("点抓取后清单真出现", found, "bid=%s" % bid)
    chk("显示博主昵称", "小狸说漫" in txt)
    chk("置顶标记出现", "置顶" in txt)
    chk("有视频标题", "绍宋" in txt)
    chk("有「② 开始处理」", "开始处理" in txt)
    n = pg.evaluate("""() => {
      const c = document.querySelector('#bg-pending .card');
      return c ? c.querySelectorAll('input[type=checkbox]').length : -1;
    }""")
    chk("该批次勾选框=30", n == 30, "rows=%s" % n)
    chk("控制台无 error", not errs, str(errs[:2]))
    chk("无未捕获异常", not perr, str(perr[:2]))

    try:
        pg.locator("#bg-pending").screenshot(path="_面板截图-短链清单-9123.png")
        print("     截图 -> _面板截图-短链清单-9123.png")
    except Exception as e:
        print("     截图失败：%s" % e)

    # 清掉这条新批次（b4 那条同一博主的清单留着给主人用）
    if bid and bid != "b4":
        pg.evaluate("""async (bid) => { await fetch('/api/douyin/blog/drop', {method:'POST',
          headers:{'Content-Type':'application/json'}, body: JSON.stringify({bid})}); }""", bid)
        print("     已删掉本次验收批次 %s（保留 b4 给主人）" % bid)

    b.close()

print("\n合计: OK %d / FAIL %d" % (ok, fail))
sys.exit(0 if fail == 0 else 1)
