# -*- coding: utf-8 -*-
"""隔离测试：_pipeline_to 的超时行为。

不改任何生产文件、不连抖音、不下任何东西。
用假 pipeline 替换 D.pipeline，验证四件事：
  ① 正常完成 → (res, "")
  ② 卡死 → (None, "timeout")，且主线程在 ~timeout 秒内返回
  ③ 抛异常 → 原样抛给调用方
  ④ 超时后卡住的线程是 daemon，不会阻止进程退出
"""
import importlib.util
import os
import sys
import time
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("dl", os.path.join(HERE, "抖音挂机下载.py"))
M = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(M)
except SystemExit:
    pass

PASS = FAIL = 0


def ck(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s %s" % (name, extra), flush=True)
    else:
        FAIL += 1
        print("  [FAIL] %s %s" % (name, extra), flush=True)


class FakeD(object):
    """假的 D 模块：按 mode 决定行为。"""
    mode = "ok"

    @staticmethod
    def pipeline(url, no_stt=False):
        if FakeD.mode == "ok":
            return {"success": True, "video_path": "x.mp4"}
        if FakeD.mode == "block":
            time.sleep(30)          # 模拟卡死
            return {"success": True, "video_path": "late.mp4"}
        if FakeD.mode == "raise":
            raise RuntimeError("模拟内部异常")
        return {}


M.D = FakeD

print("=== 1. 正常完成 ===", flush=True)
FakeD.mode = "ok"
t0 = time.time()
res, to = M._pipeline_to("http://x", False, 5)
el = time.time() - t0
ck("返回非空", res and res.get("success") is True, repr(res))
ck("无超时标记", to == "", "to=%r" % to)
ck("很快返回", el < 2.0, "%.2fs" % el)

print("=== 2. 卡死 → 超时 ===", flush=True)
FakeD.mode = "block"
t0 = time.time()
res, to = M._pipeline_to("http://x", False, 2)
el = time.time() - t0
ck("返回 None", res is None, repr(res))
ck("标记 timeout", to == "timeout", "to=%r" % to)
ck("2 秒左右返回（不永久等）", 1.8 <= el <= 3.5, "%.2fs" % el)

print("=== 3. 内部异常原样抛出 ===", flush=True)
FakeD.mode = "raise"
try:
    M._pipeline_to("http://x", False, 5)
    ck("应抛异常但没抛", False)
except RuntimeError as ex:
    ck("异常正确抛出", "模拟内部异常" in str(ex), str(ex)[:40])

print("=== 4. 卡住的线程是 daemon ===", flush=True)
alive = [t for t in threading.enumerate() if t.name == "dl-item"]
ck("存在 dl-item 线程", len(alive) > 0, "%d 个" % len(alive))
ck("且为 daemon", all(t.daemon for t in alive),
   str([t.daemon for t in alive]))

print("\n=== 5. 主线程不被卡住（连续 3 次超时）===", flush=True)
FakeD.mode = "block"
t0 = time.time()
outs = []
for k in range(3):
    r, tg = M._pipeline_to("http://x", False, 1)
    outs.append(tg)
el = time.time() - t0
ck("三次都是 timeout", outs == ["timeout"] * 3, str(outs))
ck("总耗时约 3 秒（不是 90 秒）", el < 6.0, "%.2fs" % el)

print("\n结果：PASS=%d FAIL=%d" % (PASS, FAIL), flush=True)
sys.exit(0 if FAIL == 0 else 1)
