# -*- coding: utf-8 -*-
"""STT 重跑 · 进度台（暂停 / 停止让显卡 / 继续）

2026-10-29 重写暂停逻辑 —— 原实现三个缺陷，主人实测「按了暂停没用」：
  ① 只挂起 pid 文件里那一个 pid，而 `.venv\\Scripts\\python.exe` 只是启动器壳，
     真正跑模型、吃内存的是它 spawn 的子进程（实测壳 37440 冻住了，
     子进程 40972 照跑，CPU 一路涨）。→ 改成挂起整棵进程树。
  ② 挂起 ≠ 让出显卡。权重已在显存里，冻住进程显存照占。
     主人要的是「腾出显卡做别的」→ 新增 /api/stop：写暂停标志 + 杀整棵树。
  ③ 看护（_STT看护.py）每 60 秒会把死掉的识别进程重新拉起 ——
     所以停止必须让看护知情，否则一分钟后又起来了。→ 暂停标志文件。

三种状态：
  暂停  挂起整棵树：CPU 归零、显存仍占，秒回，不丢任何进度
  停止  整棵树杀掉：显存真正释放（给别的程序用），继续时重算当前那一条
  继续  清标志；进程还活着就恢复，死了就让看护立刻拉起

接口：GET /api/state  POST /api/pause  POST /api/stop  POST /api/resume
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(ROOT, "日志")
VIDEO_ROOT = r"J:\抖音视频"
ARCHIVE_DIR = os.path.join(VIDEO_ROOT, "_旧STT")
STATE_FILE = os.path.join(ROOT, "数据", "STT进度台_状态.json")
# ★2026-10-29：暂停标志 —— 进度台与看护共用这一份状态，跨进程、跨重启都记得。
PAUSE_FLAG = os.path.join(ROOT, "数据", "STT_暂停.flag")
PORT = 9131

# ★2026-10-29 第三次修（主人报「暂停/停止/继续都没用、看不到带时间的日志」）：
#   根因之一是「继续」完全依赖看护（poke_watchdog），而看护自己也死了
#   （实测 STT看护_状态.json 停在 19:17:29，worker 19:17:12 死后 19 分钟没人拉起）。
#   看护死了 → 点继续也只是清个标志，进程照样起不来 → 主人看到的是「继续没用」。
#   修法：继续不再看护脸色，进程不在就自己拉起来；看护只作为兜底。
QWEN_PY = r"F:\Qwen3-ASR\.venv\Scripts\python.exe"
STT_SCRIPT = os.path.join(ROOT, "_批量识别.py")
WATCHDOG_STATE = os.path.join(ROOT, "数据", "STT看护_状态.json")
# ★2026-11-14 主人指令「点继续要能一直保持、除非总开关改了不许中途停」：
#   单一运行意图真源。三个按钮写它，常驻看护只读它；取代 11-10 那套
#   stt.stop / STT_通宵.flag / STT_暂停.flag 三方互抢造成的「起来又停」。
INTENT_FILE = os.path.join(ROOT, "数据", "STT_运行意图.json")
WATCHDOG_PID_F = os.path.join(ROOT, "数据", "STT看护.pid")
GATE_FILE = r"J:\AI\state\停用\stt.stop"


def read_intent():
    try:
        with open(INTENT_FILE, "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("want") or ""
    except Exception:
        return ""


def write_intent(want, by=""):
    try:
        os.makedirs(os.path.dirname(INTENT_FILE), exist_ok=True)
        with open(INTENT_FILE, "w", encoding="utf-8") as f:
            json.dump({"want": want, "at": time.strftime("%F %T"),
                       "by": by}, f, ensure_ascii=False)
        return True
    except Exception:
        return False


def clear_gate():
    """「继续」= 主人把运行开关切回运行：清掉 19301 落的总停用闸。
    与 抖音面板路由.py::qwen_start 既有行为一致（原本就 os.remove）。"""
    try:
        if os.path.exists(GATE_FILE):
            os.remove(GATE_FILE)
            return True
    except Exception:
        pass
    return False


def ensure_watchdog():
    """起一个【常驻】看护（不是 --once），带单实例检测。
    11:52 那次「继续」只起了 --once、常驻看护=0 → worker 一退没人拉回。
    ★2026-11-14 终验发现：pid 文件里可能留着已被覆盖/复用的旧号，
      _pid_alive 只验「这个号活不活」不够 —— 必须再扫一次真实命令行，
      确认活着的那个确实是 _STT看护.py 且不是 --once。"""
    try:
        if os.path.exists(WATCHDOG_PID_F):
            with open(WATCHDOG_PID_F, "r", encoding="utf-8") as f:
                p0 = int((f.read() or "").strip() or 0)
            if p0 and _pid_alive(p0):
                # 再核身份：该 pid 的命令行必须是常驻看护（含 --interval）
                try:
                    _q = ('$p=Get-CimInstance Win32_Process -Filter "ProcessId=%d"; '
                          'if($p){$p.CommandLine}' % p0)
                    _o = subprocess.run(["powershell", "-NoProfile", "-Command", _q],
                                        capture_output=True, text=True, timeout=8,
                                        creationflags=NOWIN)
                    _c = (_o.stdout or "").strip()
                    if "_STT看护" in _c and "--once" not in _c:
                        return False, p0
                except Exception:
                    pass
    except Exception:
        pass
    s = os.path.join(ROOT, "_STT看护.py")
    if not os.path.exists(s):
        return False, 0
    try:
        p = subprocess.Popen([sys.executable, "-u", s, "--interval", "20"],
                             cwd=ROOT, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             creationflags=NOWIN)
        try:
            with open(WATCHDOG_PID_F, "w", encoding="utf-8") as f:
                f.write(str(p.pid))
        except Exception:
            pass
        return True, p.pid
    except Exception:
        return False, 0
# ★2026-10-29 主人指令：STT 不许吃满显存，给别的程序留 15-20%。
#   上限值可读文件覆盖：数据\STT显存上限.txt 写一个小数（如 0.85）即生效，改完点「继续」。
GPU_CAP_F = os.path.join(ROOT, "数据", "STT显存上限.txt")


def gpu_frac():
    try:
        v = float(open(GPU_CAP_F, encoding="utf-8").read().strip())
        if 0.3 <= v < 1.0:
            return v
    except Exception:
        pass
    return 0.80

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
ntdll = ctypes.WinDLL("ntdll") if os.name == "nt" else None
k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None

PROCESS_SUSPEND_RESUME = 0x0800
_lock = threading.Lock()
_cache = {"pid": None, "pid_at": 0.0, "suspended": False}


# ---------- 进程发现 ----------
def _pid_alive(pid):
    """★2026-11-06 修「进程已死却报活着」：OpenProcess 对已终止但句柄
    未回收的僵尸进程仍会成功（taskkill 之后实测 22064 就是这种），
    于是 stop_tree 判「还剩 1 个没杀掉」、页面永远显示 running。
    必须再问一次退出码：259 = STILL_ACTIVE 才算真活。
    """
    if not k32:
        return False
    h = k32.OpenProcess(0x1000, False, int(pid))   # QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == 259                    # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def find_worker_pid():
    """找正在跑 _批量识别.py 的 python 进程（带 10 秒缓存，避免每次刷新都查）。

    2026-10-29 修正：本机 WMI 的 CommandLine 现在整表读不到（连刚起的进程也是空），
    旧办法（按命令行匹配）必然返回 None → 暂停/继续对空气喊话。
    改为优先读识别进程自己写的 pid 文件，再用 OpenProcess 验活；老办法只作兜底。
    """
    now = time.time()
    with _lock:
        if _cache["pid"] and now - _cache["pid_at"] < 10:
            return _cache["pid"]
    pid = None
    pf = os.path.join(ROOT, "数据", "STT_worker.pid")
    if os.path.exists(pf):
        try:
            with open(pf, "r", encoding="utf-8") as f:
                p0 = int((f.read() or "").strip() or 0)
        except Exception:
            p0 = 0
        if p0 and _pid_alive(p0):
            pid = p0
    if pid is None:
        try:
            # 兜底（旧的命令行匹配）：同一脚本会有两个进程 —— 父壳（只 wait，CPU≈0）
            # 和真正干活的子进程。必须按 CPU 取最大的那个，否则会挂起父壳。
            ps = ("$pids = (Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                  "Where-Object { $_.CommandLine -like '*_批量识别.py*' }).ProcessId; "
                  "if ($pids) { Get-Process -Id $pids -ErrorAction SilentlyContinue | "
                  "Sort-Object CPU -Descending | Select-Object -First 1 -ExpandProperty Id }")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=20,
                                 creationflags=NOWIN)
            s = (out.stdout or "").strip()
            pid = int(s) if s.isdigit() else None
        except Exception:
            pid = None
    with _lock:
        _cache["pid"] = pid
        _cache["pid_at"] = now
    return pid


def _open(pid):
    h = k32.OpenProcess(PROCESS_SUSPEND_RESUME, False, int(pid))
    return h or None


def suspend(pid):
    if not ntdll:
        return False, "非 Windows"
    h = _open(pid)
    if not h:
        return False, "OpenProcess 失败（进程不存在或没权限）"
    try:
        st = ntdll.NtSuspendProcess(h)
        return (st == 0), ("ok" if st == 0 else "NtSuspendProcess=0x%08X" % (st & 0xFFFFFFFF))
    finally:
        k32.CloseHandle(h)


def resume(pid):
    if not ntdll:
        return False, "非 Windows"
    h = _open(pid)
    if not h:
        return False, "OpenProcess 失败（进程不存在或没权限）"
    try:
        st = ntdll.NtResumeProcess(h)
        return (st == 0), ("ok" if st == 0 else "NtResumeProcess=0x%08X" % (st & 0xFFFFFFFF))
    finally:
        k32.CloseHandle(h)


# ---------- 整棵进程树（★2026-10-29 修复「暂停没用」的核心） ----------
def _ps_table():
    """一次拿全表 pid→ppid。本机 WMI 的 CommandLine 读不到，但 ParentProcessId 可靠。"""
    try:
        ps = ("Get-CimInstance Win32_Process | "
              "Select-Object ProcessId,ParentProcessId | ConvertTo-Json -Compress")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=25,
                             creationflags=NOWIN)
        data = json.loads((out.stdout or "").strip() or "[]")
        if isinstance(data, dict):
            data = [data]
        return {int(d["ProcessId"]): int(d.get("ParentProcessId") or 0) for d in data}
    except Exception:
        return {}


def proc_tree(pid, _tab=None):
    """含自己的整棵进程树。必须含子孙 —— 只冻壳的话子进程照样跑。

    实测：STT_worker.pid 写的是 37440（F:\\Qwen3-ASR\\.venv\\Scripts\\python.exe，
    只是启动器），真正跑模型、吃 15GB 内存的是它 spawn 的 40972。
    旧代码只挂 37440 → 主人按了暂停，CPU 照涨，所以「没用」。
    """
    if not pid:
        return []
    tab = _tab if _tab is not None else _ps_table()
    if not tab:
        return [int(pid)]
    kids = {}
    for c, p in tab.items():
        kids.setdefault(p, []).append(c)
    out, stack = [], [int(pid)]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.append(cur)
        stack.extend(kids.get(cur, []))
    return out


def suspend_tree(pid):
    ps = proc_tree(pid)
    okd, bad = [], []
    for p in ps:                     # 先挂子孙，最后挂根
        ok, msg = suspend(p)
        if ok:
            okd.append(p)
        else:
            bad.append("%d:%s" % (p, msg))
    return (bool(okd), {"suspended": okd, "failed": bad, "n": len(ps)})


def resume_tree(pid):
    ps = proc_tree(pid)
    okd, bad = [], []
    for p in ps:                     # 先根后子
        ok, msg = resume(p)
        if ok:
            okd.append(p)
        else:
            bad.append("%d:%s" % (p, msg))
    return (bool(okd), {"resumed": okd, "failed": bad, "n": len(ps)})


def stop_tree(pid):
    """整棵树杀掉 —— 唯一能真正把显存还给显卡的办法（挂起不还）。

    ★2026-11-06：pid 文件里的 22064 是启动器壳，真正加载 Qwen3-ASR-1.7B
    的是它 spawn 的 35164。重启 9123 后 WMI 全表读不到 ParentProcessId，
    proc_tree() 会退化成 [pid] 只杀壳 → 显存一点没降、日志还在写。
    这里补一条兜底：按「重跑STT 日志的持有者」找真身（CPU 最大的
    _批量识别.py python 进程），一并杀掉并逐个复核退出码。
    """
    ps = list(proc_tree(pid))
    try:
        _q = ("$p = Get-CimInstance Win32_Process -Filter \"Name='python.exe'\"; "
              "if ($p) { $p | Where-Object { $_.CommandLine -like '*_批量识别*' } | "
              "Select-Object -ExpandProperty ProcessId }")
        o = subprocess.run(["powershell", "-NoProfile", "-Command", _q],
                           capture_output=True, text=True, timeout=12,
                           creationflags=NOWIN)
        for s in (o.stdout or "").split():
            if s.strip().isdigit() and int(s) not in ps:
                ps.append(int(s))
    except Exception:
        pass
    for p in reversed(ps):
        try:
            subprocess.run(["taskkill", "/PID", str(p), "/F"],
                           capture_output=True, timeout=10, creationflags=NOWIN)
        except Exception:
            pass
    # taskkill 是异步的，必须等进程真的消失（铁律 18）
    left = []
    for _ in range(30):
        left = [p for p in ps if _pid_alive(p)]
        if not left:
            break
        time.sleep(0.25)
    return (not left), {"killed": ps, "left": left, "n": len(ps)}


# ---------- 暂停标志（进度台与看护共用，防看护偷偷拉起） ----------
def write_flag(mode):
    try:
        os.makedirs(os.path.dirname(PAUSE_FLAG), exist_ok=True)
        with open(PAUSE_FLAG, "w", encoding="utf-8") as f:
            json.dump({"paused_at": time.time(),
                       "at": time.strftime("%F %T"),
                       "mode": mode}, f, ensure_ascii=False)
        return True
    except Exception:
        return False


def read_flag():
    try:
        with open(PAUSE_FLAG, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def clear_flag():
    try:
        if os.path.exists(PAUSE_FLAG):
            os.remove(PAUSE_FLAG)
        return True
    except Exception:
        return False


def poke_watchdog():
    """清标志后让看护立刻跑一轮 —— 它自己有 PID 文件锁，重复拉起会自行退出。"""
    s = os.path.join(ROOT, "_STT看护.py")
    if not os.path.exists(s):
        return False
    try:
        subprocess.Popen([sys.executable, "-u", s, "--once"], cwd=ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, creationflags=NOWIN)
        return True
    except Exception:
        return False


def spawn_worker():
    """自己把识别进程拉起来 —— 「继续」不再依赖看护是否活着。

    日志名必须与看护一致（重跑STT-<时间戳>.log），否则 latest_log() 与
    load_progress() 认不出来，页面又会显示「等待日志」。
    """
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out_p = os.path.join(LOG_DIR, "重跑STT-%s.log" % stamp)
        err_p = os.path.join(LOG_DIR, "重跑STT-%s.err.log" % stamp)
        fo = open(out_p, "ab")
        fe = open(err_p, "ab")
        fo.write(("\n===== 识别启动 %s（进度台「继续」直接拉起）=====\n"
                  % time.strftime("%F %T")).encode("utf-8"))
        fo.flush()
        p = subprocess.Popen(
            [QWEN_PY, "-u", STT_SCRIPT, "--engine", "qwen", "--model", "1.7b",
             "--gpu-frac", str(gpu_frac())],
            cwd=ROOT, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL,
            creationflags=NOWIN,
        )
        # ★2026-11-14：立刻把 pid 落盘。否则「进度台直起」与「看护同轮 tick」
        #   之间有几秒窗口，看护读不到 pid 就又起一个 worker（实测 12:07 起俩）。
        try:
            with open(os.path.join(ROOT, "数据", "STT_worker.pid"),
                      "w", encoding="utf-8") as _pf:
                _pf.write(str(p.pid))
        except Exception:
            pass
        with _lock:
            _cache["pid"] = p.pid
            _cache["pid_at"] = time.time()
        return p.pid, out_p
    except Exception as ex:
        return 0, str(ex)


def watchdog_state():
    """看护还活着吗 —— 页面直接显示，不再等用户猜谁在看护。"""
    try:
        if not os.path.exists(WATCHDOG_STATE):
            return {"alive": False, "at": "", "ago": None, "action": []}
        with open(WATCHDOG_STATE, "r", encoding="utf-8") as f:
            o = json.load(f) or {}
        at = o.get("at") or ""
        ago = None
        try:
            ago = time.time() - time.mktime(time.strptime(at, "%Y-%m-%d %H:%M:%S"))
        except Exception:
            ago = None
        return {"alive": bool(ago is not None and ago < 180),
                "at": at, "ago": round(ago) if ago is not None else None,
                "action": o.get("action") or []}
    except Exception:
        return {"alive": False, "at": "", "ago": None, "action": []}


def _pcache(key):
    """跨请求缓存盒。

    ★2026-12-02：本模块被路由层每个请求 exec_module 一次（`_stt_prog_mod()`），
    所以模块级的 `_DISK = {"at": 0, "v": None}` 每个请求都是新的空盒子 ——
    下面那些 60 秒 TTL 缓存全部形同虚设，每次请求都真扫一遍 J 盘。
    实测后果：`/api/douyin/stt/state` 从 17ms 退化到 4105ms（全盘 walk）。
    把盒子挂到 sys.modules 上，跨请求存活。"""
    k = "_stt_pcache_" + str(key)
    box = sys.modules.get(k)
    if box is None:
        box = type(sys)(k)
        box.d = {}
        sys.modules[k] = box
    return box.d


_DISK = _pcache("disk")
_DISK.setdefault("at", 0.0)
_DISK.setdefault("v", None)


def disk_progress():
    """全库真值：磁盘上有多少 mp4、多少 srt。

    ★2026-10-29 第四次修（主人报「进度没动」）：日志里的 [i/total] 是「本次运行」的
      计数，进程一重启就从 1 开始 —— 前几轮已做的白干感、进度条倒退、done 从 45 掉到 3，
      主人看到的就是「进度没在动」。真值只有磁盘：srt / mp4。
      跳过 _旧STT 归档目录，否则归档的旧字幕会被算成「已转写」。
    """
    now = time.time()
    with _lock:
        if _DISK["v"] and now - _DISK["at"] < 60:
            return _DISK["v"]
    mp4 = srt = 0
    try:
        for dp, dns, fn in os.walk(VIDEO_ROOT):
            dns[:] = [x for x in dns if not x.startswith("_旧")]
            for f in fn:
                low = f.lower()
                if low.endswith(".mp4"):
                    mp4 += 1
                elif low.endswith(".srt"):
                    srt += 1
    except OSError:
        pass
    v = {"mp4": mp4, "srt": srt, "missing": max(0, mp4 - srt),
         "pct": round(srt * 100.0 / mp4, 1) if mp4 else 0}
    with _lock:
        _DISK["at"] = now
        _DISK["v"] = v
    return v


def do_action(action):
    """三种动作的统一入口：做完让缓存过期，页面下次 tick 后台刷新。

    ★2026-10-29：这里只把 at 归零、**不清空 v** —— 清空会让下一次 tick 变成
    同步冷算（磁盘被 STT 压满时几十秒），又回到「一直载入中」。
    保留旧值 = 立刻回一个（略旧的）状态，同时后台刷一次。
    """
    try:
        return _do_action(action)
    finally:
        with _lock:
            _BSTATE["at"] = 0.0


def _do_action(action):
    """三种动作的唯一实现。

    ★2026-10-29：进度台自己的 HTTP 和 9123 的路由都必须调这里。
    旧版 9123 路由直接调 `m.suspend(pid)` / `m.resume(pid)`（单 pid 版本），
    只冻住启动器壳 37440，真正跑模型的子进程 40972 照跑 —— 这就是
    「按了暂停没用」的直接原因，两套代码分叉是根。
    """
    # ★2026-11-10 通宵模式：外部让卡调度每约 10 分钟发一次 stop/release，
    #   会写 stop 标志 + 杀整棵 worker 树，导致整晚反复中断、每次重载模型约 2.5 分钟。
    #   只要 数据\STT_通宵.flag 在，pause/stop 一律拒绝；resume 照常放行。
    #   看护侧 _STT看护.py::pause_flag() 同步免疫。明早删掉该文件即恢复原行为。
    # ★2026-11-10 总开关唯一（主人当轮指令）：19301 的 J:\AI\state\停用\stt.stop
    #   是唯一权威，与私有 STT_暂停.flag 在这里对齐（stop 落闸 / resume 清闸），
    #   通宵免疫让位给总闸 —— 总闸在时 stop 必须真停整棵进程树，不再放假成功。
    # ★2026-11-14：运行意图是唯一真源。11-10 的「通宵免疫 + 总闸读判 +
    #   私有标志」三方互抢，正是 11:52「继续」只起孤儿进程、看护见闸不保活的
    #   根因，全部退役。三个按钮先写意图；常驻看护只读意图；
    #   总停用闸由「继续」清（= 主人把开关切回运行）、由 19301 总开关停落。
    if action == "resume":
        write_intent("running", "9123 stt/resume")
        clear_gate()
    elif action == "pause":
        write_intent("paused", "9123 stt/pause")
    elif action == "stop":
        write_intent("stopped", "9123 stt/stop")
    pid = find_worker_pid()
    if action == "pause":
        if not pid:
            return {"ok": False, "msg": "识别进程没在跑"}
        write_flag("suspend")            # 先立标志：看护这一轮就不会去拉起
        ok, info = suspend_tree(pid)
        with _lock:
            _cache["suspended"] = ok
            _cache["tree"] = info.get("n", 0)
            _cache["tree_at"] = time.time()
        return {"ok": bool(ok), "pid": pid, "detail": info,
                "msg": ("已冻结 %d 个进程（含子进程）" % len(info.get("suspended", [])))
                       if ok else "冻结失败"}
    if action == "stop":
        write_flag("stop")               # 先立标志再杀 —— 反了会被看护抢跑
        ok, info = (stop_tree(pid) if pid else (True, {"killed": [], "left": [], "n": 0}))
        with _lock:
            _cache["suspended"] = True
            _cache["pid"] = None
            _cache["pid_at"] = 0.0
            _cache["tree"] = 0
        return {"ok": bool(ok), "pid": pid, "detail": info,
                "msg": ("已停止 %d 个进程，显卡已让出" % len(info.get("killed", [])))
                       if ok else ("还剩 %d 个进程没杀掉" % len(info.get("left", [])))}
    # ★2026-11-14 主人指令：继续 = 持续运行，不是「起来一下」。
    #   ① 清私有暂停标志 ② 进程不在就拉起 ③ 起【常驻】看护按意图保活。
    #   总停用闸已在函数开头 clear_gate() 清掉；自动让卡调度在路由层被挡。
    clear_flag()
    ok, info = False, {}
    if pid:
        ok, info = resume_tree(pid)
    new_pid, _logp = (0, "")
    if not pid:
        new_pid, _logp = spawn_worker()
    # 常驻看护是唯一保活者；不再 poke --once（实测会与直起 worker 竞态起第二个）。
    # spawn_worker 已把 pid 落盘，常驻看护第一轮即认得它，不会重复拉起。
    wd_new, wd_pid = ensure_watchdog()      # 常驻看护：worker 死了 20 秒内拉回
    with _lock:
        _cache["suspended"] = False
        _cache["pid"] = new_pid or None
        _cache["pid_at"] = time.time() if new_pid else 0.0
    base = ("已恢复 %d 个进程" % len(info.get("resumed", []))) if ok else \
           (("识别进程不在 → 已直接拉起 pid=%d" % new_pid) if new_pid else "识别进程在跑")
    msg = "%s ｜ 持续保活已开启（看护 pid=%d%s，20 秒一轮）" % (
        base, wd_pid, "·新起" if wd_new else "·已在")
    return {"ok": True, "pid": pid, "new_pid": new_pid,
            "watchdog_pid": wd_pid, "watchdog_new": wd_new,
            "want": "running", "log": os.path.basename(_logp) if _logp else "",
            "detail": info, "msg": msg}


# ---------- 日志解析 ----------
def latest_log():
    """选「真的有进度」的最近日志。

    ★2026-10-29 第二次踩坑（主人报「点开始一直载入中，一小时没动」）：
      看护把 worker 拉起、还没来得及识别就被停掉，会留下 ~198 字节的空壳日志
      （只有「识别启动」+「[队列] …」两行，没有任何 [i/total] 行），而它 mtime 最新。
      旧代码纯按 mtime 选 → 页面永远 done=0/0、进度条 0、速率/ETA 全空，
      主人看到的就是「一直在载入」。
      修法：按 mtime 倒序看最近 12 个，优先返回第一个能解析出 total 的；都不行才退回最新的。
    （第一次踩坑是 .err.log，那时已排掉，注释保留在下面。）
    """
    if not os.path.isdir(LOG_DIR):
        return None
    files = [os.path.join(LOG_DIR, f) for f in os.listdir(LOG_DIR)
             if f.startswith("重跑STT-") and f.endswith(".log")
             and not f.endswith(".err.log")]
    if not files:
        return None
    try:
        files.sort(key=os.path.getmtime, reverse=True)
    except OSError:
        return files[0] if files else None
    for p in files[:12]:
        try:
            if os.path.getsize(p) < 400:
                continue                       # 空壳：还没写任何一条结果
            if parse_log(p, tail_bytes=6000).get("total"):
                return p
        except OSError:
            continue
    return files[0]


def load_progress(newest):
    """从最新那份 .err.log 的 tqdm 行读出「模型加载到百分之几」。

    ★2026-10-29 主人报「点开始一直载入中，一小时没载入」的真根因之一：
      Qwen3-ASR-1.7B 冷加载实测要 215 秒（Loading checkpoint shards: 2 片，90.67 s/it）。
      这 3.5 分钟里页面 done=0、没有任何可见变化 —— 主人以为坏了，再点一次「继续」，
      每次都把加载推倒重来，于是永远卡在起点。
      这里把加载百分比读出来，页面就敢写「模型加载中 68%，约 3.5 分钟，别重复点」。
    """
    if not newest:
        return None
    ep = newest[:-4] + ".err.log" if newest.endswith(".log") else newest + ".err.log"
    if not os.path.exists(ep):
        return None
    try:
        size = os.path.getsize(ep)
        with open(ep, "rb") as f:
            f.seek(max(0, size - 4000))
            raw = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    hits = re.findall(r"Loading checkpoint shards:\s*(\d{1,3})%", raw)
    if hits:
        return int(hits[-1])
    if "100%" in raw and "checkpoint" in raw.lower():
        return 100
    return None


LINE_RE = re.compile(
    r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]\s+\[(\d+)/(\d+)\]\s+(.*)$")


def parse_log(path, tail_bytes=200000):
    if not path or not os.path.exists(path):
        return {}
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - tail_bytes))
            raw = f.read().decode("utf-8", "replace")
    except Exception:
        return {}
    lines = [x for x in raw.splitlines() if x.strip()]
    done = total = None
    ok = fail = nospeech = 0
    last = ""
    last_ts = ""
    recent = []
    for ln in lines:
        m = LINE_RE.match(ln)
        if not m:
            continue
        ts, i, n, body = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        done, total = i, n
        last, last_ts = body, ts
        if body.startswith("ok"):
            ok += 1
            secs = re.search(r"/(\d+(?:\.\d+)?)s", body)
            recent.append((i, body, float(secs.group(1)) if secs else None, ts))
        elif "无语音" in body or "无人声" in body:
            nospeech += 1
            recent.append((i, body, None, ts))
        elif body.startswith("fail") or "失败" in body:
            fail += 1
            recent.append((i, body, None, ts))
        acc = re.search(r"累计\s+ok=(\d+)\s+fail=(\d+)\s+无语音=(\d+)", body)
        if acc:
            ok, fail, nospeech = int(acc.group(1)), int(acc.group(2)), int(acc.group(3))
    recent = recent[-10:][::-1]
    return {"done": done, "total": total, "ok": ok, "fail": fail,
            "nospeech": nospeech, "last": last, "last_ts": last_ts,
            "recent": recent, "log": path}


_CFILES = _pcache("cfiles")
_CFILES.setdefault("at", 0.0)
_CFILES.setdefault("v", None)


def count_files():
    """srt 总数 / 归档数 / 今日新写。

    ★2026-12-02 性能修复（实测 /api/douyin/stt/state 卡到 60 秒超时）：
      这两个 os.walk 是无缓存的 —— 每次请求都把 J:\\抖音视频（4449 个 mp4 +
      3114 个 srt）和归档目录整盘递归一遍，前端每 15 秒刷一次就全卡住，
      连带着顶栏四灯和页面状态全部错乱。
      现在加 60 秒 TTL（与 disk_progress 同口径）：一次扫、一分钟内复用。
      「今日新写」用 60 秒延迟完全不影响判断（没人需要秒级精确）。
    """
    now = time.time()
    with _lock:
        if _CFILES["v"] and now - _CFILES["at"] < 60:
            return _CFILES["v"]
    total_srt = today_srt = archived = 0
    today0 = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    try:
        for r, _d, fs in os.walk(VIDEO_ROOT):
            if os.path.normcase(r).startswith(os.path.normcase(ARCHIVE_DIR)):
                continue
            for f in fs:
                if f.lower().endswith(".srt"):
                    total_srt += 1
                    try:
                        if os.path.getmtime(os.path.join(r, f)) >= today0:
                            today_srt += 1
                    except OSError:
                        pass
    except Exception:
        pass
    try:
        for _r, _d, fs in os.walk(ARCHIVE_DIR):
            archived += len(fs)
    except Exception:
        pass
    v = {"srt_total": total_srt, "srt_today": today_srt, "archived": archived}
    with _lock:
        _CFILES["at"] = now
        _CFILES["v"] = v
    return v


def fmt_dur(sec):
    if sec is None or sec < 0:
        return "-"
    sec = int(sec)
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m, s = divmod(sec, 60)
    if d:
        return "%d天%d小时%d分" % (d, h, m)
    if h:
        return "%d小时%d分" % (h, m)
    return "%d分%d秒" % (m, s)


_BSTATE = {"at": 0.0, "v": None}


_SEG_PROG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "数据", "STT当前块.json")


def _seg_state():
    """读块级进度：一条长视频要跑十几分钟，不显示块就等于没在动。"""
    try:
        with open(_SEG_PROG, encoding="utf-8") as fp:
            d = json.load(fp)
        if not d:
            return {}
        return {"cur_seg": d.get("seg"), "cur_seg_total": d.get("total_seg"),
                "cur_seg_at": d.get("at_sec"), "cur_dur": d.get("dur"),
                "cur_seg_sec": d.get("seg_sec"), "cur_seg_ts": d.get("ts")}
    except Exception:
        return {}


def build_state():
    """★2026-10-29 真修「一直载入中」：陈旧可用就先回，后台再刷新。

    旧版是「缓存过期 → 当次请求现算」。而一次冷算要 count_files() 扫 J 盘 +
    proc_tree() 起 powershell，空闲 1.2 秒，磁盘被 STT 压满时几十秒 ——
    tick 每 5 秒拉一次，只要有一次超过 5 秒，主人看到的就是页面常驻「载入中」。

    现在：有过期值就**立刻回旧值**并记下 stale_sec，另起一个后台线程刷新；
    同一时刻只允许一个刷新在跑。页面永远有东西可渲染。
    （旧注释说「9123 是单线程 HTTP server」是错的 —— 实测用的是
      ThreadingHTTPServer，抖音工位服务.py:461。真因是冷算超过轮询间隔。）
    """
    now = time.time()
    with _lock:
        v = _BSTATE["v"]
        fresh = v is not None and now - _BSTATE["at"] < 2.0
        busy = _BSTATE.get("busy", False)
    if fresh:
        return v
    if v is not None:
        if not busy:
            with _lock:
                _BSTATE["busy"] = True

            def _bg():
                try:
                    nv = _build_state_uncached()
                    with _lock:
                        _BSTATE["v"] = nv
                        _BSTATE["at"] = time.time()
                except Exception:
                    pass
                finally:
                    with _lock:
                        _BSTATE["busy"] = False

            threading.Thread(target=_bg, daemon=True).start()
        out = dict(v)
        out["stale_sec"] = round(now - _BSTATE["at"], 1)
        return out
    out = _build_state_uncached()
    with _lock:
        _BSTATE["at"] = time.time()
        _BSTATE["v"] = out
    return out


def _build_state_uncached():
    log = latest_log()
    st = parse_log(log)
    files = count_files()
    pid = find_worker_pid()
    alive = bool(pid)
    total = st.get("total") or 0
    done = st.get("done") or 0
    rate = eta = elapsed = None
    if st.get("log") and done:
        try:
            born = os.path.getctime(st["log"])
            elapsed = time.time() - born
            if elapsed > 30:
                rate = done / (elapsed / 60.0)
                if rate > 0:
                    eta = (total - done) / rate * 60.0
        except OSError:
            pass
    # ★2026-10-29：暂停状态以标志文件为准（跨进程、跨重启都记得）。
    #   旧版只存在内存变量 _cache["suspended"] 里，进度台一重启就忘，且看护根本不知道。
    _fl = read_flag()
    paused = bool(_fl)
    paused_at = _fl.get("paused_at") if _fl else None
    paused_h = fmt_dur(time.time() - paused_at) if paused_at else ""
    pause_mode = (_fl.get("mode") or "") if _fl else ""
    # 进程树规模：回答「我到底冻住了哪些进程」
    _tree = 0
    if pid:
        with _lock:
            if _cache.get("tree") and time.time() - _cache.get("tree_at", 0.0) < 10:
                _tree = _cache["tree"]
        if not _tree:
            _tree = len(proc_tree(pid))
            with _lock:
                _cache["tree"] = _tree
                _cache["tree_at"] = time.time()
    # ★2026-10-28 加：进度条「不动」不等于「死了」。
    #   实测第 109 条是一条 2 小时的长视频，跑了 80 分钟日志一行都没写，
    #   百分比一直钉在 3.89% —— 主人看到会以为卡死。
    #   这两个数专门回答「它还在动吗」：日志最后写入时间 + 已经多少分钟没动了。
    # ★2026-10-29：新一轮刚起来、第一条结果还没落盘时，最新那份日志只有两行（198B），
    #   被 latest_log() 跳过 → 页面会拿上一轮的日志报「5 小时没新条目」，看着像卡死。
    #   这里把「最新日志」单独算出来，用它判断「新一轮启动中」，并用它的 mtime 算 stale。
    _newest, _newest_mt = None, 0.0
    try:
        _cand = [os.path.join(LOG_DIR, f) for f in os.listdir(LOG_DIR)
                 if f.startswith("重跑STT-") and f.endswith(".log")
                 and not f.endswith(".err.log")]
        if _cand:
            _newest = max(_cand, key=os.path.getmtime)
            _newest_mt = os.path.getmtime(_newest)
    except OSError:
        _newest_mt = 0.0
    _sel = st.get("log") or ""
    _starting = bool(_newest and _sel and
                     os.path.abspath(_newest) != os.path.abspath(_sel) and
                     _newest_mt > 0 and alive and not paused)
    _lw = 0.0
    try:
        _src = _newest if (_starting and _newest) else _sel
        if _src:
            _lw = os.path.getmtime(_src)
    except OSError:
        _lw = 0.0
    _stale = (time.time() - _lw) if _lw else None
    return {
        "ok": True,
        "pid": pid, "alive": alive, "paused": paused,
        "paused_h": paused_h, "pause_mode": pause_mode, "tree": _tree,
        "done": done, "total": total,
        **_seg_state(),
        "cur": (done + 1) if total and done < total else None,
        "pct": round(done * 100.0 / total, 2) if total else 0,
        "parsed_ok": st.get("ok", 0), "fail": st.get("fail", 0),
        "nospeech": st.get("nospeech", 0),
        "last": st.get("last", ""), "last_ts": st.get("last_ts", ""),
        "recent": [{"i": i, "body": b, "sec": s, "ts": t}
                   for i, b, s, t in st.get("recent", [])],
        "log": st.get("log", ""),
        "last_write": time.strftime("%H:%M:%S", time.localtime(_lw)) if _lw else "",
        "phase": ("starting" if _starting else ("running" if alive else "idle")),
        "load_pct": (load_progress(_newest) if (_starting and alive) else None),
        "newest_log": _newest or "",
        "newest_write": (time.strftime("%H:%M:%S", time.localtime(_newest_mt))
                         if _newest_mt else ""),
        "stale_sec": _stale,
        "stale_h": fmt_dur(_stale) if _stale else "",
        "elapsed": elapsed, "elapsed_h": fmt_dur(elapsed),
        "rate": round(rate, 3) if rate else None,
        "eta": eta, "eta_h": fmt_dur(eta),
        "srt_total": files["srt_total"], "srt_today": files["srt_today"],
        "archived": files["archived"],
        "watchdog": watchdog_state(),
        "disk": disk_progress(),
        "now": time.strftime("%H:%M:%S"),
        "now_full": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>STT 全量重跑 · 进度台</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#12161c;color:#e6edf3;
font:14px/1.6 "Microsoft YaHei",system-ui,sans-serif;padding:22px}
h1{font-size:18px;margin:0 0 4px;font-weight:600}
.sub{color:#8b949e;font-size:12px;margin-bottom:18px}
.barwrap{background:#1c2230;border-radius:10px;height:34px;position:relative;overflow:hidden;
border:1px solid #2a3242}
.barfill{height:100%;background:linear-gradient(90deg,#1f6feb,#2ea043);width:0;
transition:width .6s ease}
.bartext{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
font-weight:600;font-size:15px;letter-spacing:.5px;text-shadow:0 1px 2px #000}
.row{display:flex;gap:14px;flex-wrap:wrap;margin-top:16px}
.card{flex:1 1 150px;background:#171d27;border:1px solid #232c3a;border-radius:10px;padding:12px 14px}
.card .k{color:#8b949e;font-size:12px}
.card .v{font-size:20px;font-weight:700;margin-top:2px}
.card .v small{font-size:12px;font-weight:400;color:#8b949e}
.btns{display:flex;gap:10px;margin-top:18px}
button{cursor:pointer;border:none;border-radius:8px;padding:11px 22px;font-size:14px;
font-weight:600;color:#fff;transition:.15s}
#bPause{background:#9e6a03}#bPause:hover{background:#bb7d04}
#bStop{background:#8b1f24}#bStop:hover{background:#a8252b}
#bResume{background:#238636}#bResume:hover{background:#2ea043}
button:disabled{opacity:.4;cursor:not-allowed}
.st{margin-left:auto;align-self:center;font-size:13px;padding:6px 12px;border-radius:20px}
.run{background:#133019;color:#3fb950;border:1px solid #1f6f43}
.pause{background:#3a2a08;color:#d29922;border:1px solid #6b4a08}
.dead{background:#3a1214;color:#f85149;border:1px solid #6b1a1e}
.last{background:#171d27;border:1px solid #232c3a;border-radius:10px;padding:12px 14px;
margin-top:16px;font-size:13px;color:#c9d1d9;word-break:break-all}
table{width:100%;border-collapse:collapse;margin-top:8px;font-size:12.5px}
td{padding:5px 8px;border-bottom:1px solid #1e2530;color:#aeb9c7}
th{padding:5px 8px;border-bottom:1px solid #2b3646;color:#8b949e;font-weight:600;
font-size:12px;letter-spacing:.5px;text-align:left}
td.tm{width:132px;color:#6e7681;white-space:nowrap;font-variant-numeric:tabular-nums}
td.on{width:44px;color:#6e7681}
.hint{color:#6e7681;font-size:12px;margin-top:16px;line-height:1.9}
</style>
<h1>STT 全量重跑 · 千问 1.7B</h1>
<div class="sub" id="sub">载入中…</div>

<div class="barwrap"><div class="barfill" id="fill"></div>
<div class="bartext" id="btxt">—</div></div>

<div class="row">
  <div class="card"><div class="k">速度（条/分）</div><div class="v" id="rate">—</div></div>
  <div class="card"><div class="k">预计还需</div><div class="v" id="eta">—</div></div>
  <div class="card"><div class="k">已跑时长</div><div class="v" id="elapsed">—</div></div>
  <div class="card"><div class="k">成功 / 失败 / 无人声</div><div class="v" id="cnt">—</div></div>
  <div class="card"><div class="k">今日新字幕 · 归档旧字幕</div><div class="v" id="files">—</div></div>
</div>

<div class="btns">
  <button id="bPause">⏸ 暂停（冻结）</button>
  <button id="bStop">⏹ 停止 · 让出显卡</button>
  <button id="bResume">▶ 继续</button>
  <div class="st run" id="st">—</div>
</div>
<div class="sub" style="margin-top:8px">
  服务详情（9977 端口 / 待补 / 显存 / 日志尾）→
  <a href="/douyin/sttctl" style="color:#58a6ff">STT 控制台</a>
</div>

<div class="last"><b>当前 / 最后完成：</b><span id="last">—</span></div>
<div class="last" style="padding-top:4px">
  <b>最近 10 条日志</b><span id="wd" style="float:right;font-weight:400;color:#6e7681"></span>
  <table id="rec">
    <thead><tr>
      <th style="width:150px;text-align:left">时间</th>
      <th style="width:44px;text-align:left">#</th>
      <th style="text-align:left">内容</th>
    </tr></thead>
    <tbody></tbody>
  </table>
</div>

<div class="hint">
  <b>暂停（冻结）</b>＝把整棵进程树冻住：CPU 归零、<b>显存仍占着</b>，秒回，不丢任何进度。<br>
  <b>停止 · 让出显卡</b>＝整棵树杀掉，<b>显存真正还给显卡</b>（别的程序能用），继续时从断点续跑，只重算当前那一条。<br>
  两个都会挡住看护自动拉起（标志文件，看护每轮先看它）；点<b>继续</b>即恢复。<br>
  页面每 5 秒自刷；关掉浏览器不影响后台识别。
</div>

<script>
async function j(u,o){const r=await fetch(u,o);return r.json()}
function fmt(s){if(s==null)return '—';s=Math.round(s);const d=Math.floor(s/86400);s-=d*86400;
const h=Math.floor(s/3600);s-=h*3600;const m=Math.floor(s/60);s-=m*60;
return d?`${d}天${h}小时${m}分`:(h?`${h}小时${m}分`:`${m}分${s}秒`)}
async function tick(){
 let d;try{d=await j('/api/state')}catch(e){
   document.getElementById('sub').textContent='连不上进度台服务';return}
 const done=d.done||0,total=d.total||0,pct=d.pct||0;
 document.getElementById('fill').style.width=(d.disk&&d.disk.pct||0)+'%';
 /* ★2026-10-29：进度条改用「全库真值」（磁盘 srt / mp4），不再用「本次运行」的计数 ——
    否则每次重启进度归零，主人只会看到「怎么又从头开始了」。 */
 document.getElementById('btxt').textContent=(d.disk&&d.disk.mp4)
   ?`全库已转写 ${d.disk.srt} / ${d.disk.mp4}　${d.disk.pct}%`
   :(total?`${done} / ${total}　${pct}%`:'等待日志');
 document.getElementById('sub').textContent=(d.phase==='starting')
   ? `PID ${d.pid||'—'}　● 新一轮已启动（${d.newest_write||'—'}）　`
     + (d.load_pct!=null
        ? `模型加载中 ${d.load_pct}%（冷加载实测约 3.5 分钟）—— 这段没进度是正常的，别重复点「继续」`
        : `模型加载 / 首条识别中（冷加载实测约 3.5 分钟），第一条结果落盘后进度才开始跳`)
   : `PID ${d.pid||'—'}　第 ${d.cur||'—'} 条处理中（队列 ${total}，已做的不会重做）`
     + ((d.cur_seg&&d.cur_seg_total)?`　分块 ${d.cur_seg}/${d.cur_seg_total} · 已到 ${Math.round(d.cur_seg_at||0)}s/${Math.round(d.cur_dur||0)}s（本块 ${(d.cur_seg_sec||0).toFixed(1)}s）`:'')
     + `　日志最后写入 ${d.last_write||'—'}　刷新 ${d.now}`;
 /* ★2026-10-28：长视频会连续几十分钟不写日志，百分比钉住不动。
    这里必须把「多少分钟没动」写出来，否则主人只会以为卡死了。
    ★2026-10-29：新一轮刚起（phase=starting）时不许报这条 —— 那时旧日志本来就停着，
    报「X 小时没新条目」全是误报，主人会以为又卡死了。 */
 (function(){var s=d.stale_sec||0,el=document.getElementById('sub');
  if(d.phase!=='starting'&&s>900){el.textContent+='　⚠ 已 '+Math.round(s/60)+' 分钟没新条目（长视频在分块识别，不是卡死）';
    el.style.color='#d29922';}else{el.style.color='';}})();
 document.getElementById('rate').textContent=d.rate?d.rate.toFixed(2):'—';
 document.getElementById('eta').textContent=d.eta?fmt(d.eta):'—';
 document.getElementById('elapsed').textContent=d.elapsed_h||'—';
 document.getElementById('cnt').textContent=`${d.parsed_ok} / ${d.fail} / ${d.nospeech}`;
 document.getElementById('files').innerHTML=`${d.srt_today} <small>·</small> ${d.archived}`;
 document.getElementById('last').textContent=(d.last_ts?d.last_ts+'　':'')+(d.last||'—');
 const st=document.getElementById('st'),pz=d.paused,dead=!d.alive;
 if(pz&&dead){st.className='st dead';st.textContent='⏹ 已停止（显卡已让出 '+d.paused_h+'）';}
 else if(pz){st.className='st pause';st.textContent='⏸ 已暂停（冻结 '+d.paused_h+'）';}
 else if(dead){st.className='st dead';st.textContent='■ 未在运行';}
 else{st.className='st run';st.textContent='● 运行中 · '+d.tree+' 个进程';}
 document.getElementById('bPause').disabled=!d.alive||pz;
 document.getElementById('bStop').disabled=dead&&!pz;
 document.getElementById('bResume').disabled=!pz&&!dead;
 const tb=document.querySelector('#rec tbody');tb.innerHTML='';
 (d.recent||[]).forEach(r=>{const tr=document.createElement('tr');
  tr.innerHTML=`<td class="tm">${r.ts||'—'}</td><td class="on">${r.i}</td><td>${r.body}</td>`;
  tb.appendChild(tr)});
 /* ★2026-10-29：看护状态直接写在页面上 —— 否则「继续」按下去没反应时，
    没人知道是看护死了还是识别死了。 */
 (function(){const w=d.watchdog||{},el=document.getElementById('wd');
  if(!el)return;
  if(w.alive){el.textContent='看护在线 · 最后心跳 '+w.at;el.style.color='#6e7681';}
  else{el.textContent='⚠ 看护已停'
    +(w.ago?'（'+Math.round(w.ago/60)+' 分钟没心跳）':'')
    +' · 「继续」仍可手动拉起';el.style.color='#d29922';}})();
}
async function act(a){
 const m={pause:'bPause',stop:'bStop',resume:'bResume'};
 const btn=document.getElementById(m[a]);if(btn)btn.disabled=true;
 try{const r=await j('/api/'+a,{method:'POST'});
  if(!r.ok)alert((r.msg||'失败')+(r.detail?' '+JSON.stringify(r.detail):''))}
 catch(e){alert('请求失败')}
 setTimeout(tick,600)
}
document.getElementById('bPause').onclick=()=>act('pause');
document.getElementById('bStop').onclick=()=>{
 if(confirm('停止识别并让出显卡？　· 已完成的不重做　· 正在算的那一条会重算　· 看护不会自动拉起，点「继续」才恢复'))act('stop')};
document.getElementById('bResume').onclick=()=>act('resume');
tick();setInterval(tick,5000);
</script></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif p == "/api/state":
            try:
                self._send(200, json.dumps(build_state(), ensure_ascii=False))
            except Exception as e:
                self._send(500, json.dumps({"ok": False, "msg": str(e)}, ensure_ascii=False))
        else:
            self._send(404, '{"ok":false,"msg":"not found"}')

    def do_POST(self):
        p = self.path.split("?")[0]
        _act = {"pause": "pause", "stop": "stop", "resume": "resume"}.get(p.rsplit("/", 1)[-1])
        if _act:
            try:
                r = do_action(_act)
            except Exception as ex:
                r = {"ok": False, "msg": "动作失败: %s" % ex}
            self._send(200, json.dumps(r, ensure_ascii=False))
            return
        self._send(404, '{"ok":false,"msg":"not found"}')


def main():
    global PORT
    if "--port" in sys.argv:
        PORT = int(sys.argv[sys.argv.index("--port") + 1])
    os.makedirs(os.path.join(ROOT, "数据"), exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print("STT 进度台: http://127.0.0.1:%d/" % PORT)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
