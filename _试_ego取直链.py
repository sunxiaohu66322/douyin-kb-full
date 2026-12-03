# -*- coding: utf-8 -*-
"""临时：取一条未下载的真实视频 + 实测 ego 取直链。"""
import importlib.util as ilu
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

sp = ilu.spec_from_file_location("ledger", os.path.join(HERE, "流水线台账.py"))
M = ilu.module_from_spec(sp)
sp.loader.exec_module(M)
c = M.connect()
rows = c.execute(
    "SELECT aweme_id, title, folder_name FROM videos "
    "WHERE COALESCE(download_status,0)=0 AND aweme_id IS NOT NULL "
    "AND aweme_id!='' ORDER BY rowid DESC LIMIT 5").fetchall()
c.close()

if not rows:
    print("库里没有未下载的视频")
    raise SystemExit(0)

print("=== 挑出的候选 ===")
for r in rows:
    print("  %s | %s | %s" % (r["aweme_id"], r["folder_name"] or "", (r["title"] or "")[:38]))

aid = rows[0]["aweme_id"]
print("\n=== 实测 ego 取直链：%s ===" % aid)

import ego_取播放 as E

print("  available:", E.available())
t0 = __import__("time").time()
res = E.get_play_url(aid)
dt = __import__("time").time() - t0
print("  耗时 %.1f 秒" % dt)
print("  ok       = %s" % res.get("ok"))
print("  hasVideo = %s" % res.get("hasVideo"))
print("  waited   = %s ms" % res.get("waited_ms"))
print("  srcLen   = %s" % len(res.get("src") or ""))
print("  err      = %s" % (res.get("err") or res.get("error") or ""))
src = res.get("src") or ""
if src:
    print("  srcHead  = %s" % src[:130])
