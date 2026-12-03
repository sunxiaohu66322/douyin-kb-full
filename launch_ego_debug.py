# -*- coding: utf-8 -*-
"""带 CDP 调试口启动 ego lite —— 供抖音采集/自动化连上去用。

为什么需要这个脚本（2026-10-24 实测）：
  用户日常的 ego lite 是开机自启（注册表 Run: EgoAutoLaunch_...）拉起的，
  命令行【不带 --remote-debugging-port】。
  → 22~26 个 ego 进程在跑，但 9220-9340 区间没有任何 CDP 监听
  → 抖音系统探测回报「候选端口上都没有可控制的浏览器」
  → 所以"重启 ego"并不解决问题：普通重启仍然不带调试参数

这个脚本做的事：
  ① 检查是否已有 ego 在跑（有就先关掉 —— 必须，否则新启动只会激活旧窗口，调试口不开）
  ② 用 --remote-debugging-port 启动 ego
  ③ 轮询 /json/version 直到通，打印 Browser / 协议版本
  ④ 明确报告"登录态不会丢"（Cookie 在 profile 磁盘上，与进程无关）

用法：
  python launch_ego_debug.py              # 交互：检测 → 询问 → 关 → 起 → 验证
  python launch_ego_debug.py --check      # 只检测，不动任何进程
  python launch_ego_debug.py --port 9222  # 指定端口
  python launch_ego_debug.py --yes        # 不询问，直接关掉重启（谨慎）
  python launch_ego_debug.py --keep-dir   # 只起新实例，不关旧的（大概率无效，留作排查）

不改任何 ego 配置、不动登录态、不碰防火墙。
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

EGO_EXE = r"C:\Program Files\Citro Labs\ego lite\Application\ego.exe"
DEFAULT_PORT = 9222


def _ego_pids():
    """返回正在运行的 ego.exe PID 列表（用 CIM，不用中文匹配 —— 那个会静默漏）。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process ego -ErrorAction SilentlyContinue | "
             "Select-Object -ExpandProperty Id"],
            capture_output=True, text=True, timeout=20)
        return [int(x) for x in out.stdout.split() if x.strip().isdigit()]
    except Exception as e:
        print("[警告] 查进程失败：%s" % e)
        return []


def _probe(port, timeout=1.0):
    """探一个端口的 CDP /json/version。通返回 dict，不通返回 None。"""
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/json/version" % port, timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def _scan_ports(lo=9220, hi=9340):
    """扫一段，返回 [(port, browser)]。"""
    hits = []
    for p in range(lo, hi + 1):
        d = _probe(p, timeout=0.15)
        if d:
            hits.append((p, d.get("Browser", "?")))
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--check", action="store_true", help="只检测，不动进程")
    ap.add_argument("--yes", action="store_true", help="不询问，直接关掉重启")
    ap.add_argument("--keep-dir", action="store_true", help="不关旧实例（排查用）")
    a = ap.parse_args()

    print("=" * 62)
    print("ego lite 带调试口启动")
    print("=" * 62)

    if not os.path.exists(EGO_EXE):
        print("[失败] 找不到 %s" % EGO_EXE)
        return 2

    # ── 1. 现状 ──────────────────────────────────────────────
    pids = _ego_pids()
    print("[1] 正在运行的 ego 进程：%d 个" % len(pids))
    if pids:
        print("    PID: %s%s" % (", ".join(str(x) for x in pids[:8]),
                                 " …" if len(pids) > 8 else ""))

    print("[2] 扫描 CDP 端点 9220-9340 …")
    hits = _scan_ports()
    if hits:
        for p, b in hits:
            print("    ★ %d  %s" % (p, b))
    else:
        print("    没有任何端口响应 —— 当前 ego 未开调试口")

    want = _probe(a.port, timeout=1.0)
    if want:
        print()
        print("[结论] 端口 %d 已经可用：%s" % (a.port, want.get("Browser")))
        print("       无需重启。抖音系统可以直接连。")
        return 0

    if a.check:
        print()
        print("[结论] 端口 %d 不可用。" % a.port)
        if pids:
            print("       原因：已有 %d 个 ego 进程，但都没带 --remote-debugging-port。" % len(pids))
            print("       修复：关掉它们，再用本脚本启动（登录态不会丢，见下）。")
        else:
            print("       原因：ego 当前没在跑。直接运行本脚本即可。")
        return 1

    # ── 2. 要先关旧实例 ──────────────────────────────────────
    if pids and not a.keep_dir:
        print()
        print("!" * 62)
        print("必须先关掉正在运行的 %d 个 ego 进程。" % len(pids))
        print("为什么：Chromium 同一配置目录只允许一个实例。")
        print("        不关的话，新启动的命令会被转发给旧实例，调试口不会开。")
        print()
        print("★ 登录态不会丢：Cookie / 密码都存在 profile 目录的磁盘文件里")
        print("  （F:\\...\\Citro Labs\\ego lite\\User Data\\Profile 5），")
        print("  关进程不影响它。会丢的只有【当前打开着的那几个标签页】。")
        print("!" * 62)
        if not a.yes:
            try:
                ans = input("继续吗？关掉 %d 个 ego 并带调试口重启 [y/N]: " % len(pids)).strip().lower()
            except EOFError:
                ans = "n"
            if ans not in ("y", "yes"):
                print("[中止] 没有做任何改动。")
                print("       若想另起一个不冲突的实例，加 --keep-dir（但通常无效）。")
                return 3
        print("[3] 关闭 ego …")
        subprocess.run(["taskkill", "/F", "/IM", "ego.exe"],
                       capture_output=True, text=True)
        # taskkill 是异步的 —— 必须等进程真的消失（铁律 18 第 2 条）
        for _ in range(30):
            time.sleep(0.4)
            if not _ego_pids():
                break
        left = _ego_pids()
        if left:
            print("    [警告] 还有 %d 个没退掉：%s" % (len(left), left[:6]))
        else:
            print("    已全部退出")

    # ── 3. 启动 ──────────────────────────────────────────────
    print("[4] 启动 ego --remote-debugging-port=%d …" % a.port)
    try:
        subprocess.Popen([EGO_EXE, "--remote-debugging-port=%d" % a.port],
                         close_fds=True)
    except Exception as e:
        print("    [失败] %s" % e)
        return 4

    # ── 4. 轮询直到通（不信启动返回，只信目标自报 —— 铁律 18）──
    print("[5] 等待调试口就绪（最多 30 秒）…")
    t0 = time.time()
    got = None
    while time.time() - t0 < 30:
        got = _probe(a.port, timeout=0.6)
        if got:
            break
        time.sleep(0.5)

    print()
    if got:
        print("[OK] 调试口已就绪  用时 %.1fs" % (time.time() - t0))
        print("     Browser   %s" % got.get("Browser"))
        print("     Protocol  %s" % got.get("Protocol-Version"))
        print("     WS        %s" % str(got.get("webSocketDebuggerUrl", ""))[:70])
        print()
        print("现在可以：打开 http://127.0.0.1:9123/ → 点「同步抖音收藏夹」")
        return 0

    print("[失败] %.1fs 内端口 %d 仍无响应" % (time.time() - t0, a.port))
    print("       可能原因：")
    print("       ① ego 拒绝在该配置目录上开调试口（Chrome 136+ 的安全限制）")
    print("       ② 端口被占用")
    print("       ③ ego 启动失败")
    print("       排查：手动跑一次下面的命令，看有没有报错：")
    print('         "%s" --remote-debugging-port=%d' % (EGO_EXE, a.port))
    return 5


if __name__ == "__main__":
    sys.exit(main())
