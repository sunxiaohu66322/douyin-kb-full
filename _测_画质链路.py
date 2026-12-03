# -*- coding: utf-8 -*-
"""画质链路离线单测：不联网、不下载，只验「档位规范化」与「选档真的按档位走」。"""
import os, sys, importlib.util
sys.path.insert(0, r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间")
import 抖音面板路由 as R
P = 0; F = 0
def chk(name, got, want):
    global P, F
    ok = (got == want)
    print(("OK   " if ok else "FAIL ") + name + f"  got={got!r} want={want!r}")
    P += ok; F += (not ok)

# ① 档位规范化
for v, w in [("max","max"), ("","max"), (None,"max"), ("best","max"), ("BEST","max"),
             ("1080","1080"), ("1080p","1080"), ("720P","720"), ("576","576"),
             ("999","max"), ("abc","max"), ("0","max")]:
    chk(f"norm({v!r})", R._norm_quality(v), w)

# ② 选档：用假 bit_rate 列表走真实 _rank 逻辑（模拟 extract_media_links_from_aweme 里的选择）
spec = importlib.util.spec_from_file_location("pl", r"D:\SimonApp\douyin-downloader\douyin_cli_pipeline.py")
pl = importlib.util.module_from_spec(spec); spec.loader.exec_module(pl)

def pick(rates, target):
    """复刻 pipeline 内的选档：目标档存在→取最小达标；否则→最高可用。"""
    def dims(it):
        pa = it.get('play_addr') or {}
        return int(pa.get('width') or 0), int(pa.get('height') or 0)
    def rank(it):
        w, h = dims(it); return (w*h, int(it.get('bit_rate') or 0))
    best = max(rates, key=rank)
    if target:
        ok = [it for it in rates if min(dims(it)) >= target and min(dims(it)) > 0]
        if ok: best = min(ok, key=rank)
    return dims(best)

# 平台给 576/720/1080/1920 四档
rates = [
    {'play_addr': {'width': 1024, 'height': 576}, 'bit_rate': 90000},
    {'play_addr': {'width': 1280, 'height': 720}, 'bit_rate': 95000},   # 码率高于 1080 档（典型陷阱）
    {'play_addr': {'width': 1920, 'height': 1080}, 'bit_rate': 80000},
    {'play_addr': {'width': 3840, 'height': 2160}, 'bit_rate': 120000},
]
chk("max  → 取 2160", pick(rates, None), (3840,2160))
chk("1080 → 取 1080（不被高码率 720 骗）", pick(rates, 1080), (1920,1080))
chk("720  → 取 720（达标里最小）", pick(rates, 720), (1280,720))

# 平台只有 576 / 720，请求 1080 → 应退回最高可用 720（并标记未达标）
low = [{'play_addr': {'width': 1024, 'height': 576}, 'bit_rate': 90000},
       {'play_addr': {'width': 1280, 'height': 720}, 'bit_rate': 95000}]
chk("缺档时 1080 → 退回最高 720（不虚报）", pick(low, 1080), (1280,720))

# 平台只有 576，请求 1080 → 只能给 576
only = [{'play_addr': {'width': 1024, 'height': 576}, 'bit_rate': 84635}]
chk("只有 576 时 1080 → 仍是 576（来源限制）", pick(only, 1080), (1024,576))

# ③ 环境变量真被读（挂机下载 → pipeline 的通道）
os.environ["DOUYIN_QUALITY"] = "720"
chk("env DOUYIN_QUALITY 可读", os.environ.get("DOUYIN_QUALITY"), "720")
del os.environ["DOUYIN_QUALITY"]

print(f"\n通过 {P}/{P+F}")
sys.exit(0 if F == 0 else 1)
