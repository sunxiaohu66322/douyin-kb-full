# -*- coding: utf-8 -*-
"""验收：抖音取数能否直接接管主人已登录的 Tabbit（不新开浏览器、不用手动登录）。

判据四条：
  1) 探测能认出「哪个端口上的浏览器开着抖音页面」
  2) 接管后当前页确实是 douyin.com
  3) 能读到登录票据（sessionid / sessionid_ss 至少一个非空）
  4) 调用 close_browser() 之后，主人的 Tabbit **仍然活着**（这是硬红线）
"""
import os
import sys
import json
import subprocess

DL = r"D:\SimonApp\douyin-downloader"
sys.path.insert(0, DL)

PASS, FAIL = [], []


def ok(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (("  -> " + str(detail)) if detail else ""))


def tabbit_alive():
    """Tabbit 主进程是否还活着 + 9222 是否还在听（用系统事实判断，不问浏览器）"""
    ps = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "(Get-Process -Name Tabbit -ErrorAction SilentlyContinue | Measure-Object).Count"],
        capture_output=True, text=True, timeout=30)
    n = (ps.stdout or "0").strip()
    listen = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "if(Get-NetTCPConnection -LocalPort 9222 -State Listen -ErrorAction SilentlyContinue){'1'}else{'0'}"],
        capture_output=True, text=True, timeout=30)
    return int(n or 0), (listen.stdout or "0").strip() == "1"


print("=" * 64)
print("验收：接管主人已登录的 Tabbit")
print("=" * 64)

n0, l0 = tabbit_alive()
print(f"\n[前置] Tabbit 进程 {n0} 个 · 9222 监听={l0}")
ok("前置：Tabbit 在跑", n0 > 0, f"{n0} 个进程")
ok("前置：9222 在监听", l0)

# ---- 1. 探测 ----
import douyin_pw_api as A

print("\n[1] 探测候选端口")
cands = A._cdp_ports_preferred()
print(f"  候选：{cands}")
found = None
for p in cands:
    alive, hasdy, br = A._probe_cdp(p)
    print(f"  {p}: alive={alive} 抖音页={hasdy} browser={br or '-'}")
    if alive and hasdy:
        found = p
        break
ok("探到『开着抖音页面』的端口", found is not None, f"port={found}")

# ---- 2. 接管 ----
print("\n[2] 接管")
page = None
try:
    page = A.ensure_browser()
    url = (page.url or "") if page else ""
    print(f"  当前页：{url[:100]}")
    ok("接管成功并拿到页面", page is not None)
    ok("当前页是抖音", "douyin.com" in url, url[:60])
except Exception as e:
    ok("接管成功并拿到页面", False, repr(e))
    print("\n接管失败，后续跳过。")
    print(f"\n结果：PASS {len(PASS)} / FAIL {len(FAIL)}")
    sys.exit(1)

# ---- 3. 登录票据 ----
print("\n[3] 登录态（读 cookie 罐，不打印明文）")
try:
    cookies = page.context.cookies()
    names = {c.get("name") for c in cookies}
    sid = [n for n in ("sessionid", "sessionid_ss", "sid_tt") if n in names]
    print(f"  cookie 共 {len(cookies)} 个；登录票据命中：{sid or '无'}")
    if "sessionid" in names:
        v = next(c["value"] for c in cookies if c["name"] == "sessionid")
        print(f"  sessionid 长度={len(v)}（不打印内容）")
    ok("读登录票据 sessionid", bool(sid), f"{len(cookies)} cookies, {sid}")
    # 顺带看 cookie 是否覆盖 douyin 域
    dy = [c for c in cookies if "douyin" in (c.get("domain") or "")]
    ok("cookie 覆盖 douyin 域", len(dy) > 0, f"{len(dy)} 条")
except Exception as e:
    ok("读登录票据 sessionid", False, repr(e))

# ---- 4. 红线：关掉后主人浏览器必须还活着 ----
print("\n[4] 红线：close_browser() 不许关掉主人的浏览器")
try:
    A.close_browser()
    print("  close_browser() 已执行")
except Exception as e:
    print(f"  close_browser() 异常（不影响判定）：{e}")

n1, l1 = tabbit_alive()
print(f"  之后：Tabbit 进程 {n1} 个 · 9222 监听={l1}")
ok("Tabbit 进程数没变少", n1 >= n0 and n1 > 0, f"{n0} -> {n1}")
ok("9222 仍在监听（浏览器没被关）", l1)

print("\n" + "=" * 64)
print(f"结果：PASS {len(PASS)} / FAIL {len(FAIL)}")
if FAIL:
    print("失败项：")
    for f in FAIL:
        print("  - " + f)
print("=" * 64)
sys.exit(0 if not FAIL else 2)
