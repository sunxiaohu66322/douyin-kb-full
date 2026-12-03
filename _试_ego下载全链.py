# -*- coding: utf-8 -*-
"""临时：走 _try_ego_path 完整跑一条（取直链 → 下载 → 字幕）。"""
import importlib.util as ilu
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

sp = ilu.spec_from_file_location("dl", os.path.join(HERE, "抖音挂机下载.py"))
D = ilu.module_from_spec(sp)
sp.loader.exec_module(D)

AID = sys.argv[1] if len(sys.argv) > 1 else "7699085787450658091"
URL = "https://www.douyin.com/video/" + AID

print("=== 走 _try_ego_path：%s ===" % AID)
print("  _EGO_FIRST =", D._EGO_FIRST)
t0 = time.time()
r = D._try_ego_path(URL, no_stt=True)
dt = time.time() - t0

print("\n===== 结果（耗时 %.1f 秒）=====" % dt)
if r is None:
    print("  ★返回 None —— 意思是 ego 这条路没走通，调用方会退回原 pipeline")
else:
    for k in ("success", "video_path", "subtitle_path", "desc", "aweme_id",
              "error", "error_stage", "_via"):
        v = r.get(k)
        if k == "desc" and v:
            v = str(v)[:60]
        print("  %-14s = %s" % (k, v))
    vp = r.get("video_path") or ""
    if vp and os.path.exists(vp):
        print("  ★文件存在: %s  %.2f MB" % (vp, os.path.getsize(vp) / 1048576.0))
    elif vp:
        print("  ★文件不存在: %s" % vp)

print("\n=== 熔断判据自检（这两条以前会误判成环境坏了）===")
for msg in (
    "BrowserContext.new_page: Protocol error (Target.createTarget): Not supported",
    "接管 Tabbit(9222) 失败，已拒绝另开 Chrome",
    "STT 服务连接超时 8000ms",
    "获取视频详情失败（API+浏览器均失败，可能需要重新登录）",
):
    print("  infra=%-5s deadEnd=%-5s  %s"
          % (D._is_infra(msg), D._is_dead_end(msg), msg[:62]))
