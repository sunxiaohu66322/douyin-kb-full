# -*- coding: utf-8 -*-
"""探针：/api/embed 为什么 500？读 ollama 服务日志尾巴。"""
import os, subprocess

LOG = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\拆书车间\logs\ollama-server.log"
if os.path.exists(LOG):
    sz = os.path.getsize(LOG)
    print("日志大小: %.1f KB" % (sz / 1024))
    with open(LOG, "r", encoding="utf-8", errors="replace") as f:
        if sz > 200000:
            f.seek(sz - 200000)
        lines = f.read().splitlines()
    tail = [l for l in lines[-400:] if any(
        k in l for k in ("embed", "error", "level=ERROR", "level=WARN"))]
    print("\n=== 相关行（最近 40 条）===")
    for l in tail[-40:]:
        print(" ", l[:220])
else:
    print("日志不存在:", LOG)

# 再试一次 embed，看它报什么
import json, urllib.request, urllib.error
MODEL = "shaw/dmeta-embedding-zh:latest"
req = urllib.request.Request(
    "http://127.0.0.1:11434/api/embed",
    data=json.dumps({"model": MODEL, "input": "测试"}).encode(),
    headers={"Content-Type": "application/json"}, method="POST")
try:
    with urllib.request.urlopen(req, timeout=60) as r:
        print("成功:", r.read()[:200])
except urllib.error.HTTPError as e:
    print("\n=== /api/embed 返回体 ===")
    print(e.read().decode("utf-8", "replace")[:500])
