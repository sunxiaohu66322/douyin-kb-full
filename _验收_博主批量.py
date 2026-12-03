# -*- coding: utf-8 -*-
"""真浏览器验收：9123 抖音工位 + 博主批量（2026-10-22）。

用 Tabbit(CDP) 真的打开 http://127.0.0.1:9123/douyin，点页签、抓清单、勾选、
提交开始处理，逐项断言。不是"看代码觉得对"。
"""
import os
import sys
import json
import time
import importlib.util
import urllib.request

spec = importlib.util.spec_from_file_location(
    "blog", r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\博主批量.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

SEC_LINK = "https://www.douyin.com/user/MS4wLjABAAAArsovm8c_cQkGLZ9KFkxFzECmNKtj6E74R4sfSZT0favP6BWAHM403zAz2xOzQGBV"
OK, FAIL = [], []


def chk(name, cond, note=""):
    (OK if cond else FAIL).append(name)
    print(("OK   " if cond else "FAIL ") + name + (("  → " + str(note)) if note else ""), flush=True)


def new_tab(port, url):
    req = urllib.request.Request(
        "http://127.0.0.1:%d/json/new?%s" % (port, urllib.parse.quote(url, safe="")),
        method="PUT")
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def main():
    import urllib.parse
    port = B._pick_port()
    print("[CDP] 端口", port, flush=True)
    t = new_tab(port, "http://127.0.0.1:9123/douyin")
    import websocket
    ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=60, suppress_origin=True)
    cdp = B._CDP(ws)
    time.sleep(4)

    def js(expr, timeout=30):
        return cdp.eval_js(expr, timeout)

    # ① 页面与页签
    chk("页面标题/地址是 9123", "9123" in (js("location.href") or ""), js("location.href"))
    tabs = js("Array.from(document.querySelectorAll('.tab')).map(b=>b.textContent.trim()).join('|')")
    print("     页签：", tabs, flush=True)
    chk("页签里有「博主批量」", "博主批量" in (tabs or ""))
    chk("页签里没有残留的豆包入口", "豆包" not in (tabs or ""))

    # ② 切到博客页并确认渲染
    js("go('blog')")
    time.sleep(1)
    v = js("(function(){var p=document.getElementById('p-blog');return JSON.stringify({"
           "disp:getComputedStyle(p).display,cls:p.className,"
           "hasLink:!!document.getElementById('bg-link'),"
           "hasBtn:!!document.getElementById('bg-fetch'),"
           "opts:Array.from(document.querySelectorAll('#bg-limit option')).map(o=>o.value).join(',')})})()")
    print("     p-blog:", v, flush=True)
    d = json.loads(v or "{}")
    chk("博主批量面板已显示", d.get("cls", "").find("on") >= 0 and d.get("disp") != "none", v)
    chk("输入框 / 抓取按钮 / 条数下拉齐", d.get("hasLink") and d.get("hasBtn") and "30" in (d.get("opts") or ""),
        d.get("opts"))

    # ③ 真抓一次清单（限 20，少抓点）
    js("document.getElementById('bg-link').value=%s; document.getElementById('bg-limit').value='20';"
       "document.getElementById('bg-fetch').click();" % json.dumps(SEC_LINK))
    pend = ""
    for i in range(30):
        time.sleep(1)
        pend = js("(document.getElementById('bg-pending')||{}).innerHTML||''") or ""
        if "待确认" in pend or "抓取失败" in (js("(document.getElementById('bg-hint')||{}).textContent") or ""):
            break
    chk("清单已抓到并渲染出「待确认」卡", "待确认" in pend, pend[:120])
    n_box = js("document.querySelectorAll('#bg-pending input[type=checkbox]').length") or 0
    chk("清单里每行一个勾选框", int(n_box) >= 15, "勾选框 %s 个" % n_box)
    chk("置顶标记出现在清单里", "置顶" in pend)
    chk("有「② 开始处理」按钮", "② 开始处理" in pend)

    # ④ 只勾一条再提交（别真去下 20 个）
    bid = (js("(BG_STATE.batches||[]).filter(b=>b.state==='preview')[0].bid") or "").strip()
    print("     当前批次：", bid, flush=True)
    chk("拿到批次 id", bool(bid), bid)
    js("bgPickAll(%s,0)" % json.dumps(bid))
    time.sleep(1.2)
    aid = js("(function(){var b=(BG_STATE.batches||[]).filter(x=>x.bid===%s)[0]||{};"
             "var it=(b.items||[]).filter(i=>!i.top)[0]||(b.items||[])[0]||{};"
             "if(!it.aid) return ''; bgPick(%s, it.aid, true); return it.aid;})()"
             % (json.dumps(bid), json.dumps(bid)))
    print("     勾中：", aid, flush=True)
    time.sleep(1.2)
    picked = js("((BG_STATE.batches||[]).filter(x=>x.bid===%s)[0]||{}).picked" % json.dumps(bid))
    chk("全不勾之后能重新勾中一条", str(picked) == "1", "picked=%s" % picked)

    js("document.getElementById('bg-go-%s').click()" % bid)
    time.sleep(3)
    st = json.loads(urllib.request.urlopen(
        "http://127.0.0.1:9123/api/douyin/quick/state", timeout=20).read())
    blogt = [t for t in (st.get("tasks") or []) if t.get("blog") == bid]
    chk("任务已进快速处理队列且带 blog 标签", len(blogt) == 1, "带标签任务 %d 条" % len(blogt))
    if blogt:
        print("     任务：%s state=%s url=%s" % (blogt[0]["id"], blogt[0]["state"], blogt[0]["raw"]), flush=True)

    # ⑤ 快速处理页不该再显示这批（两份视图，不混排）
    js("go('quick')")
    time.sleep(3.5)
    qk = js("(document.getElementById('qk-tasks')||{}).innerHTML||''") or ""
    chk("快速处理页把这批标成「来自博主批量」而不是混排", "博主批量" in qk, qk[:100])

    # ⑥ 9123 与 9100 的分工
    def http(url, method="GET"):
        req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
        try:
            r = urllib.request.urlopen(req, timeout=8)
            return r.status, r.read()[:200]
        except urllib.error.HTTPError as e:
            return e.code, e.read()[:200]
        except Exception as e:
            return 0, str(e).encode()

    code, body = http("http://127.0.0.1:9123/api/douyin/health")
    chk("9123 health 200", code == 200 and b'"ok": true' in body.replace(b'"ok":true', b'"ok": true'), body[:80])

    print("\n合计：OK %d / FAIL %d" % (len(OK), len(FAIL)), flush=True)
    if FAIL:
        print("失败项：" + "、".join(FAIL), flush=True)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
