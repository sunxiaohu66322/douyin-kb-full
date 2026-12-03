# -*- coding: utf-8 -*-
"""测下载循环的两件事：① 瞬时故障会补一次；② 每条都留「收尾事件」。

隔离方式：台账/结果/日志全部指到临时目录，pick_rows 用假清单，
D.pipeline 第一次抛「积极拒绝」(10061)、第二次成功。真库、真台账一律不碰。
"""
import os
import sys
import json
import tempfile
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "_dl_test", os.path.join(HERE, "抖音挂机下载.py"))
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

tmp = tempfile.mkdtemp(prefix="dlretry_")
M.LEDGER = os.path.join(tmp, "led.json")
M.RESULT = os.path.join(tmp, "res.json")
M.LOG_DIR = os.path.join(tmp, "log")
M.pick_rows = lambda *a, **k: ([{"video_id": "111", "title": "测试条",
                                 "page_index": 0, "found_at": ""}], 1, 0)
M.out_dir = lambda: tmp

vp = os.path.join(tmp, "x.mp4")
open(vp, "wb").write(b"\0" * 2048)
sp = os.path.join(tmp, "x.srt")
with open(sp, "w", encoding="utf-8") as f:
    f.write("1\n00:00:01,000 --> 00:00:02,000\nhi\n")

calls = []


def fake_pipe(url):
    calls.append(url)
    if len(calls) == 1:
        raise ConnectionRefusedError(
            "[WinError 10061] 由于目标计算机积极拒绝，无法连接。")
    return {"success": True, "video_path": vp, "subtitle_path": sp,
            "desc": "测试条", "aweme_id": "111"}


M.D.pipeline = fake_pipe
sys.argv = ["x", "--folder", "ai", "--limit", "1", "--no-kb"]
rc = M.main()

res = json.load(open(M.RESULT, encoding="utf-8"))
it = res["items"][0]
print("== 结论：rc=%s ｜ pipeline 调用 %d 次 ｜ state=%s ｜ attempts=%s ｜ done=%s/target=%s"
      % (rc, len(calls), it.get("state"), it.get("attempts"),
         res.get("done"), res.get("target")))
logs = []
d = M.LOG_DIR
if os.path.isdir(d):
    for n in sorted(os.listdir(d)):
        for ln in open(os.path.join(d, n), encoding="utf-8"):
            o = json.loads(ln)
            logs.append(o)
print("== 事件 %d 条：" % len(logs))
for o in logs:
    print("   %-22s %s" % (o["kind"], o["msg"][:50]))
