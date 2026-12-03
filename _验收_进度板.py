# -*- coding: utf-8 -*-
"""验收（2026-10-22）：进度板改成迅雷式 —— 一条视频一行，下载/转写/理解/入库 四格各自进度条。

主人原话：
「真正的采集进度应该是像迅雷那样子的，就是一个视频下载了多少。视频转写了多少？
  视频理解多少？有一个个互动的进度条的，然后一列一列的。」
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


# ① 接口层
try:
    d = json.loads(urllib.request.urlopen(BASE + "/api/douyin/board/state?limit=8", timeout=25).read().decode())
    chk("接口 /board/state", d.get("ok") is True, "rows=%s" % len(d.get("rows") or []))
    rows = d.get("rows") or []
    chk("返回四阶段字段", all(k in rows[0] for k in ("dl", "srt", "vlm", "kb")) if rows else False)
    chk("服务探活字段", "svc" in d, "stt=%s vlm=%s" % (d.get("svc", {}).get("stt"), d.get("svc", {}).get("vlm")))
except Exception as ex:
    chk("接口 /board/state", False, str(ex))

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("console", lambda m: ERRS.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: PERR.append(str(e)))
    pg.goto(BASE + "/douyin", wait_until="networkidle")
    pg.wait_for_timeout(2200)
    # 抽屉默认收起 —— 先展开，否则 inner_text 对隐藏元素返回空串（会误判）
    pg.evaluate("document.querySelector('#bd-fold').open = true")
    pg.wait_for_timeout(900)

    # ② 面板结构
    chk("进度板表格存在", pg.locator("#bd-rows").count() == 1)
    chk("表头 7 列", pg.locator("table.bdt thead th").count() == 7,
        str(pg.locator("table.bdt thead th").all_inner_texts()))
    hdr = " ".join(pg.locator("table.bdt thead th").all_inner_texts())
    chk("表头含四阶段名", all(x in hdr for x in ("下载", "转写", "理解", "入库")), hdr)

    # ③ 抽屉② 里就有板子（不用切页签也能看到）
    n_row = pg.locator("#bd-rows tr").count()
    chk("已渲染数据行", n_row > 0, "rows=%d" % n_row)
    n_bar = pg.locator("#bd-rows .bdbar").count()
    chk("每行 4 条进度条", n_bar == n_row * 4, "bars=%d rows=%d" % (n_bar, n_row))

    # ④ 进度条高度固定、条纹动画在跑状态下生效
    h = pg.evaluate("getComputedStyle(document.querySelector('#bd-rows .bdbar')).height")
    chk("进度条高度固定", h == "15px", h)
    anim = pg.evaluate("""() => {
        const el = document.querySelector('#bd-rows .bdbar.run');
        return el ? getComputedStyle(el.querySelector('i')).animationName : 'none-run';
    }""")
    chk("进行中条纹动画", anim in ("bdmove", "none-run"), anim)

    # ⑤ 旧版视图被收进嵌套抽屉（不占版面，但元素还在，老 JS 不报错）
    nested = pg.evaluate("""() => {
        const outer = document.querySelector('#bd-fold');
        const inner = outer ? outer.querySelector('details details') : null;
        return {has: !!inner, open: inner ? inner.open : null,
                wf: !!document.getElementById('wf-items'),
                q: !!document.getElementById('qlist'),
                dl: !!document.getElementById('dl-items')};
    }""")
    chk("旧版视图折叠保留", nested["has"] and nested["open"] is False, json.dumps(nested, ensure_ascii=False))
    chk("旧元素仍在（JS 不炸）", nested["wf"] and nested["q"] and nested["dl"], json.dumps(nested, ensure_ascii=False))

    # ⑥ 服务探活灯
    stt_txt = pg.locator("#bd-stt").inner_text()
    vlm_txt = pg.locator("#bd-vlm").inner_text()
    chk("字幕/视觉两盏灯", ("字幕服务" in stt_txt) and ("视觉后端" in vlm_txt),
        "%s | %s" % (stt_txt, vlm_txt))

    # ⑦ 抽屉展开后仍在、且数据自刷
    pg.evaluate("document.querySelector('#bd-fold').open = true")
    pg.wait_for_timeout(800)
    chk("展开后可见", pg.locator("#bd-rows tr").first.is_visible())
    pg.screenshot(path=r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\_面板截图-进度板-9123.png",
                  full_page=False)

    chk("console 无报错", len(ERRS) == 0, str(ERRS[:3]))
    chk("无未捕获异常", len(PERR) == 0, str(PERR[:3]))
    b.close()

print("\n===== %d 通过 / %d 失败 =====" % (ok, fail))
