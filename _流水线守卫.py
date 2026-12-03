# -*- coding: utf-8 -*-
"""_流水线守卫.py —— 下载跑完就自动接上批量识别（2026-10-28 主人要求）

主人的口径（原话）：
  「批量下载的话，就首先把任务批量视频先下载下来，然后再统一一起识别。
    别下一个识别一个，这样太费劲」
  「千问它有问题就是启动的太慢」

所以两阶段必须**串行**，且第二阶段的模型**只加载一次**：
    下载（网络 IO，不吃显卡） → 下载结束 → 批量识别（GPU，模型常驻）

本守卫只做一件事：**盯着下载进程，它一退就起识别**。
不重复起第二个识别进程；识别跑完写状态文件供面板/人查看。

用法：
    python _流水线守卫.py --once     只查一次状态并决定要不要起（便于手工确认）
    python _流水线守卫.py            常驻，每 60 秒查一次
停：
    python _流水线守卫.py --stop
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "日志", "流水线守卫.log")
STATE = os.path.join(HERE, "数据", "流水线守卫_状态.json")
DL_LOG = os.path.join(HERE, "日志", "_dl_stdout.log")
STT_LOG = os.path.join(HERE, "日志", "_stt_stdout.log")
QWEN_PY = r"F:\Qwen3-ASR\.venv\Scripts\python.exe"
STT_SCRIPT = os.path.join(HERE, "_批量识别.py")
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def save_state(obj):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def procs(pattern):
    """按命令行找 python 进程，返回 [(pid, createtime)]。不看 pid 文件（会被复用）。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -like '*%s*' } | "
             "ForEach-Object { \"$($_.ProcessId)|$($_.CreationDateTime)\" }" % pattern],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=NOWIN, timeout=40,
        )
    except Exception as ex:
        log("[警告] 查进程失败：%s" % ex)
        return []
    out = []
    for ln in (r.stdout or "").splitlines():
        ln = ln.strip()
        if "|" in ln:
            p, _, ct = ln.partition("|")
            if p.isdigit():
                out.append((int(p), ct))
    return out


def count_files():
    """(mp4, srt, 缺字幕) —— 递归，真值来自磁盘。"""
    mp4 = 0
    stems = set()
    srts = set()
    roots = [r"J:\抖音视频"]
    for root in roots:
        for dp, _dn, fn in os.walk(root):
            for f in fn:
                low = f.lower()
                if low.endswith(".mp4"):
                    mp4 += 1
                    stems.add(os.path.join(dp, f)[:-4].lower())
                elif low.endswith(".srt"):
                    srts.add(os.path.join(dp, f)[:-4].lower())
    return mp4, len(srts), len(stems - srts)


def start_stt():
    os.makedirs(os.path.dirname(STT_LOG), exist_ok=True)
    fh = open(STT_LOG, "ab")
    fh.write(("\n===== 批量识别启动 %s =====\n" % time.strftime("%F %T")).encode("utf-8"))
    fh.flush()
    p = subprocess.Popen(
        [QWEN_PY, STT_SCRIPT, "--engine", "qwen", "--model", "1.7b"],
        cwd=HERE, stdout=fh, stderr=subprocess.STDOUT, creationflags=NOWIN,
    )
    return p.pid


def tick(once=False):
    dl = procs("抖音挂机下载")
    stt = procs("_批量识别")
    mp4, srt, missing = count_files()
    st = {
        "at": time.strftime("%F %T"),
        "download_pids": [p for p, _ in dl],
        "stt_pids": [p for p, _ in stt],
        "mp4": mp4, "srt": srt, "missing_srt": missing,
        "action": "",
    }
    if dl:
        st["action"] = "等下载（还有 %d 个下载进程）" % len(dl)
        log("[状态] 下载在跑 %s ｜ mp4=%d srt=%d 缺=%d"
            % (st["download_pids"], mp4, srt, missing))
    elif stt:
        st["action"] = "等识别（已有 %d 个识别进程）" % len(stt)
        log("[状态] 识别在跑 %s ｜ mp4=%d srt=%d 缺=%d"
            % (st["stt_pids"], mp4, srt, missing))
    elif missing > 0:
        pid = start_stt()
        st["action"] = "已自动开识别 pid=%d（缺 %d 条）" % (pid, missing)
        log("[动作] 下载已结束，自动开批量识别 pid=%d ｜ 缺字幕 %d 条" % (pid, missing))
    else:
        st["action"] = "全部完成（无缺字幕）"
        log("[完成] mp4=%d srt=%d 无缺口" % (mp4, srt))
    save_state(st)
    return st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--interval", type=int, default=60)
    a = ap.parse_args()
    if a.stop:
        for pid, _ in procs("_流水线守卫"):
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, creationflags=NOWIN)
            print("已停守卫 pid=%d" % pid)
        return
    if a.once:
        s = tick(once=True)
        print(json.dumps(s, ensure_ascii=False, indent=1))
        return
    log("[启动] 守卫开始，每 %d 秒检查一次" % a.interval)
    while True:
        try:
            tick()
        except Exception as ex:
            log("[异常] %s" % ex)
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
