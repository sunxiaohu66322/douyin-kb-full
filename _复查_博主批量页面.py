# -*- coding: utf-8 -*-
"""复查：改完 JS 后页面是否仍正常（真浏览器），并截图留证。"""
import os
import sys
import json
import time
import base64
import importlib.util
import urllib.request
import urllib.parse

spec = importlib.util.spec_from_file_location(
    "blog", r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\博主批量.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

OUT = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\_面板截图-博主批量-9123.png"


def main():
    import websocket
    port = B._pick_port()
    req = urllib.request.Request(
        "http://127.0.0.1:%d/json/new?%s" % (port, urllib.parse.quote("http://127.0.0.1:9123/douyin", safe="")),
        method="PUT")
    t = json.loads(urllib.request.urlopen(req, timeout=10).read())
    ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=60, suppress_origin=True)
    cdp = B._CDP(ws)
    time.sleep(4)
    js = lambda e, to=30: cdp.eval_js(e, to)

    err = js("(window.__err||'')")
    js("go('blog')")
    time.sleep(2.5)
    v = js("(function(){var q=document.getElementById('bg-batches');"
           "var p=document.getElementById('bg-pending');"
           "return JSON.stringify({batches:(q?q.innerText:'').replace(/\\n+/g,' | ').slice(0,300),"
           "pend:(p?p.innerText:'').replace(/\\n+/g,' | ').slice(0,200),"
           "run:(document.getElementById('bg-run')||{}).innerText||''});})()")
    print("[页面]", v, flush=True)

    # 截图（用 Page.captureScreenshot，免去外部工具）
    cdp._call("Page.enable", {})
    r = cdp._call("Page.captureScreenshot", {"format": "png"}, timeout=40)
    data = (r or {}).get("data")
    if data:
        with open(OUT, "wb") as f:
            f.write(base64.b64decode(data))
        print("[截图]", OUT, os.path.getsize(OUT), "bytes", flush=True)
    else:
        print("[截图] 失败", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
