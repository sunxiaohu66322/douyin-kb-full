# -*- coding: utf-8 -*-
"""_STT看护.py —— 批量识别 + 进度台的常驻看护（2026-10-29 建立）

为什么要有它：
  2026-10-28 夜里那一轮，识别进程跑到 23:17 就静默死了（110/2777），
  进度台也一样死了，谁都没发现 —— 因为没有东西看着它们。
  合上「夜里自动干活必须有重试」这一条。

它做两件事（每 60 秒一轮）：
  1. 识别进程死了、且磁盘上还有缺字幕的视频 → 重新拉起来（带崩溃退避，防疯狂重启）
  2. 进度台（9401）没应答 → 重新拉起来

它不做的事：
  不碰队列、不改识别逻辑、不动已完成条目；识别脚本自己按「已有 srt」跳过。
  单实例由 _批量识别.py 自己的 pid 文件闸门保证，这里不重复判。

用法：
    python _STT看护.py           常驻（配合 启动STT看护.vbs 无窗后台跑）
    python _STT看护.py --once    只跑一轮，便于人工确认
    python _STT看护.py --stop    停掉看护自己
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "日志", "STT看护.log")
STATE = os.path.join(HERE, "数据", "STT看护_状态.json")
PID_F = os.path.join(HERE, "数据", "STT_worker.pid")
VIDEO_ROOT = r"J:\抖音视频"

QWEN_PY = r"F:\Qwen3-ASR\.venv\Scripts\python.exe"
MAIN_PY = r"F:\pyenvs\douyin\Scripts\python.exe"
STT_SCRIPT = os.path.join(HERE, "_批量识别.py")


def _gpu_frac():
    """显存上限（主人指令：STT 不许吃满，留 15-20% 给别的程序）。
    与进度台共用 数据\\STT显存上限.txt；默认 0.80。"""
    try:
        v = float(open(os.path.join(HERE, "数据", "STT显存上限.txt"),
                       encoding="utf-8").read().strip())
        if 0.3 <= v < 1.0:
            return str(v)
    except Exception:
        pass
    return "0.80"
PANEL_SCRIPT = os.path.join(HERE, "_stt进度台.py")
PANEL_PORT = 9401
# ★2026-10-29：进度台已经并进 9123（/douyin/stt），9401 是 01:24 那个旧副本。
#   看护继续维护它 → 会出现两个入口，主人在旧页面上点按钮（旧代码，单 pid 挂起）
#   → 表现就是「暂停没用」。这里关掉，唯一入口只有 9123。
MANAGE_PANEL = False
# ★2026-11-14：常驻看护把自己的 pid 写这里，供进度台 ensure_watchdog 单实例检测。
WATCHDOG_PID_F = os.path.join(HERE, "数据", "STT看护.pid")
# ★2026-12-02：单实例锁（防止两个看护各拉一个识别进程抢同一条视频）
LOCK_F = os.path.join(HERE, "数据", "STT看护.lock")

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0

# 崩溃退避：连击次数 → 等待秒数
BACKOFF = [0, 0, 0, 120, 300, 600, 1800]
_rapid = 0          # 连续「刚起就死」的次数
_started_at = 0.0
_was_paused = False # 上一轮是否处于「暂停标志」状态（只为日志不刷屏）


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def pause_flag():
    """进度台写的暂停标志。存在 = 主人要求「别拉起」，返回 mode 字符串。

    ★2026-11-10 通宵模式：主人要求今晚 STT 一直正常运行、不要停。
      外部有让卡调度每约 10 分钟写一次 mode=stop（并杀掉 worker），
      看护见标志就停止拉起 → 整晚反复中断。只要 数据\\STT_通宵.flag 在，
      看护忽略一切暂停标志，持续保活识别进程；明早删掉该文件即恢复原行为。

    ★2026-10-29：主人实测「按了暂停没用」的第三个原因就是这里 ——
      进度台把识别进程冻住/杀掉，看护 60 秒后又拉起，看起来就像从未暂停过。
    """
    # ★2026-11-14 单一真源（优先）：数据\STT_运行意图.json
    #   running  → 放行保活：worker 死了立刻拉回；任何外部中途停都会被续上
    #   paused / stopped → 不拉起（主人在 9123 进度台按的暂停/停止）
    #   没有意图文件（老状态）→ 回退下面 11-10 的旧判据，行为不变。
    try:
        ip = os.path.join(HERE, "数据", "STT_运行意图.json")
        if os.path.exists(ip):
            with open(ip, "r", encoding="utf-8") as f:
                want = (json.load(f) or {}).get("want") or ""
            if want == "running":
                return ""
            if want in ("paused", "stopped"):
                return want
    except Exception:
        pass
    # ---- 旧判据（兼容回退）----
    try:
        if os.path.exists(os.path.join(r"J:\AI\state\停用", "stt.stop")):
            if not getattr(pause_flag, "_gate_notice", False):
                log("[总停用闸] J:\\AI\\state\\停用\\stt.stop 在 → 跳过本轮不拉起 STT（通宵意图让位总闸）")
                pause_flag._gate_notice = True
            return "stop"
    except Exception:
        pass
    if getattr(pause_flag, "_gate_notice", False):
        log("[总停用闸] stt.stop 已清除 → 恢复原判定（含通宵免疫）")
        pause_flag._gate_notice = False
    try:
        if os.path.exists(os.path.join(HERE, "数据", "STT_通宵.flag")):
            return ""            # 通宵免疫：不认任何 stop/pause
    except Exception:
        pass
    f = os.path.join(HERE, "数据", "STT_暂停.flag")
    try:
        if not os.path.exists(f):
            return ""
        with open(f, "r", encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("mode") or "?"
    except Exception:
        return "?"


def save_state(obj):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def pid_alive(pid):
    """只认目标自己：OpenProcess 能拿到句柄 + GetExitCodeProcess 仍是
    STILL_ACTIVE(259) 才算活着。★2026-11-06：句柄能打开不代表进程还活着
    （taskkill 之后僵尸句柄照样打开），否则看护会以为识别还在跑、永不拉起。
    """
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, int(pid))   # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def worker_pid():
    try:
        with open(PID_F, "r", encoding="utf-8") as f:
            p = int((f.read() or "").strip() or 0)
    except Exception:
        return 0
    return p if p and pid_alive(p) else 0


def port_open(port, host="127.0.0.1", timeout=2.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def count_missing():
    """磁盘真值：mp4 没有同名 srt 的条数。"""
    mp4 = 0
    stems = set()
    srts = set()
    try:
        for dp, _dn, fn in os.walk(VIDEO_ROOT):
            for f in fn:
                low = f.lower()
                full = os.path.join(dp, f)
                if low.endswith(".mp4"):
                    mp4 += 1
                    stems.add(full[:-4].lower())
                elif low.endswith(".srt"):
                    srts.add(full[:-4].lower())
    except Exception as ex:
        log("[警告] 统计失败：%s" % ex)
        return -1, 0, 0
    return len(stems - srts), mp4, len(srts)


def start_worker():
    global _started_at
    os.makedirs(os.path.join(HERE, "日志"), exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_p = os.path.join(HERE, "日志", "重跑STT-%s.log" % stamp)      # 进度台认这个前缀
    err_p = os.path.join(HERE, "日志", "重跑STT-%s.err.log" % stamp)
    fo = open(out_p, "ab")
    fe = open(err_p, "ab")
    fo.write(("\n===== 识别启动 %s（看护拉起）=====\n" % time.strftime("%F %T")).encode("utf-8"))
    fo.flush()
    p = subprocess.Popen(
        [QWEN_PY, "-u", STT_SCRIPT, "--engine", "qwen", "--model", "1.7b",
         "--gpu-frac", _gpu_frac()],
        cwd=HERE, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL,
        creationflags=NOWIN,
    )
    _started_at = time.time()
    return p.pid, out_p


def start_panel():
    os.makedirs(os.path.join(HERE, "日志"), exist_ok=True)
    out_p = os.path.join(HERE, "日志", "进度台.out.log")
    fo = open(out_p, "ab")
    fo.write(("\n===== 进度台启动 %s（看护拉起）port=%d =====\n"
              % (time.strftime("%F %T"), PANEL_PORT)).encode("utf-8"))
    fo.flush()
    p = subprocess.Popen(
        [MAIN_PY, "-u", PANEL_SCRIPT, "--port", str(PANEL_PORT)],
        cwd=HERE, stdout=fo, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        creationflags=NOWIN,
    )
    return p.pid


def tick():
    global _rapid, _started_at
    st = {"at": time.strftime("%F %T"), "action": [], }
    try:
        _ip = os.path.join(HERE, "数据", "STT_运行意图.json")
        st["want"] = ((json.load(open(_ip, encoding="utf-8")) or {}).get("want") or ""
                      if os.path.exists(_ip) else "")
        st["action"].append("运行意图:%s" % (st["want"] or "未设置"))
    except Exception:
        st["want"] = ""

    # 1) 进度台
    if not MANAGE_PANEL:
        st["action"].append("进度台:已并入 9123（/douyin/stt），本看护不管")
    elif not port_open(PANEL_PORT):
        pid = start_panel()
        time.sleep(3)
        ok = port_open(PANEL_PORT)
        st["action"].append("进度台:拉起 pid=%d ｜3 秒后可达=%s" % (pid, ok))
        log("[动作] 进度台未应答 → 拉起 pid=%d ｜3 秒后可达=%s" % (pid, ok))
    else:
        st["action"].append("进度台:在线")

    # 2) 识别进程 —— ★2026-10-29：先看暂停标志。
    #    主人在进度台点了「暂停/停止让显卡」，看护必须知情；否则一分钟后又拉起，
    #    表现就是「暂停没用」。只在状态切换时写日志，避免每轮刷屏。
    global _was_paused
    pz = pause_flag()
    if pz:
        st["action"].append("识别:已暂停（主人手动，看护不拉起）")
        st["paused"] = pz
        st["worker_pid"] = worker_pid()
        if not _was_paused:
            log("[暂停] 检测到暂停标志（%s）→ 看护停止拉起识别进程" % pz)
        _was_paused = True
        save_state(st)
        return st
    if _was_paused:
        log("[恢复] 暂停标志已清除 → 看护恢复拉起职责")
        _was_paused = False

    wp = worker_pid()
    if wp:
        st["action"].append("识别:在跑 pid=%d" % wp)
        st["worker_pid"] = wp
        if _started_at and time.time() - _started_at > 600:
            _rapid = 0            # 活过 10 分钟算稳定，清零连击
    else:
        # 上一次是它自己死的？判断是不是「刚起就死」
        if _started_at:
            lived = time.time() - _started_at
            if lived < 120:
                _rapid = min(_rapid + 1, len(BACKOFF) - 1)
            else:
                _rapid = 0
        wait = BACKOFF[_rapid]
        missing, mp4, srt = count_missing()
        st.update({"missing": missing, "mp4": mp4, "srt": srt, "rapid": _rapid})
        if missing == 0:
            st["action"].append("识别:未运行，磁盘无缺口 → 不需要拉起")
            log("[完成] 未运行且磁盘无缺字幕（mp4=%d srt=%d）→ 不再拉起" % (mp4, srt))
        elif wait > 0:
            st["action"].append("识别:未运行，崩溃退避中（再等 %ds，连击 %d）" % (wait, _rapid))
            log("[退避] 识别未运行，连击 %d → 等 %ds 再试（缺 %d 条）" % (_rapid, wait, missing))
        else:
            pid, outp = start_worker()
            st["action"].append("识别:未运行，缺 %d 条 → 拉起 pid=%d" % (missing, pid))
            st["worker_pid"] = pid
            log("[动作] 识别未运行 ｜ 缺字幕 %d 条 ｜ 拉起 pid=%d ｜ 日志 %s"
                % (missing, pid, os.path.basename(outp)))

    save_state(st)
    return st


def _single_instance():
    """★2026-12-02：看护原来没有单实例锁 —— 手起一个、脚本再起一个，
    两个看护各拉各的识别进程，磁盘上就出现两个 _批量识别.py 同时转同一条，
    CPU 打架、日志互相覆盖。这里加一把独占锁文件，抢不到就直接退出。

    锁内容是自己的 pid；若锁里的 pid 已经死了（上次异常退出没清理），
    抢过来继续跑，不让死锁挡住自愈。"""
    try:
        if os.path.exists(LOCK_F):
            try:
                old = int((open(LOCK_F, encoding="utf-8").read() or "").strip() or 0)
            except Exception:
                old = 0
            if old and old != os.getpid() and pid_alive(old):
                return False
            try:
                os.remove(LOCK_F)
            except Exception:
                pass
        fd = os.open(LOCK_F, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except Exception:
        return True      # 锁机制本身出问题时不阻断看护（宁可多跑不可不跑）


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--interval", type=int, default=60)
    a = ap.parse_args()

    if a.stop:
        try:
            import ctypes
            # 把自己这类进程找出来杀掉（看护只有一个实例）
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                 "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=NOWIN, timeout=40)
            n = 0
            for ln in (out.stdout or "").splitlines():
                pid, _, cmd = ln.partition("|")
                if pid.strip().isdigit() and "_STT看护" in cmd and int(pid) != os.getpid():
                    subprocess.run(["taskkill", "/PID", pid.strip(), "/F"],
                                   capture_output=True, creationflags=NOWIN)
                    n += 1
            print("已停看护 %d 个（自己 %d 随后退出）" % (n, os.getpid()))
        except Exception as ex:
            print("停看护失败：%s" % ex)
        return

    if a.once:
        print(json.dumps(tick(), ensure_ascii=False, indent=1))
        return

    if not _single_instance():
        log("[退出] 已有另一个看护在跑（锁 %s），本实例 pid=%d 直接退出"
            % (os.path.basename(LOCK_F), os.getpid()))
        return

    log("[启动] STT 看护开始 pid=%d ｜ 每 %d 秒一轮 ｜ 进度台 :%d"
        % (os.getpid(), a.interval, PANEL_PORT))
    try:
        os.makedirs(os.path.dirname(WATCHDOG_PID_F), exist_ok=True)
        with open(WATCHDOG_PID_F, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass
    while True:
        try:
            tick()
        except Exception as ex:
            log("[异常] %s" % ex)
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
