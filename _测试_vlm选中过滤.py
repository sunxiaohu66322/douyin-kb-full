# -*- coding: utf-8 -*-
"""_vlm_start 的 ids（只理解所选）过滤器单元测试。

为什么这样测：真跑一次视频理解要占 GPU、要几分钟，而这里要证明的只是
「勾了 B、C 就只排队 B、C，不会按文件夹顺序抓前 N 条」。
所以把视觉后端与后台启动都换成桩，全程不碰 GPU、不写台账状态。
"""
import importlib.util
import json
import os

ROUTE = (r"G:\Users\Administrator\Documents\deepseek-harness"
         r"\default-workspace\重建车间\抖音面板路由.py")
spec = importlib.util.spec_from_file_location("r_probe", ROUTE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

out = m._read_ini_path()
mp4s = [f for f in os.listdir(out) if f.lower().endswith(".mp4")][:3]
p1 = os.path.join(out, mp4s[0])
p2 = os.path.join(out, mp4s[1])

rows = [
    {"aweme_id": "A", "title": "a", "video_path": p1, "folder_name": "ai", "vlm_status": 0},
    {"aweme_id": "B", "title": "b", "video_path": p1, "folder_name": "ai", "vlm_status": 0},
    {"aweme_id": "C", "title": "c", "video_path": p2, "folder_name": "ai", "vlm_status": 0},
    {"aweme_id": "D", "title": "d", "video_path": p2, "folder_name": "ai", "vlm_status": 0},
]


class LStub:
    def query(self, *a, **k):
        return {"rows": rows}

    def set_status(self, *a, **k):
        pass


class VStub:
    DEFAULT_BACKEND = "stub"

    @staticmethod
    def resolve_backend(b):
        return b

    @staticmethod
    def check(b):
        return ["stub-model"]

    @staticmethod
    def model_ready(b):
        return True

    @staticmethod
    def default_model(b):
        return "stub-model"

    @staticmethod
    def backend_of(b):
        return {"base": "stub"}


m._ledger_mod = lambda: LStub()
m._vision_mod = lambda: VStub
m._vlm_state = lambda: {"job": {}}
started = {}


def fake_run_bg(kind, label, cmd, **kw):
    started["kind"] = kind
    started["total"] = kw.get("total")
    return {"ok": True}


m._run_bg = fake_run_bg

qf = os.path.join(m.HERE, "数据", "视频理解队列.json")
old = None
if os.path.exists(qf):
    with open(qf, "r", encoding="utf-8") as f:
        old = f.read()

try:
    r1 = m._vlm_start(folder="ai", limit=5, ids=["B", "C"])
    with open(qf, "r", encoding="utf-8") as f:
        q1 = json.load(f)
    got1 = sorted(x["aweme_id"] for x in q1)
    print("T1 只勾 B、C        → ok=%s queued=%s 排队=%s 启动总数=%s"
          % (r1.get("ok"), r1.get("queued"), got1, started.get("total")))
    print("   PASS" if got1 == ["B", "C"] and r1.get("queued") == 2 else "   FAIL")

    started.clear()
    r2 = m._vlm_start(folder="ai", limit=2)
    with open(qf, "r", encoding="utf-8") as f:
        q2 = json.load(f)
    got2 = sorted(x["aweme_id"] for x in q2)
    print("T2 不勾（旧行为 limit=2）→ ok=%s queued=%s 排队=%s"
          % (r2.get("ok"), r2.get("queued"), got2))
    print("   PASS" if got2 == ["A", "B"] and r2.get("queued") == 2 else "   FAIL")

    r3 = m._vlm_start(folder="ai", limit=5, ids=["ZZZ"])
    print("T3 勾了一个不存在的 id → ok=%s error=%s"
          % (r3.get("ok"), r3.get("error")))
    print("   PASS" if r3.get("ok") is False else "   FAIL")
finally:
    if old is not None:
        with open(qf, "w", encoding="utf-8") as f:
            f.write(old)
        print("（队列文件已还原）")
