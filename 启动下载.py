# -*- coding: utf-8 -*-
"""启动下载.py —— 用「无窗 + 单实例」的方式拉起 抖音挂机下载.py

为什么需要这个文件（2026-10-28 实测踩到）：
    直接用 pwsh 后台 job 跑下载器，实测出现了**两个同命令行、同一秒启动**的
    python 进程（PID 27832 / 41396），两套并行写同一份台账 → 重复下载、互相覆盖。
    而且 job_kill 只结束了 pwsh 外壳，python 子进程还在跑（12:35 还在产 mp3）。

本文件的做法：
    ① 单实例：先查有没有同名下载器在跑，有就直接退出并报 PID（不重复起）
    ② 无窗：CREATE_NO_WINDOW（宿主无控制台时 Windows 会给子进程新建可见 conhost）
    ③ 输出重定向到日志文件，PID 写进 数据/下载.pid，便于精确停/查

用法：
    python 启动下载.py                 # 用默认清单开跑
    python 启动下载.py --stop          # 停掉（按 pid 文件 + 命令行双判据）
    python 启动下载.py --status        # 只看状态
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
TARGET = os.path.join(HERE, "抖音挂机下载.py")
IDS = os.path.join(HERE, "数据", "清单_两夹_20261028.json")
LOG = os.path.join(HERE, "日志", "两夹_下载_20261028.log")
PIDFILE = os.path.join(HERE, "数据", "下载.pid")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def _running():
    """返回正在跑的下载器 [(pid, createtime), ...]。按命令行匹配，不信 pid 文件。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -like '*抖音挂机下载*' } | "
             "ForEach-Object { \"$($_.ProcessId)|$($_.CreationDate)\" }"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=NOWIN, timeout=30,
        )
    except Exception as ex:  # 查不到就当没有，但要打印原因
        print("[警告] 查进程失败：%s" % ex)
        return []
    rows = []
    for line in (out.stdout or "").splitlines():
        line = line.strip()
        if "|" in line:
            pid, _, ct = line.partition("|")
            if pid.isdigit():
                rows.append((int(pid), ct))
    return rows


def cmd_status():
    rows = _running()
    if rows:
        for pid, ct in rows:
            print("在跑 pid=%d 启动=%s" % (pid, ct))
    else:
        print("没在跑")
    if os.path.exists(LOG):
        size = os.path.getsize(LOG)
        print("日志 %s (%.1f MB)" % (LOG, size / 1048576.0))
        with open(LOG, "r", encoding="utf-8", errors="replace") as fh:
            tail = fh.readlines()[-3:]
        for t in tail:
            print("  " + t.rstrip()[:160])
    return 0


def cmd_stop():
    rows = _running()
    if not rows:
        print("没在跑，无需停")
        return 0
    for pid, ct in rows:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, creationflags=NOWIN)
        print("已停 pid=%d（启动于 %s）" % (pid, ct))
    time.sleep(2)
    left = _running()
    print("复查剩余：%s" % (("、".join(str(p) for p, _ in left)) if left else "0 个"))
    return 0 if not left else 1


def cmd_start(args):
    rows = _running()
    if rows:
        print("[跳过] 已有下载器在跑：%s —— 不重复起第二个（避免双写台账）"
              % "、".join("pid=%d" % p for p, _ in rows))
        return 0

    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    cmd = [PY, TARGET, "--ids-file", args.ids, "--no-stt",
           "--item-timeout", str(args.item_timeout),
           "--fail-abort", str(args.fail_abort)]
    fh = open(LOG, "ab")
    fh.write(("\n===== 启动 %s =====\n" %
              time.strftime("%Y-%m-%d %H:%M:%S")).encode("utf-8"))
    fh.flush()
    p = subprocess.Popen(cmd, cwd=HERE, stdout=fh, stderr=subprocess.STDOUT,
                         creationflags=NOWIN)
    os.makedirs(os.path.dirname(PIDFILE), exist_ok=True)
    with open(PIDFILE, "w", encoding="utf-8") as f:
        f.write("%d\t%s\n" % (p.pid, time.strftime("%Y-%m-%d %H:%M:%S")))

    # 起来之后**等 5 秒再报**：立刻报 PID 但进程秒退，就是假成功（铁律 18）
    time.sleep(5)

    # ★★2026-10-28：实测本机拉起后会**多出一个同命令行的 python 子进程**
    #   （46232 → 47612，同一秒、同一命令行），两套并行写同一份台账 = 重复下载 +
    #   互相覆盖。来源未能确定（脚本内没有自我 spawn），所以不靠"找到原因"，
    #   改成**按结果收敛**：复查一次，多于一个就保留最早的、杀掉其余。
    #   判据只看命令行匹配，不信 pid 文件（pid 会被复用）。
    alive = _running()
    if len(alive) > 1:
        alive.sort(key=lambda x: x[1] or "")  # CreationDate 最早的在前
        keep = alive[0][0]
        for pid, _ct in alive[1:]:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, creationflags=NOWIN)
            print("[收敛] 杀掉重复进程 pid=%d，保留 pid=%d" % (pid, keep))
        time.sleep(1)
        alive = _running()

    if alive:
        print("[已启动] pid=%s ｜ 日志 %s" % ("、".join(str(p) for p, _ in alive), LOG))
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            for line in f.readlines()[-4:]:
                print("  " + line.rstrip()[:160])
        return 0
    print("[失败] 进程 5 秒内就退出了，看日志：%s" % LOG)
    return 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--ids", default=IDS)
    ap.add_argument("--item-timeout", type=int, default=120)
    ap.add_argument("--fail-abort", type=int, default=40)
    a = ap.parse_args()
    if a.status:
        return cmd_status()
    if a.stop:
        return cmd_stop()
    return cmd_start(a)


if __name__ == "__main__":
    sys.exit(main())
