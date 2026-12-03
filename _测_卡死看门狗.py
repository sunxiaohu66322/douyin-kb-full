# -*- coding: utf-8 -*-
"""测卡死看门狗：还活着就绝不误杀；超时且无输出才杀。

用真子进程（不输出、只 sleep），不碰面板、不碰台账。
"""
import os
import sys
import time
import importlib.util
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "_route_test", os.path.join(HERE, "抖音面板路由.py"))
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)

print("IDLE_LIMIT 默认 = %d 分钟（可用 DOUYIN_IDLE_LIMIT 秒改）"
      % int(R.IDLE_LIMIT / 60))

p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(0.5)
ok1 = R._guard_idle(p, time.time(), 60)          # 刚刚有活动 → 不许杀
alive1 = p.poll() is None
ok2 = R._idle_too_long(time.time() - 9999, 60)   # 判据本身
ok3 = R._guard_idle(p, time.time() - 9999, 60)   # 超时 → 杀
try:
    p.wait(timeout=10)
except Exception:
    pass
dead = p.poll() is not None
print("① 有活动时不动手(应 False)=%s ｜ 进程还活着=%s" % (ok1, alive1))
print("② 超时判据(应 True)=%s" % ok2)
print("③ 超时后杀(应 True)=%s ｜ 进程已死=%s ｜ 退出码=%s"
      % (ok3, dead, p.returncode))
print("== 结论：%s" % ("PASS" if (ok1 is False and alive1 and ok2
                                 and ok3 is True and dead) else "FAIL"))
