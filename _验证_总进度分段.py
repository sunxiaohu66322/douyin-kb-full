# -*- coding: utf-8 -*-
"""真浏览器验收：总进度卡（按阶段细分 + 可展开 + 按钮齐全）。
只读页面，不点任何"开始"类按钮。"""
import sys, json
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:9123/douyin"
ok = []
bad = []

def chk(name, cond, extra=""):
    (ok if cond else bad).append(name + ((" | " + str(extra)) if extra else ""))

with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 950})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(URL, wait_until="domcontentloaded", timeout=30000)

    # 1) 卡片存在
    chk("总进度卡存在", pg.locator("#pg-card").count() == 1)

    # 2) 等首屏统计完成（最多 30 秒）
    got = False
    for _ in range(30):
        pg.wait_for_timeout(1000)
        txt = pg.eval_on_selector("#pg-sub", "e=>e.textContent") or ""
        if "收藏" in txt:
            got = True
            break
    sub = pg.eval_on_selector("#pg-sub", "e=>e.textContent")
    chk("首屏统计完成", got, sub)

    # 3) 五段齐全
    rows = pg.eval_on_selector_all("#pg-body .row", "els=>els.map(e=>e.innerText.replace(/\\s+/g,' ').trim())")
    names = ["待下载", "待转写", "待理解", "待入库", "已完成"]
    chk("五段齐全", len(rows) == 5, rows)
    for nm in names:
        chk("含「%s」" % nm, any(nm in r for r in rows))

    # 4) 点「近 7 天」→ 轴标签变化
    pg.click("button.pg-w[data-w='7d']")
    pg.wait_for_timeout(4500)
    sub7 = pg.eval_on_selector("#pg-sub", "e=>e.textContent") or ""
    chk("切到近7天后标签变化", "近 7 天" in sub7, sub7)

    # 5) 点「待下载」展开
    pg.click("button.pg-w[data-w='all']")
    pg.wait_for_timeout(4500)
    pg.evaluate("pgOpen('todo_dl')")
    pg.wait_for_timeout(600)
    items = pg.eval_on_selector_all("#pg-list .item", "els=>els.length")
    chk("待下载可展开且有条目", items > 0, "items=%s" % items)

    # 6) 展开行里按钮齐全（待下载段应至少每行有「原视频」）
    btns = pg.eval_on_selector_all("#pg-list .item:first-child .btn, #pg-list .item:first-child a.btn",
                                   "els=>els.map(e=>e.innerText.trim())")
    chk("待下载行有按钮", len(btns) >= 1, btns)

    # 7) 换到一段「已有 mp4」的（待转写），按钮应更多（打开文件夹/字幕）
    pg.evaluate("pgOpen('todo_srt')")
    pg.wait_for_timeout(800)
    btns2 = pg.eval_on_selector_all("#pg-list .item:first-child .btn, #pg-list .item:first-child a.btn",
                                    "els=>els.map(e=>e.innerText.trim())")
    chk("待转写行按钮 ≥2", len(btns2) >= 2, btns2)

    # 8) 收起
    pg.evaluate("pgOpen('todo_srt')")
    pg.wait_for_timeout(400)
    chk("可收起", pg.eval_on_selector_all("#pg-list .item", "e=>e.length") == 0)

    # 9) 数字自洽：五段之和 = total
    st = pg.evaluate("PG_DATA ? PG_DATA.stages.reduce((a,s)=>a+s.n,0) : -1")
    tt = pg.evaluate("PG_DATA ? PG_DATA.total : -2")
    chk("五段之和 == 收藏总数", st == tt, "sum=%s total=%s" % (st, tt))

    # 10) 无 JS 报错
    chk("无页面 JS 异常", len(errs) == 0, errs[:3])

    # 11) 原有功能未被破坏
    chk("原有收藏视频卡仍在", pg.locator("#fl-kpi-total").count() == 1)
    chk("原有下载卡仍在", pg.locator("#dl-items").count() == 1)

    pg.screenshot(path=r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\_验收截图-总进度分段.png",
                  full_page=False)
    b.close()

print("PASS:", len(ok))
for x in ok:
    print("  ok  ", x)
if bad:
    print("FAIL:", len(bad))
    for x in bad:
        print("  FAIL", x)
sys.exit(1 if bad else 0)
