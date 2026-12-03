# -*- coding: utf-8 -*-
"""服务看守.py —— 9123 抖音工位 / 9977 STT 的端口级自愈

为什么需要它（2026-10-26 首次建立）：

    9123 和 9977 都已经静默死过至少 3 次，死的时候没有任何人知道。
    本机其实已经有一堆守护任务在跑（导航 / 拆书看板 / Ollama / 换脸 / 处理台工人），
    唯独抖音工位和 STT 没有端口级守护。

    而且已有的「处理台工人守护」**不管这件事** —— 它的逻辑是：
        「队列没有待办 → 收工」
    队列一空就直接 return，根本走不到「拉 STT」那一段（工人守护.py:357 之前）。
    所以 STT 死的时候，它看一眼队列是空的就走了。

设计（照 项目导航\\运维.py heal 的模式）：

    · **不常驻**：由计划任务每 2 分钟叫一次，跑完就退。
      常驻的东西崩了没人知道（本机「知识库整理」当年就这么死 14 天）。

    · **不弹窗**：所有子进程 CREATE_NO_WINDOW / DETACHED_PROCESS。

    · **只认目标自己的健康端点**，不认 Start-Process 的返回、不认端口是否 LISTEN。
      端口在听但服务卡死（例如 9123 的 handler 全被占满）也是坏的。

    · **重启有冷却**（默认 300 秒），避免「拉起 → 没起来 → 立刻再拉」抖成重启风暴。

    · **不抢别人的活**：
        - 9123 走 schtasks /Run（任务本身是常驻的，重复 Run 不会起第二个实例）；
        - 9977 起之前先查 stt-server.exe 进程，已在启动中就不再拉。

用法：

    python 服务看守.py          # 巡检 + 修补（计划任务用这个）
    python 服务看守.py status   # 只看不动（体检）
    python 服务看守.py logs     # 看最近日志

退出码：0 = 一切正常或已修好；1 = 仍有服务不在（拉起失败）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
LOGS = os.path.join(HERE, "logs")
STATE = os.path.join(DATA, "服务看守_状态.json")
LOG = os.path.join(LOGS, "服务看守.log")

CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008

# 本机 7890 代理会把健康检查也代理出去，实测导致回 403/501（运维.py 踩过）→ 绕开代理
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# ── 服务表 ───────────────────────────────────────────────────────────────
# 每项：
#   name     显示名
#   port     TCP 端口（用于兜底判断）
#   health   健康 URL（首选判据；HTTP 200 才算活）
#   kind     "task" = schtasks /Run 拉起；"proc" = 直接起进程
#   target   kind=task 时是任务名；kind=proc 时是可执行文件路径
#   cwd      kind=proc 时的工作目录
#   guard    拉起前先查这个进程名，存在就不拉（防重复）
#   cooldown 重启冷却秒数
# 停用闸（2026-10-31）：主人在 19301 点「关闭」后落标志，本看守不得复活它。
STOP_DIR = r"J:\AI\state\停用"


def stopped(key):
    try:
        return bool(key) and os.path.exists(os.path.join(STOP_DIR, key + ".stop"))
    except Exception:
        return False


SERVICES = [
    {
        "name": "抖音工位 9123",
        "key": "douyin",
        "port": 9123,
        "health": "http://127.0.0.1:9123/api/douyin/health",
        "kind": "task",
        "target": "抖音工位服务 (9123)",
        "cooldown": 300,
    },
    {
        "name": "STT 9977",
        "key": "stt",
        "port": 9977,
        "health": "http://127.0.0.1:9977/",
        "kind": "proc",
        "target": r"F:\stt-20250805\stt-server.exe",
        "cwd": r"F:\stt-20250805",
        "guard": "stt-server",
        "cooldown": 600,          # STT 加载模型要几十秒，冷却给长一点
    },
]


# ── 基础 ────────────────────────────────────────────────────────────────
def log(msg: str) -> None:
    os.makedirs(LOGS, exist_ok=True)
    line = "[%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_state() -> dict:
    try:
        with open(STATE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(st: dict) -> None:
    os.makedirs(DATA, exist_ok=True)
    try:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ── 探活 ────────────────────────────────────────────────────────────────
def http_ok(url: str, timeout: float = 6.0) -> bool:
    """只要 HTTP 200 才算活。其它一律当死（服务可能回了 500/502 但进程还在）。"""
    try:
        with _OPENER.open(url, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def port_listening(port: int) -> bool:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "$c=Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction SilentlyContinue;"
             "if($c){'1'}else{'0'}" % port],
            capture_output=True, text=True, timeout=8,
            creationflags=CREATE_NO_WINDOW,
        )
        return r.stdout.strip() == "1"
    except Exception:
        return False


def proc_exists(name: str) -> bool:
    """按进程名（不含 .exe）判断存在与否。用于防止 STT 重复拉起。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "$p=Get-Process -Name '%s' -ErrorAction SilentlyContinue;"
             "if($p){'1'}else{'0'}" % name],
            capture_output=True, text=True, timeout=8,
            creationflags=CREATE_NO_WINDOW,
        )
        return r.stdout.strip() == "1"
    except Exception:
        return False


def alive(svc: dict) -> tuple[bool, str]:
    """返回 (是否活着, 依据说明)"""
    if http_ok(svc["health"]):
        return True, "health 200"
    if port_listening(svc["port"]):
        # 端口在听但健康检查不过 —— 算坏（半死比全死更麻烦）
        return False, "端口在听但 health 不通"
    return False, "端口无监听"


# ── 拉起 ────────────────────────────────────────────────────────────────
def start_task(task_name: str) -> tuple[bool, str]:
    try:
        r = subprocess.run(
            ["schtasks", "/Run", "/TN", task_name],
            capture_output=True, text=True, timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
        out = (r.stdout or "") + (r.stderr or "")
        ok = r.returncode == 0
        return ok, out.strip()[:200]
    except Exception as e:
        return False, str(e)


def start_proc(exe: str, cwd: str) -> tuple[bool, str]:
    """用 WMI 起进程 —— 关键：Start-Process 起的进程会被调用者的会话带走。

    实测踩过 3 次（采集器 exit=-1、控制中心启动即退、9123 挂掉）。
    WMI 起的进程挂在 WmiPrvSE.exe 下，与会话无关。
    """
    try:
        ps = (
            "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            "-Arguments @{CommandLine='\"%s\"'; CurrentDirectory='%s'};"
            "Write-Output \"$($r.ReturnValue)|$($r.ProcessId)\""
            % (exe, cwd)
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=30,
            creationflags=CREATE_NO_WINDOW,
        )
        out = (r.stdout or "").strip()
        if out.startswith("0|"):
            return True, "PID %s" % out.split("|", 1)[1]
        return False, out or (r.stderr or "").strip()[:200]
    except Exception as e:
        return False, str(e)


# ── 主流程 ──────────────────────────────────────────────────────────────
def run(do_heal: bool = True) -> int:
    st = load_state()
    now = time.time()
    bad = 0
    changed = False

    for svc in SERVICES:
        name = svc["name"]
        if stopped(svc.get("key")):
            log("%s 已被手动关闭（停用闸），跳过" % name)
            continue
        ok, why = alive(svc)

        if ok:
            log("%s 正常（%s）" % (name, why))
            # 活着就把冷却记录清掉，下次死了能立刻拉
            if st.get(name, {}).get("last_start"):
                st[name] = {}
                changed = True
            continue

        bad += 1
        log("%s 不在（%s）" % (name, why))

        if not do_heal:
            continue

        # 冷却检查
        last = st.get(name, {}).get("last_start", 0)
        wait = svc.get("cooldown", 300) - (now - last)
        if wait > 0:
            log("  → 跳过：%d 秒前刚拉过，还差 %.0f 秒冷却" % (now - last, wait))
            continue

        # 防重复：进程已存在（可能正在启动）就不拉
        guard = svc.get("guard")
        if guard and proc_exists(guard):
            log("  → 跳过：%s.exe 已在进程表（可能正在启动）" % guard)
            continue

        # 拉起
        if svc["kind"] == "task":
            ok2, info = start_task(svc["target"])
        else:
            ok2, info = start_proc(svc["target"], svc.get("cwd", HERE))

        st[name] = {"last_start": now}
        changed = True

        if not ok2:
            log("  → 拉起失败：%s" % info)
            continue

        log("  → 已拉起（%s），等 12 秒复查" % info)
        time.sleep(12)

        ok3, why3 = alive(svc)
        if ok3:
            log("  → 复查通过（%s）" % why3)
            bad -= 1
            st[name] = {}
        else:
            log("  → 复查仍不通（%s）" % why3)

    if changed:
        save_state(st)

    if bad == 0:
        log("巡检结束：全部正常")
        return 0
    log("巡检结束：仍有 %d 项不通" % bad)
    return 1


def show_status() -> int:
    st = load_state()
    log("=== 体检（只看不动）===")
    for svc in SERVICES:
        ok, why = alive(svc)
        mark = "OK  " if ok else "DOWN"
        last = st.get(svc["name"], {}).get("last_start")
        last_s = datetime.fromtimestamp(last).strftime("%H:%M:%S") if last else "-"
        print("%s %-14s %-28s %s" % (mark, svc["name"], why, "上次拉起 " + last_s))
    return 0


def show_logs(n: int = 40) -> int:
    if not os.path.exists(LOG):
        print("还没有日志：%s" % LOG)
        return 0
    with open(LOG, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    for ln in lines[-n:]:
        print(ln.rstrip())
    return 0


def main() -> int:
    arg = (sys.argv[1] if len(sys.argv) > 1 else "").lower()
    if arg == "status":
        return show_status()
    if arg == "logs":
        return show_logs()
    return run(do_heal=True)


if __name__ == "__main__":
    sys.exit(main())
