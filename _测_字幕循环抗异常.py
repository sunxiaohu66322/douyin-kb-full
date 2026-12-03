# -*- coding: utf-8 -*-
"""测「补字幕循环里单条抛异常，后面还跑不跑」。

做法：把 抖音下载驱动.py 当模块加载，替换掉 D 的四个函数（不碰真 STT、不碰真库），
给 3 个空 mp4 组清单，跑 --srt-list 分支。第 2 条故意 raise。
判据：3 条都要被 attempted，且 3 条都要有 RESULT 行（面板靠 RESULT 改状态）。
"""
import os
import sys
import json
import tempfile
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "_drv_test", os.path.join(HERE, "抖音下载驱动.py"))
MOD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MOD)
D = MOD.D

MOD.rescan_ledger = lambda why="": None      # 不碰真台账库

tmp = tempfile.mkdtemp(prefix="srtloop_")
files = []
for i in range(1, 4):
    p = os.path.join(tmp, "v%d.mp4" % i)
    with open(p, "wb") as f:
        f.write(b"\x00" * 1024)
    files.append(p)
lst = os.path.join(tmp, "list.json")
with open(lst, "w", encoding="utf-8") as f:
    json.dump({"videos": files}, f)

attempted = []
counter = {"result": 0}


HARD = os.environ.get("HARD") == "1"   # HARD=1：第 2 条是「重试也没用」的硬失败


def fake_stt(fp):
    attempted.append(fp)
    if HARD and fp.endswith("v2.mp4"):
        raise RuntimeError("音频解码失败：文件损坏")
    if not HARD and len(attempted) == 2:
        raise RuntimeError("模拟：STT(9977) 连接被重置")
    return {"code": 0, "data": [{"text": "ok"}]}


class Tee:
    def __init__(self, raw):
        self._raw = raw

    def write(self, s):
        if "  RESULT " in s:
            counter["result"] += 1
        try:
            return self._raw.write(s)
        except Exception:
            return len(s)

    def flush(self):
        try:
            return self._raw.flush()
        except Exception:
            return None

    def __getattr__(self, n):
        return getattr(self._raw, n)


D.find_existing_subtitle = lambda fp: None
D.content_duplicate_video = lambda fp: False
D.check_stt_available = lambda: True
D.stt_transcribe_file = fake_stt
D.save_subtitle = lambda data, fp, fmt=None: fp[:-4] + ".srt"

sys.stdout = Tee(sys.stdout)
sys.argv = ["x", "--srt-list", lst]
try:
    rc = MOD.main()
except BaseException as ex:
    rc = "主循环被异常打断: %r" % (ex,)
print("== 结论：rc=%s ｜ 被尝试条数 %d/3 ｜ RESULT 行 %d ｜ 硬失败？ %s"
      % (rc, len(attempted), counter["result"],
         "是（循环被打断）" if not isinstance(rc, int) else "否（循环跑完）"))
