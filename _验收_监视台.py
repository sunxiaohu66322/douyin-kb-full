# -*- coding: utf-8 -*-
"""视频理解监视台 —— 真浏览器验收

看三件事：
  ① 控制台无 JS 错误 / 无未捕获 Promise
  ② 五块卡片真的渲染出数（不是"读取中…"）
  ③ 显卡 / 驻留 / 产物 / 日志 真的取到值
用法: python _验收_监视台.py [base]
"""
import sys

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

errors, pageerrors = [], []

with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    pg = b.new_page(viewport={"width": 1500, "height": 950})
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: pageerrors.append(str(e)))

    print("\n=== 1. 加载 ===")
    r = pg.goto(BASE + "/douyin/vlm", wait_until="networkidle", timeout=60000)
    ok("HTTP 200", r.status == 200, r.status)
    pg.wait_for_timeout(5500)          # 等第一次 load() + loadFolders

    print("\n=== 2. 控制台 ===")
    real = [e for e in errors if not any(
        k in e for k in ("favicon", "ERR_ABORTED", "net::ERR"))]
    ok("无 JS 运行时错误", not real, " | ".join(real[:3]))
    ok("无未捕获 Promise", not pageerrors, " | ".join(pageerrors[:3]))

    print("\n=== 3. 五块卡片渲染出数 ===")
    t = pg.evaluate("""() => ({
        cur:  (document.querySelector('#cur')||{}).textContent || '',
        cursub:(document.querySelector('#cursub')||{}).textContent || '',
        gpu:  (document.querySelector('#gpu')||{}).textContent || '',
        gpusub:(document.querySelector('#gpusub')||{}).textContent || '',
        prog: (document.querySelector('#prog')||{}).textContent || '',
        progsub:(document.querySelector('#progsub')||{}).textContent || '',
        loaded:(document.querySelector('#loaded')||{}).innerText || '',
        dot:  (document.querySelector('#hdot')||{}).textContent || '',
        artdir:(document.querySelector('#artdir')||{}).textContent || '',
    })""")
    ok("连接状态灯=已连接", "已连接" in t["dot"], t["dot"].strip())
    ok("① 在做什么有值", t["cur"].strip() not in ("", "—"), t["cur"].strip()[:30])
    ok("① 副标题有值", len(t["cursub"]) > 3, t["cursub"][:50])
    ok("② 显卡显示 MiB", "MiB" in t["gpu"], t["gpu"].strip()[:30])
    ok("② 显卡副标题(型号/温度)", "°C" in t["gpusub"], t["gpusub"][:52])
    ok("③ 进度显示 x / y", "/" in t["prog"], t["prog"].strip()[:34])
    ok("③ 副标题有还差", "还差" in t["progsub"], t["progsub"][:52])
    ok("④ 驻留区不是读取中", "读取中" not in t["loaded"], t["loaded"].strip()[:40])
    ok("产物目录有路径", "vlm" in t["artdir"] or "\\" in t["artdir"],
       t["artdir"][-40:])

    print("\n=== 4. 表格与日志 ===")
    n = pg.evaluate("""() => ({
        artRows: document.querySelectorAll('#art table tr').length,
        procRows: document.querySelectorAll('#procs table tr').length,
        arts: document.querySelectorAll('#arts .kv').length,
        logLen: ((document.querySelector('#log')||{}).textContent||'').length,
        fopt: (document.querySelector('#m-folder')||{}).options.length,
        mopt: (document.querySelector('#m-model')||{}).options.length,
    })""")
    ok("产物表有行", n["artRows"] > 1, "%d 行" % n["artRows"])
    ok("产物目录列出", n["arts"] >= 1, "%d 条" % n["arts"])
    ok("日志有内容", n["logLen"] > 100, "%d 字符" % n["logLen"])
    ok("收藏夹下拉已填", n["fopt"] > 1, "%d 项" % n["fopt"])
    ok("模型下拉已填", n["mopt"] >= 1, "%d 项" % n["mopt"])

    print("\n=== 5. 交互：切日志 / 开产物 ===")
    try:
        pg.locator("#lg-job").click(timeout=4000)
        pg.wait_for_timeout(900)
        ok("切到任务日志不报错", True)
        pg.locator("#lg-guard").click(timeout=4000)
        pg.wait_for_timeout(900)
    except Exception as e:
        ok("切日志", False, str(e)[:60])
    try:
        f = pg.locator("#art .file").first
        if f.count():
            f.click(timeout=4000)
            pg.wait_for_timeout(1500)
            vb = pg.evaluate("()=>((document.querySelector('#vbody')||{}).textContent||'').length")
            ok("产物查看器打开且有内容", vb > 50, "%d 字符" % vb)
            pg.keyboard.press("Escape")
        else:
            ok("产物查看器", False, "没有可点的文件")
    except Exception as e:
        ok("产物查看器", False, str(e)[:60])

    print("\n=== 6. 主面板按钮还在 ===")
    pg.goto(BASE + "/douyin", wait_until="networkidle", timeout=60000)
    pg.wait_for_timeout(3500)
    has = pg.evaluate("""() => ({
        mon: !!document.querySelector('button[onclick="vlmOpen()"]'),
        fast: !!document.querySelector('#fl-vlmbtn'),
        scan: !!document.querySelector('#fl-scanbtn'),
    })""")
    ok("主面板有「打开监视台」", has["mon"])
    ok("主面板有「快速跑 5 条」", has["fast"])
    ok("主面板有「校正状态」", has["scan"])
    real2 = [e for e in errors if not any(
        k in e for k in ("favicon", "ERR_ABORTED", "net::ERR"))]
    ok("主面板无 JS 错误", not real2, " | ".join(real2[:2]))

    try:
        pg.goto(BASE + "/douyin/vlm", wait_until="networkidle", timeout=45000)
        pg.wait_for_timeout(4000)
        pg.screenshot(path=r"G:\Users\Administrator\Documents\deepseek-harness"
                           r"\default-workspace\重建车间\_监视台截图.png",
                      full_page=False)
        print("\n   截图: _监视台截图.png")
    except Exception:
        pass
    b.close()

print("\n================  %d 通过 / %d 失败  ================" % (PASS, FAIL))
if BAD:
    print("未过项: " + ", ".join(BAD))
sys.exit(0 if FAIL == 0 else 1)
