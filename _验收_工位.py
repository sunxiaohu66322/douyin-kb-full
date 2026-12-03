# -*- coding: utf-8 -*-
"""采集工位 UI 闭环验收（真浏览器 · Playwright）

三项必验：
  ① 控制台无 JS 运行时错误 / 未捕获 Promise 异常
  ② 表格结构：列宽统一、行高固定、溢出省略、表体内部滚动
  ③ 新功能按钮存在且状态已渲染

用法: python _验收_工位.py [base]
"""
import sys
import json

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:9123"

PASS, FAIL, BAD = 0, 0, []


def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [OK]   %s%s" % (name, " · " + str(extra) if extra else ""))
    else:
        FAIL += 1
        BAD.append(name)
        print("  [FAIL] %s%s" % (name, " · " + str(extra) if extra else ""))


from playwright.sync_api import sync_playwright            # noqa: E402

errors, pageerrors, failed = [], [], []

with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("console", lambda m: errors.append(m.text)
          if m.type == "error" else None)
    pg.on("pageerror", lambda e: pageerrors.append(str(e)))
    pg.on("requestfailed", lambda r: failed.append(r.url))

    print("\n=== 1. 加载页面 ===")
    resp = pg.goto(BASE + "/douyin", wait_until="networkidle", timeout=60000)
    ok("HTTP 200", resp.status == 200, "status=%s" % resp.status)
    pg.wait_for_timeout(4000)

    print("\n=== 2. 控制台（必验项 ①）===")
    real = [e for e in errors if not any(
        k in e for k in ("favicon", "ERR_ABORTED", "net::ERR"))]
    ok("无 JS 运行时错误", not real, " | ".join(real[:3]))
    ok("无未捕获 Promise 异常", not pageerrors, " | ".join(pageerrors[:3]))

    print("\n=== 3. 结构存在性 ===")
    counts = pg.evaluate("""() => ({
        head: document.querySelectorAll('.flhead').length,
        body: document.querySelectorAll('.flbody').length,
        tool: document.querySelectorAll('.fltool').length,
        scan: document.querySelectorAll('#fl-scanbtn').length,
        vlm:  document.querySelectorAll('#fl-vlmbtn').length,
        rows: document.querySelectorAll('.flrow').length,
        tabs: document.querySelectorAll('#fl-tabs button').length,
        bar:  document.querySelectorAll('.flbar').length,
    })""")
    ok("表头唯一", counts["head"] == 1, counts["head"])
    ok("表体唯一", counts["body"] == 1, counts["body"])
    ok("台账工具条", counts["tool"] == 1, counts["tool"])
    ok("校正按钮", counts["scan"] == 1)
    ok("理解按钮", counts["vlm"] == 1)
    ok("有数据行", counts["rows"] > 0, "%d 行" % counts["rows"])
    ok("收藏夹页签", counts["tabs"] > 1, "%d 个" % counts["tabs"])
    ok("进度条存在", counts["bar"] > 0, "%d 条" % counts["bar"])

    print("\n=== 4. 列宽统一 / 行高固定（必验项 ②）===")
    g = pg.evaluate("""() => {
        const h = document.querySelector('.flhead');
        const r = document.querySelector('.flrow');
        if (!h || !r) return null;
        const cs = getComputedStyle(r);
        return {head: getComputedStyle(h).gridTemplateColumns,
                row: getComputedStyle(r).gridTemplateColumns,
                h: cs.height, pad: cs.paddingLeft};
    }""")
    ok("表头与行格线完全一致", g and g["head"] == g["row"], g["head"] if g else "")
    ok("格线 6 列", g and len(g["head"].split()) == 6, g["row"] if g else "")
    ok("行高固定 52px", g and g["h"] == "52px", g["h"] if g else "")

    print("\n=== 5. 标题溢出省略 ===")
    t = pg.evaluate("""() => {
        const e = document.querySelector('.fltitle');
        if (!e) return null;
        const c = getComputedStyle(e);
        return {to: c.textOverflow, ov: c.overflow, nw: c.whiteSpace,
                w: Math.round(e.getBoundingClientRect().width)};
    }""")
    ok("text-overflow ellipsis", t and t["to"] == "ellipsis", t["to"] if t else "")
    ok("overflow hidden", t and t["ov"] == "hidden", t["ov"] if t else "")
    ok("white-space nowrap", t and t["nw"] == "nowrap", t["nw"] if t else "")

    print("\n=== 6. 彩色进度条 ===")
    seg = pg.evaluate("""() => {
        const s = [...document.querySelectorAll('.flbar .seg')];
        const d = s.filter(x => x.classList.contains('done'));
        const done = document.querySelector('.flbar .seg.done');
        return {n: s.length, done: d.length,
                color: done ? getComputedStyle(done).backgroundColor : '',
                h: s[0] ? getComputedStyle(s[0]).height : ''};
    }""")
    ok("每行 4 段", seg["n"] > 0 and seg["n"] % 4 == 0,
       "%d 段 = %d 行" % (seg["n"], seg["n"] // 4))
    ok("已完成段染色", seg["done"] > 0, "%d 段" % seg["done"])
    ok("完成色 = 绿", seg["color"].replace(" ", "") == "rgb(34,197,94)",
       seg["color"])

    print("\n=== 7. 表体内部滚动（必验项 ②）===")
    sc = pg.evaluate("""() => {
        const b = document.querySelector('.flbody');
        const c = getComputedStyle(b);
        return {mh: c.maxHeight, oy: c.overflowY,
                ch: b.clientHeight, sh: b.scrollHeight};
    }""")
    ok("overflow-y auto", sc["oy"] == "auto", sc["oy"])
    ok("有 max-height", sc["mh"].endswith("px"), sc["mh"])
    ok("内容超高→内部滚动", sc["sh"] > sc["ch"],
       "scroll=%d > client=%d" % (sc["sh"], sc["ch"]))

    print("\n=== 8. 勾选框对齐 ===")
    pk = pg.evaluate("""() => {
        const rows = [...document.querySelectorAll('.flrow')].slice(0, 6);
        const xs = rows.map(r => { const b = r.querySelector('.flpick input');
            return b ? Math.round(b.getBoundingClientRect().left) : -1; });
        const ts = rows.map(r => Math.round(r.getBoundingClientRect().top));
        return {xs, deltas: ts.slice(1).map((v, i) => v - ts[i])};
    }""")
    ok("勾选框左边缘一致", len(set(pk["xs"])) == 1, "x=%s" % pk["xs"][0])
    ok("行距等差 52", all(d == 52 for d in pk["deltas"]),
       json.dumps(pk["deltas"]))

    print("\n=== 9. 状态文本已渲染 ===")
    st = pg.evaluate("""() => ({
        stat: (document.querySelector('#fl-stat')||{}).innerText || '',
        vlm:  (document.querySelector('#fl-vlm')||{}).innerText || '',
        scan: (document.querySelector('#fl-scan')||{}).innerText || '',
        db:   (document.querySelector('#fl-db')||{}).innerText || '',
    })""")
    ok("统计条有数字", any(c.isdigit() for c in st["stat"]),
       st["stat"].replace("\n", " ")[:60])
    ok("理解状态已渲染", len(st["vlm"]) > 0, st["vlm"][:60])
    ok("校正时间已渲染", "校正" in st["scan"], st["scan"][:40])
    ok("台账文件名已渲染", ".db" in st["db"], st["db"][:40])

    print("\n=== 10. 交互后复检控制台 ===")
    try:
        pg.locator("#fl-tabs button").nth(1).click(timeout=5000)
        pg.wait_for_timeout(3000)
    except Exception as e:
        print("    (切换按钮点击跳过: %s)" % e)
    real2 = [e for e in errors if not any(
        k in e for k in ("favicon", "ERR_ABORTED", "net::ERR"))]
    ok("切换后仍无 JS 错误", not real2, " | ".join(real2[:2]))
    ok("切换后仍无 Promise 异常", not pageerrors, " | ".join(pageerrors[:2]))

    try:
        pg.screenshot(path=r"G:\Users\Administrator\Documents\deepseek-harness"
                           r"\default-workspace\重建车间\_工位截图.png")
        print("\n   截图: _工位截图.png")
    except Exception:
        pass
    b.close()

print("\n================  %d 通过 / %d 失败  ================" % (PASS, FAIL))
if BAD:
    print("未过项: " + ", ".join(BAD))
if failed:
    print("请求失败: " + " | ".join(failed[:5]))
sys.exit(0 if FAIL == 0 else 1)
