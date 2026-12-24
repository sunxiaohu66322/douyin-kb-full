# -*- coding: utf-8 -*-
"""
抖音知识库 · 面板后端（挂在重建车间 9100 上，不新开端口）

三段职责，对应页面三栏：
  下载          —— 把链接喂给 douyin_cli_pipeline（下载 mp4 + STT 出 srt）
  知识库转换    —— 把本地视频/字幕交给豆包做分析（batch_collect / doubao）
  知识库整理    —— 读 collection.db，检索、打标、导出

设计约束（与拆书车间一致，改动前先读）：
  * 本模块**每个请求**由 拆书服务器.py 用 spec_from_file_location 重新加载，
    所以**不要在这里放跨请求的模块级状态** —— 进程级注册表放在 _DOUYIN_STATE 里
    （见 sys.modules 复用），否则「接口回 ok 但进度永远不动」。
  * 子进程一律走 CREATE_NO_WINDOW，否则 pythonw 父进程会闪黑框。
  * 只读路径全部写死成本文件常量；写入只允许落在 产物目录 与 collection.db。
"""

import os
import re
import sys
import json
import time
import sqlite3
import threading
import subprocess
import urllib.request
import urllib.error
from datetime import datetime, timedelta
from urllib.parse import unquote, urlparse, parse_qs

# ── 路径 ────────────────────────────────────────────────────────────────
DOUYIN_DIR = r"D:\SimonApp\douyin-downloader"
PYENV = r"F:\pyenvs\douyin\Scripts\python.exe"
COLLECTION_DB = os.path.join(DOUYIN_DIR, "collection.db")
CONFIG_INI = os.path.join(DOUYIN_DIR, "config.ini")
LINKS_JSON = os.path.join(DOUYIN_DIR, "收藏链接.json")
STT_BASE = "http://127.0.0.1:9977"
STT_LAUNCHER = os.path.join(DOUYIN_DIR, "qi-dong-STT.cmd")
LOG_DIR = os.path.join(DOUYIN_DIR, "logs")

# 主人 6 月那个「抖音收藏转知识库」项目的库（挂机采集用；只读）
FAV_DB = (r"G:\Users\Administrator\Documents\抖音收藏转知识库"
          r"\db\douyin_kb.sqlite")

# 产物目录：与 config.ini 的 path 一致（读不到就退回默认）
DEFAULT_OUT = r"J:\抖音视频"

# ── 进程级状态注册表 ────────────────────────────────────────────────────
# 为什么不用模块级变量：拆书服务器.py 每个请求 exec_module 一次，
# 模块级变量每个请求都是新的，POST 线程写的 GET 读不到。
_STATE_KEY = "_douyin_panel_state"
if _STATE_KEY not in sys.modules:
    sys.modules[_STATE_KEY] = {
        "job": None,        # 最近启动的那个任务（兼容旧读点）
        "jobs": {},         # 2026-10-23 按槽位分开：{slot: job}，不同槽可并行
        "lock": threading.Lock(),
        "seq": 0,
    }
ST = sys.modules[_STATE_KEY]


# ── 小工具 ──────────────────────────────────────────────────────────────
def _no_window():
    """Windows: 不许闪控制台黑框。"""
    if os.name != "nt":
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _read_ini_path():
    try:
        import configparser
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(CONFIG_INI, encoding="utf-8")
        if "main" in cp:
            return cp["main"].get("path", DEFAULT_OUT) or DEFAULT_OUT
    except Exception:
        pass
    return DEFAULT_OUT


def _cookie_expiry():
    """从配置里的 cookie 估算到期时间；估不出就返回 None。
    抖音的 sid_guard 形如 <value>|<ts>|<ttl>|<GMT>，值可能被 URL 编码（%7C）。
    真源是 douyin_cookies.json；config.ini 只是同步过去的副本。"""
    import urllib.parse
    cookie = ""
    try:
        import configparser
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(CONFIG_INI, encoding="utf-8")
        cookie = cp["main"].get("cookie", "") if "main" in cp else ""
    except Exception:
        return None, 0
    if not cookie:
        return None, 0
    m = re.search(r"sid_guard=([^;|]+)\|(\d+)\|(\d+)", cookie)
    if not m:
        # 再试 URL 解码后的形状
        m = re.search(r"sid_guard=([^;]+?)(?:;\s|$)", cookie)
        if m:
            v = urllib.parse.unquote(m.group(1))
            m2 = re.match(r"^[^|]+\|(\d+)\|(\d+)", v)
            if m2:
                ts, ttl = int(m2.group(1)), int(m2.group(2))
                exp = ts + ttl
                return (datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M"), exp)
        return None, 0
    ts, ttl = int(m.group(2)), int(m.group(3))
    exp = ts + ttl
    return (datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M"), exp)


def _stt_alive():
    try:
        import urllib.request
        with urllib.request.urlopen(STT_BASE + "/", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


# ══════════════ STT 控制台（2026-10-26）══════════════
# 为什么建它：在此之前 STT 只有一个「启动」按钮，没有任何入口能看到
# 「它现在在干什么、跑到第几条、能不能停下」。2026-10-26 实测的后果是：
# STT 在 03:43 崩掉后，正在跑的补字幕**没有任何感知**，把之后 45 个好视频
# 逐条判成"视频本身没有音轨"并写进 无音轨.json —— 永久跳过。
# 所以这个控制台要做的不只是"能启动"，而是**能看见 + 能随时停**。
_CREATE_NO_WINDOW = 0x08000000


# ★2026-12-23：进程内读 GPU（NVML），替代 nvidia-smi。
# 为什么必须换：nvidia-smi 是控制台程序，每次调用都会建控制台窗口。
# 本机实测，即使加了 CREATE_NO_WINDOW，窗口仍会被创建并闪一下
# （火绒 HIPS 在进程创建阶段介入，把无窗标志削掉了）。
# NVML 是加载 nvml.dll 的进程内调用 —— 没有子进程，也就没有窗口。
def _gpu_stat():
    try:
        _p = os.path.join(os.path.abspath(os.path.join(HERE, "..")),
                          "本地服务控制中心")
        if _p not in sys.path:
            sys.path.insert(0, _p)
        from gpuinfo import gpu_stat
        return gpu_stat()
    except Exception:
        return None


def _stt_ctl_paths():
    """视频知识库那份补字幕脚本的相关路径（集中一处，别散落）。"""
    root = os.path.abspath(os.path.join(HERE, "..", "视频知识库"))
    return {
        "root":   root,
        "script": os.path.join(root, "补字幕.py"),
        "pause":  os.path.join(root, "数据", "STT暂停.flag"),
        "status": os.path.join(root, "数据", "补字幕状态.json"),
        "noaudio": os.path.join(root, "数据", "无音轨.json"),
        "logs":   os.path.join(root, "logs"),
    }


def _pid_alive(pid):
    """进程还在不在。用 os.kill(pid, 0) —— 不依赖 psutil。"""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False
    except Exception:
        return False


_PORT_OWNER_CACHE = {}


def _port_owner(port, ttl=30.0):
    """端口监听者的 PID（查不到返回 0，不抛）。

    ★2026-10-29：实测起一个 powershell 只为读一个监听 PID 要 **2.37 秒**
    （纯进程冷启动），而端口属主几十秒内不会变 —— 加 30 秒缓存。
    """
    now = time.time()
    hit = _PORT_OWNER_CACHE.get(int(port))
    if hit and now - hit[0] < ttl:
        return hit[1]
    pid = 0
    # ★2026-12-23：改用 psutil 在进程内查端口属主，不再起 powershell。
    # 原来这里每次 2.37 秒冷启动，而且本机加了无窗标志仍会闪窗。
    try:
        import psutil as _psu
        for _c in _psu.net_connections(kind="inet"):
            try:
                if _c.laddr and _c.laddr.port == int(port) and _c.status == "LISTEN":
                    pid = int(_c.pid or 0)
                    break
            except Exception:
                continue
    except Exception:
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(Get-NetTCPConnection -LocalPort %d -State Listen "
                                "-ErrorAction SilentlyContinue | Select-Object -First 1)"
                                ".OwningProcess" % int(port)],
                               capture_output=True, text=True, timeout=12,
                               creationflags=_CREATE_NO_WINDOW)
            s = (r.stdout or "").strip()
            pid = int(s) if s.isdigit() else 0
        except Exception:
            pid = 0
    _PORT_OWNER_CACHE[int(port)] = (now, pid)
    return pid


_PROCTIME_CACHE = {}


def _proc_start_time(pid):
    """进程启动时间串（查不到返回空串；同一个 PID 只查一次，进程活着它就不会变）。"""
    if not pid:
        return ""
    if pid in _PROCTIME_CACHE:
        return _PROCTIME_CACHE[pid]
    try:
        # ★2026-12-23：改用 psutil 取启动时间，不再起 powershell。
        import psutil as _psu
        import time as _t
        val = _t.strftime("%Y-%m-%d %H:%M:%S",
                          _t.localtime(_psu.Process(int(pid)).create_time()))
    except Exception:
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "try{(Get-Process -Id %d).StartTime.ToString('yyyy-MM-dd HH:mm:ss')}catch{''}"
                                % int(pid)],
                               capture_output=True, text=True, timeout=12,
                               creationflags=_CREATE_NO_WINDOW)
            val = (r.stdout or "").strip()
        except Exception:
            val = ""
    _PROCTIME_CACHE[pid] = val
    return val


_PENDING_CACHE = {"at": 0.0, "n": 0}


def _iter_files(root, prune_prefix="_旧"):
    """一次目录枚举走完全部文件，返回 DirEntry。

    ★2026-10-29 真修「一直载入中」：旧写法扫完目录还要对 4042 个 mp4 **逐个**
    os.path.exists + os.path.getsize 再探一次盘。盘空闲时这只要 1.0 秒，
    但 STT 正在读大视频、J 盘排队时，每个探测都要等几十毫秒，一次请求能拖到
    30 秒以上直接超时 —— 页面就一直停在「加载中…」。
    DirEntry 的 is_dir / stat 走的是列目录时已经拿到的目录项缓存，
    属于**同一次枚举**，不再发第二次探测。
    """
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if not e.name.startswith(prune_prefix):
                                stack.append(e.path)
                        else:
                            yield e
                    except OSError:
                        pass
        except OSError:
            pass


def _stt_pending_count(max_age=30):
    """缺字幕的 mp4 数量（单次枚举，带 30 秒缓存）。"""
    now = time.time()
    if now - _PENDING_CACHE["at"] < max_age:
        return _PENDING_CACHE["n"]
    P = _stt_ctl_paths()
    try:
        with open(P["noaudio"], "r", encoding="utf-8") as f:
            skip = set(json.load(f) or [])
    except Exception:
        skip = set()
    # 第一遍：一次枚举同时收「有效字幕的完整主干路径」和「全部 mp4 的完整路径」。
    # 必须用完整路径配对 —— 同名的 mp4/srt 可能分布在不同子目录，按文件名配会误判。
    have = set()
    mp4s = []
    try:
        for e in _iter_files(r"J:\抖音视频"):
            low = e.name.lower()
            if low.endswith(".srt"):
                try:
                    if e.stat(follow_symlinks=False).st_size > 20:
                        have.add(os.path.normcase(e.path[:-4]))
                except OSError:
                    pass
            elif low.endswith(".mp4"):
                mp4s.append(e)
    except Exception:
        pass
    n = 0
    for e in mp4s:
        if e.name in skip:
            continue
        if os.path.normcase(e.path[:-4]) in have:
            continue
        n += 1
    _PENDING_CACHE["at"] = now
    _PENDING_CACHE["n"] = n
    return n


def _newest_log(d):
    """目录里最新的 .log 文件（没有返回空串）。"""
    try:
        fs = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".log")]
        if not fs:
            return ""
        return max(fs, key=os.path.getmtime)
    except Exception:
        return ""


def _tail(path, n=40):
    """读文件最后 n 行（文件不存在返回空列表，不抛）。"""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return [x.rstrip("\r\n") for x in lines[-int(n):]]
    except Exception as ex:
        return ["[读取失败] %s" % ex]


def _stt_ctl_status():
    """控制台一次拉全：服务 / 任务 / 待补 / 显存 / 日志尾巴。"""
    P = _stt_ctl_paths()
    out = {"ok": True, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

    # ① STT 服务
    alive = _stt_alive()
    spid = _port_owner(9977)
    out["service"] = {
        "alive": alive, "port": 9977, "pid": spid,
        "since": _proc_start_time(spid) if spid else "",
    }

    # ② 补字幕任务
    st = {}
    try:
        with open(P["status"], "r", encoding="utf-8") as f:
            st = json.load(f) or {}
    except FileNotFoundError:
        st = {"state": "idle"}
    except Exception as ex:
        st = {"state": "unknown", "error": str(ex)[:120]}

    # ★状态文件说 running 但进程没了 → 必须如实改口，不能沿用旧状态骗人
    tpid = 0
    try:
        tpid = int(st.get("pid") or 0)
    except Exception:
        tpid = 0
    if tpid and st.get("state") in ("running", "paused"):
        if not _pid_alive(tpid):
            st["state"] = "dead"
            st["note"] = "进程已不在（可能崩了或被停掉）"
    st["pid"] = tpid
    st["paused_flag"] = os.path.exists(P["pause"])
    if st["paused_flag"] and st.get("state") == "running":
        st["state"] = "pausing"          # 正在等当前这条转完
    out["task"] = st

    # ③ 待补 / 无音轨
    try:
        with open(P["noaudio"], "r", encoding="utf-8") as f:
            out["noaudio_count"] = len(json.load(f) or [])
    except Exception:
        out["noaudio_count"] = 0
    out["pending"] = _stt_pending_count()

    # ④ 显存（STT 能不能跑，看这一行就够）
    # ★2026-12-23：改走 NVML 进程内读。原来起 nvidia-smi —— 哪怕带了
    # CREATE_NO_WINDOW，在这台机器上仍会闪可见窗口（火绒 HIPS 削掉了无窗标志）。
    # NVML 是加载 nvml.dll，没有子进程，绝对不会弹。
    try:
        _s = _gpu_stat()
        if _s and _s.get("mem_total"):
            out["gpu"] = {"used_mb": int(_s.get("mem_used") or 0),
                          "total_mb": int(_s["mem_total"])}
        else:
            import subprocess as _sp
            r = _sp.run(["nvidia-smi", "--query-gpu=memory.used,memory.total",
                         "--format=csv,noheader,nounits"],
                        capture_output=True, text=True, timeout=8,
                        creationflags=_CREATE_NO_WINDOW)
            parts = [x.strip() for x in (r.stdout or "").strip().split(",")]
            out["gpu"] = ({"used_mb": int(parts[0]), "total_mb": int(parts[1])}
                          if len(parts) == 2 and parts[0].isdigit() else None)
    except Exception:
        out["gpu"] = None

    # ⑤ 日志尾巴
    out["log_file"] = _newest_log(P["logs"])
    out["log_tail"] = _tail(out["log_file"], 40)
    return out


_STT_STATUS_CACHE = {"at": 0.0, "v": None, "busy": False}


def _stt_ctl_status_cached(ttl=6.0):
    """★2026-10-29 真修「一直载入中」：改成「陈旧可用就先回，后台再刷新」。

    上一版只把 ttl 设成 3 秒，而控制台前端正好每 3 秒轮询一次 ——
    ttl 和轮询间隔相等，等于**每次都是冷算**，缓存形同虚设。
    冷算 _stt_ctl_status() 空闲时要 3.0–4.2 秒，J 盘被 STT 压满时（它一边读
    大视频、我这边一边对 4042 个文件逐个发 exists 探测）能拖到 30 秒以上
    直接超时 —— 这就是主人看到的「连状态都还没连上」。

    现在的规则：
      · ttl 内 —— 直接回缓存；
      · 超过 ttl —— **立刻回上一次的值**（哪怕旧），另起一个后台线程去刷新；
      · 同一时刻只允许一个刷新在跑（busy 闸门），不会越点越多把机器压死；
      · 服务刚上线、一次都没算过 —— 只能现算，仅此一次。
    所以页面永远有数据可渲染，「加载中…」只会出现一瞬，不会常驻。

    另注：本文件旧注释写「9123 是单线程 HTTP server」是**错的** ——
    实测抖音工位服务.py:461 用的是 ThreadingHTTPServer。真正的原因就是上面的
    「ttl == 轮询间隔」+ 冷算超过间隔，不是排队。
    """
    now = time.time()
    v = _STT_STATUS_CACHE["v"]
    if v is not None and now - _STT_STATUS_CACHE["at"] < ttl:
        return v
    if v is not None:
        # 有旧值：先给旧的，后台刷新
        if not _STT_STATUS_CACHE["busy"]:
            _STT_STATUS_CACHE["busy"] = True

            def _bg():
                try:
                    nv = _stt_ctl_status()
                    _STT_STATUS_CACHE["v"] = nv
                    _STT_STATUS_CACHE["at"] = time.time()
                except Exception:
                    pass
                finally:
                    _STT_STATUS_CACHE["busy"] = False

            threading.Thread(target=_bg, daemon=True).start()
        out = dict(v)
        out["stale_sec"] = round(now - _STT_STATUS_CACHE["at"], 1)
        return out
    try:
        nv = _stt_ctl_status()
    except Exception as ex:
        return {"ok": False, "error": str(ex)[:200]}
    _STT_STATUS_CACHE["at"] = time.time()
    _STT_STATUS_CACHE["v"] = nv
    return nv


def _stt_ctl_action(act, data=None):
    """控制台动作。每个动作都返回 {ok, msg}，失败说明原因，不静默。

    ★2026-11-06 修「两边开关都控制不了」：
      本机真正在占卡转写的是 **Qwen3-ASR-1.7B**（重建车间\\_批量识别.py，
      由 _stt进度台.py 的进程树管理），**不是 9977 的 faster-whisper**。
      旧版 start_service / stop_service 只去查 9977 端口 —— 它根本没监听，
      于是每个动作都回「本来就没在监听」= 按了没反应。
      现在服务级动作一律转到进度台 do_action（唯一真实开关），
      9977 那套只保留给 whisper 引擎作兼容，不再是主路径。
    """
    data = data or {}
    # ★2026-11-10 总开关唯一（主人当轮指令）：J:\AI\state\停用\stt.stop 为唯一权威，
    #   优先于 数据\STT_通宵.flag 的临时通宵意图。总闸在 → qwen_stop 必须真停整棵
    #   进程树并回真值，不许再被「通宵运行中：已忽略」判成假成功
    #   （19301 曾显示「已关闭」而 9977 还在跑 / 落了假闸）。
    #   总闸不存在时保持原行为：不落闸、不强停，通宵免疫照旧。
    _stt_gate = os.path.join(r"J:\AI\state\停用", "stt.stop")
    # ★Lead 2026-11-10 16:55：force=19301 手动点「停」的显式授权 —— 它有权先落闸，
    # 因为主人这一下就是要真停。core-fix 把落闸挪到「动作成功后」（防假成功），
    # 而下面强停分支的判据是「闸已存在」→ 两者叠加会形成时序死锁（先点启动清了闸，
    # 再点停时闸还没落，9123 又退回通宵免疫）。改由 force 在动作发起前落闸解死锁。
    # 外部自动让卡调度不发 force，不在这里落闸，不会误杀。
    if act == "qwen_stop" and bool(data.get("force")):
        try:
            os.makedirs(r"J:\AI\state\停用", exist_ok=True)
            with open(_stt_gate, "w", encoding="utf-8") as _gf:
                # ★2026-12-02 修正假署名：原来这里硬编码写「19301 models_act
                #   stt stop（手动授权）」，于是总闸里永远显示是 19301 干的 ——
                #   排查时被这句话误导，以为是模型页在自动停 STT。
                #   实际写这个文件的一直是 9123 自己（收到外部 force 请求）。
                #   改成如实记录：谁请求的、带没带 force。
                _gf.write("%s\t9123 qwen_stop force=%s（请求方=%s）"
                          % (time.strftime("%Y-%m-%d %H:%M:%S"),
                             bool(data.get("force")),
                             str(data.get("by") or data.get("src") or "未标注")))
            # ★2026-11-14：总开关停是唯一允许的中途停止 —— 同步写运行意图，
            #   否则常驻看护按 want=running 会在 20 秒内把它拉回，总开关形同虚设。
            _ip = os.path.join(HERE, "数据", "STT_运行意图.json")
            with open(_ip, "w", encoding="utf-8") as _if:
                json.dump({"want": "stopped", "at": time.strftime("%F %T"),
                           "by": "19301 总开关"}, _if, ensure_ascii=False)
        except Exception:
            pass
    # ★2026-11-14 主人：「除非我的总开关改了，否则不允许它跑到一半停掉」。
    #   19301 手动停必带 force（上面那段）；不带 force 的 qwen_stop 只可能来自
    #   外部自动让卡调度 / 旧动作名，持续运行意图下一律忽略，不落闸、不杀树。
    #   9123 进度台三按钮走 /api/douyin/stt/* 直连 do_action，不经过这里，不受影响。
    if act == "qwen_stop" and not bool(data.get("force")):
        try:
            _ip = os.path.join(HERE, "数据", "STT_运行意图.json")
            _want = ""
            if os.path.exists(_ip):
                with open(_ip, "r", encoding="utf-8") as _f:
                    _want = (json.load(_f) or {}).get("want") or ""
        except Exception:
            _want = ""
        if _want == "running":
            return {"ok": True, "ignored": True,
                    "msg": "持续运行中：已忽略本次停止请求（只有 9123 进度台按钮或 19301 总开关可停）"}
    # qwen_start = 19301 手动「启用」：先清总闸；do_action("resume") 随后写
    # want=running + 起常驻看护，持续保活随之建立。
    if act == "qwen_start":
        try:
            if os.path.exists(_stt_gate):
                os.remove(_stt_gate)
        except Exception:
            pass
    # 19301 总控台转发的四个动作 → 进度台唯一实现（整棵进程树 + 暂停标志）
    if act in ("qwen_stop", "qwen_pause", "qwen_resume", "qwen_start"):
        m = _stt_prog_mod()
        if m is None:
            return {"ok": False, "msg": "进度台模块加载失败"}
        a = {"qwen_stop": "stop", "qwen_pause": "pause",
             "qwen_resume": "resume", "qwen_start": "resume"}[act]
        try:
            r = m.do_action(a)
            out = {"ok": bool(r.get("ok")), "msg": r.get("msg") or "",
                   "pid": r.get("pid"), "detail": r.get("detail")}
            # 总闸在 + qwen_stop：进度台若仍被通宵免疫判「已忽略」（旧版本/未重启）
            # → 走底层强停整棵进程树，回真值 + 一行人话说明，杜绝假成功。
            if act == "qwen_stop" and os.path.exists(_stt_gate):
                # ★Lead 2026-11-10 16:55 补最后一环 ─────────────────────────
                # 占着 9977 的常常是 stt-server.exe（faster-whisper 兼容引擎，
                # 实测 PID 10800），而进度台管的 worker（_批量识别.py /
                # Qwen3-ASR-1.7B）此刻可能根本没在跑 → find_worker_pid()=None
                # → stop_tree(None) 回「已停止 0 个进程」判成功，9977 一个字节没碰。
                # 这就是「点了关闭、页面说关了、9977 还在」的最后一环。
                # 白名单硬约束：只杀「9977 端口属主 且 进程名 stt-server」，
                # 绝不按名字横扫（35B 也叫 llama-server，不在此列）。
                _eng = _port_owner(9977)
                _eng_killed = []
                if _eng:
                    try:
                        _tl = subprocess.run(
                            ["tasklist", "/FI", "PID eq %d" % _eng, "/NH"],
                            capture_output=True, text=True, timeout=8,
                            encoding="mbcs", errors="replace",
                            creationflags=_CREATE_NO_WINDOW)
                        _tl_l = (_tl.stdout or "").lower()
                        # ★2026-12-04 主人报「关了过一会儿又在」的根因：
                        #   本机 9977 的属主不是 stt-server.exe，而是
                        #   C:\Python311\pythonw.exe -X utf8 start.py（F:\stt-20250805）。
                        #   旧判据只认 "stt-server"，于是这支进程永远不被杀 ——
                        #   页面按 Qwen worker 报「已停止」，而 9977 从 12-03 起一直活着，
                        #   看起来就像「关了又自动起来」。它不是重启，是压根没死。
                        # 判据放宽成两条，但仍逐个验身，绝不按名字横扫：
                        #   ① 进程名含 stt-server ② 命令行确实是 F:\stt-20250805\start.py
                        _is_stt = ("stt-server" in _tl_l)
                        if not _is_stt:
                            try:
                                # ★2026-12-23：psutil 读命令行，不起 powershell
                                import psutil as _psu
                                _cl = " ".join(_psu.Process(int(_eng)).cmdline()).lower()
                                _is_stt = ("start.py" in _cl and "python" in _cl)
                            except Exception:
                                _is_stt = False
                        if _is_stt:
                            subprocess.run(["taskkill", "/F", "/T", "/PID", str(_eng)],
                                           capture_output=True, timeout=20,
                                           creationflags=_CREATE_NO_WINDOW)
                            _eng_killed.append(_eng)
                    except Exception:
                        pass
                _msg = out["msg"] or ""
                if (not out["ok"]) or "忽略" in _msg or "通宵" in _msg or not _eng:
                    try:
                        _p = m.find_worker_pid()
                        m.write_flag("stop")
                        _ok2, _info2 = (m.stop_tree(_p) if _p
                                        else (True, {"killed": [], "left": [], "n": 0}))
                        out["pid"] = _p
                        out["detail"] = dict(_info2 or {}, **{"9977引擎": _eng_killed})
                    except Exception as _ex2:
                        out["detail"] = {"进度台": str(_ex2), "9977引擎": _eng_killed}
                # 铁律 18：判「成了」只认目标自证 —— 9977 不再监听才算真停。
                # ★Lead 16:58：进程退出 / CUDA 异步归还有延迟，单次 0.8 秒判会
                # 把「其实已经停掉」误报成失败（实测：返回 ok:false，但 2 秒后
                # 9977=0、stt-server 进程数=0）。改成最多 10 秒轮询，容许它慢。
                _left = None
                for _i in range(20):
                    time.sleep(0.5)
                    _left = _port_owner(9977)
                    if not _left:
                        break
                # ★2026-11-14：成功判据改为「运行意图 stopped + Qwen worker 真停」。
                #   9977 是旧 faster-whisper 兼容引擎（常驻 pythonw 25228），与
                #   本轮 Qwen3-ASR-1.7B 是两条链；拿它的端口当失败会让总开关停
                #   报「没停干净」，而主人要停的 worker 其实早停了。只作附注。
                _want = ""
                try:
                    _ip = os.path.join(HERE, "数据", "STT_运行意图.json")
                    if os.path.exists(_ip):
                        with open(_ip, "r", encoding="utf-8") as _f:
                            _want = (json.load(_f) or {}).get("want") or ""
                except Exception:
                    pass
                _worker_left = None
                try:
                    _worker_left = m.find_worker_pid()
                except Exception:
                    pass
                out["ok"] = bool(_want == "stopped" and not _worker_left)
                out["msg"] = ("已按总开关停止：运行意图 stopped，Qwen 识别进程已停；"
                              "常驻看护不再拉起，已出字幕保留，点继续/启用可续跑"
                              if out["ok"] else
                              "总开关停止未完全生效：want=%s，残留 worker=%s"
                              % (_want or "?", _worker_left))
                out["engine_9977"] = ("仍在监听 PID %d（旧兼容引擎，不影响本轮停止）" % _left
                                      if _left else "已释放")
            return out
        except Exception as ex:
            return {"ok": False, "msg": "动作失败：%s" % ex}

    # 旧动作名兼容：19301 老版本发的是 start_service / stop_service
    if act == "stop_service":
        return _stt_ctl_action("qwen_stop", data)
    if act == "start_service":
        return _stt_ctl_action("qwen_start", data)
    if act in ("pause", "resume", "stop_task", "start_task"):
        a = {"pause": "qwen_pause", "resume": "qwen_resume",
             "stop_task": "qwen_stop", "start_task": "qwen_start"}[act]
        return _stt_ctl_action(a, data)

    P = _stt_ctl_paths()

    # ── 9977 faster-whisper 兼容分支（旧引擎，当前没在用）──
    if act == "start_service":
        if _stt_alive():
            return {"ok": True, "msg": "STT 已经在跑（端口 9977）"}
        try:
            subprocess.Popen(["cmd", "/c", STT_LAUNCHER], cwd=DOUYIN_DIR,
                             creationflags=_no_window(),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as ex:
            return {"ok": False, "msg": "拉起失败：%s" % ex}
        for _ in range(40):
            time.sleep(3)
            if _stt_alive():
                return {"ok": True, "msg": "STT 已就绪（等了 %d 秒）" % ((_ + 1) * 3)}
        return {"ok": False, "msg": "等了 120 秒 9977 还没起来，去看 logs"}

    # ── 停止 STT 服务 ──
    if act == "stop_service":
        pid = _port_owner(9977)
        if not pid:
            return {"ok": True, "msg": "9977 本来就没在监听"}
        # ★正在转写的不许停 —— 停了当前这条就白跑，而且补字幕会立刻开始
        #   把后面每一条判成"无音轨"（2026-10-26 那 45 条就是这么来的）
        st = {}
        try:
            with open(P["status"], "r", encoding="utf-8") as f:
                st = json.load(f) or {}
        except Exception:
            pass
        if st.get("state") == "running" and _pid_alive(int(st.get("pid") or 0)):
            if not data.get("force"):
                return {"ok": False,
                        "msg": "补字幕正在跑（第 %s/%s 条），先「暂停」或「停止任务」再停服务"
                               % (st.get("done", "?"), st.get("total", "?"))}
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=20,
                           creationflags=_CREATE_NO_WINDOW)
        except Exception as ex:
            return {"ok": False, "msg": "停止失败：%s" % ex}
        time.sleep(1)
        return {"ok": True, "msg": "STT 已停止（原 PID %d）" % pid}

    # ── 启动补字幕任务 ──
    if act == "start_task":
        if not _stt_alive():
            return {"ok": False, "msg": "STT 没在跑，先「启动服务」"}
        st = {}
        try:
            with open(P["status"], "r", encoding="utf-8") as f:
                st = json.load(f) or {}
        except Exception:
            pass
        if st.get("state") in ("running", "paused") and _pid_alive(int(st.get("pid") or 0)):
            return {"ok": False, "msg": "已经有一个补字幕在跑（PID %s）" % st.get("pid")}
        # 起任务前先把暂停开关清掉（否则一起来就停住）
        try:
            if os.path.exists(P["pause"]):
                os.remove(P["pause"])
        except Exception:
            pass
        cmd = [PYENV, P["script"], "--dir", r"J:\抖音视频"]
        lim = int(data.get("limit") or 0)
        if lim > 0:
            cmd += ["--limit", str(lim)]
        try:
            p = subprocess.Popen(cmd, cwd=P["root"],
                                 creationflags=_no_window(),
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception as ex:
            return {"ok": False, "msg": "启动失败：%s" % ex}
        return {"ok": True, "msg": "补字幕已启动（PID %d）%s"
                                    % (p.pid, "，只跑 %d 条" % lim if lim else "")}

    # ── 暂停（等当前这条转完才停，不打断）──
    if act == "pause":
        try:
            os.makedirs(os.path.dirname(P["pause"]), exist_ok=True)
            with open(P["pause"], "w", encoding="utf-8") as f:
                f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        except Exception as ex:
            return {"ok": False, "msg": "建暂停标记失败：%s" % ex}
        return {"ok": True, "msg": "已请求暂停 —— 当前这条转完就停在新的一条之前"}

    # ── 恢复 ──
    if act == "resume":
        try:
            if os.path.exists(P["pause"]):
                os.remove(P["pause"])
                return {"ok": True, "msg": "已恢复"}
            return {"ok": True, "msg": "本来就没暂停"}
        except Exception as ex:
            return {"ok": False, "msg": "删暂停标记失败：%s" % ex}

    # ── 停止任务（杀进程，保留已出的字幕）──
    if act == "stop_task":
        st = {}
        try:
            with open(P["status"], "r", encoding="utf-8") as f:
                st = json.load(f) or {}
        except Exception:
            pass
        pid = int(st.get("pid") or 0)
        if not pid or not _pid_alive(pid):
            # 状态文件可能过期，兜底按命令行特征找人
            return {"ok": True, "msg": "没有在跑的补字幕进程"}
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=20,
                           creationflags=_CREATE_NO_WINDOW)
        except Exception as ex:
            return {"ok": False, "msg": "停止失败：%s" % ex}
        # 顺手把暂停标记清掉，免得下次启动一上来就卡住
        try:
            if os.path.exists(P["pause"]):
                os.remove(P["pause"])
        except Exception:
            pass
        # ★主动停止要把状态写回 "stopped"，否则界面会一直显示"进程已不在"
        #   （那是"崩了"的意思，跟"用户叫停"必须分开，不然天天报警没人再看）
        try:
            st2 = dict(st)
            st2.update(state="stopped", pid=0, cur="", note="由控制台停止")
            with open(P["status"] + ".tmp", "w", encoding="utf-8") as f:
                json.dump(st2, f, ensure_ascii=False, indent=1)
            os.replace(P["status"] + ".tmp", P["status"])
        except Exception:
            pass
        return {"ok": True, "msg": "已停止（PID %d）。已出的字幕不会丢" % pid}

    # ── 清空无音轨名单（给误标一次改回来的机会）──
    if act == "clear_noaudio":
        try:
            bak = P["noaudio"] + ".bak-" + datetime.now().strftime("%Y%m%d-%H%M%S")
            if os.path.exists(P["noaudio"]):
                import shutil as _sh
                _sh.copy2(P["noaudio"], bak)
                with open(P["noaudio"], "w", encoding="utf-8") as f:
                    json.dump([], f, ensure_ascii=False, indent=1)
                _PENDING_CACHE["at"] = 0
                return {"ok": True, "msg": "已清空（原文件备份到 %s）" % os.path.basename(bak)}
            return {"ok": True, "msg": "文件本来就不存在"}
        except Exception as ex:
            return {"ok": False, "msg": "清空失败：%s" % ex}

    return {"ok": False, "msg": "未知动作：%s" % act}


# ── 批量任务环境预检（2026-10-24 阶段 A） ────────────────────────────────
#  事故背景：2026-10-23 一次「一键执行」选中 345 条，下载阶段逐条等 CDP
#  8 秒超时，最终「成功新下 0 ｜ 失败 345 ｜ 耗时 59.2 分钟」，而 state 仍写
#  done。同批 109 条转写也因 STT 9977 没起而整批跳过。
#  所以：**开跑前先问一句，答不上就不开始**，不再用时间换 0 产出。

def _cdp_alive(port=None):
    """CDP 探活：端口在听 **且** /json/version 能解析出 browser。

    只探端口不够 —— 2026-10-23 实测：9222 端口是开的（`<ws connected>` 成功），
    但握手阶段 Timeout 8000ms，因为上面挂着 3 个抖音风控验证码 iframe 把
    标签页占住了。端口通 ≠ 能干活，必须真的读到 version。

    ⚠️ 调用形状（2026-10-24 踩过）：Tabbit浏览器.probe() 成功/失败**都返回
    dict**，成功键是小写 `browser`；detect_port() 返回 **tuple (port, dict)**
    而不是 int。当成 int 用会抛异常 → 被 except 吃掉 → 每条下载都被误拦。
    """
    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import Tabbit浏览器 as _TB

        def _norm_port(x):
            """detect_port 可能回 int 也可能回 (port, info)。"""
            if isinstance(x, (tuple, list)):
                x = x[0] if x else 0
            try:
                return int(x or 0)
            except Exception:
                return 0

        p = _norm_port(port)
        v = _TB.probe(p, timeout=3) if p else None
        if not (isinstance(v, dict) and v.get("ok")):
            p = _norm_port(_TB.detect_port(timeout=2))
            v = _TB.probe(p, timeout=3) if p else None

        if not p:
            return {"ok": False, "port": 0,
                    "msg": "探不到调试端口（9222/9333/9223-9225 都不通）"}
        if not (isinstance(v, dict) and v.get("ok")):
            return {"ok": False, "port": p,
                    "msg": ("端口 %d 在听，但 /json/version 读不到（%s）—— "
                            "多半是页面被风控验证页占住，关掉那些标签页再试"
                            % (p, str((v or {}).get("error") or "")[:80]))}
        return {"ok": True, "port": p,
                "msg": "端口 %d · %s" % (p, str(v.get("browser") or "")[:48])}
    except Exception as ex:
        return {"ok": False, "port": 0, "msg": "CDP 探活异常：%s" % ex}


def _cdp_can_newtab(port=0, timeout=3):
    """CDP 端口能不能**真的新开一个标签页**。

    为什么必须单独探（2026-10-26 实测，就是那次"假放行"的根因）：
        9222 上跑的是 **Trae CN**（Electron 套壳 IDE），
        `/json/version` 读得到（browser 字段还是 Chrome/142），
        但 `PUT /json/new?about:blank` 直接报
            Protocol error (Target.createTarget): Not supported
        ⇒ **「端口在听 + version 能读」不等于「能开标签页干活」**。
        而下载器的取详情恰恰靠新开标签页 —— 于是预检说 ok、第一条就失败。

    判据：PUT /json/new?about:blank 返回 JSON，且带 id 或 url。
    探完立刻 DELETE 掉那个 tab，不在用户的浏览器里留垃圾。
    """
    try:
        import urllib.request

        if not port:
            a = _cdp_alive(None)
            port = int(a.get("port") or 0)
        if not port:
            return {"ok": False, "port": 0, "msg": "没有已知的 CDP 端口"}

        base = "http://127.0.0.1:%d" % int(port)
        # ★2026-12-03 主人指令：**不再在主人浏览器里真开标签页做探活**。
        #   旧实现 `PUT /json/new?about:blank` 会闪开一个空白页再关掉 ——
        #   这本身就是「占用主浏览器」。现在只做只读探测（/json/version），
        #   真正需要开页一律走 ego 的 AI 任务空间（TaskSpace）。
        try:
            with urllib.request.urlopen(base + "/json/version", timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
        except Exception as ex:
            return {"ok": False, "port": int(port),
                    "msg": "端口 %d 读不到 /json/version：%s"
                           % (int(port), str(ex)[:90])}
        try:
            d = json.loads(raw or "{}")
        except Exception:
            d = {}
        return {"ok": True, "port": int(port),
                "msg": "端口 %d 可用（只读探测；开页走 ego AI 空间）" % int(port),
                "browser": str(d.get("Browser") or "")}
    except Exception as ex:
        return {"ok": False, "port": int(port or 0),
                "msg": "开标签页探活异常：%s" % ex}


def _preflight(steps):
    """批量任务开跑前的环境预检。

    返回 {"ok": bool, "blocked": [{"svc","reason"}], "checks": {...}}
    **只检查真正会被用到的东西** —— 只勾「下载」时不该因为 STT 没跑而拒跑
    （那是另一件事，错误地拒会让人以为程序坏了）。
    """
    checks, blocked = {}, []
    steps = [str(s) for s in (steps or [])]
    route = ""

    # ① 下载通道（2026-10-26 重写）
    #    旧版只查 _cdp_alive()：端口在听 + /json/version 读得到就算过。
    #    可 9222 上跑的是 Trae CN —— version 读得到，**不能 createTarget**。
    #    于是预检 ok=True → 真开跑 → 第一条就 fail → 用户看到"一条都没成"。
    #    ★ 假放行比没有预检更糟，所以这里改成两档真判据：
    #        优先 ego：ego-browser + ego_取播放.mjs 都在 → TaskSpace 直读，
    #                  根本不需要 CDP（这正是 9222 死掉的那一步）
    #        次选 CDP：真的 PUT 一次 /json/new，拿到 target 才算能开标签页
    if "download" in steps:
        ego = {"ok": False, "msg": ""}
        try:
            if HERE not in sys.path:
                sys.path.insert(0, HERE)
            import ego_取播放 as _EGP
            ego = _EGP.available()
        except Exception as ex:
            ego = {"ok": False, "msg": "ego 桥不可用：%s" % ex}
        checks["ego"] = {"ok": bool(ego.get("ok")), "msg": ego.get("msg") or ""}

        if ego.get("ok"):
            route = "ego"
            checks["cdp"] = {"ok": True, "port": 0,
                             "msg": "不依赖 CDP（走 ego TaskSpace 读 <video>）"}
        else:
            c = _cdp_alive()
            can = _cdp_can_newtab(c.get("port") or 0)
            route = "cdp" if (c.get("ok") and can.get("ok")) else ""
            checks["cdp"] = {
                "ok": bool(c.get("ok") and can.get("ok")),
                "port": c.get("port") or 0,
                "msg": "%s；%s" % (c.get("msg") or "", can.get("msg") or ""),
            }
            if not checks["cdp"]["ok"]:
                blocked.append({
                    "svc": "download-channel",
                    "reason": ("没有可用的下载通道 —— ego 不可用（%s）；"
                               "CDP %s" % (ego.get("msg") or "", can.get("msg") or "")),
                })

    # ② STT：只有转写步骤需要
    #    ★ 转写读的是**本地 mp4**，不需要浏览器；旧版把它也算进 CDP 检查是过严。
    if "srt" in steps:
        ok = _stt_alive()
        checks["stt"] = {"ok": ok, "port": 9977,
                         "msg": ("9977 正常" if ok else "9977 连不上（服务没起）")}
        if not ok:
            blocked.append({"svc": "stt",
                            "reason": "STT 9977 连不上 —— 先点「启动 STT」"})

    # ③ 磁盘：下载要写盘
    if "download" in steps:
        try:
            import shutil
            du = shutil.disk_usage(DOUYIN_DIR)
            free_gb = du.free / (1024.0 ** 3)
            ok = free_gb >= 2.0
            checks["disk"] = {"ok": ok, "free_gb": round(free_gb, 1),
                              "msg": "下载盘剩余 %.1f GB" % free_gb}
            if not ok:
                blocked.append({"svc": "disk",
                                "reason": "下载盘只剩 %.1f GB（< 2 GB）" % free_gb})
        except Exception as ex:
            checks["disk"] = {"ok": True, "free_gb": None,
                              "msg": "磁盘检查跳过：%s" % ex}

    return {"ok": not blocked, "blocked": blocked, "checks": checks,
            "route": route}


# ── 任务控制：暂停 / 取消（2026-10-24 阶段 A 收尾）──────────────────────
# 设计底线（读完再改）：
#   * 一键流水跑在 threading.Thread + 独立子进程里，**不能靠内存变量传递指令**
#     —— 本模块每请求 exec_module 一次，模块级变量每个请求都是新的。
#   * 因此控制指令走**文件**：数据\流水控制.json。路由线程写、后台线程读、
#     子进程（抖音挂机下载.py）也读 —— 三方共享同一个真值。
#   * **绝不 p.terminate() 正在写文件的子进程**：Playwright / 下载器被杀会在
#     下一次写管道时炸 EPIPE（2026-10-23 18:00:52 实测，见 _CtlDoc）。
#     暂停/取消一律「不再领取新条目 + 等当前条目自然结束」。
# 注意：HERE 在本文件靠后处才赋值，所以这里不能在模块级算路径 ——
# 必须惰性取，否则 exec_module 当场 NameError（本轮实测踩过）。
def _flow_ctl_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "数据", "流水控制.json")


def _flow_ctl_read():
    """读当前控制指令：''（无）/ 'pause' / 'cancel'。读不到一律当无指令。"""
    try:
        with open(_flow_ctl_path(), encoding="utf-8") as f:
            d = json.load(f) or {}
        c = str(d.get("cmd") or "")
        return c if c in ("pause", "cancel") else ""
    except Exception:
        return ""


def _flow_ctl_set(cmd, note=""):
    """写控制指令。cmd 传 '' 表示清除（恢复开跑前必须清）。"""
    d = {"cmd": cmd, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
         "note": note}
    try:
        _atomic_json(_flow_ctl_path(), d, indent=1)
        return True
    except Exception:
        return False


def _panel_lb(kind, msg, level="info", **f):
    """面板自己的结构化日志。

    为什么不能直接用 `_lb(...)`：本文件里**根本没有** _lb —— 那是
    抖音挂机下载.py 里的函数。2026-10-24 实测：在 routes_post 里写
    `_lb(...)` 直接 NameError，导致「暂停」接口 500（控制文件其实写成功了，
    但用户看到的是失败）。
    也不能 import 下载器来借它 —— 那个模块会连带拉起 douyin_cli_pipeline。
    所以这里写一个最小同格式版本，**与 _events_query 读同一个文件**，
    保证「写得进去的，一定查得到」。
    """
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        logdir = os.path.join(os.path.dirname(base), "taobao-picker", "日志")
        os.makedirs(logdir, exist_ok=True)
        p = os.path.join(logdir, "events-%s.jsonl"
                         % datetime.now().strftime("%Y%m%d"))
        rec = {"ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3],
               "kind": kind, "level": level, "msg": msg, "f": f}
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ── 登录态 ──────────────────────────────────────────────────────────────
AUTH_PY = os.path.join(DOUYIN_DIR, "douyin_auth.py")
COOKIE_JSON = os.path.join(DOUYIN_DIR, "douyin_cookies.json")
COOKIE_META = os.path.join(DOUYIN_DIR, "douyin_cookies.meta.json")
LOGIN_PY = os.path.join(DOUYIN_DIR, "douyin_login.py")
LOGIN_STATUS = os.path.join(DOUYIN_DIR, "douyin_login.status.json")
IMPORT_PY = os.path.join(DOUYIN_DIR, "导入cookie.py")


def _login_scan_status():
    """扫码窗口的实时状态（由 douyin_login.py 写）。"""
    try:
        with open(LOGIN_STATUS, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"state": "none", "note": ""}


def _auth_mod():
    """抖音登录模块（真源 douyin_cookies.json 的读写都在它里面）。
    本模块每个请求被重新 exec_module，所以这里每次也重新加载，
    不做缓存 —— 保证读到的是最新的 cookie 状态。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("douyin_auth_panel", AUTH_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PROBE_JSON = os.path.join(DOUYIN_DIR, "douyin_login.probe.json")
PROBE_TTL = 600          # 探活结论有效期（秒）


def _login_probe_read():
    """读最近一次真探活结果；超过 TTL 视为无结论（返回 None）。"""
    try:
        with open(PROBE_JSON, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
        if time.time() - float(d.get("at_ts") or 0) <= PROBE_TTL:
            return d
    except Exception:
        pass
    return None


def _business_alive(hours=24):
    """业务侧证据：最近 N 小时内有没有真的落新视频。

    这是比探活更可靠的判据 —— 抖音的 aweme/detail 接口对未签名请求一律回
    非 JSON（风控页），所以 check_alive() 在这台机器上永远拿不到结论；
    但「能下回视频」这件事本身就证明 cookie 是能用的。

    ★2026-12-02：窗口从 6 小时放宽到 24 小时 —— 用户不是每小时都在下片，
    6 小时太紧，会把「昨天还能下、今天没开工」误判成无证据。
    单层 scandir，<50ms，可每请求调用。"""
    try:
        d = os.path.join(r"J:\抖音视频", "9123")
        cutoff = time.time() - hours * 3600
        n = 0
        with os.scandir(d) as it:
            for e in it:
                try:
                    if e.name.lower().endswith(".mp4") and e.stat().st_mtime >= cutoff:
                        n += 1
                        if n >= 5:
                            return n
                except Exception:
                    pass
        return n
    except Exception:
        return 0


def _login_probe_run(by="auto"):
    """真连抖音验证一次并把结论落盘 —— 灯与页面共用同一份判定。

    ★2026-12-02 根因：旧 _login_state() 只看 cookie 文件里记的 expire 时间戳，
    那个值 2026-11-13 就过了 ⇒ 灯恒报「已过期」，可主人当时正用博主批量正常下载。
    历史时间戳只能说明「这个 cookie 是那天签发的」，证明不了现在还能不能用。
    另外：check_alive() 打的 aweme/detail 需要 a_bogus 签名，无签名必回非 JSON，
    所以「请求失败/解析失败」只能判为【无结论】，绝不能判成【已过期】。"""
    r = {"kind": "probe", "by": by,
         "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "at_ts": time.time()}
    try:
        a = _auth_mod()
        got = a.check_alive()
        if isinstance(got, dict):
            r.update(got)
        ok = bool(r.get("ok"))
        err = str(r.get("error") or "")
        desc = str(r.get("desc") or "")
        if ok:
            r["alive"] = True
            r["verdict"] = "online"
        elif any(k in err for k in ("Expecting value", "请求失败", "timed out",
                                    "Timeout", "Connection", "JSONDecode")):
            r["alive"] = None            # 探活通道不可用：无结论，不是过期
            r["verdict"] = "unknown"
        elif any(k in (err + desc) for k in ("登录", "login", "未授权", "not login")):
            r["alive"] = False           # 明确未登录
            r["verdict"] = "offline"
        else:
            r["alive"] = None
            r["verdict"] = "unknown"
    except Exception as ex:
        r["alive"] = None
        r["verdict"] = "unknown"
        r["error"] = str(ex)[:200]
    try:
        _dump_json(PROBE_JSON, r)
    except Exception:
        pass
    try:
        _lb("login.probe", "info", "登录探活 verdict=%s alive=%s by=%s %s"
            % (r.get("verdict"), r.get("alive"), by,
               r.get("reason") or r.get("error") or ""))
    except Exception:
        pass
    return r


_PROBE_GUARD = {"at": 0.0, "busy": False}


def _login_probe_lazy():
    """页面驱动探活：只要有人打开面板轮询 login/state，就顺手补一次真探活。

    ★2026-12-02：不把「自动刷新登录状态」押在后台线程上 —— 那些线程会随模块
    热重载被换掉、也没法从外部确认它到底在不在跑。改成「谁看页面谁触发」，
    120 秒节流 + busy 闸，绝不叠加请求。"""
    try:
        now = time.time()
        if _PROBE_GUARD["busy"] or now - _PROBE_GUARD["at"] < 120:
            return
        _PROBE_GUARD["at"] = now
        _PROBE_GUARD["busy"] = True

        def _w():
            try:
                _login_probe_run("lazy")
            except Exception:
                pass
            finally:
                _PROBE_GUARD["busy"] = False
        threading.Thread(target=_w, daemon=True).start()
    except Exception:
        pass


def _login_state():
    """当前登录态 —— 三级判据，谁有证据听谁的：

      ① 探活明确 online          → 绿「有效」
      ② 探活无结论 + 近期有新视频落盘 → 绿「有效（业务验证）」
      ③ 探活明确 offline          → 红「已过期」
      ④ 都没证据                  → 黄「待核验」

    过期只由第③条触发；cookie 文件里的历史时间戳只作参考，不再当结论。"""
    try:
        a = _auth_mod()
        exp = a.expiry_info()
        meta = a.read_meta()
        n = len(a.load_cookies())
        days = None
        exp_s = None
        if exp.get("expires"):
            exp_s = exp["expires"].strftime("%Y-%m-%d %H:%M")
            days = (exp["expires"] - datetime.now()).days
        probe = _login_probe_read()
        # ★2026-12-02 关键修复：只认带 verdict 字段的新格式结论。
        #   旧 probe.json（旧代码写的，只有 alive:false、没有 verdict）代表的是
        #   「探活请求本身失败」，不是「cookie 过期」。之前直接采信它 →
        #   verified=True / alive=False → 灯恒报「已过期」，而实际下载一直正常。
        verified = bool(probe and probe.get("verdict"))
        alive = probe.get("alive") if verified else None
        note = ""
        biz = 0
        if alive is None:
                biz = _business_alive(24)
                if biz > 0:
                    alive = True
                    note = "业务验证：近 24 小时落盘 %d 个新视频（能下就说明凭据可用）" % biz
                elif n > 0:
                    note = "探活接口需签名、拿不到结论；近 24 小时也没有新下载可供佐证"
        return {
            "ok": True,
            "has_cookie": n > 0,
            "count": n,
            "expire": exp_s,           # cookie 文件里记录的签发时间，仅供参考
            "days_left": days,         # 同上：本地推算，不再当成过期结论
            "source": meta.get("来源", ""),
            "updated": meta.get("更新于", ""),
            "missing": meta.get("缺失必需键", []),
            "verified": verified,
            "verified_alive": alive,
            "verified_at": (probe or {}).get("at", ""),
            "probe_reason": (probe or {}).get("reason", "") or (probe or {}).get("error", ""),
            "probe_verdict": (probe or {}).get("verdict", "") if verified else "",
            "business_new": biz,
            "login_note": note,
            "expired": (alive is False),      # 只有「明确未登录」才是过期
            "unverified": (alive is None),    # 无证据：不下结论，灯显黄
        }
    except Exception as ex:
        return {"ok": False, "error": str(ex), "has_cookie": False}


BATCH_PID = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "数据", "批量识别.pid")


def _batch_worker_alive():
    """全量转写进程（_批量识别.py）是否在跑。读 pid 文件 + 真判活。"""
    try:
        with open(BATCH_PID, "r", encoding="utf-8") as f:
            p = int((f.read() or "").strip() or 0)
    except Exception:
        return 0
    if not p:
        return 0
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, p)
        if not h:
            return 0
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return 0
            return p if code.value == 259 else 0
        finally:
            k32.CloseHandle(h)
    except Exception:
        return 0


def _batch_start_worker():
    """拉起全量转写（Qwen 1.7B，扫 J:\\抖音视频 找缺字幕的）。

    ★2026-12-02：原来靠外部 pythonw 起的 _STT看护.py 保活，可那个进程
    反复自己消失（今天 17:48、19:23、19:29 起了三次全没了），于是
    「1645 条缺字幕、一条都不转」。现在把保活塞进 9123 这个常驻服务里 ——
    9123 活着，转写就一直有人管，不再依赖任何外部看护进程。"""
    try:
        import subprocess as _sp
        HERE = os.path.dirname(os.path.abspath(__file__))   # 局部遮蔽：模块级 HERE 定义在后面
        py = r"F:\Qwen3-ASR\.venv\Scripts\python.exe"
        script = os.path.join(HERE, "_批量识别.py")
        if not (os.path.exists(py) and os.path.exists(script)):
            return 0, "缺可执行/脚本"
        logd = os.path.join(HERE, "日志")
        os.makedirs(logd, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        fo = open(os.path.join(logd, "重跑STT-%s.log" % stamp), "ab")
        fe = open(os.path.join(logd, "重跑STT-%s.err.log" % stamp), "ab")
        fo.write(("\n===== 识别启动 %s（9123 守护拉起）=====\n"
                  % time.strftime("%F %T")).encode("utf-8"))
        fo.flush()
        frac = "0.80"
        try:
            v = open(os.path.join(HERE, "数据", "STT显存上限.txt"),
                     encoding="utf-8").read().strip()
            if v and 0.3 <= float(v) < 1.0:
                frac = v
        except Exception:
            pass
        p = _sp.Popen([py, "-u", script, "--engine", "qwen", "--model", "1.7b",
                       "--gpu-frac", frac],
                      cwd=HERE, stdout=fo, stderr=fe, stdin=_sp.DEVNULL,
                      creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0x08000000))
        try:
            with open(BATCH_PID, "w", encoding="utf-8") as f:
                f.write(str(p.pid))
        except Exception:
            pass
        return p.pid, "重跑STT-%s.log" % stamp
    except Exception as ex:
        return 0, str(ex)[:120]


def _bg_guards():
    """常驻守护（2026-12-02 建立）—— 治「状态不对 + 下完不转」两个老毛病：

    ① 登录探活：每 240 秒真连一次抖音，结论写 probe.json 给四灯用。
       主人要求「进页面发现过期就自动刷新」，靠的就是这条，不再靠人手点。
    ② 单视频 STT 自愈：队列有活、但线程 20 分钟没有任何新记录 → 重新入队拉起。
       阈值 20 分钟是有意的：164MB 的长视频用 medium CPU 转半小时很正常，
       期间 done 不涨、日志不写，短阈值会把正在转的活杀掉重来。
    ③ 全量转写保活：磁盘上还有缺字幕的 ≠ 0 时，_批量识别.py 不在就拉起来。
       每 60 秒查一次；连续拉不起来就退避，避免疯狂重启。"""
    time.sleep(8)
    last_probe = 0.0
    last_batch = 0.0
    last_vlm = 0.0
    last_prog = 0.0
    while True:
        try:
            if time.time() - last_probe > 240:
                _login_probe_run("bg240")
                last_probe = time.time()
        except Exception:
            pass
        try:
            m = _one_stt_mod()
            if m is not None:
                s = m.state() or {}
                pend = int(s.get("pending") or 0)
                if pend > 0:
                    idle = int(s.get("idle_sec") or 0)
                    if (not s.get("alive")) or idle > 1200:
                        m.enqueue_inproc(m.missing_from_quick())
                        try:
                            _lb("stt.guard", "warn",
                                "单视频STT 无推进 %ss（pending=%d）→ 重新入队拉起"
                                % (idle, pend))
                        except Exception:
                            pass
        except Exception:
            pass
        try:
            # ⑤ 后台预热进度台缓存（30 秒一轮）。
            #    /douyin/stt 的 disk_progress/count_files 是 60 秒 TTL 的全盘 walk
            #    （J 盘 4400+ 文件约 4~7 秒）。前端每 15 秒轮询，TTL 一到期就卡一次。
            #    这里提前把缓存焐热，用户点开永远是毫秒级。
            if time.time() - last_prog > 30:
                last_prog = time.time()
                try:
                    mp = _stt_prog_mod()
                    if mp is not None:
                        mp.disk_progress()
                        mp.count_files()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            # ④ 后台预热 vlm 状态（15 秒一轮 > 20 秒 TTL 的一半，保证缓存常热）。
            #    这样用户在页面上看到的「理解」灯永远是热缓存（毫秒级），
            #    不用自己等那 8 秒冷路径。
            if time.time() - last_vlm > 15:
                last_vlm = time.time()
                try:
                    _vlm_state()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            # ③ 全量补字幕（60 秒一轮）：磁盘上还有缺字幕的，就从磁盘补进
            #    CPU 队列（faster-whisper，不占显卡）。
            #
            #    ★2026-12-02 为什么不再拉 _批量识别.py：那套吃 GPU，而这台机器
            #    magnitude-inference.exe 常驻占 21GB 内存 + 大部分显存
            #    （实测 7564/8192 MiB），Qwen 模型加载到「Loading checkpoint
            #    shards: 0%」就被 OOM 静默杀掉、err 里无任何异常 —— 反复拉起
            #    反复死，1645 条一条都转不出来。CPU 这条链路今天已连着转成 12 条，
            #    是唯一被证明能持续跑的方案，所以全量补齐改走它。
            #    低水位才补（<20），避免一次性塞 1600 条把队列文件撑爆。
            if time.time() - last_batch > 60:
                last_batch = time.time()
                m2 = _one_stt_mod()
                if m2 is not None:
                    s2 = m2.state() or {}
                    pend = int(s2.get("pending") or 0)
                    if pend < 20:
                        dk = m2.count_disk_missing() or {}
                        miss = int(dk.get("missing") or 0)
                        if miss > 0:
                            items = m2.scan_missing(limit=50)
                            if items:
                                m2.enqueue_inproc(items)
                                try:
                                    _lb("stt.batch", "info",
                                        "磁盘缺字幕 %d 条 → 补 %d 条进 CPU 队列（当前 pending=%d）"
                                        % (miss, len(items), pend))
                                except Exception:
                                    pass
        except Exception:
            pass
        time.sleep(30)


def _ensure_bg():
    """起常驻守护线程（同进程内只起一根）。"""
    try:
        if any(getattr(t, "name", "") == "dy-bg-guards" for t in threading.enumerate()):
            return
        threading.Thread(target=_bg_guards, name="dy-bg-guards", daemon=True).start()
    except Exception:
        pass


try:                      # 模块加载即挂上（线程内 sleep 8s 再干活，避让模块初始化）
    _ensure_bg()
except Exception:
    pass


def _db():
    conn = sqlite3.connect(COLLECTION_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _ensure_links_store():
    """收藏链接.json 是本面板自己的待下载队列（不依赖光盾）。
    结构: {"v":1,"items":[{"url","title","state","added_at","video","srt","error"}]}"""
    if not os.path.exists(LINKS_JSON):
        _dump_json(LINKS_JSON, {"v": 1, "items": []})
    try:
        with open(LINKS_JSON, "r", encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("items", [])
        return d
    except Exception:
        return {"v": 1, "items": []}


def _dump_json(path, obj):
    return _atomic_json(path, obj, indent=2)


# ── 队列：解析链接 ──────────────────────────────────────────────────────
_URL_RE = re.compile(r"https?://[^\s<>\"']+")
# 抖音短链的唯一标识：v.douyin.com/<code> / www.douyin.com/video/<id> 等
_SHORT_RE = re.compile(
    r"https?://(?:v\.douyin\.com/[A-Za-z0-9_\-]+"
    r"|(?:www\.)?iesdouyin\.com/share/video/(\d+)"
    r"|(?:www\.)?douyin\.com/video/(\d+)"
    r"|(?:www\.)?douyin\.com/note/(\d+))")


def link_key(text):
    """从一段分享文本里取出**稳定的去重键**。

    为什么不能拿整行当 key（2026-10-05 主人报「为什么下载两遍」的根因）：
    抖音的分享文本形如
        `5.84 Y@m.Qx :4pm 11/11 caN:/ 【标题】 https://v.douyin.com/xxx/`
    前面那串口令**每次复制都不一样**，整行一比就不相等 → 同一视频被当成新链接收下 → 下两遍。
    真正唯一的是 `v.douyin.com/<code>` 这一段。
    取不到链接时退回整行（至少还能去重完全相同的行）。
    """
    m = _SHORT_RE.search(text or "")
    if m:
        # 数字型 id 归一化成 video/<id>，避免 /video/ 和 /note/ 指向同一视频时漏判
        for g in m.groups():
            if g:
                return "id:" + g
        return "short:" + m.group(0).rstrip("/").lower()
    # 任何别的 http 链接，用去参数后的 URL
    u = _URL_RE.search(text or "")
    if u:
        try:
            pr = urlparse(u.group(0))
            return "url:%s://%s%s" % (pr.scheme, pr.netloc, pr.path.rstrip("/"))
        except Exception:
            return "url:" + u.group(0)
    return "raw:" + re.sub(r"\s+", " ", (text or "").strip())[:120]


def _split_links(text):
    """一段粘贴文本 → 一条条分享口令（抖音的分享文本里，链接和标题在同一行）。"""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if ("douyin.com" in line or "iesdouyin" in line
                or "bilibili.com" in line or "b23.tv" in line
                or _URL_RE.match(line)):
            out.append(line)
        else:
            # 没链接也收 —— 可能是纯标题，标个待补
            for u in _URL_RE.findall(line):
                out.append(u)
    # 去重：按 link_key（真实链接），不按整行
    seen, uniq = set(), []
    for x in out:
        k = link_key(x)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(x)
    return uniq


def _guess_title(line):
    """从分享口令里抠出中文标题（与 8780 面板同一套规则）。"""
    t = re.sub(r"\s*复制此链接.*", "", line)
    t = re.sub(r"#\s*[^#]+?(?=\s#|$)", "", t)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    for i, ch in enumerate(t):
        if "\u4e00" <= ch <= "\u9fff":
            r = t[i:].strip()
            return r[:80] + ("..." if len(r) > 80 else "")
    return t[:80] or line[:80]


def _quick_mod():
    """按需加载「分享链接快速处理」模块（进程级缓存 + mtime 失效 ——
    路由每请求重新 exec；不加失效检查的话，改完 快速处理.py 要重启 9100 才生效）。"""
    import importlib.util as _iu
    _p = os.path.join(HERE, "快速处理.py")
    _mt = os.path.getmtime(_p) if os.path.exists(_p) else 0
    m = sys.modules.get("_quick_mod")
    if m is not None and sys.modules.get("_quick_mod_mtime") == _mt:
        return m
    _s = _iu.spec_from_file_location("_quick_mod", _p)
    m = _iu.module_from_spec(_s)
    _s.loader.exec_module(m)
    sys.modules["_quick_mod"] = m
    sys.modules["_quick_mod_mtime"] = _mt
    return m


def _board_mod():
    """按需加载「进度板（迅雷式）」模块（与 _quick_mod 同一套缓存 + mtime 失效）。"""
    import importlib.util as _iu
    _p = os.path.join(HERE, "抖音进度板.py")
    _mt = os.path.getmtime(_p) if os.path.exists(_p) else 0
    m = sys.modules.get("_board_mod")
    if m is not None and sys.modules.get("_board_mod_mtime") == _mt:
        return m
    _s = _iu.spec_from_file_location("_board_mod", _p)
    m = _iu.module_from_spec(_s)
    _s.loader.exec_module(m)
    sys.modules["_board_mod"] = m
    sys.modules["_board_mod_mtime"] = _mt
    return m


def _blog_mod():
    """按需加载「博主主页批量」模块（与 _quick_mod 同一套缓存 + mtime 失效）。"""
    import importlib.util as _iu
    _p = os.path.join(HERE, "博主批量.py")
    _mt = os.path.getmtime(_p) if os.path.exists(_p) else 0
    m = sys.modules.get("_blog_mod")
    if m is not None and sys.modules.get("_blog_mod_mtime") == _mt:
        return m
    _s = _iu.spec_from_file_location("_blog_mod", _p)
    m = _iu.module_from_spec(_s)
    _s.loader.exec_module(m)
    sys.modules["_blog_mod"] = m
    sys.modules["_blog_mod_mtime"] = _mt
    return m


# ── 子进程任务 ──────────────────────────────────────────────────────────
# ── 2026-10-25 P0：日志来源分类 ────────────────────────────────────
# 实测：events-*.jsonl 里【淘宝与抖音事件混在一起】，只能按 kind 前缀分。
#   淘宝：search.*（搜索）· collect.*（采集卡片）
#   抖音：download.* · dl.* · flow.*（一键流水）· favsync.* · vlm.* · stt.*
# 之前我只看返回里有 collect.*，就断言「读的是淘宝日志」—— 那句话是错的。
# 真相是同一个文件同时装两个项目，缺少来源标记。
_TAOBAO_KINDS = ("search.", "collect.")
_DOUYIN_KINDS = ("download.", "dl.", "flow.", "favsync.", "vlm.", "stt.",
                 "pipe.", "kb.")


def _kind_source(kind):
    """按 kind 前缀判定这条事件属于哪个项目。"""
    k = str(kind or "")
    for p in _DOUYIN_KINDS:
        if k.startswith(p):
            return "douyin"
    for p in _TAOBAO_KINDS:
        if k.startswith(p):
            return "taobao"
    return "unknown"


def _tail_logs(pattern_prefix="", lines=120, q="", max_bytes=512 * 1024):
    """读裸日志（重建车间\\logs\\*.log）的【尾部】。

    2026-10-25：抖音的业务流水其实写在 重建车间\\logs\\ 下
    （流水-下载-*.log 912 KB / 抖音工位9123.log 2.0 MB 等 194 份），
    而 events-*.jsonl 只覆盖结构化事件。两者互不替代，必须都能查。

    只读尾部 max_bytes 字节，绝不整份读 —— 单份 2 MB、194 份一次读完会拖死服务。
    """
    base = os.path.dirname(os.path.abspath(__file__))
    logdir = os.path.join(base, "logs")
    out, files = [], 0
    if not os.path.isdir(logdir):
        return {"ok": True, "dir": logdir, "files": 0, "items": [],
                "note": "logs 目录不存在"}
    try:
        cands = []
        for fn in os.listdir(logdir):
            if not fn.lower().endswith(".log"):
                continue
            if pattern_prefix and pattern_prefix not in fn:
                continue
            fp = os.path.join(logdir, fn)
            try:
                cands.append((os.path.getmtime(fp), fp, fn))
            except Exception:
                continue
        cands.sort(reverse=True)
        cands = cands[:6]          # 只看最近 6 份，够判断"现在在干什么"
        files = len(cands)
        for _mt, fp, fn in cands:
            try:
                sz = os.path.getsize(fp)
                with open(fp, "rb") as f:
                    if sz > max_bytes:
                        f.seek(sz - max_bytes)
                        f.readline()        # 丢掉被切断的半行
                    raw = f.read()
                text = raw.decode("utf-8", "replace")
            except Exception:
                continue
            # 日志行格式：[2026-10-24 03:59:35] [挂机下载] …… ｜ 也兼容无时间戳行
            import re as _re
            for ln in text.splitlines():
                ln = ln.rstrip()
                if not ln:
                    continue
                if q and (q.lower() not in ln.lower()):
                    continue
                m = _re.match(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]\s*(.*)$", ln)
                ts = m.group(1).replace(" ", "T") if m else ""
                body = m.group(2) if m else ln
                lvl = "error" if ("出错" in body or "Traceback" in body
                                  or "Error" in body or "错误" in body) else "info"
                out.append({"ts": ts, "level": lvl, "msg": body[:600],
                            "file": fn, "kind": "raw"})
    except Exception as ex:
        return {"ok": False, "dir": logdir, "error": str(ex), "items": []}
    out = out[-int(lines):]        # 只留最后 N 行
    return {"ok": True, "dir": logdir, "files": files,
            "items": out, "returned": len(out)}


def _events_query(kind="", level="", vid="", q="", since="", until="",
                  days=2, limit=200, source=""):
    """结构化日志查询（2026-10-24 阶段 A · 2026-10-25 P0 加来源区分）。

    数据源：taobao-picker\\日志\\events-YYYYMMDD.jsonl
    每行 {"ts","kind","level","msg","f":{...}}，由各脚本的 _lb() 写。

    为什么要有这个接口：logs\\ 下有 194 个 .log / 16.9 MB，其中单份
    「流水-下载-20261024.log」就有 906 KB。让本地 AI 去 grep 那种裸日志，
    既慢又容易断章取义。结构化查询能直接按「作品 ID / 阶段 / 级别」定位。

    ⚠️ 2026-10-25 更正：上一轮我说"这个接口读的是淘宝日志" —— 不准确。
       真实情况是【同一个 events 文件里淘宝与抖音事件混放】，缺来源标记。
       实测 events-20261024.jsonl 的 kind 分布：
         download.item 468 · download.item.done 467（抖音）
         search.step 10 · collect.start 5 · collect.end 3（淘宝）
       所以现在每条返回带 source 字段，并支持 ?source=douyin 过滤。
    """
    base = os.path.dirname(os.path.abspath(__file__))
    import datetime as _dt          # 本文件只在个别函数里局部 import，这里同样局部引
    # ⚠️ 路径实况：_lb() 的 LOG_DIR 指向 taobao-picker\日志（历史遗留，
    #   抖音日志与淘宝日志混放）。这里跟着真实路径走，不擅自搬动历史文件。
    logdir = os.path.join(os.path.dirname(base), "taobao-picker", "日志")
    days = max(1, min(int(days or 2), 30))
    limit = max(1, min(int(limit or 200), 2000))
    files = []
    for i in range(days):
        d = datetime.now() - _dt.timedelta(days=i)
        p = os.path.join(logdir, "events-%s.jsonl" % d.strftime("%Y%m%d"))
        if os.path.exists(p):
            files.append(p)

    items, total = [], 0
    for p in files:
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if kind and not str(r.get("kind") or "").startswith(kind):
                        continue
                    if level and str(r.get("level") or "") != level:
                        continue
                    # 2026-10-25：来源过滤（douyin / taobao / unknown）
                    _src = _kind_source(r.get("kind"))
                    if source and _src != source:
                        continue
                    ff = r.get("f") or {}
                    if vid and str(ff.get("vid") or "") != str(vid):
                        continue
                    # q 搜索范围（2026-10-24 收尾）：原来只搜 msg，错误原文
                    # 全在 f.err / f.error 里，搜「超时」「Timeout」查不到 —— 
                    # 而定位故障恰恰最需要搜这些。现在 msg + 整个 f 一起搜。
                    if q:
                        _ql = q.lower()
                        _hay = (str(r.get("msg") or "") + " "
                                + json.dumps(ff, ensure_ascii=False)).lower()
                        if _ql not in _hay:
                            continue
                    ts = str(r.get("ts") or "")
                    if since and ts < since:
                        continue
                    if until and ts > until:
                        continue
                    total += 1
                    items.append({
                        "ts": ts, "kind": r.get("kind"), "level": r.get("level"),
                        "msg": r.get("msg"), "f": ff, "source": _src,
                    })
        except Exception:
            continue
    items.sort(key=lambda x: str(x.get("ts") or ""), reverse=True)
    return {"ok": True, "total": total, "returned": min(len(items), limit),
            "log_dir": logdir,
            "files": [os.path.basename(x) for x in files],
            "items": items[:limit]}


def _dashboard():
    """只读总览（2026-10-25 P0-C）。

    为什么要有它：此前 AI 要报系统状态得连调 5~8 个接口
    （overview / favlist / vlm/list / favsync/state / ledger/stats / queue），
    每个口径不同、容易拿错。现在一次调用拿到全部数字，且【每个数字都标来源】。

    ★ 原则：只读、不触发扫描、不跑模型、不加锁。任何一项失败单独标 fail，
      不让一个坏组件把整个 dashboard 拖垮。
    """
    base = os.path.dirname(os.path.abspath(__file__))
    import socket as _sk
    d = {"ok": True,
         "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
         "step": "P0-C 只读总览",
         "sections": {}, "errors": []}

    def _sec(name, fn):
        try:
            d["sections"][name] = fn()
        except Exception as ex:
            d["sections"][name] = {"ok": False, "error": str(ex)}
            d["errors"].append("%s: %s" % (name, ex))

    def _port(port, timeout=0.8):
        s = None
        try:
            s = _sk.socket(_sk.AF_INET, _sk.SOCK_STREAM)
            s.settimeout(timeout)
            return s.connect_ex(("127.0.0.1", int(port))) == 0
        finally:
            if s:
                s.close()

    # ── ① 健康：每项都真探，不看进程名 ──────────────────────────
    def _health():
        r = {"api": True}
        # 数据库：真打开一次
        try:
            import sqlite3
            p = os.path.join(base, "数据", "knowledge_pipeline.db")
            cn = sqlite3.connect("file:%s?mode=ro" % p.replace("\\", "/"), uri=True)
            try:
                n = cn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
            finally:
                cn.close()
            r["db"] = {"ok": True, "videos": int(n),
                       "path": p, "note": "knowledge_pipeline.db 只读打开成功"}
        except Exception as ex:
            r["db"] = {"ok": False, "error": str(ex)}
        # STT
        r["stt"] = {"ok": _port(9977), "port": 9977}
        # 浏览器（ego 专用 / 通用 CDP）
        ports = {}
        for p in (9222, 9223, 9333, 9224, 9225):
            ports[str(p)] = _port(p, 0.4)
        live = [k for k, v in ports.items() if v]
        r["browser"] = {"ok": bool(live), "listening": live, "probed": ports,
                        "note": "无监听 = 同步会 2 秒内 fail（拉不到收藏夹列表）"}
        # 磁盘
        try:
            import shutil
            out = "C:\\" if os.name == "nt" else "/"
            j = "J:\\"
            if os.path.isdir(j):
                u = shutil.disk_usage(j)
                r["disk"] = {"ok": True, "drive": "J:",
                             "free_gb": round(u.free / (1024 ** 3), 1),
                             "total_gb": round(u.total / (1024 ** 3), 1)}
            else:
                u = shutil.disk_usage(out)
                r["disk"] = {"ok": True, "drive": out,
                             "free_gb": round(u.free / (1024 ** 3), 1)}
        except Exception as ex:
            r["disk"] = {"ok": False, "error": str(ex)}
        return r

    # ── ② 台账：直接 count，不调别的函数 ────────────────────────
    def _ledger():
        import sqlite3
        r = {"ok": True, "sources": {}}
        p1 = os.path.join(base, "数据", "knowledge_pipeline.db")
        try:
            cn = sqlite3.connect("file:%s?mode=ro" % p1.replace("\\", "/"), uri=True)
            try:
                cols = [x[1] for x in
                        cn.execute("PRAGMA table_info(videos)").fetchall()]
                r["sources"]["knowledge_pipeline.videos"] = {
                    "rows": int(cn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]),
                    "has_folder_id": "folder_id" in cols,
                    "has_share_url": "share_url" in cols,
                    "columns_sample": cols[:12],
                }
            finally:
                cn.close()
        except Exception as ex:
            r["sources"]["knowledge_pipeline.videos"] = {"ok": False, "error": str(ex)}
        # 收藏主库（真库在另一个盘，数据\ 下两个同名文件是 0 字节空壳）
        p2 = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
        try:
            cn = sqlite3.connect("file:%s?mode=ro" % p2.replace("\\", "/"), uri=True)
            try:
                r["sources"]["douyin_kb"] = {
                    "path": p2,
                    "favorite_page_items": int(cn.execute(
                        "SELECT COUNT(*) FROM favorite_page_items").fetchone()[0]),
                    "raw_favorites": int(cn.execute(
                        "SELECT COUNT(*) FROM raw_favorites").fetchone()[0]),
                }
            finally:
                cn.close()
        except Exception as ex:
            r["sources"]["douyin_kb"] = {"ok": False, "path": p2, "error": str(ex)}
        # 空壳库（明确标出来，防止以后又按名字找错）
        for nm in ("收藏夹.db", "抖音收藏.db"):
            fp = os.path.join(base, "数据", nm)
            if os.path.exists(fp):
                r["sources"]["空壳_" + nm] = {
                    "path": fp, "bytes": os.path.getsize(fp),
                    "note": "0 字节 = 空壳，不是数据源"}
        return r

    # ── ③ 磁盘 ────────────────────────────────────────────────
    def _disk():
        out = r"J:\抖音视频\9123"
        if not os.path.isdir(out):
            return {"ok": False, "error": "目录不存在", "path": out}
        import collections
        cnt = collections.Counter()
        n = 0
        for root, _dirs, files in os.walk(out):
            for f in files:
                n += 1
                cnt[os.path.splitext(f)[1].lower()] += 1
        return {"ok": True, "path": out, "files_total": n,
                "by_ext": dict(cnt.most_common(8)),
                "note": "这是磁盘真实文件数；与台账数不是一回事"}

    # ── ④ 状态文件（三阶段进度各自为政，如实列出）──────────────
    def _states():
        # 2026-10-25（V3 阶段1.4）：原文案硬编码「全项目 0 个 task_id」，
        # 而 task 表实际已有记录 —— 静态描述会随时间过时且不报错，
        # 读这个接口的 AI 会拿到与事实相反的结论。改为动态读 task 表。
        _tn, _ts = 0, {}
        try:
            _c = sqlite3.connect(os.path.join(base, "数据", "knowledge_pipeline.db"))
            _tn = _c.execute("SELECT COUNT(*) FROM task").fetchone()[0]
            for _s, _n in _c.execute("SELECT status, COUNT(*) FROM task GROUP BY status"):
                _ts[_s] = _n
            _c.close()
        except Exception as _ex:
            _ts = {"_error": str(_ex)[:80]}
        r = {"ok": True, "files": {},
             "task_total": _tn, "task_by_status": _ts,
             "note": (("任务台账已接通：共 %d 个任务，状态分布 %s" % (_tn, _ts))
                      if _tn else "任务表为空（尚未创建任何任务）")}
        for nm in ("批量流水状态.json", "收藏夹同步状态.json"):
            fp = os.path.join(base, "数据", nm)
            try:
                with open(fp, encoding="utf-8") as f:
                    st = json.load(f)
                keep = {k: st.get(k) for k in
                        ("state", "at", "started_at", "note", "err",
                         "total", "declared", "gap", "fail", "added",
                         "folders", "folders_total", "steps", "current_step")
                        if k in st}
                r["files"][nm] = keep
            except FileNotFoundError:
                r["files"][nm] = {"exists": False}
            except Exception as ex:
                r["files"][nm] = {"exists": True, "error": str(ex)}
        return r

    _sec("health", _health)
    _sec("ledger", _ledger)
    _sec("disk", _disk)
    _sec("states", _states)
    d["ok"] = True
    return d


def _flow_elapsed(st):
    """已运行秒数。

    2026-10-24（真批次实测后）：原来 _flow_view 里 `elapsed` 硬编码 0，
    前端只能显示「进行中」，**用户看不出已经跑了多久**。
    实测那次单条卡死 12 分钟，页面上毫无异常迹象 —— 这是「点了暂停没反应」
    体感的一部分。现在按 started_at 真算；非运行态算到结束时刻为止。
    """
    sa = st.get("started_at") or ""
    if not sa:
        return 0
    try:
        t0 = datetime.strptime(sa, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return 0
    if st.get("state") in ("running", "paused"):
        end = datetime.now()
    else:
        try:
            end = datetime.strptime(st.get("at") or "", "%Y-%m-%d %H:%M:%S")
        except Exception:
            end = datetime.now()
    try:
        return max(0, int((end - t0).total_seconds()))
    except Exception:
        return 0


def _flow_view():
    """把「一键流水」的状态映射成任务卡数据。

    2026-10-22 主人报「日志按钮和进度条都没了」——真因不是被删掉：
    任务卡的显示开关挂在本函数的 label 上，而一键流水走的是
    数据\\批量流水状态.json + logs\\流水-*.log，**根本不写 ST["job"]**，
    于是 label 恒为空 → 前端 `if(!j.label){card.style.display='none'}` →
    整张卡（日志按钮 / 进度条 / 停止按钮）一起消失。
    """
    try:
        base = os.path.dirname(os.path.abspath(__file__))
        sp = os.path.join(base, "数据", "批量流水状态.json")
        try:
            with open(sp, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            return None
        if not st or st.get("state") in (None, "never"):
            return None
        state = st.get("state")
        running = (state == "running")
        step = st.get("current_step") or ""
        LBL = {"download": "下载视频", "srt": "生成转写",
               "kb": "知识入库", "vlm": "视频理解"}
        lbl = st.get("step_label") or LBL.get(step, step or "一键流水")
        # blocked = 环境预检拦下（CDP/STT/磁盘不通，一条都没跑）
        if state == "blocked":
            lbl = "环境预检不通过"
        elif state == "paused":
            lbl = "已暂停（等当前步骤结束）"
        elif state == "cancelled":
            lbl = "已取消"
        elif state == "failed":
            lbl = lbl + "（失败）"
        elif state == "partial":
            lbl = lbl + "（部分完成）"
        ok = fail = total = 0
        for r in (st.get("results") or []):
            todo = r.get("todo") or 0
            miss = r.get("still_missing") or 0
            total += todo
            fail += miss
            ok += max(0, todo - miss)
        log = []
        try:
            logdir = os.path.join(base, "logs")
            day = datetime.now().strftime("%Y%m%d")
            cand = []
            for fn in os.listdir(logdir):
                if fn.startswith("流水-") and fn.endswith(".log"):
                    cand.append((os.path.getmtime(os.path.join(logdir, fn)), fn))
            cand.sort(reverse=True)
            pick = None
            for _, fn in cand:                       # 优先：当前步 + 当天
                if step and step in fn and day in fn:
                    pick = fn
                    break
            if not pick and cand:                    # 其次：最近一份
                pick = cand[0][1]
            if pick:
                p = os.path.join(logdir, pick)
                size = os.path.getsize(p)
                with open(p, "r", encoding="utf-8", errors="replace") as rf:
                    rf.seek(max(0, size - 150000))
                    lines = [x.rstrip() for x in rf.read().splitlines() if x.strip()]
                out, lastpct = [], -1
                for line in lines:                   # 进度行节流：只留百分比变化的
                    m = re.search(r"\[下载\]\s+(\d+)%", line)
                    if m:
                        pv = int(m.group(1))
                        if pv == lastpct:
                            continue
                        lastpct = pv
                    out.append(line)
                log = ["── 日志 %s ──" % pick] + out[-260:]
        except Exception:
            log = []
        if not log:
            log = [st.get("note") or "（还没有日志）"]
        try:
            mt = os.path.getmtime(sp)
        except Exception:
            mt = 0
        return {
            "id": "flow", "kind": "flow",
            # 2026-10-24 阶段 A：把 state / note / blocked / preflight 透给前端。
            # 原来这里是固定字段白名单，预检拦下时前端只看到「已结束」，
            # 不知道为什么 —— 那就等于白拦（用户只会以为程序坏了）。
            "state": state,
            "note": st.get("note") or "",
            "blocked": st.get("blocked") or [],
            "preflight": st.get("preflight") or {},
            "label": "一键流水 · " + lbl + ("（进行中）" if running else "（已结束）"),
            "running": running, "done": not running, "rc": 0,
            "started": (st.get("started_at") or "")[-8:],
            "elapsed": _flow_elapsed(st),
            # 当前处理到第几条 / 单条超时阈值 —— 前端据此显示
            # 「正在等待第 3/20 条（已 4 分 12 秒）」，卡死时用户看得见。
            "current": st.get("i") or 0,
            "item_timeout": st.get("item_timeout") or 90,
            "log": log,
            "total": total or (st.get("ids") or 0),
            "ok": ok, "fail": fail,
            "src": "flow", "_mt": mt,
        }
    except Exception:
        return None


def _job_view():
    j = ST.get("job")
    # 一键流水不写 ST["job"]，它写 数据\批量流水状态.json —— 两者取"更新的那个"。
    fv = _flow_view()
    base = None
    if j and j.get("label"):
        live = j.get("proc") is not None and j["proc"].poll() is None
        if live or not fv or (fv.get("_mt") or 0) <= (j.get("t0") or 0):
            base = _job_view_raw(j)
    if base is None:
        base = fv or {"running": False, "log": [], "label": "", "done": True, "rc": None}
    # 2026-10-23：把「所有正在跑的链路」一起回给前端。
    # 改多槽前这里只有一条，所以面板只能显示一个任务，主人看不到下载和
    # 理解其实都在跑。现在附一个 jobs 数组，前端按它列出来。
    runs = []
    for slot, jj in list(_jobs().items()):
        if jj and jj.get("proc") is not None and jj["proc"].poll() is None:
            runs.append({
                "slot": slot,
                "kind": jj.get("kind"),
                "label": jj.get("label") or "",
                "started": jj.get("started") or "",
                "elapsed": round(time.time() - (jj.get("t0") or time.time()), 1),
                "total": jj.get("total", 0),
                "ok": jj.get("ok", 0),
                "fail": jj.get("fail", 0),
                "src": "slot",
            })
    if fv and fv.get("running"):
        runs.append({
            "slot": "flow", "kind": "flow",
            "label": fv.get("label") or "一键流水",
            "started": fv.get("started") or "",
            "elapsed": fv.get("elapsed") or 0,
            "total": fv.get("total") or 0,
            "ok": fv.get("ok") or 0,
            "fail": fv.get("fail") or 0,
            "src": "flow",
        })
    base["jobs"] = runs
    base["running_count"] = len(runs)
    return base


_DL_LOG_PATS = ("流水-下载-", "挂机下载-")


def _dl_log_view(tail_n=400):
    """下载实时日志与进度（2026-11-04）。

    为什么单独做这一层：红框面板原来只读 /favsync/log（收藏同步），
    下载的进度从来没进过面板；而 dl/state 只认 logs\\挂机下载-*.log，
    一键流水写的却是 logs\\流水-下载-*.log —— 两边永远对不上，面板必然空白。
    数据源两个，取更新鲜的那个：内存 job（面板点「开始下载」起的）
    与磁盘日志（一键流水/挂机下载，进程死了也留得下）。
    """
    import re as _re
    out = {"ok": True, "running": False, "state": "idle", "lines": [],
           "label": "", "file": "", "idx": 0, "total": 0, "pct": 0,
           "cur": "", "added": 0, "fail": 0, "reused": 0,
           "started": "", "elapsed": 0, "err": "", "src": ""}
    lines = []
    # ① 内存 job（dl 槽位优先）
    j = None
    try:
        j = _jobs().get("dl")
    except Exception:
        j = None
    if not j:
        _jj = ST.get("job") or {}
        _k = str(_jj.get("kind") or "")
        if _k.startswith("dl") or _k.startswith("flow"):
            j = _jj
    if j and j.get("log"):
        lines = [str(x) for x in j.get("log")][-tail_n:]
        out["src"] = "job"
        out["label"] = j.get("label") or ""
        out["started"] = j.get("started") or ""
        out["total"] = int(j.get("total") or 0)
        out["elapsed"] = round(time.time() - (j.get("t0") or time.time()), 1)
        try:
            out["running"] = bool(j.get("proc") is not None
                                  and j["proc"].poll() is None)
        except Exception:
            out["running"] = False
    # ② 磁盘日志：正在写（180 秒内有新行）就压过内存 job
    try:
        ldir = os.path.join(HERE, "logs")
        cands = []
        if os.path.isdir(ldir):
            for n in os.listdir(ldir):
                if n.endswith(".log") and n.startswith(_DL_LOG_PATS):
                    p = os.path.join(ldir, n)
                    try:
                        cands.append((os.path.getmtime(p), p, n))
                    except Exception:
                        pass
        if cands:
            cands.sort()
            _mt, _p, _n = cands[-1]
            _fresh = (time.time() - _mt) < 180
            if (out["src"] != "job") or (not out["running"] and _fresh):
                _d = []
                with open(_p, "r", encoding="utf-8", errors="replace") as f:
                    for ln in f:
                        ln = ln.rstrip("\r\n")
                        if ln:
                            _d.append(ln)
                lines = _d[-tail_n:]
                out["src"] = "file"
                out["file"] = _n
                out["running"] = _fresh
                if not out["label"]:
                    out["label"] = _n
    except Exception as ex:
        out["err"] = str(ex)
    out["lines"] = lines
    # ③ 从日志行解析进度
    re_i = _re.compile(r"\[(\d+)/(\d+)\]\s*下载中\s*(.+)$")
    re_p = _re.compile(r"\[下载\]\s*(\d+)%")
    re_a = _re.compile(r"新下\s*(\d+)\s*｜\s*复用(?:磁盘)?\s*(\d+)")
    re_f = _re.compile(r"失败\s*(\d+)")
    for ln in lines:
        m = re_i.search(ln)
        if m:
            out["idx"] = int(m.group(1))
            out["total"] = int(m.group(2))
            out["cur"] = m.group(3).strip()
            continue
        m = re_p.search(ln)
        if m:
            out["pct"] = int(m.group(1))
            continue
        m = re_a.search(ln)
        if m:
            out["added"] = int(m.group(1))
            out["reused"] = int(m.group(2))
        m = re_f.search(ln)
        if m:
            out["fail"] = int(m.group(1))
    # ④ 状态只按日志自己说的，不猜
    _tail = "\n".join(lines[-6:])
    if out["running"]:
        out["state"] = "running"
    elif "熔断中止" in _tail:
        out["state"] = "failed"
    elif out["idx"] or out["added"]:
        out["state"] = "done"
    else:
        out["state"] = "idle"
    return out


def _job_view_raw(j):
    if not j:
        return {"running": False, "log": [], "label": "", "done": True, "rc": None}
    return {
        "id": j.get("id"),
        "kind": j.get("kind"),
        "label": j.get("label"),
        "running": j.get("proc") is not None and j["proc"].poll() is None,
        "done": j.get("done", False),
        "rc": j.get("rc"),
        "started": j.get("started"),
        "elapsed": round(time.time() - j.get("t0", time.time()), 1),
        "log": j.get("log", [])[-400:],
        "total": j.get("total", 0),
        "ok": j.get("ok", 0),
        "fail": j.get("fail", 0),
    }


# ── 卡死看门狗（2026-10-22）────────────────────────────────────────────
# 实测缺口：一条视频卡住（浏览器没响应、STT 挂住）时子进程还在、但不再产任何
# 输出，原来的循环 `while p.poll() is None` 会**一直等**，面板永远停在 running。
# 「任务能不能正确结束」在这一格是空的 —— 一条卡死 = 整批永远不结束。
# 判据：子进程还活着 + 已经 N 分钟没有任何新输出 → 杀掉，把原因写进日志，
# 让这一条按失败落账、后面的照跑（而不是整批陪它一起等）。
IDLE_LIMIT = float(os.environ.get("DOUYIN_IDLE_LIMIT") or 1500)   # 25 分钟


def _idle_too_long(last_ts, limit=None):
    return (time.time() - float(last_ts or 0)) > float(limit or IDLE_LIMIT)


def _guard_idle(proc, last_ts, limit=None):
    """没有新输出超时 → 杀掉子进程。返回是否真的杀了。"""
    if proc is None or proc.poll() is not None or not _idle_too_long(last_ts, limit):
        return False
    try:
        proc.kill()
    except Exception:
        pass
    return True


def _norm_quality(v):
    """把前端传来的画质档位规范成 douyin_cli_pipeline 认得的值（2026-10-23）。

    允许：max / best / highest（= 最高可用）、1080 / 720 / 576 / 540 / 480 等具体档。
    认不出的一律回落 'max' —— 宁可给最高可用，也不给下载器一个它看不懂的档位。
    注意：'1080' 是**目标档**，不是承诺。平台没有该档时下载器退回最高可用，
    并在结果里如实记 quality_actual，不虚报。
    """
    s = str(v or "").strip().lower().replace("p", "")
    if s in ("", "max", "best", "highest", "auto"):
        return "max"
    try:
        n = int(s)
    except Exception:
        return "max"
    return str(n) if n in (480, 540, 576, 720, 1080, 1440, 2160) else "max"


# ── 任务槽位（2026-10-23 主人指令）────────────────────────────────────
# 原话：「我希望视频理解和视频下载转字幕这两个不同的链路不要互相干扰……
#         那两个都要同时可以运行。」
#
# 原来 ST["job"] 是**全局唯一工位**（老 docstring 原话「一次只允许一个任务」），
# 后果：视频理解占着它，下载/转写一按就被直接拒绝，面板只回一句
# 「已有任务在跑：视频理解 · 180 条」。而这两条链路本来互不相干 ——
# 理解是读本地 mp4 抽帧喂视觉模型，下载是走网络拿文件，没有任何理由排队。
#
# 现在改成**按槽位互斥**：
#   · 同一槽内仍只许一个（防止两个下载抢同一批文件、两路转写抢同一个 STT）
#   · 不同槽并行（下载 / 转写 / 理解 / 知识库 四条各走各的）
_SLOT_ALIAS = {
    "dl": "dl", "download": "dl",    # 下载有两个入口（批量下载 / 挂机下载），同一槽
    "srt": "srt",                    # 转写
    "vlm": "vlm",                    # 视频理解
    "analyze": "kb",                 # 知识库转换
}
SLOT_NAMES = {"dl": "下载", "srt": "转写", "vlm": "视频理解", "kb": "知识库"}


def _slot_of(kind):
    k = str(kind or "").strip()
    return _SLOT_ALIAS.get(k, k or "other")


def _jobs():
    """槽位表。老进程里这个键可能不存在（路由按 mtime 热重载、服务不重启），
    所以每处访问都走 setdefault，不能假定 ST 初始化过。"""
    d = ST.setdefault("jobs", {})
    # 热重载迁移：改多槽之前启动的任务只躺在 ST["job"] 里、没占槽。
    # 不补登记的话新逻辑会以为该槽空着，允许再起一个同槽任务
    # （两个下载抢同一批文件 / 两个 8B 抢显存）。
    j = ST.get("job")
    if j and j.get("slot") is None:
        s = _slot_of(j.get("kind"))
        j["slot"] = s
        if j.get("proc") is not None and j["proc"].poll() is None:
            d.setdefault(s, j)
    return d


def _slot_live(slot):
    """该槽位是否有活着的任务；有则返回它。"""
    j = _jobs().get(slot)
    if j and j.get("proc") is not None and j["proc"].poll() is None:
        return j
    return None


def _run_bg(kind, label, cmd, cwd=DOUYIN_DIR, total=0, env=None):
    """起一个后台子进程，逐行收日志。

    2026-10-23：由「全局唯一工位」改为「按槽位互斥」，见 _SLOT_ALIAS 说明。
    同一槽仍只许一个，不同槽并行。
    """
    slot = _slot_of(kind)
    with ST["lock"]:
        cur = _slot_live(slot)
        if cur:
            return {"ok": False,
                    "error": "「%s」链路已在跑：%s"
                             % (SLOT_NAMES.get(slot, slot), cur.get("label"))}
        ST["seq"] += 1
        job = {
            "id": ST["seq"], "kind": kind, "slot": slot, "label": label, "cmd": cmd,
            "log": ["$ " + " ".join(cmd)], "t0": time.time(), "done": False,
            "rc": None, "started": datetime.now().strftime("%H:%M:%S"),
            "total": total, "ok": 0, "fail": 0, "proc": None,
            "last": time.time(),
        }
        _jobs()[slot] = job      # 该槽位占住
        ST["job"] = job          # 兼容旧读点：取「最近启动的那个」
    e = dict(os.environ)
    e["PYTHONIOENCODING"] = "utf-8"
    e["PYTHONUNBUFFERED"] = "1"
    if env:
        e.update(env)
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=_no_window(), env=e,
        )
    except Exception as ex:
        job["log"].append("[启动失败] %s" % ex)
        job["done"] = True
        job["rc"] = -1
        return {"ok": False, "error": str(ex)}
    job["proc"] = proc

    def watch():
        """唯一工位被卡死的兜底：超时无输出就杀，别让它一直占着。"""
        while proc.poll() is None:
            time.sleep(15)
            if _guard_idle(proc, job.get("last")):
                try:
                    job["log"].append(
                        "[看门狗] 已 %d 分钟没有新输出，判定卡死，终止子进程"
                        % int(IDLE_LIMIT / 60))
                except Exception:
                    pass
                break

    threading.Thread(target=watch, daemon=True).start()

    def pump():
        # 进度行（"[下载] 63% (4112KB/6525KB)"）一条视频能刷几百行，会把真结果冲掉。
        # 只保留百分比发生变化的那一行 —— 面板上看得到进度，又不会被淹。
        last_pct = [-1]
        results = []

        def emit(line):
            job["last"] = time.time()      # 看门狗按这个判「还在动吗」
            m = re.search(r"\[下载\]\s+(\d+)%", line)
            if m:
                pct = int(m.group(1))
                if pct == last_pct[0]:
                    return
                last_pct[0] = pct
            job["log"].append(line)

        try:
            for line in proc.stdout:
                line = line.rstrip("\r\n")
                emit(line)
                if line.startswith("  RESULT "):
                    try:
                        results.append(json.loads(line[9:]))
                    except Exception:
                        pass
                if '"success": true' in line or "OK " in line:
                    job["ok"] += 1
                if '"success": false' in line or "[失败]" in line:
                    job["fail"] += 1
        except Exception:
            pass
        finally:
            proc.wait()
            job["rc"] = proc.returncode
            job["done"] = True
            job["proc"] = None
            job["log"].append("── 结束，退出码 %s ──" % proc.returncode)
            _apply_results(results)

    threading.Thread(target=pump, daemon=True).start()
    return {"ok": True, "job": _job_view()}


def _stop_job(slot=None):
    """停任务。带 slot 只停那一条链路，不带则停所有在跑的。

    2026-10-23：改多槽后必须支持按槽停 —— 否则「停止下载」会把正在跑的
    视频理解一起杀掉，正是主人要避免的互相干扰。
    """
    if slot:
        s = _slot_of(slot)
        j = _jobs().get(s)
        if not j or j.get("proc") is None or j["proc"].poll() is not None:
            return {"ok": True, "note": "「%s」没有在跑的任务"
                                        % SLOT_NAMES.get(s, s)}
        try:
            j["proc"].kill()
            return {"ok": True, "stopped": s}
        except Exception as ex:
            return {"ok": False, "error": str(ex)}
    n = 0
    stopped = []
    for s, j in list(_jobs().items()):
        if j and j.get("proc") is not None and j["proc"].poll() is None:
            try:
                j["proc"].kill()
                stopped.append(s)
                n += 1
            except Exception:
                pass
    if not n:
        return {"ok": True, "note": "没有在跑的任务"}
    return {"ok": True, "stopped": stopped, "count": n}


def _apply_results(results):
    """驱动脚本每条都回一行 `RESULT {json}` —— 按它把队列状态改成 done/failed。
    之前只靠「猜文件是否存在」来判成败，结果是：明明成功下载了，队列却标成 failed
    （2026-10-04 实测踩到）。成败必须由驱动回报，不能猜。
    2026-10-18：no_speech=True（无语音视频，BGM/纯字幕类）也是成功 —— 视频在、
    字幕本来就不该有，标 done 并带 ns 标记，前端显示「完成·无字幕」。"""
    if not results:
        return
    try:
        d = _ensure_links_store()
        by_url = {r.get("url"): r for r in results if r.get("url")}
        for it in d["items"]:
            r = by_url.get(it.get("url"))
            if not r:
                continue
            it["state"] = "done" if r.get("ok") else "failed"
            it["video"] = r.get("video")
            it["srt"] = r.get("srt")
            it["error"] = r.get("error")
            it["no_speech"] = bool(r.get("no_speech"))
            if r.get("desc"):
                it["title"] = r["desc"][:80]
        _dump_json(LINKS_JSON, d)
    except Exception:
        pass


def _refresh_queue_states():
    """兜底：驱动没回报（例如被强杀）时，按产物落盘情况收尾。
    只在拿不到 RESULT 时才用，正常路径走 _apply_results。"""
    try:
        d = _ensure_links_store()
        changed = False
        for it in d["items"]:
            if it.get("state") != "running":
                continue
            it["state"] = "failed"
            changed = True
        if changed:
            _dump_json(LINKS_JSON, d)
    except Exception:
        pass


# ── 知识库同步（下载 → Obsidian 笔记 + 向量）────────────────────────────
def _kb_mod():
    """向量库模块。和本模块一样每次重新加载，保证读到最新代码。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "dy_kbvec", os.path.join(HERE, "抖音知识库向量.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _kb_write_mod():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "dy_kbwrite", os.path.join(HERE, "抖音知识库写盘.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _read_srt_text(path):
    """srt → 纯台词（剥时间轴与序号）。"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception:
        return ""
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or "-->" in s or s.isdigit():
            continue
        out.append(s)
    return "".join(out)


def _read_srt_timed(path):
    """srt → [(起始秒, 台词)]，供笔记渲染可点击时间戳。
    与 _read_srt_text 分工：指纹和向量库仍用纯文本 —— 时间轴进指纹的话，
    同一内容重转一遍会因几毫秒漂移而判成两条，去重就废了。"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception:
        return []
    out, cur = [], 0
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        if "-->" in s:
            m = re.match(r"(\d+):(\d+):(\d+)[,.]\d+", s)
            cur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else cur
            continue
        if s.isdigit():
            continue
        out.append((cur, s))   # 同一条字幕的第二行共用 cur（不许掉回 0）
    return out


def _parse_name(path):
    """从产物文件名反解 (日期, 标题)。文件名形如 2026-08-03_标题.srt。"""
    import re as _re
    nm = os.path.splitext(os.path.basename(path or ""))[0]
    nm = _re.sub(r"_20\d{12}_[0-9a-f]{6,}$", "", nm)  # 去掉重复下载后缀
    m = _re.match(r"^(\d{4}-\d{2}-\d{2})_(.+)$", nm)
    if m:
        return m.group(1), m.group(2).strip()
    return "", nm.strip()


def sync_result_to_kb(r):
    """把一条下载/转写结果同步进 Obsidian + 向量库。

    设计要点：
      * 指纹用**逐字稿内容**（不是文件名）—— 同一视频的重复副本，文件名不同、
        内容相同，必须认成同一条，否则知识库会被重复条目灌满。
      * 字幕缺失也建条目（正文标注「尚未生成」），这样面板上能看到待办。
      * 整个函数不许抛异常把下载搞挂 —— 调用方已 try，这里再兜一层。
    """
    import hashlib
    srt = r.get("subtitle_path") or ""
    video = r.get("video_path") or ""
    text = _read_srt_text(srt) if srt else ""
    timed = _read_srt_timed(srt) if srt else []
    # 笔记里的时间戳要能点回原视频：取本轮链接里的第一个 URL（抖音短链/B站链接都吃 ?t=秒）
    _m = _URL_RE.search((r.get("url") or "") + " " + (r.get("share_url") or ""))
    date, title = _parse_name(srt or video)
    title = r.get("desc") or title
    fp = hashlib.md5(text.encode("utf-8")).hexdigest() if text else ""
    aid = "v_" + (fp[:16] if fp else hashlib.md5(
        (video or title).encode("utf-8")).hexdigest()[:16])

    rec = {
        "aweme_id": aid, "title": title, "author": r.get("author") or "",
        # ★2026-10-25（V3 阶段1.2）：aid 是「内容指纹」（用于同内容不同文件名去重），
        #   原始抖音作品 ID 必须单独保留 —— 否则入库后无法从笔记反查作品。
        #   不改主键、不改既有去重逻辑，只多记一个字段。
        "src_aweme_id": str(r.get("aweme_id") or ""),
        "url": r.get("url") or "", "folder": r.get("folder") or "ai",
        "collected": date or datetime.now().strftime("%Y-%m-%d"),
        "transcript": text, "summary": r.get("summary") or "",
        "category": r.get("category") or "",
        "video_path": video, "srt_path": srt, "fp": fp,
        # 2026-10-18 学 bili-creator-to-knowledge：逐字稿带可点击时间戳。
        "timed": timed,
        # 时间戳链接落点优先级：抖音数字 id（www.douyin.com/video/<id> 认 ?t=秒；
        # v.douyin.com 短链是 302，t= 会被吞）> 分享文本里的第一个 URL > 页面直链。
        "watch_url": ("https://www.douyin.com/video/%s" % r["aweme_id"]
                      if str(r.get("aweme_id") or "").isdigit()
                      else (_m.group(0) if _m else (r.get("page_url") or ""))),
    }
    note_rel = ""
    indexed = False
    try:
        w = _kb_write_mod()
        note_rel, _abs = w.write_note(rec)
        rec["note_path"] = note_rel
    except Exception as ex:
        print("[kb] 写笔记失败: %s" % ex)
    if text:
        try:
            kb = _kb_mod()
            kb.upsert_doc(rec)
            indexed = True
        except Exception as ex:
            print("[kb] 入向量库失败: %s" % ex)
    return {"note": note_rel, "indexed": indexed, "aid": aid}


def _kb_vec_stats():
    """向量知识库的体检数据（面板「知识库整理」页用）。"""
    try:
        kb = _kb_mod()
        s = kb.stats()
        try:
            w = _kb_write_mod()
            s["obsidian_notes"] = w.count_notes()
            s["obsidian_root"] = w.OBSIDIAN_KB
        except Exception:
            s["obsidian_notes"] = 0
        s["embed_ok"] = bool(kb.embed_alive())
        # 2026-10-17 加：嵌入到底跑在哪台，一眼可见。
        # 以前只显示 ok/不 ok，101 挂了跟模型没装长得一模一样，排查要翻日志。
        try:
            s["embed_where"] = kb.embed_where() or ""
            s["embed_why"] = kb.embed_why() or ""
        except Exception:
            s["embed_where"] = ""
            s["embed_why"] = ""
        return s
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def _kb_build(data=None):
    """把产物目录里**所有**已有字幕灌进 Obsidian + 向量库。

    为什么要有这个入口：字幕早就转好了，但知识库是新建的；
    不可能让主人为了进库把 37 条视频再下一遍。这里就地扫描、就地入库。
    幂等：按内容指纹去重，重复点只是刷新，不会灌出重复条目。
    """
    import hashlib
    data = data or {}
    W = _kb_write_mod()
    KB = _kb_mod()
    out = _read_ini_path()
    if not os.path.isdir(out):
        return {"ok": False, "error": "产物目录不存在: %s" % out}
    folder = data.get("folder") or "ai"
    _wraw = data.get("paths") or []
    if isinstance(_wraw, str):           # 同上：字符串要当单元素，不能逐字符
        _wraw = [_wraw]
    want = [str(p) for p in _wraw if p]
    if want:
        # 勾选后只灌这几条（2026-10-19）：从前这里永远扫整个目录 ——
        # 勾 4 条却灌 400 条，与「只作用于所选」冲突。
        srts = []
        for p in want:
            # 前端给的是 .srt 路径（也可能给 .mp4）—— 两种都要能认，
            # 只剥 .mp4 会去找 `xxx.srt.srt`，静默 0 命中（2026-10-19 实测踩到）。
            low = p.lower()
            stem = p[:-4] if (low.endswith(".mp4") or low.endswith(".srt")) else p
            cand = os.path.basename(stem) + ".srt"
            if os.path.exists(os.path.join(out, cand)):
                srts.append(cand)
        srts = sorted(set(srts))
    else:
        srts = [f for f in os.listdir(out) if f.lower().endswith(".srt")]
    seen, added, skipped, failed = {}, 0, 0, 0
    for s in srts:
        sp = os.path.join(out, s)
        try:
            text = _read_srt_text(sp)
        except Exception:
            failed += 1
            continue
        if len(text) < 30:
            skipped += 1
            continue
        fp = hashlib.md5(text.encode("utf-8")).hexdigest()
        if fp in seen:                      # 同一内容的多个字幕副本
            skipped += 1
            continue
        seen[fp] = s
        date, title = _parse_name(s)
        aid = "srt_" + fp[:16]
        vpath = os.path.join(out, _clean_stem(s) + ".mp4")
        rec = {"aweme_id": aid, "title": title, "author": "", "url": "",
               "folder": folder, "collected": date, "transcript": text,
               "summary": "", "video_path": vpath if os.path.exists(vpath) else "",
               "srt_path": sp, "fp": fp,
               # 回填也带时间戳：watch_url 留空 → write_note 落「本地播放」链接
               "timed": _read_srt_timed(sp)}
        try:
            rel, _abs = W.write_note(rec)
            rec["note_path"] = rel
        except Exception:
            pass
        try:
            KB.upsert_doc(rec)
            added += 1
        except Exception:
            failed += 1
    try:
        W.update_index()
    except Exception:
        pass
    return {"ok": True, "scanned": len(srts), "indexed": added,
            "skipped": skipped, "failed": failed,
            "stats": _kb_vec_stats()}


# ── 逐字稿工作流（主人 2026-10-05 确认的真实流程：豆包优先 → 不行才下载）──
def _wf_mod():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "wf", os.path.join(HERE, "逐字稿工作流.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tb_mod():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "tb", os.path.join(HERE, "Tabbit浏览器.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _job_view_simple(jid):
    """给面板看的一行任务（含逐条明细）。"""
    wf = _wf_mod()
    j = wf.load_job(jid)
    if not j:
        return {"ok": False, "error": "没有这个任务"}
    return {"ok": True, "job": j, "counts": wf._counts(j)}


def _batch_run(data):
    """挂机采集主入口：收藏夹 + 时间范围 → 逐字稿 → 知识库。

    原料是**已采到的分享口令**（raw_favorites.raw_share_text）——
    那是喂给豆包/下载器的正确输入（带乱码前缀的原文）。
    没有口令的 vid 只能跳过并如实报数，不能假装采了。
    """
    folder = data.get("folder") or ""
    days = int(data.get("days") or 0)
    limit = int(data.get("limit") or 50)
    mode = data.get("mode") or "stt_only"   # 豆包流程已废：缺省即「下载+本地转写」
    db = FAV_DB
    if not os.path.exists(db):
        return {"ok": False, "error": "找不到收藏夹库"}
    try:
        import datetime as _dt
        c = sqlite3.connect(db, timeout=15)
        c.row_factory = sqlite3.Row
        # 找这个收藏夹对应的 folder_name
        r = c.execute("SELECT folder_name FROM favorite_page_items "
                      "WHERE folder_id=? OR folder_name=? LIMIT 1",
                      (folder, folder)).fetchone()
        fname = r["folder_name"] if r else folder

        # 已有口令的条目（优先取带逐字稿为空的新条目）
        rows = c.execute(
            "SELECT video_id, share_url, raw_share_text, title, transcript, "
            "collected_at FROM raw_favorites WHERE favorite_folder=? "
            "AND share_url LIKE '%douyin.com%' "
            "ORDER BY (CASE WHEN COALESCE(transcript,'')='' THEN 0 ELSE 1 END), "
            "COALESCE(collected_at,'') DESC LIMIT ?", (fname, max(int(limit) * 3, 200))
        ).fetchall()

        # 时间过滤：用 raw_favorites.collected_at（**与预览 _fav_scan 同一口径**）
        # ⚠️ 两处口径必须一致，否则「预览说 50 条、实际跑 0 条」。
        # 另外这里的日期是「我们采到它的时间」，不是视频发布日期 —— 抖音 API 不给。
        texts, picked, skipped_text, skipped_time = [], [], 0, 0
        if days > 0:
            cutoff = (_dt.datetime.now() -
                      _dt.timedelta(days=days)).strftime("%Y-%m-%d")
        else:
            cutoff = ""
        for r in rows:
            if len(texts) >= int(limit):
                break
            if (r["transcript"] or "").strip():
                skipped_text += 1
                continue                      # 已有逐字稿，跳过
            if cutoff and (r["collected_at"] or "")[:10] < cutoff:
                skipped_time += 1
                continue
            raw = (r["raw_share_text"] or "").strip() or (r["share_url"] or "")
            if not raw:
                continue
            texts.append(raw)
            picked.append({"video_id": r["video_id"],
                           "title": (r["title"] or "")[:80],
                           "collected_at": r["collected_at"] or ""})
        c.close()
    except Exception as ex:
        return {"ok": False, "error": str(ex)}

    if not texts:
        # 分清「时间范围内没有」和「根本没口令」——两种原因给不同的话
        why = []
        if skipped_time:
            why.append("时间范围内没有（这个收藏夹的条目都是 %s 采的，"
                       "「近 %d 天」自然是空的 —— 想全采就把时间范围选「全部」）"
                       % ((rows[0]["collected_at"] or "")[:7] if rows else "?", days))
        if skipped_text:
            why.append("有 %d 条已经有逐字稿了，跳过" % skipped_text)
        return {"ok": False,
                "error": "没找到可处理的条目。" + ("；".join(why) if why
                          else "这个收藏夹里没有可用的分享口令（要先跑口令采集）"),
                "skipped_time": skipped_time, "skipped_have_text": skipped_text}

    wf = _wf_mod()
    res = wf.start_job(
        label="挂机采集 · %s · %s" % (fname, ("近%d天" % days) if days else "全部"),
        texts=texts, mode=mode, folder=fname,
        doubao_timeout=int(data.get("timeout") or 240))
    if not res.get("ok"):
        return res
    job = res["job"]
    job["source"] = "batch"
    job["picked"] = picked
    job["skipped_have_text"] = skipped_text
    wf.save_job(job)
    # 统一返回结构：前端读 d.job.id
    return {"ok": True, "job": job, "picked": picked,
            "skipped_have_text": skipped_text, "skipped_time": skipped_time}


def _reveal(path):
    """在资源管理器里打开并选中这个文件。

    安全：只允许产物目录内的路径（防目录穿越）。
    ⚠️ explorer 会**返回非 0 退出码**即使成功（这是它的老毛病），
    所以不能用 rc 判成败 —— 只看「文件在不在」「是不是在允许目录里」。
    """
    if not path:
        return {"ok": False, "error": "没有路径"}
    out = os.path.abspath(_read_ini_path())
    allow = os.path.dirname(out) or out
    ap = os.path.abspath(path)
    if not (ap.lower().startswith(out.lower() + os.sep)
            or ap.lower().startswith(allow.lower() + os.sep)):
        return {"ok": False, "error": "只能打开产物盘内的文件"}
    if not os.path.exists(ap):
        return {"ok": False, "error": "文件不存在：%s" % ap}
    try:
        subprocess.Popen(["explorer", "/select,", ap],
                         creationflags=_no_window())
        return {"ok": True, "path": ap}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def _fav_state():
    """收藏夹现状（只读）—— 挂机采集那一栏的底数。

    数据源是主人 6 月那个 `抖音收藏转知识库` 项目的库：
      favorite_page_items  = API 采到的 vid 列表（当导航地图）
      raw_favorites        = 已采到的分享口令
    本函数**只读**，不触发采集。

    ⚠️ 实测（2026-10-05）：`favorite_page_items` 只采到了 **ai 一个文件夹**
    （2014 条），主人在抖音里其实有 33 个收藏夹。所以「按收藏夹选」这个功能
    目前只有 ai 可用。这一点要如实讲，不能让他以为 33 个都能选。
    """
    db = FAV_DB
    if not os.path.exists(db):
        return {"ok": False, "error": "找不到收藏夹库：%s" % db}
    try:
        c = sqlite3.connect(db, timeout=10)
        c.row_factory = sqlite3.Row
        vids = c.execute("SELECT COUNT(*) FROM favorite_page_items").fetchone()[0]
        folders = c.execute(
            "SELECT COUNT(DISTINCT folder_name) FROM favorite_page_items").fetchone()[0]
        share = c.execute(
            "SELECT COUNT(*) FROM raw_favorites WHERE share_url LIKE '%douyin.com%'"
        ).fetchone()[0]
        rows = c.execute(
            "SELECT folder_name,COUNT(*) n FROM favorite_page_items "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 12").fetchall()
        c.close()
        return {"ok": True, "folders": folders or 0, "vids": vids or 0,
                "share": share or 0, "todo": max(0, (vids or 0) - (share or 0)),
                "top": [{"folder": r["folder_name"], "n": r["n"]} for r in rows],
                "db": db}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def _fav_folders():
    """可选的收藏夹列表（挂机采集的下拉框）。

    只列**有 vid 底数**的收藏夹 —— 没底数的选了也采不出东西。
    """
    db = FAV_DB
    if not os.path.exists(db):
        return {"ok": False, "error": "找不到收藏夹库", "folders": []}
    try:
        c = sqlite3.connect(db, timeout=10)
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT folder_name, folder_id, COUNT(*) n, "
            "SUM(CASE WHEN has_share_text=1 THEN 1 ELSE 0 END) got "
            "FROM favorite_page_items GROUP BY folder_name, folder_id "
            "ORDER BY n DESC").fetchall()
        # 已经在 raw_favorites 里采到口令的，按文件夹统计
        gotmap = {}
        try:
            for r in c.execute(
                    "SELECT favorite_folder, COUNT(*) n FROM raw_favorites "
                    "WHERE share_url LIKE '%douyin.com%' GROUP BY 1"):
                gotmap[r[0]] = r[1]
        except Exception:
            pass
        c.close()
        # 2026-10-24 V2.1 修：前端读 f.count（L1488/L3269），而本函数原只给 n →
        # 收藏夹条数在界面上一直是 undefined。两个键都给，旧调用方不受影响。
        fs = [{"name": r["folder_name"] or "(未命名)",
               "id": r["folder_id"] or r["folder_name"],
               "count": int(r["n"] or 0), "n": r["n"],
               "got": gotmap.get(r["folder_name"], 0)} for r in rows]
        return {"ok": True, "folders": fs,
                "note": ("只有这几个收藏夹有视频底数。想采别的收藏夹，"
                         "得先跑一次「收藏夹列表采集」把它的 vid 拉下来。")}
    except Exception as ex:
        return {"ok": False, "error": str(ex), "folders": []}


def _fav_scan(folder_id, days=30, limit=50):
    """按收藏夹 + 时间范围，算出**这次要处理哪些**。

    ⚠️ 时间口径必须讲清楚（2026-10-05）：抖音 API **不返回视频发布日期**，
    所以「近一个月」实际是「最近一个月**被我们采集到**的收藏」。
    在没跑过列表采集、found_at 全空的情况下，时间筛选会退化成「全都要」——
    这种情况要如实提示，不能假装筛过了。
    """
    db = FAV_DB
    if not os.path.exists(db):
        return {"ok": False, "error": "找不到收藏夹库"}
    try:
        import datetime as _dt
        c = sqlite3.connect(db, timeout=10)
        c.row_factory = sqlite3.Row

        # 先把收藏夹名解析出来 —— 下面 raw_favorites 按 folder_name 查
        fr = c.execute("SELECT folder_name FROM favorite_page_items "
                       "WHERE folder_id=? OR folder_name=? LIMIT 1",
                       (folder_id, folder_id)).fetchone()
        fname = fr["folder_name"] if fr else folder_id

        where = "(folder_id=? OR folder_name=?)"
        total = c.execute(
            "SELECT COUNT(*) FROM favorite_page_items WHERE " + where,
            (folder_id, folder_id)).fetchone()[0]

        cutoff = ""
        if days and int(days) > 0:
            cutoff = (_dt.datetime.now() -
                      _dt.timedelta(days=int(days))).strftime("%Y-%m-%d")
        range_note = ("时间口径：近 %d 天**采集到**的（抖音 API 不给发布日期）"
                      % int(days)) if cutoff else "不限时间：整个收藏夹"

        have_text = 0
        try:
            have_text = c.execute(
                "SELECT COUNT(*) FROM raw_favorites WHERE favorite_folder=? "
                "AND share_url LIKE '%douyin.com%' "
                "AND transcript IS NOT NULL AND transcript<>''",
                (fname,)).fetchone()[0]
        except Exception:
            pass

        # ⚠️ 预览口径必须与 _batch_run **完全一致**：
        #   原料是 raw_favorites 里有口令的条目，时间按 collected_at 算。
        #   第一版预览看的是 favorite_page_items.found_at、执行看的是
        #   raw_favorites.collected_at —— 两个表两个字段，必然对不上。
        rows = c.execute(
            "SELECT video_id, title, share_url, raw_share_text, transcript, "
            "collected_at FROM raw_favorites WHERE favorite_folder=? "
            "AND share_url LIKE '%douyin.com%' "
            "ORDER BY COALESCE(collected_at,'') DESC",
            (fname,)).fetchall()
        c.close()

        avail = [x for x in rows
                 if not (x["transcript"] or "").strip()
                 and ((x["raw_share_text"] or "").strip() or (x["share_url"] or ""))]
        if cutoff:
            in_range = sum(1 for x in avail
                           if (x["collected_at"] or "")[:10] >= cutoff[:10])
        else:
            in_range = len(avail)

        items = [{"video_id": x["video_id"], "title": (x["title"] or "")[:110],
                  "author": "", "found_at": x["collected_at"] or "",
                  "has_share": True} for x in avail[:int(limit)]]

        note = ""
        got = 0
        for f in _fav_folders().get("folders", []):
            if f["id"] == folder_id or f["name"] == folder_id:
                got = f["got"]
                break
        if got == 0 and total > 0:
            note = ("这个收藏夹**还没有采到分享口令**（口令是喂给豆包/下载的原料）。"
                    "得先跑一次「口令采集」才能开工 —— 这一步需要浏览器自动化。")
        return {"ok": True, "total": total, "in_range": in_range,
                "will_do": min(int(limit), len(items)), "have_text": have_text,
                "items": items, "note": note, "range_note": range_note,
                "got_share": got}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def _kb_search(q, n=20, mode="fuse", folder=""):
    """知识库检索。embed 不可用时自动降级成纯关键词，不让整页挂掉。"""
    try:
        kb = _kb_mod()
        r = kb.search(q, limit=n, mode=mode, folder=folder)
        if not r.get("ok") and mode != "kw":
            r = kb.search(q, limit=n, mode="kw", folder=folder)
            r["degraded"] = "嵌入不可用，已降级为关键词检索"
        return r
    except Exception as ex:
        return {"ok": False, "error": str(ex), "items": []}


# ── 产物（以视频为中心）────────────────────────────────────────────────
def _clean_stem(name):
    """去掉重复下载后缀，得到「干净名」—— 把同内容的两个副本认成一家人。"""
    return re.sub(r"_20\d{12}_[0-9a-f]{6,}$", "", os.path.splitext(name)[0])


def _parse_name(path):
    """从产物文件名反解 (日期, 标题)。形如 2026-08-03_标题.srt。"""
    nm = _clean_stem(os.path.basename(path or ""))
    m = re.match(r"^(\d{4}-\d{2}-\d{2})_(.+)$", nm)
    if m:
        return m.group(1), m.group(2).strip()
    return "", nm.strip()


def _q(path):
    from urllib.parse import quote
    return quote(path, safe="")


COVER_DIRNAME = "_封面"


def _cover_fetch(aweme_id, force=False):
    """获取一条作品的封面。V2.1。

    source 必须如实标（任务书：备用截图不许伪装成平台原始封面）：
      first_image  图文作品的第一张图 —— 这是图文的正规封面
      video_frame  从视频抽帧 —— **这是备用图，不是抖音官方封面**
      platform     抖音原始封面 —— 本轮**未接**（要登录态接口，不假装已做）

    返回里 `source` 与 `note` 会原样透到前端，界面据此显示「官方封面 / 备用截图」。
    """
    import shutil
    A = _asset_mod()
    aweme_id = str(aweme_id or "").strip()
    if not aweme_id:
        return {"ok": False, "error": "缺 aweme_id"}
    try:
        out = _read_ini_path()
    except Exception:
        out = r"J:\抖音视频\9123"
    cdir = os.path.join(out, COVER_DIRNAME)
    try:
        os.makedirs(cdir, exist_ok=True)
    except OSError as ex:
        return {"ok": False, "error": "建封面目录失败: %s" % ex}

    cur = A.get(aweme_id).get("item") or {}
    if not force and cur.get("cover_path") and os.path.exists(cur["cover_path"]):
        return {"ok": True, "cached": True, "cover_path": cur["cover_path"],
                "cover_source": cur.get("cover_source") or "",
                "note": "已有封面，未重复获取"}

    # ① 图文：第一张图直接复制
    try:
        imgs = A.scan_image_posts(out)
    except Exception:
        imgs = {}
    info = imgs.get(aweme_id)
    if info and info.get("first") and os.path.exists(info["first"]):
        ext = os.path.splitext(info["first"])[1] or ".jpg"
        dst = os.path.join(cdir, "%s%s" % (aweme_id, ext))
        try:
            if os.path.abspath(info["first"]) != os.path.abspath(dst):
                shutil.copy2(info["first"], dst)
            r = A.upsert(aweme_id, cover_path=dst, cover_source="first_image",
                         cover_status=1, cover_updated_at=_now_str())
            return {"ok": True, "cover_path": dst, "cover_source": "first_image",
                    "note": "图文作品，用的是图片集第一张"}
        except Exception as ex:
            A.upsert(aweme_id, cover_status=2)
            return {"ok": False, "error": "复制封面失败: %s" % ex}

    # ② 视频：ffmpeg 抽第 1 秒 —— 明确标成备用图
    L = _ledger_mod()
    vp = ""
    try:
        c = sqlite3.connect(L.DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row
        r0 = c.execute("SELECT video_path FROM videos WHERE aweme_id=?",
                       (aweme_id,)).fetchone()
        c.close()
        vp = (r0["video_path"] if r0 else "") or ""
    except Exception:
        vp = ""
    if not vp or not os.path.exists(vp):
        A.upsert(aweme_id, cover_status=2)
        return {"ok": False, "error": "这条既没有图片集也没有视频文件，无法取封面"}
    dst = os.path.join(cdir, "%s.jpg" % aweme_id)
    try:
        import subprocess
        cp = subprocess.run(
            ["ffmpeg", "-y", "-ss", "1", "-i", vp, "-frames:v", "1",
             "-vf", "scale=480:-2", "-q:v", "3", dst],
            capture_output=True, timeout=60)
        if cp.returncode != 0 or not os.path.exists(dst):
            A.upsert(aweme_id, cover_status=2)
            _err = (cp.stderr or b"")[-300:].decode("utf-8", "replace")
            return {"ok": False, "error": "ffmpeg 抽帧失败: %s" % _err}
    except Exception as ex:
        A.upsert(aweme_id, cover_status=2)
        return {"ok": False, "error": "抽帧异常: %s" % ex}
    A.upsert(aweme_id, cover_path=dst, cover_source="video_frame",
             cover_status=1, cover_updated_at=_now_str())
    return {"ok": True, "cover_path": dst, "cover_source": "video_frame",
            "note": "这是从视频抽的**备用截图**，不是抖音官方封面"}


def _now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _wiki_scan(limit=5000):
    """扫「已理解完成」的作品，批量产生 Wiki 更新任务。V2.1。

    幂等：同一 aweme_id + 同一 vlm_path 已有 待处理/处理中/成功 记录 → 跳过。
    只产生任务，**不写 Wiki 内容** —— 真正写由 9150 侧处理。
    """
    A = _asset_mod()
    L = _ledger_mod()
    made = 0
    dup = 0
    skipped = 0
    errs = []
    try:
        c = sqlite3.connect(L.DB_PATH, timeout=20)
        c.row_factory = sqlite3.Row
        rs = c.execute(
            "SELECT aweme_id,title,vlm_path,subtitle_path,vlm_status "
            "FROM videos WHERE vlm_status=2 LIMIT ?", (int(limit),)).fetchall()
        c.close()
    except Exception as ex:
        return {"ok": False, "error": "读台账失败: %s" % ex}
    for r in rs:
        vp = r["vlm_path"] or ""
        if not vp or not os.path.exists(vp):
            skipped += 1
            continue
        res = A.wiki_push(str(r["aweme_id"]), r["title"] or "",
                          r["subtitle_path"] or "", vp, "理解完成自动入队")
        if not res.get("ok"):
            errs.append(str(res.get("error"))[:80])
            continue
        if res.get("dedup"):
            dup += 1
        else:
            made += 1
    return {"ok": True, "scanned": len(rs), "created": made, "dedup": dup,
            "skipped_no_file": skipped, "errors": errs[:5],
            "total_tasks": len(A.wiki_tasks(limit=100000))}


WIKI_BASE = "http://127.0.0.1:9150"


def _wiki_sync(limit=50):
    """把待处理的 Wiki 任务推给 9150，按真实返回更新状态。V2.1。

    契约（2026-10-24 实测核过，不是假设）：
      POST http://127.0.0.1:9150/api/control
      {"action":"douyin_task","task":{aweme_id,title,srt_path,vlm_path}}
      → {"ok":true,"result":{"ok":true,"path":...,"dedup":bool}}

    Wiki 不可用时**不丢任务**：状态保持 0（待处理），retries+1，等下次重试。
    """
    import urllib.request
    import urllib.error
    A = _asset_mod()
    pend = [x for x in A.wiki_tasks(status=0, limit=int(limit))]
    if not pend:
        return {"ok": True, "pushed": 0, "failed": 0,
                "note": "没有待处理任务"}
    pushed, failed, detail = 0, 0, []
    for t in pend:
        payload = json.dumps({
            "action": "douyin_task",
            "task": {"aweme_id": t["aweme_id"], "title": t["title"],
                     "srt_path": t["srt_path"], "vlm_path": t["vlm_path"]},
        }, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            WIKI_BASE + "/api/control", data=payload,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                j = json.loads(resp.read().decode("utf-8") or "{}")
            res = j.get("result") or {}
            if j.get("ok") and res.get("ok"):
                A.wiki_update(t["id"], status=2)
                pushed += 1
            else:
                A.wiki_update(t["id"], status=3,
                              err=str(res.get("error") or "Wiki 侧返回失败")[:300],
                              bump_retry=True)
                failed += 1
                detail.append({"id": t["id"], "error": res.get("error")})
        except Exception as ex:
            # 9150 不可用：保持待处理，只累计重试次数
            A.wiki_update(t["id"], status=0, err="Wiki 不可用: %s" % str(ex)[:200],
                          bump_retry=True)
            failed += 1
            detail.append({"id": t["id"], "error": str(ex)[:120]})
    return {"ok": True, "pushed": pushed, "failed": failed,
            "pending_before": len(pend), "detail": detail[:5]}


def _fav_move(ids, to):
    """把作品转移到另一个收藏夹 —— 三处归属一起改，硬盘文件不动。

    2026-11-04 主人：「比如明明网络运营技术的内容，我把它收藏到了明星同款，
      这时候就要有一个标签，让我可以给它转移文件夹 —— 不光是底层，
      表现（列表里显示的归属）也要能转。」

    为什么必须三处一起改（少改一处，屏幕上的数字就会对不上）：
      ① knowledge_pipeline.db → videos.folder_name
         面板的收藏夹筛选、每个夹的 count/remain 全从这张表 GROUP BY 出来，
         不改它 = 卡片还在老夹里，或者数字变了卡片没变
      ② douyin_kb.sqlite → favorite_page_items(folder_id, folder_name)
         「同步收藏夹」的范围下拉框来自这张表，不改会出现「列表换了夹、
         下次同步还去老夹里找」
      ③ 媒体资产.db → media_folder
         资产页按它列多夹归属，不同步就会出现两边归属打架
    产物是平铺目录（9123 一个目录），没有按夹分的子目录 ⇒ 只换归属、不挪文件，
    也不会把 mp4 和它的 srt 挪散成两半。
    """
    import sqlite3 as _sq
    to = to or {}
    name = str(to.get("name") or "").strip()
    fid = str(to.get("id") or "").strip()
    if not name:
        return {"ok": False, "error": "没指定目标收藏夹名"}
    ids = [str(x).strip() for x in (ids or []) if str(x).strip()]
    if not ids:
        return {"ok": False, "error": "没有选中任何作品"}

    q = ",".join("?" * len(ids))

    # ① 面板真源（列表 / 筛选 / 夹计数）
    moved = 0
    try:
        c = _sq.connect(_ledger_mod().DB_PATH, timeout=20)
        cur = c.execute(
            "UPDATE videos SET folder_name=?, updated_at=CURRENT_TIMESTAMP "
            "WHERE aweme_id IN (%s)" % q, [name] + ids)
        moved = int(cur.rowcount or 0)
        c.commit()
        c.close()
    except Exception as ex:
        return {"ok": False, "error": "台账写入失败: %s" % ex}

    # ② 收藏夹同步索引：夹已存在就沿用它的 folder_id，别硬塞 local:* 造成同名分裂
    kb_n, kb_err = 0, ""
    try:
        c = _sq.connect(FAV_DB, timeout=20)
        c.row_factory = _sq.Row
        try:
            hit = c.execute(
                "SELECT folder_id FROM favorite_page_items "
                "WHERE folder_name=? AND folder_id IS NOT NULL AND folder_id<>'' "
                "LIMIT 1", (name,)).fetchone()
            if hit and str(hit["folder_id"]):
                fid = str(hit["folder_id"])
        except Exception:
            pass
        if not fid:
            fid = "local:" + name
        try:
            cur = c.execute(
                "UPDATE favorite_page_items SET folder_id=?, folder_name=? "
                "WHERE video_id IN (%s)" % q, [fid, name] + ids)
            kb_n = int(cur.rowcount or 0)
        except Exception as ex:
            kb_err = str(ex)[:120]
        c.commit()
        c.close()
    except Exception as ex:
        kb_err = str(ex)[:120]
    if not fid:
        fid = "local:" + name

    # ③ 资产页多夹归属（失败不算致命）
    media_n = 0
    try:
        A = _asset_mod()
        for aid in ids:
            if A.set_folders(aid, [{"id": fid, "name": name}]).get("ok"):
                media_n += 1
    except Exception:
        pass

    # 审计留痕（改归属这种操作必须能回溯）
    try:
        logp = os.path.join(HERE, "数据", "转移记录.jsonl")
        with open(logp, "a", encoding="utf-8") as f:
            for aid in ids:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                    "aweme_id": aid, "to_id": fid, "to": name},
                                   ensure_ascii=False) + "\n")
    except Exception:
        pass

    return {"ok": True, "to": {"id": fid, "name": name}, "count": len(ids),
            "ledger_updated": moved, "kb_updated": kb_n,
            "media_updated": media_n, "kb_error": kb_err, "ids": ids}


def _disk_targets_for_aid(aid, out_dir):
    """★2026-11-04：按 aweme_id 从磁盘反查全部产物。

    为什么必须有它：videos.video_path 实测大量为空字符串（下载器只写了台账的
    download_status，没回写路径），于是 clean 算出的 targets 为空、一个文件没删，
    却照样写排除记录并回报 ok=True —— 主人看到的就是「删了刷新还在」。
    判据：文件名里含该 19 位 aid，且整串数字里只有它一个 19 位数字（防误伤）。
    """
    import re
    aid = str(aid or "").strip()
    if not re.fullmatch(r"\d{15,22}", aid) or not os.path.isdir(out_dir):
        return []
    got = []
    for dp, _dn, fns in os.walk(out_dir):
        for fn in fns:
            nums = re.findall(r"\d{15,22}", fn)
            if aid in nums and set(nums) == {aid}:
                got.append(os.path.join(dp, fn))
    return got


def _asset_apply(ids, action, folder=None, dry=False):
    """V2.1 批量资产管理。逐条返回结果，绝不因为一条失败中断整批。

    action 语义**严格区分**（任务书要求，不许混为一谈）：
      hide          隐藏资源但保留文件      → media_extra.hidden=1
      unhide        取消隐藏
      move          改本地分类归属          → media_folder，**不动磁盘**
      exclude       从库移除 + 写排除记录   → 不删任何文件，待下载不再补回
      clean         彻底清理                → **真删文件** + 写排除记录

    clean 的三道安全闸：
      ① 共享引用：同一 basename 被多个 aweme 指向 → 这条跳过，报"共享"
      ② dry=True 只预演，不动文件
      ③ 只删它自己的产物（mp4/srt/同名副本/图文目录/理解结果），不清别的
    """
    import shutil
    A = _asset_mod()
    ids = [str(x).strip() for x in (ids or []) if str(x).strip()]
    if not ids:
        return {"ok": False, "error": "没有选中任何资源"}
    L = _ledger_mod()
    # 一次读全表：basename → [aweme_id...]，用于共享引用判定
    owners = {}
    rows = {}
    try:
        c = sqlite3.connect(L.DB_PATH, timeout=20)
        c.row_factory = sqlite3.Row
        for r in c.execute("SELECT aweme_id,title,video_path,subtitle_path,"
                           "vlm_path,vlm_status FROM videos"):
            aid = str(r["aweme_id"] or "")
            rows[aid] = dict(r)
            vp = r["video_path"] or ""
            if vp:
                owners.setdefault(os.path.basename(vp), []).append(aid)
        c.close()
    except Exception as ex:
        return {"ok": False, "error": "读台账失败: %s" % ex}

    img_map = {}
    try:
        img_map = A.scan_image_posts(_read_ini_path())
    except Exception:
        pass

    out = []
    for aid in ids:
        rec = rows.get(aid) or {}
        title = rec.get("title") or ""
        one = {"aweme_id": aid, "title": title[:60], "action": action, "ok": False}

        if action == "hide":
            r = A.upsert(aid, hidden=1)
            one.update(ok=r.get("ok"), error=r.get("error", ""))
            out.append(one)
            continue
        if action == "unhide":
            r = A.upsert(aid, hidden=0)
            one.update(ok=r.get("ok"), error=r.get("error", ""))
            out.append(one)
            continue
        if action in ("pin", "unpin"):
            # 置顶/取消置顶：只动 priority，不改下载时间、不动文件
            r = A.upsert(aid, priority=(1 if action == "pin" else 0))
            one.update(ok=r.get("ok"), error=r.get("error", ""))
            out.append(one)
            continue
        if action == "move":
            fid = str((folder or {}).get("id") or (folder or {}).get("name") or "")
            if not fid:
                one["error"] = "没指定目标分类"
                out.append(one)
                continue
            r = A.set_folders(aid, [{"id": fid,
                                     "name": (folder or {}).get("name") or ""}])
            one.update(ok=r.get("ok"), error=r.get("error", ""))
            out.append(one)
            continue
        if action == "exclude":
            if dry:
                one.update(ok=True, dry=True, will="写排除记录，不删文件")
                out.append(one)
                continue
            r = A.exclude(aid, title, "用户从媒体库移除", "user_delete")
            one.update(ok=r.get("ok"), error=r.get("error", ""))
            out.append(one)
            continue
        if action != "clean":
            one["error"] = "不认识的动作 %s" % action
            out.append(one)
            continue

        # ── clean：先算要删什么，再核共享引用 ──
        targets, skipped = [], []
        vp = rec.get("video_path") or ""
        if vp:
            bn = os.path.basename(vp)
            share = [x for x in owners.get(bn, []) if x != aid]
            if share:
                skipped.append("视频被 %s 共用，未删" % ",".join(share[:2]))
            else:
                if os.path.exists(vp):
                    targets.append(vp)
                stem = os.path.splitext(vp)[0]
                for ext in (".srt", ".ass", ".vtt"):
                    if os.path.exists(stem + ext):
                        targets.append(stem + ext)
        for key in ("subtitle_path", "vlm_path"):
            p0 = rec.get(key) or ""
            if p0 and os.path.exists(p0) and p0 not in targets:
                targets.append(p0)
        img = img_map.get(aid)
        img_dir = (img or {}).get("dir") or ""
        if img_dir and os.path.isdir(img_dir):
            targets.append(img_dir + "\\*")     # 标记：整目录
        # ★2026-11-04：台账路径常为空 / 只指向其中一份副本，而磁盘上同一 aid
        #   往往有 1 个原名 + N 个带时间戳的重复下载文件。一律按 aid 补齐，
        #   否则「删了」只删掉一个副本，其余刷新后还挂在列表里。
        try:
            _out_root = _read_ini_path()
        except Exception:
            _out_root = ""
        for p1 in _disk_targets_for_aid(aid, _out_root):
            if p1 not in targets:
                targets.append(p1)
        if dry:
            one.update(ok=True, dry=True,
                       will=[os.path.basename(t.rstrip("\\*")) for t in targets],
                       will_count=len(targets), skipped=skipped)
            out.append(one)
            continue
        errs, gone = [], 0
        for t in targets:
            try:
                if t.endswith("\\*"):
                    shutil.rmtree(t[:-2], ignore_errors=False)
                elif os.path.exists(t):
                    os.remove(t)
                else:
                    continue
                gone += 1
            except Exception as ex:
                errs.append("%s: %s" % (os.path.basename(t), ex))
        A.exclude(aid, title, "彻底清理（含文件）", "batch_clean")
        # 删完立刻作废 /outlist 缓存：否则 30 秒内刷新仍是旧快照（看起来没删掉）
        try:
            _MEDIA_LIST_CACHE["data"] = None
            _MEDIA_LIST_CACHE["t"] = 0.0
        except Exception:
            pass
        one.update(ok=not errs, error="; ".join(errs),
                   deleted=gone, planned=len(targets), skipped=skipped)
        out.append(one)
    okn = sum(1 for x in out if x.get("ok"))
    return {"ok": True, "action": action, "total": len(out), "succeeded": okn,
            "failed": len(out) - okn, "items": out}


def _asset_mod():
    """媒体资产模块（媒体资产.py）—— V2.1 旁挂表，不动 videos 结构。

    与 _ledger_mod 同一套按 mtime 重载的做法：拆书服务器每个请求
    exec_module 一次，模块级的连接/缓存每个请求都是新的，所以按名字复用。
    """
    name = "dy_media_asset"
    m = sys.modules.get(name)
    _p = os.path.join(HERE, "媒体资产.py")
    try:
        _mt = os.path.getmtime(_p)
    except OSError:
        _mt = 0
    if m is not None and getattr(m, "_loaded_mtime", 0) == _mt:
        return m
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, _p)
    m = importlib.util.module_from_spec(spec)
    m._loaded_mtime = _mt
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


_META_CACHE = {"key": None, "vm": {}, "am": {}, "bt": {}}


def _meta_cache_key():
    """台账库 mtime —— 库一变就重读；没变就复用上一次的结果。

    2026-10-24：`_video_meta_map` 每次请求都全表读 1114 行（实测 1.08s），
    `_aweme_meta_map` 读 5438 行。合成 1.16s 的固定开销，而库几分钟才变一次。
    """
    try:
        L = _ledger_mod()
        return os.path.getmtime(L.DB_PATH)
    except Exception:
        return None


def _video_meta_map():
    """basename(video_path) → {aweme_id, folder, vlm, frames_dir, title_db}。

    2026-10-24 V2.1：`/outlist` 原本只反查 aweme_id，前端要的 folder 和
    media_type 只能靠自己 join `videos` 表兜底 —— 那是**契约缺口不是已实现**。
    这里一次读全表补齐，前端不许再自己拼。
    """
    _k = _meta_cache_key()
    if _k is not None and _META_CACHE["key"] == _k and _META_CACHE["vm"]:
        return _META_CACHE["vm"]
    m = {}
    try:
        L = _ledger_mod()
        c = sqlite3.connect(L.DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row          # ← 不设它，下面 r["video_path"] 会抛
        try:                                 #   TypeError，被 except 吞掉 → 全表映射为空
            for r in c.execute(
                    "SELECT aweme_id, video_path, folder_name, vlm_status, "
                    "frames_dir, title FROM videos WHERE video_path<>'' "
                    "AND video_path IS NOT NULL"):
                if r["video_path"]:
                    m[os.path.basename(r["video_path"])] = {
                        "aweme_id": str(r["aweme_id"] or ""),
                        "folder": r["folder_name"] or "",
                        "vlm": int(r["vlm_status"] or 0),
                        "frames_dir": r["frames_dir"] or "",
                        "title_db": r["title"] or "",
                    }
        finally:
            c.close()
    except Exception:
        pass
    if _k is not None:
        _META_CACHE["key"] = _k
        _META_CACHE["vm"] = m
    return m


def _fav_ts_str(page_index, found_at=""):
    """收藏时间 → 'YYYY-MM-DD HH:MM:SS'（秒级）。

    ★2026-11-04 主人口径：「按我收藏的时间来排序，而不是我今天看到的视频
      是我三个月以前收藏的。」
      page_index 是采集时从抖音拿到的收藏时间 epoch 秒（逐条不同、与页面顺序
      一致），found_at 只是我们这边「哪天扫到的」，一次同步会压成同一秒。
      所以：page_index 优先，缺失才退回 found_at。
    """
    try:
        pi = int(page_index or 0)
    except Exception:
        pi = 0
    if pi > 1000000000:                      # 2001-09 之后才算有效 epoch
        try:
            return datetime.fromtimestamp(pi).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    # 兜底：历史 found_at 有 '2026/10/8 23:59:49' 这种斜杠、不补零的写法，
    # 字符串比较会把它排到 '2026-11-03' 后面 —— 统一成 ISO 形式再返回。
    t = (found_at or "").strip().replace("/", "-")[:19]
    try:
        import re as _re
        m = _re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?", t)
        if m:
            y, mo, d, hh, mm, ss = m.groups()
            return "%s-%02d-%02d %02d:%02d:%02d" % (y, int(mo), int(d),
                                                     int(hh or 0), int(mm or 0), int(ss or 0))
    except Exception:
        pass
    return t


def _aweme_meta_map():
    """aweme_id → {title, folder, vlm, frames_dir, video_path, subtitle_path}。

    图文作品的 video_path 是空的，按 basename 索引查不到，所以另建一套。
    """
    _k = _meta_cache_key()
    if _k is not None and _META_CACHE["key"] == _k and _META_CACHE["am"]:
        return _META_CACHE["am"]
    m = {}
    try:
        L = _ledger_mod()
        c = sqlite3.connect(L.DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row          # ← 同上，不设就按列名取值必抛
        try:
            # ★2026-11-04：补 found_at —— 收藏时间排序要用（主人：「按我收藏的
            #   时间来排序，而不是我下载的时间」）。此前只给截到「日」的 publish_time。
            for r in c.execute(
                    "SELECT aweme_id, title, folder_name, vlm_status, frames_dir, "
                    "video_path, subtitle_path, found_at, page_index FROM videos"):
                aid = str(r["aweme_id"] or "")
                if not aid:
                    continue
                m[aid] = {
                    "title": r["title"] or "",
                    "folder": r["folder_name"] or "",
                    "vlm": int(r["vlm_status"] or 0),
                    "frames_dir": r["frames_dir"] or "",
                    "video_path": r["video_path"] or "",
                    "subtitle_path": r["subtitle_path"] or "",
                    # ★收藏时间：page_index（秒级 epoch，与抖音收藏夹页面同序）优先，
                    #   缺失时退回 found_at（同步时间）。
                    "fav_at": _fav_ts_str(r["page_index"], r["found_at"]),
                }
        finally:
            c.close()
    except Exception:
        pass
    return m


def _video_url_map():
    """basename(video_path) → aweme_id。给「已完成」清单反查抖音链接用。

    主人 2026-10-23：「也有按钮可以直接点开这个已经转写的视频，它的字幕。
    和打开这个视频的链接地址，直接转跳转抖音。」—— 文件名里没有 aweme_id，
    只能回台账反查。一次读全表，别在循环里查。
    """
    m = {}
    try:
        L = _ledger_mod()
        c = sqlite3.connect(L.DB_PATH, timeout=10)
        try:
            for aweme, vp in c.execute(
                    "SELECT aweme_id, video_path FROM videos "
                    "WHERE video_path IS NOT NULL AND video_path<>''"):
                if aweme and vp:
                    m[os.path.basename(vp)] = str(aweme)
        finally:
            c.close()
    except Exception:
        pass
    return m


# ⚠️ 2026-10-24 关键：拆书服务器**每个请求都 exec_module 一次**本模块，
#   所以任何模块级缓存（普通 dict）在每个请求里都是全新的 → 缓存等于没做。
#   实测后果：/outlist 在下载任务抢 IO 时要 15–91 秒，页面永远停在「正在读媒体库…」。
#   修法：把缓存挂在 sys 上（进程级），跨请求共享。
_MEDIA_LIST_CACHE = getattr(sys, "_douyin_media_cache", None)
if _MEDIA_LIST_CACHE is None:
    _MEDIA_LIST_CACHE = {"t": 0.0, "data": None, "busy": False}
    sys._douyin_media_cache = _MEDIA_LIST_CACHE


def _media_list_refresh():
    """后台重算一次并回填缓存。同一时刻只允许一个在跑。"""
    if _MEDIA_LIST_CACHE["busy"]:
        return
    _MEDIA_LIST_CACHE["busy"] = True
    try:
        _r = _media_list_uncached(None)
        _MEDIA_LIST_CACHE["data"] = _r
        _MEDIA_LIST_CACHE["t"] = time.time()
    except Exception:
        pass
    finally:
        _MEDIA_LIST_CACHE["busy"] = False


def _media_list(q=None):
    """视频清单。以 mp4 为主体，挂上同名字幕；同内容副本标 dup_of。

    为什么以视频为主体（2026-10-05 改）：原来按文件平铺，
    一个视频两份 mp4 + 一份 srt 会显示成三行，主人对不上哪个是哪个。

    ⚠️ 2026-10-24 两级策略（这才是「内容全没了」的真修复）：
    本函数要遍历产物目录下 1300+ 文件并逐个 stat。空闲时 0.6 秒；
    **下载任务正在写同一块盘时实测 15–91 秒**（J 盘 IO 被下载占满），
    前端等不到结果，主人看到的就是「内容全没了」—— 数据一条都没丢。

      · 已有旧结果 → **立刻返回旧结果**，后台线程重算（永不阻塞页面）
      · 没有旧结果 → 只能同步算一次（服务刚启动时会这样，页面显示「正在读媒体库…」）

    代价：下载过程中新文件最多晚一个刷新周期出现。这是正确取舍 ——
    「看到东西」比「数字精确到秒」重要。带 include_hidden 的请求不走缓存。
    """
    _no_cache = bool((q or {}).get("include_hidden"))
    if not _no_cache and _MEDIA_LIST_CACHE["data"] is not None:
        # 后台刷新限频（★2026-11-04 由 120 秒缩到 30 秒）：
        #   原值 120 秒导致「刚下载完的片子，刷新页面还是看不到」——
        #   页面拿到的是最多两分钟前的快照，主人以为下载没成功 / 同步没生效。
        #   实测扫盘已经很快（暖态 0.3–5 秒），30 秒一次不会把服务堵死；
        #   单线程排队问题仍由「先返回旧结果、后台线程重算」保证不阻塞页面。
        if time.time() - _MEDIA_LIST_CACHE["t"] > 30 and not _MEDIA_LIST_CACHE["busy"]:
            threading.Thread(target=_media_list_refresh, daemon=True).start()
        return _MEDIA_LIST_CACHE["data"]
    _result = _media_list_uncached(q)
    if not _no_cache:
        _MEDIA_LIST_CACHE["t"] = time.time()
        _MEDIA_LIST_CACHE["data"] = _result
    return _result


try:                                    # 标题指纹：磁盘文件名 ↔ 库内 title 的唯一稳定桥
    from 标题指纹 import key as _fp
except Exception:                       # 兜底：指纹拿不到就退化成空串（宁可不合并，不误并）
    def _fp(s):
        return ""


def _title_meta_map():
    """标题指纹 → {aweme_id, folder, vlm}。
    ★2026-10-28 修（主人报「媒体库主页面乱套、分类全没了」的根因）：
      `/outlist` 的 folder/aweme_id 只用 `basename(videos.video_path)` 反查。
      而下载器**只把 mp4 落盘、从不回写 videos.video_path** ——
      今天新下的 2000 多条的 video_path 全是空，于是：
        · 每条都查不到 → folder='' → 前端 buildChips 只剩「未归类 1499」
        · aweme_id='' → 点开没有原视频链接、下载/字幕状态全丢
      实测：1500 条里 1499 条 folder 为空（磁盘上文件都在，是映射断了）。
      这里用标题指纹做第二把钥匙 —— 文件名和 title 本就是同一句话，换个键就能对上。
    """
    _k = _meta_cache_key()
    if _k is not None and _META_CACHE["key"] == _k and _META_CACHE.get("bt"):
        return _META_CACHE["bt"]
    m = {}
    try:
        L = _ledger_mod()
        c = sqlite3.connect(L.DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            for r in c.execute("SELECT aweme_id, title, folder_name, vlm_status "
                               "FROM videos"):
                aid = str(r["aweme_id"] or "")
                if not aid:
                    continue
                _t = _fp(r["title"] or "")
                if not _t or _t in m:      # 同指纹只认第一条，不猜
                    continue
                m[_t] = {"aweme_id": aid, "folder": r["folder_name"] or "",
                         "vlm": int(r["vlm_status"] or 0)}
        finally:
            c.close()
    except Exception:
        pass
    if _k is not None:
        _META_CACHE["key"] = _k
        _META_CACHE["bt"] = m
    return m


def _title_prefix_map():
    """归一化标题前 20 字 → [(aweme_id, folder)]。**第三把钥匙**。

    ★2026-11-02 新增（主人报「全部里 359 条标题/分类对不上」）：
      下载器早期把文件存成 `<date>_<标题>.mp4`，标题被截到 ~80 字就断了；
      台账里 title 是完整的 ⇒ `_fp(文件名)` 与 `_fp(标题)` 不是同一个指纹，
      这条就查不到 aweme_id / folder，页面上显示成「未归类」。
      实测：308 条里用「前 20 字前缀」能补回 114 条，且**没有多义冲突**
      （多义 0 条）；剩下 194 条是搜索下载 / 改名文件，台账里本来就没这号
      title —— 那批如实标「未归档」，不猜。
    """
    _k = _meta_cache_key()
    if _k is not None and _META_CACHE.get("btp_k") == _k:
        return _META_CACHE.get("btp") or {}
    m = {}
    try:
        L = _ledger_mod()
        c = sqlite3.connect(L.DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            for r in c.execute("SELECT aweme_id, title, folder_name FROM videos"):
                aid = str(r["aweme_id"] or "")
                if not aid:
                    continue
                # 归一化必须和前端/文件名一致：去日期前缀、去 #、去所有空白与标点
                t = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", (r["title"] or ""))
                t = t.replace("#", "").replace("＃", "")
                t = re.sub(r"[\s_，,。\.！!？?、·|｜~～\u3000\"'“”‘’]", "", t).lower()
                if len(t) < 15:
                    continue
                m.setdefault(t[:20], []).append(
                    (aid, r["folder_name"] or ""))
        finally:
            c.close()
    except Exception:
        pass
    if _k is not None:
        _META_CACHE["btp_k"] = _k
        _META_CACHE["btp"] = m
    return m


def _media_list_uncached(q=None):
    q = q or {}
    out = _read_ini_path()
    if not os.path.isdir(out):
        return {"ok": False, "error": "产物目录不存在: %s" % out, "items": []}
    # 2026-10-23 修：原来只 os.listdir 顶层，而 mp4 全在 9123 子目录里 →
    # 「已完成」清单永远是空的，主人说「看不到已完成的内容」就是这个。
    files, fstat = {}, {}
    # 2026-10-24 性能修复：原来用 os.walk 收集路径，随后在 1316 条循环里
    # 又做 os.path.exists + os.stat —— 实测 2630 次独立 stat，J 盘上合计 12 秒，
    # /outlist 从 1.3s 涨到 13.9s，前端等不到结果就显示「没有符合条件的资源」。
    # 改用 os.scandir：DirEntry 自带类型与一次 stat()，全程只碰一次磁盘。
    _stack = [out]
    while _stack:
        _d = _stack.pop()
        try:
            with os.scandir(_d) as _it:
                for e in _it:
                    try:
                        if e.is_dir():
                            _stack.append(e.path)
                        elif e.is_file():
                            files[e.name] = e.path
                            _st = e.stat()
                            fstat[e.name] = (_st.st_size, _st.st_mtime)
                    except OSError:
                        pass
        except OSError:
            pass
    meta = _video_meta_map()
    awm = _aweme_meta_map()
    _bytitle = _title_meta_map()
    _bypref = _title_prefix_map()
    try:
        _A = _asset_mod()
        extra = _A.get_all()
        img_posts = _A.scan_image_posts(out)
        img_trust = _A.image_trust(out)          # 封面可信度（P0：防张冠李戴）
    except Exception:
        extra, img_posts, img_trust = {}, {}, {}

    items, seen_stem, seen_aid = [], {}, set()
    # V3 修（2026-10-26）：`图文视频\<同名>.mp4` 是**图文作品合成的纯图片视频**（无音轨），
    # 不是独立视频作品。实测 72 套图文目录与 72 个合成 mp4 的 aweme_id **100% 重合**。
    # 旧逻辑先跑视频循环、把这些 aid 全部吃进 seen_aid，随后图文分支 `if aid in seen_aid: continue`
    # 把它们**全部跳过** ⇒ 媒体库里 72 套图文一条都出不来、全部被标成 video，
    # 缩略图只能落到 ▶ 占位符（主人看到的「显示成一个表情」）。
    # 现在：合成 mp4 不进视频循环，交给下面的图文分支出卡（并把播放地址带上）。
    _IMG_VDIR = os.path.join(out, "图文视频")

    def _is_img_video(p):
        try:
            return os.path.dirname(os.path.abspath(p)) == _IMG_VDIR
        except Exception:
            return False

    mp4s = [f for f in files if f.lower().endswith(".mp4")]
    for f in mp4s:
        fp = files[f]
        if f not in fstat:
            continue                      # 上面 scandir 已 stat 过，这里不再碰磁盘
        if _is_img_video(fp):
            continue                      # 图文合成片，交给图文分支出卡
        stem = os.path.splitext(f)[0]
        clean = _clean_stem(f)
        srt = ""
        for cand in (stem + ".srt", clean + ".srt"):
            if cand in files:
                srt = files[cand]
                break
        date, title = _parse_name(f)
        # size/mtime 全部取自 scandir 那一次 stat，循环里不再访问磁盘
        size, mtime = fstat[f]
        dup_of = ""
        if clean != stem and clean in seen_stem:
            dup_of = clean + ".mp4"
        else:
            seen_stem[clean] = f
        # V2.1：folder / media_type / has_vlm / 资产属性 全部由后端给，
        # 前端不许再自己 join —— 上一轮就是靠前端兜底才没暴露契约缺口。
        mi = meta.get(f) or {}
        if not mi:
            # ★2026-10-28：video_path 反查落空时的第二把钥匙（标题指纹）。
            #   这一条不修，页面上的分类（buildChips）就只剩「未归类」一个。
            try:
                mi = _bytitle.get(_fp(f)) or {}
            except Exception:
                mi = {}
        aid = mi.get("aweme_id") or ""
        # ★2026-11-02 修（主人报「全部里有 359 条标题/分类对不上」的根因）：
        #   早期下载器把文件存成 `<date>_<标题>.mp4`（标题被截到 ~80 字），
        #   而台账里的 title 是完整标题 ⇒ 标题指纹对不上 ⇒ aweme_id/folder 全空，
        #   页面上就显示成「未归类」、点开也没有原视频链接。
        #   但**文件名里本来就带着作品 ID 的**那批（`douyin_<id>.mp4`、
        #   `搜索_<id>.mp4`、`<id>.mp4`）不该被判成孤儿 —— 这里按 19 位数字补回。
        if not aid:
            try:
                _m19 = re.search(r"(\d{19})", f)
                if _m19 and awm.get(_m19.group(1)):
                    aid = _m19.group(1)
                    am0 = awm.get(aid) or {}
                    mi = {"aweme_id": aid,
                          "folder": am0.get("folder") or "",
                          "vlm": am0.get("vlm") or 0}
                elif not _m19:
                    # 第三把钥匙：归一化标题前 20 字前缀（文件名被截断时唯一能对上的键）
                    _n = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", stem)
                    _n = _n.replace("#", "").replace("＃", "")
                    _n = re.sub(
                        r"[\s_，,。\.！!？?、·|｜~～\u3000\"'“”‘’]", "", _n).lower()
                    _cand = _bypref.get(_n[:20]) if len(_n) >= 15 else None
                    if _cand and len(_cand) == 1:   # 多义不猜
                        aid, _fd = _cand[0]
                        mi = {"aweme_id": aid, "folder": _fd, "vlm": 0}
            except Exception:
                pass
        if aid:
            seen_aid.add(aid)
        am = awm.get(aid) or {}
        ex = extra.get(aid) or {}
        items.append({
            "video": f, "video_path": fp,
            "srt": os.path.basename(srt) if srt else "", "srt_path": srt,
            "title": am.get("title") or title, "date": date,
            "mb": round(size / 1048576, 2), "mtime": mtime,
            "mtime_s": datetime.fromtimestamp(mtime).strftime("%m-%d %H:%M"),
            "has_srt": bool(srt), "dup_of": dup_of,
            # V2.1：有效语音秒数（逐条累计，不是最后时间戳）—— Tab3 的 5 秒
            # 自动待办规则靠它，前端不许自己猜。
            "dur": (_speech_stats(srt)[0] if srt else 0),
            "play": "/api/douyin/play?p=" + _q(fp),
            "video_id": aid,
            "url": ("https://www.douyin.com/video/" + aid) if aid else "",
            "aweme_id": aid,
            "fav_at": (am.get("fav_at") or ""),   # ★收藏时间（秒级完整值，供「按收藏时间」排序）
            "folder": mi.get("folder") or am.get("folder") or "",
            "media_type": "video",
            "cover_trust": "verified",       # 视频首帧由本地 mp4 现抽，不会张冠李戴
            "cover_shared": 0,
            "has_vlm": bool(mi.get("vlm") or 0),
            "cover": (ex.get("cover_path") or _auto_cover(fp)),
            # ★2026-10-26：抽不出封面时标记「纯音频」——189 个 mp4 只有 aac 流
            "audio_only": bool(not (ex.get("cover_path") or _auto_cover(fp)) and _is_audio_only(fp)),
            "cover_source": ex.get("cover_source") or "",
            "priority": int(ex.get("priority") or 0),
            "sort_order": float(ex.get("sort_order") or 0),
            "access_count": int(ex.get("access_count") or 0),
            "hidden": int(ex.get("hidden") or 0),
        })

    # ── 图文作品（V2.1）：图片集就是产物，没有 mp4 也算已下载 ──
    #   上一版 /outlist 只扫 mp4，58 套图文在媒体库里完全不可见。
    for aid, info in img_posts.items():
        if aid in seen_aid:
            continue                      # 同一作品已有视频，不重复出卡
        seen_aid.add(aid)
        am = awm.get(aid) or {}
        ex = extra.get(aid) or {}
        try:
            mt = os.path.getmtime(info["first"])
        except OSError:
            mt = 0
        _d = ""
        _m2 = re.match(r"^(\d{4}-\d{2}-\d{2})_", info.get("name") or "")
        if _m2:
            _d = _m2.group(1)
        # P0：封面可信度。suspect = 首图与别的作品是同一文件；dirty = 整目录 ≥50% 图与他人重复。
        # V3 修（2026-10-26）：原来这两类**不给封面路径**，实测 19/68 套图文因此变成空白占位符，
        # 主人看到的就是「缩略图变成一个表情」。改成**仍给首图、但保留 cover_trust 标记**，
        # 前端可据此显示"封面待确认"角标 —— 既不整块空白，也没有隐瞒可信度。
        _tr = (img_trust.get(aid) or {}).get("trust") or "unknown"
        _cover = ex.get("cover_path") or info.get("first") or ""
        # 图文合成 mp4（图文视频目录里那条）—— 按需找到它，给卡片一个可播地址。
        # 找不到也不要紧：图文作品本来就以图片集为产物（任务书「图文以图片集完整性为准」）。
        _imgvd = ""
        for _cf in mp4s:
            if aid and aid in _cf and _is_img_video(files.get(_cf) or ""):
                _imgvd = files[_cf]
                break
        items.append({
            "video": "", "video_path": _imgvd,
            "srt": "", "srt_path": "",
            "title": am.get("title") or info.get("name") or aid, "date": _d,
            "mb": round(os.path.getsize(_imgvd) / 1048576, 2) if _imgvd else 0, "mtime": mt,
            "mtime_s": datetime.fromtimestamp(mt).strftime("%m-%d %H:%M") if mt else "",
            "has_srt": False, "dup_of": "",
            "play": ("/api/douyin/play?p=" + _q(_imgvd)) if _imgvd else "", "video_id": aid,
            "url": "https://www.douyin.com/video/" + aid,
            "aweme_id": aid,
            "folder": am.get("folder") or "",
            "media_type": "image",
            "image_dir": info.get("dir") or "",
            "image_total": int(info.get("count") or 0),
            "images": (info.get("images") or [])[:300],
            "cover_trust": _tr,
            "cover_shared": int((img_trust.get(aid) or {}).get("shared") or 0),
            "has_vlm": bool(am.get("vlm") or 0),
            "cover": _cover,
            "cover_source": ex.get("cover_source") or ("first_image" if _cover else ""),
            "priority": int(ex.get("priority") or 0),
            "sort_order": float(ex.get("sort_order") or 0),
            "access_count": int(ex.get("access_count") or 0),
            "hidden": int(ex.get("hidden") or 0),
        })

    # 排序：置顶优先 → 手动顺序 → 下载时间倒序
    items.sort(key=lambda x: (-int(x.get("priority") or 0),
                              float(x.get("sort_order") or 0),
                              -float(x.get("mtime") or 0)))

    # 字幕孤本（srt 在、对应视频没了）—— 别丢，主人可能删了视频留字幕
    orphs = []
    have = {i["srt"] for i in items if i["srt"]}
    for f, fp in files.items():
        if f.lower().endswith(".srt") and f not in have:
            orphs.append({"srt": f, "srt_path": fp,
                          "title": _parse_name(f)[1],
                          "mb": round(os.path.getsize(fp) / 1048576, 2)})

    _show_hidden = bool((q or {}).get("include_hidden"))
    if not _show_hidden:
        items = [i for i in items if not i.get("hidden")]
    # ★2026-11-04：媒体库是「按磁盘扫」出来的，原先完全不读排除表 ——
    #   主人点「彻底清理」后，排除记录写了、文件却因台账路径为空没删掉，
    #   于是刷新后卡片照在（「删了没反应」的第二个原因）。这里补上过滤，
    #   与待下载列表（:4630）用同一份 media_excluded，口径一致。
    try:
        _excl_ids = set(str(x) for x in _asset_mod().excluded_ids())
    except Exception:
        _excl_ids = set()
    if _excl_ids:
        items = [i for i in items
                 if str(i.get("aweme_id") or i.get("video_id") or "") not in _excl_ids]
    _folders = {}
    for i in items:
        f0 = i.get("folder") or ""
        if f0:
            _folders[f0] = _folders.get(f0, 0) + 1
    # ★2026-10-28：原来 items[:1500] 硬截断 —— 磁盘实有 4000+ mp4，
    #   媒体库只看得见前 1500 条（主人看到「内容少了/对不上」的一部分来源）。
    #   响应体从 1.7MB → 约 4.6MB，实测生成耗时由 4s → 5s（大头是扫盘不是序列化），
    #   页面本身就按 60 条一页滚动加载，不会一次全渲染。
    # ★2026-11-09：媒体库主源已换成收藏全量（favlist），本接口降为「补富信息」，
    #   磁盘实有 4127+ 个产物，[:4000] 会把最旧那批的封面/图集丢掉 → 放开到 8000。
    return {"ok": True, "dir": out, "items": items[:8000],
            "orphan_srt": orphs[:100],
            "counts": {
                "videos": len(mp4s),
                "images": sum(1 for i in items if i.get("media_type") == "image"),
                "with_srt": sum(1 for i in items if i["has_srt"]),
                "with_vlm": sum(1 for i in items if i.get("has_vlm")),
                "hidden": sum(1 for i in items if i.get("hidden")),
                "pinned": sum(1 for i in items if i.get("priority")),
                "dup": sum(1 for i in items if i["dup_of"]),
                "total": len(items),
            },
            "folders": [{"name": k, "count": v}
                        for k, v in sorted(_folders.items(), key=lambda x: -x[1])],
            "total_mb": round(sum(i["mb"] for i in items), 1)}


def _media_detail(path):
    """单个视频展开后的详情：字幕 + 知识库条目 + 同内容副本。"""
    if not path or not os.path.exists(path):
        return {"ok": False, "error": "文件不存在"}
    name = os.path.basename(path)
    date, title = _parse_name(name)
    folder = os.path.dirname(path)
    stem = os.path.splitext(name)[0]
    clean = _clean_stem(name)

    dups = []
    try:
        for f in os.listdir(folder):
            if f.lower().endswith(".mp4") and f != name and _clean_stem(f) == clean:
                dups.append({"name": f, "mb": round(
                    os.path.getsize(os.path.join(folder, f)) / 1048576, 2)})
    except Exception:
        pass

    srt_path = ""
    for cand in (stem + ".srt", clean + ".srt"):
        p = os.path.join(folder, cand)
        if os.path.exists(p):
            srt_path = p
            break

    peek = _srt_peek(srt_path, 3000) if srt_path else {"ok": False, "text": ""}

    kb_hit = None
    try:
        import hashlib
        text = _read_srt_text(srt_path) if srt_path else ""
        fp = hashlib.md5(text.encode("utf-8")).hexdigest() if text else ""
        if fp:
            kb = _kb_mod()
            c = kb.vecdb()
            r = c.execute("SELECT * FROM kb_docs WHERE fp=?", (fp,)).fetchone()
            if r:
                kb_hit = {
                    "title": r["title"], "note_path": r["note_path"],
                    "folder": r["folder"],
                    "chunks": c.execute("SELECT COUNT(*) FROM kb_vec WHERE doc_id=?",
                                        (r["id"],)).fetchone()[0],
                }
            c.close()
    except Exception:
        pass

    return {"ok": True, "video": name, "title": title, "date": date,
            "mb": round(os.path.getsize(path) / 1048576, 2),
            "play": "/api/douyin/play?p=" + _q(path),
            "srt": os.path.basename(srt_path) if srt_path else "",
            "srt_path": srt_path, "srt_text": peek.get("text", ""),
            "srt_lines": peek.get("lines", 0),
            "dups": dups, "kb": kb_hit}


def _serve_video(path):
    """把产物 mp4 流给浏览器播（支持 Range，能拖进度条）。

    安全：只允许读产物目录内的文件，防目录穿越。
    返回值交给 拆书服务器.py 的 __FILE__ 约定去真发字节。
    """
    if not path:
        return (400, b"missing p", "text/plain; charset=utf-8")
    out = os.path.abspath(_read_ini_path())
    ap = os.path.abspath(path)
    if not ap.lower().startswith(out.lower() + os.sep):
        return (403, b"forbidden", "text/plain; charset=utf-8")
    if not os.path.isfile(ap):
        return (404, b"not found", "text/plain; charset=utf-8")
    return ("__FILE__", ap)


# ══ 读接口 ══════════════════════════════════════════════════════════════
def _overview():
    """概览 —— 30 秒跨请求缓存。

    ★2026-12-02：实测这个接口 4.5~7.7 秒（列目录逐个 getsize/getmtime +
    向量库统计 + 台账查询）。它只用来点亮顶栏和几张卡片，条数不需要秒级精确。
    加 30 秒缓存后，页面打开就是毫秒级。"""
    box = _persistent_cache("overview")
    box.setdefault("t", 0.0)
    box.setdefault("v", None)
    now = time.time()
    if box["v"] is not None and now - box["t"] < 30.0:
        return box["v"]
    try:
        v = _overview_impl()
    except Exception:
        return box["v"] or {}
    box["t"] = now
    box["v"] = v
    return v


def _overview_impl():
    out = _read_ini_path()
    # 产物统计
    vids, srs = [], []
    if os.path.isdir(out):
        for f in os.listdir(out):
            fp = os.path.join(out, f)
            if not os.path.isfile(fp):
                continue
            if f.lower().endswith(".mp4"):
                vids.append((fp, os.path.getsize(fp), os.path.getmtime(fp)))
            elif f.lower().endswith(".srt"):
                srs.append(fp)
    total_mb = round(sum(v[1] for v in vids) / 1048576, 1)

    # 知识库
    # ⚠️ 页头徽章与「知识库」页签必须报**同一个数** —— 都是向量库的条目数。
    # 原来这里读 collection.db 的 `videos` 表（6 月那套豆包流程的老账，只有 13 行），
    # 而页签读 kb_vec 的 docs（38）→ 页头 13、页签 38，同一屏两个数，谁看都以为是 bug。
    # 2026-10-05 实测出这个不一致，改成统一取向量库；取不到再退回老账。
    kb_total = kb_analyzed = kb_today = 0
    try:
        kb_total = _kb_vec_stats().get("docs") or 0
    except Exception:
        kb_total = 0
    try:
        c = _db()
        kb_analyzed = c.execute(
            "SELECT COUNT(*) FROM videos WHERE status='analyzed'").fetchone()[0]
        kb_today = c.execute(
            "SELECT COUNT(*) FROM videos WHERE substr(analyzed_at,1,10)=?",
            (datetime.now().strftime("%Y-%m-%d"),)).fetchone()[0]
        if not kb_total:
            kb_total = c.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
        c.close()
    except Exception:
        pass

    _exp_str, exp_ts = _cookie_expiry()
    days_left = None
    if exp_ts:
        days_left = int((exp_ts - time.time()) / 86400)
    stt = _stt_alive()

    return {
        "ok": True,
        "out_dir": out,
        "videos": len(vids),
        "srt": len(srs),
        "no_srt": max(0, len(vids) - len(srs)),
        "total_mb": total_mb,
        "latest_video": (max(vids, key=lambda v: v[2])[0].split("\\")[-1]
                         if vids else ""),
        "latest_video_at": (datetime.fromtimestamp(max(v[2] for v in vids))
                            .strftime("%Y-%m-%d %H:%M") if vids else ""),
        "kb_total": kb_total,
        "kb_analyzed": kb_analyzed,
        "kb_pending": max(0, kb_total - kb_analyzed),
        "kb_today": kb_today,
        "stt_alive": stt,
        "stt_port": 9977,
        "cookie_expire": _exp_str,
        "cookie_days_left": days_left,
        "login": _login_state(),
        "env_ready": os.path.exists(PYENV),
        "pyenv": PYENV,
    }


# ── 总进度：按时间窗 × 阶段细分（2026-10-23 主人要求）──────────────────
# 主人原话：「收藏夹的数字没有变，处理完的和待处理的一直都是这么多……待处理里面也要分，
#           是待下载还是待转写？还是待视频理解」。
#
# 口径**以磁盘为准，不信 DB 的单个状态列**：
#   待下载 = 盘上找不到这条的 mp4
#   待转写 = 有 mp4、没有同名 srt
#   待理解 = 有 mp4 + srt、没有画面理解产物
#   待入库 = 有 mp4 + srt + 理解、没有知识文件
#   已完成 = 四样齐
# 为什么不信 DB：2026-10-23 实测 磁盘 982 个 mp4、DB 只认 665 条（download_status=2），
# 差 317 条。拿 DB 报数，主人看到的就是「处理完的永远不动」，这正是他抱怨的那句。
def _stem_key(s):
    """文件名 / 标题 → 比对键：去日期前缀 → 去标点 → 小写 → 前 24 字。

    为什么不能只截前 24 字：三类产物的命名规则完全不同 ——
      mp4/srt  `2024-05-31_教你一个口播…`
      切帧目录 `2026-01-27_邪修！3招教你…`（带全角标点）
      _理解    `11wstars爆火项目复用大量现成ui设计一份designmd.json`（无日期、去标点、小写）
    不统一成同一个键，就永远匹配不上，界面上就会出现「磁盘明明有 758 个字幕、已完成却只有 6 条」。
    """
    s = os.path.splitext(str(s or ""))[0]
    if len(s) > 11 and s[4] == "-" and s[7] == "-" and s[10] == "_":
        s = s[11:]
    s = re.sub(r"[^\w\u4e00-\u9fff]", "", s).lower()
    return s[:24]


def _scan_media():
    """扫全部产物 → (mp4_by, srt, vlm, kb, mp4_n, srt_n, today_new)。

    四类产物分四处，命名规则各异，全部归一到 _stem_key：
      mp4/srt  产物目录（含子目录，必须 os.walk）
      切帧     视频知识库\切帧\<目录>  → 视为已有画面理解产物
      _理解    J:\\抖音视频\\_理解\\*.json → 画面理解稿
      知识文件 Obsidian\10-AI互动库\\07-抖音知识库\\*.md
    """
    here = HERE
    out = _read_ini_path()
    mp4, srt, vlm, kb = {}, set(), set(), set()
    mp4_n = srt_n = today_new = 0
    today = datetime.now().strftime("%Y-%m-%d")

    if os.path.isdir(out):
        for root, _dirs, files in os.walk(out):
            for f in files:
                low = f.lower()
                if low.endswith(".mp4"):
                    mp4_n += 1
                    fp = os.path.join(root, f)
                    mp4.setdefault(_stem_key(f), fp)
                    try:
                        if datetime.fromtimestamp(
                                os.path.getmtime(fp)).strftime("%Y-%m-%d") == today:
                            today_new += 1
                    except Exception:
                        pass
                elif low.endswith(".srt"):
                    srt_n += 1
                    srt.add(_stem_key(f))

    # 画面理解：切帧目录（等价于「已理解」）+ _理解 里的 json
    try:
        fr = os.path.join(here, "视频知识库", "切帧")
        if os.path.isdir(fr):
            for d in os.listdir(fr):
                if os.path.isdir(os.path.join(fr, d)):
                    vlm.add(_stem_key(d))
    except Exception:
        pass
    try:
        und = r"J:\抖音视频\_理解"
        if os.path.isdir(und):
            for f in os.listdir(und):
                if f.lower().endswith(".json"):
                    vlm.add(_stem_key(f))
    except Exception:
        pass

    # 知识文件：Obsidian 抖音知识库
    try:
        kbdir = r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian\10-AI互动库\07-抖音知识库"
        if os.path.isdir(kbdir):
            for root, _dirs, files in os.walk(kbdir):
                for f in files:
                    if f.lower().endswith(".md"):
                        kb.add(_stem_key(f))
    except Exception:
        pass

    return mp4, srt, vlm, kb, mp4_n, srt_n, today_new


def _progress(win="all", limit=60):
    import datetime as _dt          # 本文件只在个别函数里局部 import，这里同样局部引
    mp4_by, srt_keys, vlm_keys, kb_keys, mp4_n, srt_n, today_new = _scan_media()
    today = datetime.now().strftime("%Y-%m-%d")
    if win == "today":
        start, label = today, "今天（%s）" % today
    elif win == "7d":
        start = (datetime.now() - _dt.timedelta(days=6)).strftime("%Y-%m-%d")
        label = "近 7 天（%s 起）" % start
    elif win == "30d":
        start = (datetime.now() - _dt.timedelta(days=29)).strftime("%Y-%m-%d")
        label = "近 30 天（%s 起）" % start
    else:
        start, label = "", "全部收藏"

    order = [("todo_dl", "待下载"), ("todo_srt", "待转写"),
             ("todo_vlm", "待理解"), ("todo_kb", "待入库"), ("done", "已完成")]
    groups = dict((k, {"key": k, "name": nm, "n": 0, "items": []})
                  for k, nm in order)

    total = 0
    # ⚠️ 必须走流水线台账（knowledge_pipeline.db）—— 5429 行 videos 在这；
    # `_db()` 连的是老的 collection.db，里面没有 folder_name，会直接报
    # "no such column: folder_name"（2026-10-23 踩过）。
    c = _ledger_mod().connect()
    try:
        rows = c.execute(
            "SELECT aweme_id,title,folder_name,found_at,video_path,subtitle_path,"
            "vlm_path,knowledge_path,frames_dir FROM videos").fetchall()
    finally:
        c.close()

    for r in rows:
        fa = str(r["found_at"] or "")[:10]
        if start and fa < start:
            continue
        total += 1
        k = _stem_key(r["title"] or "")
        vp = r["video_path"] or ""
        mp4p = vp if (vp and os.path.exists(vp)) else mp4_by.get(k, "")
        has_mp4 = bool(mp4p)
        sp = r["subtitle_path"] or ""
        has_srt = bool(sp and os.path.exists(sp)) or (k in srt_keys)
        vmp = r["vlm_path"] or ""
        fd = r["frames_dir"] or ""
        has_vlm = (bool(vmp and os.path.exists(vmp))
                   or bool(fd and os.path.isdir(fd))
                   or (k in vlm_keys))
        kp = r["knowledge_path"] or ""
        has_kb = bool(kp and os.path.exists(kp)) or (k in kb_keys)

        if not has_mp4:
            g = "todo_dl"
        elif not has_srt:
            g = "todo_srt"
        elif not has_vlm:
            g = "todo_vlm"
        elif not has_kb:
            g = "todo_kb"
        else:
            g = "done"

        groups[g]["n"] += 1
        if len(groups[g]["items"]) < limit:
            groups[g]["items"].append({
                "aid": r["aweme_id"],
                "title": r["title"] or "",
                "folder": r["folder_name"] or "",
                "found_at": fa,
                "video": mp4p,
                "srt": sp if has_srt else "",
                "url": ("https://www.douyin.com/video/%s" % r["aweme_id"]
                        if r["aweme_id"] else ""),
            })

    stages = []
    for key, nm in order:
        g = groups[key]
        pct = round(100.0 * g["n"] / total, 1) if total else 0.0
        stages.append({"key": key, "name": nm, "n": g["n"],
                       "pct": pct, "items": g["items"]})

    return {
        "ok": True,
        "window": win,
        "window_label": label,
        "total": total,
        "stages": stages,
        "disk": {"mp4": mp4_n, "srt": srt_n, "dir": _read_ini_path()},
        "today_new_mp4": today_new,
        "stt_alive": _stt_alive(),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _queue():
    d = _ensure_links_store()
    items = d.get("items", [])

    # V3（2026-10-25）：按 priority 升序（数字小=优先），同级按加入时间。
    # 老条目没有 priority 字段 → 默认 50（= batch 档），不影响既有行为。
    # ★不能用 `x.get("priority") or 50` —— priority=0（最高优先级）是 falsy，
    #   会被当成 50，导致"手动提交的链接排到最后"（实测踩到）。
    def _prio(x):
        v = x.get("priority")
        if v is None or v == "":
            return 50
        try:
            return int(v)
        except (TypeError, ValueError):
            return 50

    items = sorted(items, key=lambda x: (_prio(x), x.get("added_at") or ""))
    counts = {"all": len(items)}
    for s in ("wait", "running", "done", "failed"):
        counts[s] = sum(1 for i in items if i.get("state") == s)
    return {"ok": True, "items": items[:500], "counts": counts}


def _kb_list(q="", status="", limit=200):
    where, args = [], []
    if q:
        where.append("(title LIKE ? OR author LIKE ? OR analysis_summary LIKE ? "
                     "OR transcript LIKE ? OR url LIKE ?)")
        like = "%" + q + "%"
        args += [like] * 5
    if status == "analyzed":
        where.append("status='analyzed'")
    elif status == "pending":
        where.append("status<>'analyzed' OR status IS NULL")
    sql = "SELECT id,aweme_id,url,title,author,collected_at,analyzed_at,status," \
          "video_path,subtitle_path,analysis_summary,transcript,doubao_content," \
          "suggested_category,growth_relevance,growth_reason " \
          "FROM videos"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY COALESCE(analyzed_at,collected_at) DESC LIMIT ?"
    args.append(int(limit))
    rows = []
    try:
        c = _db()
        for r in c.execute(sql, args):
            d = dict(r)
            # 列表里只带摘要，正文走详情接口 —— 一条逐字稿上万字，全塞进列表会卡
            for k in ("analysis_summary", "transcript", "doubao_content"):
                v = d.get(k) or ""
                d[k + "_len"] = len(v)
                d[k] = v[:180] + ("..." if len(v) > 180 else "")
            d["title"] = (d.get("title") or "")[:110]
            rows.append(d)
        c.close()
    except Exception as ex:
        return {"ok": False, "error": str(ex), "items": []}
    return {"ok": True, "items": rows, "total": len(rows)}


def _kb_detail(vid):
    try:
        c = _db()
        r = c.execute("SELECT * FROM videos WHERE id=?", (int(vid),)).fetchone()
        c.close()
    except Exception as ex:
        return {"ok": False, "error": str(ex)}
    if not r:
        return {"ok": False, "error": "没有这条记录"}
    return {"ok": True, "item": dict(r)}


def _kb_stats():
    """知识库整理用的统计：分类分布 / 时间分布 / 有无字幕。"""
    try:
        c = _db()
        by_status = {r[0] or "(空)": r[1] for r in c.execute(
            "SELECT status,COUNT(*) FROM videos GROUP BY status")}
        by_cat = {r[0] or "(未分类)": r[1] for r in c.execute(
            "SELECT suggested_category,COUNT(*) FROM videos "
            "GROUP BY suggested_category ORDER BY 2 DESC")}
        by_month = {r[0] or "?": r[1] for r in c.execute(
            "SELECT substr(COALESCE(analyzed_at,collected_at),1,7) m,COUNT(*) "
            "FROM videos GROUP BY m ORDER BY m DESC LIMIT 12")}
        has_srt = c.execute(
            "SELECT COUNT(*) FROM videos WHERE subtitle_path IS NOT NULL "
            "AND subtitle_path<>''").fetchone()[0]
        has_tr = c.execute(
            "SELECT COUNT(*) FROM videos WHERE transcript IS NOT NULL "
            "AND transcript<>''").fetchone()[0]
        c.close()
        return {"ok": True, "by_status": by_status, "by_category": by_cat,
                "by_month": by_month, "has_srt": has_srt, "has_transcript": has_tr}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


def _srt_peek(path, n=400):
    """字幕预览（面板上直接看，不用去翻文件）。"""
    if not path or not os.path.exists(path):
        return {"ok": False, "error": "字幕文件不存在"}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read(200000)
    except Exception as ex:
        return {"ok": False, "error": str(ex)}
    # 剥掉时间轴，只留台词
    lines = [l for l in txt.splitlines()
             if l.strip() and "-->" not in l and not l.strip().isdigit()]
    return {"ok": True, "text": "\n".join(lines)[:n * 40], "lines": len(lines)}


# ══ 路由 ════════════════════════════════════════════════════════════════
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "抖音面板.html")


_FLOW_LOCK = threading.Lock()


def _atomic_json(path, obj, indent=1):
    """原子写 JSON —— 唯一 tmp 名 + 失败退避重试。

    2026-10-22 事故：一键流水点下去弹
        [WinError 32] 另一个程序正在使用此文件，进程无法访问:
        ...\\重建车间\\数据\\批量流水状态.json.tmp
    根因两条，缺一不可：
      ① tmp 名写死（`<path>.tmp`）。HTTP 服务是多线程的，用户连点两下
         = 两个请求同时 open 同一个 tmp → 必撞。
      ② 写完立刻 os.replace。Windows 上杀软实时防护 / 同步盘 / 索引器
         会瞬时打开刚创建的新文件 → rename 失败。
    修法：tmp 名带 pid + 随机后缀（永不撞车），replace 失败退避重试。
    """
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=indent)
    last = None
    for attempt in range(6):
        tmp = "%s.%d.%s.tmp" % (path, os.getpid(), os.urandom(4).hex())
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(data)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            for k in range(8):
                try:
                    os.replace(tmp, path)
                    return True
                except (PermissionError, OSError) as ex:
                    last = ex
                    time.sleep(0.02 * (k + 1))
        except (PermissionError, OSError) as ex:
            last = ex
            time.sleep(0.05 * (attempt + 1))
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
    sys.stderr.write("[WARN] _atomic_json 放弃: %s (%s)\n" % (path, last))
    return False


def _j(obj):
    return json.dumps(obj, ensure_ascii=False)


# ── AI 收藏夹 · 全流程清单（采集 → 下载 → 字幕 → 知识库 → 理解）──────
PIPE_STAGES = [("vid", "已采集"), ("mp4", "已下载"), ("srt", "已出字幕"),
               ("kb", "已入知识库"), ("vd", "已理解"), ("keep", "指定保留")]


try:
    from 标题指纹 import key as _norm      # 唯一口径，见 标题指纹.py 头注
except ImportError:
    def _norm(s):
        s = _clean_stem(s or "")
        s = re.sub(r"^\d{4}-\d{2}-\d{2}[_\-\s]*", "", s)
        s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s)
        return s[:32].lower()


def _disk_index():
    """磁盘现状：{指纹: {mp4, srt, mb, mtime, dup}}。同指纹只认第一份，别被副本覆盖。"""
    out = _read_ini_path()
    idx = {}
    if not os.path.isdir(out):
        return idx, out
    for f in os.listdir(out):
        fp = os.path.join(out, f)
        if not os.path.isfile(fp):
            continue
        low = f.lower()
        slot = "mp4" if low.endswith(".mp4") else ("srt" if low.endswith(".srt") else "")
        if not slot:
            continue
        k = _norm(f)
        if not k:
            continue
        d = idx.setdefault(k, {})
        d["dup"] = d.get("dup", 0) + 1
        if slot in d:
            continue
        d[slot] = fp
        try:
            d["mb"] = round(os.path.getsize(fp) / 1048576, 2)
            d["mtime"] = os.path.getmtime(fp)
            d["mtime_s"] = datetime.fromtimestamp(
                d["mtime"]).strftime("%m-%d %H:%M")
        except Exception:
            pass
    return idx, out


def _kb_index():
    """知识库已有：{指纹: {status, analyzed_at, title}}（读 collection.db 的 videos 表）。"""
    idx = {}
    try:
        c = _db()
        for r in c.execute("SELECT aweme_id,title,video_path,status,analyzed_at "
                           "FROM videos"):
            d = dict(r)
            for cand in (d.get("title"), os.path.basename(d.get("video_path") or "")):
                k = _norm(cand)
                if k:
                    idx.setdefault(k, {"status": d.get("status") or "",
                                       "analyzed_at": (d.get("analyzed_at") or "")[:16],
                                       "kb_title": d.get("title") or "",
                                       "aweme_id": d.get("aweme_id") or ""})
        c.close()
    except Exception:
        pass
    return idx


def _understand_index():
    """视频理解产物：{指纹: 文件名}（落在产物目录 _理解\\ 下才算）。"""
    out = _read_ini_path()
    d = os.path.join(out, "_理解")
    idx = {}
    if not os.path.isdir(d):
        return idx
    for f in os.listdir(d):
        k = _norm(f)
        if k:
            idx.setdefault(k, f)
    return idx


def _keep_set():
    """主人点名要留的（面板上勾的），存 keep.json；没有就是空集。"""
    try:
        p = os.path.join(DOUYIN_DIR, "keep.json")
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return {_norm(x) for x in json.load(f)}
    except Exception:
        pass
    return set()


def _dl_pipeline(folder="ai", limit=300, q=""):
    """AI 收藏夹全流程清单 —— 一张表看清每条走到哪一步。

    顺序即流程：① 已采集（库里有 vid）→ ② 已下载（磁盘有 mp4）
    → ③ 已出字幕（磁盘有 srt）→ ④ 已入知识库（collection.db 有）→ ⑤ 已理解。
    计数按**整个收藏夹**算，列表可按关键词筛、按 limit 截。
    """
    if not os.path.exists(FAV_DB):
        return {"ok": False, "error": "找不到收藏夹库: %s" % FAV_DB, "items": []}
    disk, out = _disk_index()
    kbi = _kb_index()
    vdi = _understand_index()
    keep = _keep_set()
    try:
        c = sqlite3.connect(FAV_DB, timeout=10)
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT video_id,title,found_at,author,has_share_text "
            "FROM favorite_page_items WHERE folder_name=? "
            "ORDER BY found_at DESC, video_id DESC", (folder,)).fetchall()
        c.close()
    except Exception as ex:
        return {"ok": False, "error": str(ex), "items": []}

    cnt = {k: 0 for k, _ in PIPE_STAGES}
    recs = []
    ql = (q or "").strip().lower()
    for r in rows:
        k = _norm(r["title"])
        d = disk.get(k, {}) if k else {}
        kd = kbi.get(k, {}) if k else {}
        vd = vdi.get(k, "") if k else ""
        has = {"vid": True, "mp4": bool(d.get("mp4")), "srt": bool(d.get("srt")),
               "kb": bool(kd), "vd": bool(vd),
               "keep": bool(k) and k in keep}
        for kk, vv in has.items():
            if vv:
                cnt[kk] += 1
        title = r["title"] or ""
        vid = r["video_id"] or ""
        if ql and ql not in title.lower() and ql not in vid.lower():
            continue
        recs.append({
            "title": title[:120], "video_id": vid, "author": r["author"] or "",
            "found_at": (r["found_at"] or "")[:10],
            "fav_at": (r["found_at"] or ""),   # ★完整收藏时间（秒级），排序用它
            "has": has,
            "share_text": bool(r["has_share_text"]),
            "mb": d.get("mb", 0), "dup": d.get("dup", 0),
            "mtime_s": d.get("mtime_s", ""),
            "video": os.path.basename(d.get("mp4", "")),
            "srt": os.path.basename(d.get("srt", "")),
            "srt_path": d.get("srt", ""),
            "kb_status": kd.get("status", ""), "kb_at": kd.get("analyzed_at", ""),
            "vd_file": vd,
            "url": "https://www.douyin.com/video/" + vid,
            "play": ("/api/douyin/play?p=" + _q(d["mp4"])) if d.get("mp4") else "",
            "reveal": ("/api/douyin/reveal"), "video_path": d.get("mp4", ""),
        })
    try:
        lim = max(1, min(int(limit), 3000))
    except Exception:
        lim = 300
    return {
        "ok": True, "folder": folder, "dir": out, "db_total": len(rows),
        "counts": cnt, "matched": len(recs), "items": recs[:lim],
        "stages": [{"id": k, "name": n} for k, n in PIPE_STAGES],
        "keep_file": os.path.join(DOUYIN_DIR, "keep.json"),
        "understand_dir": os.path.join(out, "_理解"),
        "note": ("计数按整个收藏夹算；指纹匹配 = 两边标题都去掉日期/重复后缀/"
                 "标点后再比。「已理解」要 %s\\_理解\\<视频名>.json 存在才亮。"
                 % out),
    }


# ── 收藏夹全量索引表（2026-10-09 主人要的：「先有全表，再在上面涂颜色」）──
def _pick_path():
    return os.path.join(HERE, "数据", "视频清单勾选.json")


def _picks():
    """每行的四个开关 {video_id: {dl,srt,kb,vd}}；没有就是空 dict。"""
    try:
        p = _pick_path()
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _picks_save(d):
    p = _pick_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    _atomic_json(p, d, indent=0)
    return p


def _fav_folders_list():
    """收藏夹清单（名字 / 条数 / 最近采集时间），按条数倒序。

    ⚠️ 2026-10-24 V2.1：本函数**原名 `_fav_folders`，被 L1157 的同名函数静默覆盖**
    （Python 后定义覆盖前定义）→ 平台真实 `folder_id` 全程丢失，只剩名字，
    这是「选明星同款却下到别的夹」的根因之一。已改名为 `_fav_folders_list`，
    保留原始 list 契约给需要它的调用方；主入口回到带 id 的那一版。
    """
    out = []
    try:
        c = sqlite3.connect(FAV_DB, timeout=10)
        c.row_factory = sqlite3.Row
        rs = c.execute(
            "SELECT folder_name AS n, COUNT(*) AS c, MAX(found_at) AS t "
            "FROM favorite_page_items GROUP BY folder_name "
            "ORDER BY COUNT(*) DESC").fetchall()
        c.close()
        for r in rs:
            out.append({"name": r["n"] or "", "count": int(r["c"] or 0),
                        "at": (r["t"] or "")[:16]})
    except Exception:
        pass
    return out


def _ledger_mod():
    """流水线台账模块（knowledge_pipeline.db）—— 状态的唯一真源。

    为什么用 _load 而不是直接 import：拆书服务器.py 每个请求 exec_module 一次，
    模块级变量每个请求都是新的（同一个病在 AGENTS.md 里记过）。
    台账要跨请求共享连接语义，所以按名字复用 sys.modules 里那一份。
    —— 但磁盘源码更新后必须能看到：按 mtime 比对，文件变了就重载（2026-10-19）。
    """
    name = "dy_pipeline_ledger"
    m = sys.modules.get(name)
    _p = os.path.join(HERE, "流水线台账.py")
    try:
        _mt = os.path.getmtime(_p)
    except OSError:
        _mt = 0
    if m is not None and getattr(m, "_loaded_mtime", 0) == _mt:
        return m
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(HERE, "流水线台账.py"))
    m = importlib.util.module_from_spec(spec)
    m._loaded_mtime = _mt
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def _recon_mod():
    """资源对账模块（扫盘 ↔ 台账对账）。与别的模块一样每次现读，改完即生效。"""
    name = "dy_resource_recon"
    m = sys.modules.get(name)
    if m is not None:
        return m
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(HERE, "资源对账.py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def _vlm_own_dirs():
    """9123 自己的下载目录（主人 2026-10-22：只理解「我这边下载的」，别把别处视频算进来）。

    口径：先在 数据\\存放范围.json 里找 own_dirs；没有就用默认 J:\\抖音视频\\9123。
    **该目录存在且里面真有视频时才算「已启用分离」** —— 否则退回「台账里所有已下载的」，
    免得刚建目录那一刻理解库突然变空、看着像坏了。
    """
    dirs = [r"J:\抖音视频\9123"]
    try:
        p = os.path.join(HERE, "数据", "存放范围.json")
        with open(p, "r", encoding="utf-8") as f:
            j = json.load(f)
        if isinstance(j.get("own_dirs"), list) and j["own_dirs"]:
            dirs = [str(x) for x in j["own_dirs"] if x]
    except Exception:                                        # noqa: BLE001
        pass
    n = 0
    for d in dirs:
        if os.path.isdir(d):
            try:
                n += sum(1 for f in os.scandir(d)
                         if f.is_file() and f.name.lower().endswith(_VID_EXT))
            except Exception:                                # noqa: BLE001
                pass
    return dirs, n


_VID_EXT = (".mp4", ".flv", ".mkv", ".webm", ".mov", ".m4v")


_SPEECH_CACHE = {}


def _speech_stats(srt_path):
    """有效语音累计时长（秒）、有效条数、总条数。V2.1 新增。

    ⚠️ 任务书明确要求：**不能只拿 SRT 最后一条时间戳当有效语音时长。**
    判据四层：
      ① 逐条解析 `HH:MM:SS,mmm --> HH:MM:SS,mmm`
      ② 文本剥掉标记后长度 >= 2 才算「有效」——剔 [音乐]/(music)/纯标点
      ③ 单条 > 30 秒视为异常段（整段没切/文件损坏），不计入
      ④ 累计**有效条目**的时长，不是首尾相减（首尾相减会把静音段也算进去）

    返回 (秒, 有效条数, 总条数)。文件不存在或解析失败 → (0, 0, 0)。
    """
    if not srt_path or not os.path.exists(srt_path):
        return 0.0, 0, 0
    try:
        st = os.stat(srt_path)
        ck = (srt_path, st.st_mtime, st.st_size)
        if ck in _SPEECH_CACHE:
            return _SPEECH_CACHE[ck]
    except OSError:
        ck = None
    # ⚠️ 必须自己读文件，**不能用 _read_srt_text()** —— 它返回的是剥掉时间戳的
    #    纯正文，正则一条也匹配不上（2026-10-24 实测：500 条全部 ok=0/0）。
    txt = ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(srt_path, "r", encoding=enc) as f:
                txt = f.read()
            break
        except UnicodeDecodeError:
            continue
        except OSError:
            return 0.0, 0, 0
    if not txt.strip():
        return 0.0, 0, 0
    _TS = re.compile(
        r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
        r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")
    _NOISE = re.compile(r"^[\s\.\,\!\?\-—…·、，。！？；：\"'()（）\[\]【】]*$")
    _MUSIC = re.compile(r"^[\[\(（【]?\s*(音乐|music|掌声|applause|♪|🎵|BGM)", re.I)
    total = 0
    ok = 0
    secs = 0.0
    for line in txt.splitlines():
        m = _TS.search(line)
        if not m:
            continue
        total += 1
        h1, m1, s1, _ = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
        h2, m2, s2, _ = int(m.group(5)), int(m.group(6)), int(m.group(7)), m.group(8)
        a = h1 * 3600 + m1 * 60 + s1
        b = h2 * 3600 + m2 * 60 + s2
        d = b - a
        if d <= 0 or d > 30:              # ③ 异常段不计
            continue
        secs += d
        ok += 1
    # 文本有效性单独走一遍：只在「有时长」的块里看有没有实际文字
    blocks = re.split(r"\n\s*\n", txt)
    good = 0
    for b in blocks:
        if not _TS.search(b):
            continue
        body = "\n".join(ln for ln in b.splitlines()
                         if not _TS.search(ln) and not ln.strip().isdigit())
        body = body.strip()
        if len(body) < 2 or _NOISE.match(body) or _MUSIC.match(body):
            continue
        good += 1
    if good == 0:
        secs = 0.0
    res = (round(secs, 1), good, total)
    if ck:
        if len(_SPEECH_CACHE) > 4000:
            _SPEECH_CACHE.clear()
        _SPEECH_CACHE[ck] = res
    return res


def _vlm_lib(flt="todo", q="", limit=500, folder="all", scope="auto"):
    """视频理解库 —— 从台账读，**不另建一套库**（主人要求：与原收藏记录相通）。

    待理解 = 有视频文件、还没理解成功、也不在跑。
    已下载但未理解的，即使已出字幕并进了知识库，也照样留在这里（任务书第四节第 5 条）。
    2026-10-19：加 folder —— 理解库有自己的收藏夹选择器（任务书三）。
    2026-10-22：加 scope —— 默认只认「9123 自己下载的目录」，不把别处视频算进来；
                同时把「收藏 5377」与「已下载 569」分开显示（主人问过：我哪有下五千个）。
    """
    L = _ledger_mod()
    try:
        r = L.query(folder or "all", q or "", 8000)
    except Exception as ex:
        return {"ok": False, "error": "台账查询失败: %s" % ex, "items": []}
    rows = r["rows"]

    own_dirs, own_n = _vlm_own_dirs()
    # auto：只有专属目录里真的有视频，才启用"只认它"；否则按台账里所有已下载的
    if scope == "all":
        use_own = False
    elif scope == "own":
        use_own = True
    else:
        use_own = own_n > 0

    def _is_own(vp):
        if not vp:
            return False
        low = os.path.normpath(vp).lower()
        return any(low.startswith(os.path.normpath(d).lower() + os.sep) for d in own_dirs)

    # V2.1：手动加入待办的作品 —— 绕过 scope 与 5 秒规则（任务书第六节
    # 「没有有效字幕的纯视觉作品默认不自动进入，但允许手动加入」）。
    try:
        manual_set = _asset_mod().manual_ids()
    except Exception:
        manual_set = set()

    cnt = {"collected": len(rows), "downloaded": 0, "own": 0,
           "todo": 0, "doing": 0, "fail": 0, "done": 0,
           "manual": 0,
           "no_speech": 0,          # V2.1：有视频但有效语音 <5 秒，不进自动待办
           # ★2026-10-26：无字幕 ≠ 无语音。这些只是还没转写，大概率有语音，
           #   归入 todo 并单独计数，让主人看得见「有多少是因为没转写才排进来的」。
           "no_srt": 0}
    items = []
    for x in rows:
        st = int(x.get("vlm_status") or 0)
        vp = x.get("video_path") or ""
        has_video = bool(vp) and os.path.exists(vp)
        is_own = has_video and _is_own(vp)
        if has_video:
            cnt["downloaded"] += 1
        if is_own:
            cnt["own"] += 1
        _aid = str(x.get("aweme_id") or "")
        if _aid in manual_set:
            cnt["manual"] += 1
        if use_own and not is_own and _aid not in manual_set:
            continue
        if st == 2:
            cnt["done"] += 1
        elif st == 1:
            cnt["doing"] += 1
        elif st == 3:
            cnt["fail"] += 1
        elif has_video:
            # V2.1：只有「有效语音 >5 秒」才进自动待办。
            # 原判据只要求有视频 → 纯音乐/舞蹈/图文混进来，任务书明令禁止。
            # 5 秒判定用 _speech_stats（逐条累计有效时长），不是最后时间戳。
            #
            # ★2026-10-26 修：原来「没有字幕文件」被当成「没有语音」，一律进
            #   no_speech。实测 1283 条已下载里只有 580 条有 srt —— 另外 700 条
            #   只是没转写，语音很可能在。它们被永久挡在待办外，主人看到的
            #   todo 只有 161，而他期望的是「有语音的都该理解」。
            #   改成：无字幕 → 也算待办，但单独计 no_srt 以便区分。
            _sub = x.get("subtitle_path") or ""
            _sp = _speech_stats(_sub) if _sub else (0, 0, 0)
            if _sp[0] >= 5:
                cnt["todo"] += 1
            elif not _sub:
                cnt["todo"] += 1
                cnt["no_srt"] += 1
            else:
                cnt["no_speech"] += 1

        if flt == "todo":
            if not has_video or st == 2 or st == 1:
                continue
            # 手动加入的不看有效语音时长 —— 纯视觉/纯音乐就是靠这条路进来的
            if _aid not in manual_set:
                _sub = x.get("subtitle_path") or ""
                # ★2026-10-26：无字幕的放行（它们只是没转写，语音可能就在），
                #   只有「有字幕但有效语音 <5 秒」的才继续挡在外面。
                if _sub and _speech_stats(_sub)[0] < 5:
                    continue
        if flt == "doing" and st != 1:
            continue
        if flt == "fail" and st != 3:
            continue
        if flt == "done" and st != 2:
            continue
        items.append({
            "video_id": x.get("aweme_id"), "title": (x.get("title") or "")[:140],
            "author": x.get("author") or "", "folder": x.get("folder_name") or "",
            "found_at": (x.get("publish_time") or x.get("found_at") or "")[:10],
            "vlm_st": st, "vlm_file": x.get("vlm_path") or "",
            "frames": int(x.get("frames_status") or 0),
            "has": {"mp4": has_video,
                    "srt": bool(x.get("subtitle_path")),
                    "kb": bool(x.get("knowledge_path"))},
            "video_path": vp, "url": "https://www.douyin.com/video/%s" % x.get("aweme_id"),
            "play": ("/api/douyin/play?p=" + _q(vp)) if vp else "",
            # ★2026-10-26 修「按收藏夹筛选时全部没封面」：
            #   favlist 原来只给 play，压根没有 cover 字段 ——
            #   前端 thumb() 走 it.video 分支渲染 <video preload="none">，
            #   而 preload=none 不加载任何帧 ⇒ 就是一片黑。
            #   现在带 _封面\<同名>.jpg（纯 os.path.exists，不起子进程，秒回）。
            #   ★2026-11-09：再兜到 <产物目录>/_封面/<作品ID>.jpg ——
            #   同步阶段下好的平台首图，未下载作品也显示真封面而非文字卡。
            "cover": _cover_for(str(x.get("aweme_id") or ""), vp),
            "video_path": vp or "",
        })
    lim = max(1, min(int(limit or 500), 5000))
    folders = [{"name": p.get("folder") or "(未分类)", "count": int(p.get("total") or 0)}
               for p in (r.get("per_folder") or [])]
    cnt["all"] = cnt["downloaded"]      # 兼容老前端：all 不再等于「收藏总数」
    return {"ok": True, "filter": flt, "folder": folder or "all", "counts": cnt,
            "scope": {"mode": "own" if use_own else "all",
                      "dirs": own_dirs, "own_files": own_n},
            "folders": folders,
            "items": items[:lim], "shown": min(len(items), lim)}


def _vlm_result(vid):
    """一条视频的视觉理解结果（给「查看理解结果」用）。只读文件。"""
    L = _ledger_mod()
    try:
        r = L.get(vid)
    except Exception:
        r = None
    if not r:
        return {"ok": False, "error": "台账里没有这条 %s" % vid}
    p = r.get("vlm_path") or ""
    if not p or not os.path.exists(p):
        return {"ok": False, "error": "这条还没有理解结果文件"}
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception as ex:
        return {"ok": False, "error": "读不了产物: %s" % ex}
    frames = []
    try:
        j = json.loads(raw)
        res = (j.get("result") if isinstance(j, dict) else None) or j
        for fr in (res.get("frames") or []):
            frames.append({"idx": fr.get("idx"), "desc": fr.get("desc") or ""})
        model = res.get("model") or ""
    except Exception:
        model = ""
    return {"ok": True, "video_id": vid, "path": p, "model": model,
            "frames": frames, "chars": len(raw),
            "text": raw[:4000] if not frames else ""}


def _hangji_map():
    """挂机下载台账 {aweme_id: item}：收藏行在这里补充图文/媒体类型信息。"""
    try:
        with open(os.path.join(HERE, "数据", "挂机下载台账.json"), encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _favlist(folder="all", limit=1500, q="", hide_done=False):
    """★ 收藏夹全量索引表 —— 数据源改为 knowledge_pipeline.db。

    主人 2026-10-10：「他这个下没下载？有没有转字幕？有没有转好字幕？
    有没有纳入知识库？有没有做图片理解的状态？这个好像对不上。」

    对不上的根因：旧实现**每次请求现算**，而且只比对「标题指纹」——
    视频文件名带 `_20261009003526_d5b` 这类后缀、标题又常被截断，
    指纹对不上就一律判成「没下载」，于是屏幕显示灰的、磁盘上文件明明在。

    现在：**数据库是结论，磁盘是证据**。状态来自 videos 表（由 rescan() 用
    磁盘校正过），前端不再自己拼。视频还没入库的记录 → 提示先跑一次「校正」。
    """
    L = _ledger_mod()
    try:
        r = L.query(folder or "all", q or "", limit)
    except Exception as ex:
        import traceback
        return {"ok": False, "error": "台账查询失败: %s" % ex,
                "tb": traceback.format_exc()[-1200:], "items": []}

    if r["total"] == 0:
        # 库空 = 还没回填过。这不是错误，是「请先校正一次」。
        return {"ok": True, "folder": folder or "all", "items": [],
                "folders": (_folders_with_remain() if L else []),
                "counts": {"vid": 0, "mp4": 0, "srt": 0, "kb": 0, "vd": 0},
                "db_total": 0, "matched": 0,
                "dir": _read_ini_path(), "stages": [{"id": k, "name": n}
                                              for k, n in PIPE_STAGES],
                "understand_dir": os.path.join(_read_ini_path(), "_理解"),
                "picks_file": _pick_path(),
                "ledger": {"db": L.DB_PATH, "need_scan": True}}

    picks = _picks()
    keep = _keep_set()
    # 2026-10-23 性能修复：_hangji_map() 每调一次就读一整份「挂机下载台账.json」。
    # 原来它被写在 3024 次循环里逐条调用 → 本机实测 _favlist 7.06 秒、HTTP 侧 21.4 秒，
    # 前端等不到结果，页面永远停在「加载中…」，行内按钮（播放/字幕/定位）根本没渲染出来。
    # 一次读进内存、循环里查表即可，行为完全不变。
    hm_map = _hangji_map()
    # V2.1：彻底清理过的作品写进了 media_excluded → 待下载列表必须减掉，
    # 否则下一次「同步收藏夹」又把它补回来，用户删了等于白删。
    try:
        _excl = _asset_mod().excluded_ids()
    except Exception:
        _excl = set()
    cnt = {"vid": 0, "mp4": 0, "srt": 0, "kb": 0, "vd": 0, "keep": 0,
           "doing": 0, "excluded": 0}
    per = {}
    recs = []
    for it in r["rows"]:
        vid = it["aweme_id"]
        if str(vid) in _excl:
            cnt["excluded"] += 1
            continue
        fld = it["folder_name"] or ""
        st = {"dl": int(it["download_status"] or 0),
              "srt": int(it["subtitle_status"] or 0),
              "kb": int(it["knowledge_status"] or 0),
              "vd": int(it["vlm_status"] or 0)}
        has = {"vid": True, "mp4": st["dl"] == 2, "srt": st["srt"] == 2,
               "kb": st["kb"] == 2, "vd": st["vd"] == 2, "keep": False}
        # 保留位（主人点名要留的）仍按旧的 keep 集合判断
        k = _norm(it["title"] or "")
        if k and k in keep:
            has["keep"] = True
        if fld not in per:
            per[fld] = {x: 0 for x, _ in PIPE_STAGES}
        for kk in ("mp4", "srt", "kb", "vd"):
            if has[kk]:
                cnt[kk] += 1
                tag = {"mp4": "mp4", "srt": "srt", "kb": "kb",
                       "vd": "vd"}[kk]
                per[fld][tag] += 1
        if 1 in st.values():
            cnt["doing"] += 1
        cnt["vid"] += 1
        if has["keep"]:
            cnt["keep"] += 1

        # 主人 2026-10-23：「保证我这边已经下载和转写完的视频列表，不出现在这个
        # 收藏视频列表里」。计数照旧按全量算（那是进度），只是明细里不再列。
        if hide_done and st["dl"] == 2 and st["srt"] == 2:
            cnt["done_hidden"] = cnt.get("done_hidden", 0) + 1
            continue

        pk = picks.get(vid)
        if isinstance(pk, dict):
            pk = {"dl": 1 if pk.get("dl") else 0,
                  "srt": 1 if pk.get("srt") else 0,
                  "kb": 1 if pk.get("kb") else 0,
                  "vd": 1 if pk.get("vd") else 0}
        else:
            pk = {"dl": 1, "srt": 1, "kb": 1, "vd": 0}

        vp = it["video_path"] or ""
        sp = it["subtitle_path"] or ""
        # 图文补充信息：挂机台账同 aweme 的 image/媒体类型字段（收藏入口同款识别）
        hj = hm_map.get(str(vid)) or {}
        recs.append({
            "title": (it["title"] or "")[:140], "video_id": vid,
            "folder": fld, "author": it["author"] or "",
            "found_at": (it["publish_time"] or it["found_at"] or "")[:10],
            # ★2026-11-04 收藏时间（秒级完整值）：主人要按「我收藏的时间」排序，
            #   与抖音收藏夹页面同序。publish_time 是「作品发布日期」，不是收藏日期。
            "fav_at": _fav_ts_str(it.get("page_index"), it.get("found_at")),
            # ★2026-10-26 时效性排序四件套（主人：「信息越靠近现在时效性越高，
            #   评分要往前排；默认加分就是时间，但主要还是靠手工 ↑↓」）
            #   publish_ts  —— 真实发布 Unix 秒（aweme_id>>32 或 extra_json）
            #   publish_src —— aid / extra_json / manual，标明来源可信度
            #   manual_rank —— 手工偏移，↑=+1 ↓=-1，可累加；★主排序键
            #   publish_date—— 给前端显示的 YYYY-MM-DD（同 found_at，保留兼容）
            "publish_ts": int(it.get("publish_ts") or 0),
            "publish_src": it.get("publish_src") or "",
            "manual_rank": int(it.get("manual_rank") or 0),
            # ★2026-11-09：夹内收藏顺序（0=最新），与抖音收藏夹页面同序。
            "fav_ord": int(it.get("page_index") or 0),
            "has": has, "pick": pk, "st": st,
            "media_type": hj.get("media_type") or "",
            "image_dir": hj.get("image_dir") or "",
            "image_zip": hj.get("image_zip") or "",
            "image_total": hj.get("image_total") or 0,
            "image_ok": hj.get("image_ok") or 0,
            "audio": hj.get("audio") or "",
            "mb": round(os.path.getsize(vp) / 1048576.0, 1)
                  if vp and os.path.exists(vp) else 0,
            "video": os.path.basename(vp), "srt": os.path.basename(sp),
            "srt_path": sp, "video_path": vp,
            "kb_path": it["knowledge_path"] or "", "kb_at": "",
            "vd_file": it["vlm_path"] or "",
            "url": "https://www.douyin.com/video/" + vid,
            "play": ("/api/douyin/play?p=" + _q(vp)) if vp else "",
            # ★2026-10-26 修「按收藏夹筛选时全部没封面」：
            #   favlist 原来只给 play，压根没有 cover 字段 ——
            #   前端 thumb() 走 it.video 分支渲染 <video preload="none">，
            #   而 preload=none 不加载任何帧 ⇒ 就是一片黑。
            #   现在带 _封面\<同名>.jpg（纯 os.path.exists，不起子进程，秒回）。
            #   ★2026-11-09：再兜到 <产物目录>/_封面/<作品ID>.jpg ——
            #   同步阶段下好的平台首图，未下载作品也显示真封面而非文字卡。
            "cover": _cover_for(vid, vp),
            "video_path": vp or "",
            "updated": (it["updated_at"] or "")[:19],
        })

    try:
        lim = max(1, min(int(limit), 8000))
    except Exception:
        lim = 1500
    out = _read_ini_path()
    # 2026-10-25 修 P0-1：cnt 原来是遍历 r["rows"] 累加的，而 r["rows"] 被
    # L.query(..., limit=1500) 截断 → cnt["vid"] 只有 1500，页面显示「总数 1500」，
    # 可 db_total 和 per_db 是全量的 5460，同一屏上两个数互相打架。
    # 改为从 per_folder（SQL GROUP BY，全量）汇总真实计数；本次实际返回条数另给 returned。
    # 保留 cnt 原值作 counts_page（分页窗口内的统计），老调用方若读它语义不变。
    _full = None
    try:
        _rows_pf = r.get("per_folder") or []
        if _rows_pf:
            _acc = {"vid": 0, "mp4": 0, "srt": 0, "kb": 0, "vd": 0}
            for _pf in _rows_pf:
                if not isinstance(_pf, dict):
                    continue
                _acc["vid"] += int(_pf.get("total") or 0)
                _acc["mp4"] += int(_pf.get("mp4") or 0)
                _acc["srt"] += int(_pf.get("srt") or 0)
                _acc["kb"] += int(_pf.get("kb") or 0)
                _acc["vd"] += int(_pf.get("vlm") or 0)
            _full = _acc
    except Exception:
        _full = None
    _counts = dict(cnt)
    if _full:
        # 五个核心计数用全量；doing/keep/excluded 保持原语义（excluded 本来就是全量判断）
        for _k in ("vid", "mp4", "srt", "kb", "vd"):
            _counts[_k] = _full[_k]
    _counts["returned"] = len(recs[:lim])
    _counts["db_total"] = int(r["total"])
    _counts["counts_page"] = cnt
    return {
        "ok": True, "folder": folder or "all", "dir": out,
        "folders": _folders_with_remain(),
        "db_total": int(r["total"]),
        "counts": _counts, "per_folder": per, "per_db": r["per_folder"],
        "matched": len(recs), "returned": len(recs[:lim]), "items": recs[:lim],
        "picks_file": _pick_path(),
        "stages": [{"id": k, "name": n} for k, n in PIPE_STAGES],
        "understand_dir": os.path.join(out, "_理解"),
        "ledger": {"db": L.DB_PATH, "last_scan": r["meta"].get("last_scan", ""),
                   "need_scan": False},
    }


def _auto_cover(vp):
    """★2026-10-26 封面兜底：视频没存封面时，用同目录 _封面/<同名>.jpg。

    背景（实测）：
      · media 库 cover 空 95.3%（1430/1500）—— 不是生成失败，是**从没生成过**
      · videos 表根本没有 cover 列
      · 磁盘 1642 个 mp4，封面 0 张
    ⇒ 用 ffmpeg 抽 mp4 第一帧（0.5s）存成 360 宽 jpg，实测 1.6 秒/条 / 17 KB
      ★视频首帧天然不会张冠李戴，比图文那边的封面可信度高得多

    生成脚本：重建车间\\_生成封面.py（幂等，已有就跳过）
    """
    if not vp:
        return ""
    try:
        stem = os.path.splitext(os.path.basename(vp))[0]
        p = os.path.join(os.path.dirname(vp), "_封面", stem + ".jpg")
        return p if os.path.exists(p) else ""
    except Exception:
        return ""


def _cover_for(aweme_id, vp=""):
    """★2026-11-09：favlist / vlm_list 统一取封面。

    优先本地视频同目录的抽帧封面（老逻辑），没有就用同步阶段下好的
    平台首图 <产物目录>/_封面/<作品ID>.jpg —— **未下载作品靠这条才有封面**。
    纯 os.path.exists，不起子进程，秒回。
    """
    p = _auto_cover(vp)
    if p:
        return p
    aid = str(aweme_id or "").strip()
    if not aid:
        return ""
    try:
        cdir = os.path.join(_read_ini_path(), "_封面")
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            q = os.path.join(cdir, aid + ext)
            if os.path.exists(q) and os.path.getsize(q) > 2048:
                return q
    except Exception:
        pass
    return ""


_AUDIO_ONLY_CACHE = {}
_AUDIO_ONLY_SET = None
_AUDIO_ONLY_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "数据", "_纯音频清单.json")


def _load_audio_only():
    """只读离线清单：{paths:[...绝对路径...]}

    ★2026-10-26：为什么改成离线清单
      outlist 每条视频都调 _is_audio_only → 起一次 ffprobe 子进程
      1526 条 = 几分钟，接口直接 60 秒超时（实测 favlist limit=8 也超时）
      清单由 重建车间\_扫纯音频.py 一次扫出，此后只读 JSON，毫秒级。
      新增视频后重跑一次那个脚本即可（幂等）。
    """
    global _AUDIO_ONLY_SET
    if _AUDIO_ONLY_SET is not None:
        return _AUDIO_ONLY_SET
    s = set()
    try:
        if os.path.exists(_AUDIO_ONLY_JSON):
            with open(_AUDIO_ONLY_JSON, "r", encoding="utf-8") as f:
                for k in (json.load(f).get("paths") or []):
                    s.add(str(k).lower())
    except Exception:
        pass
    _AUDIO_ONLY_SET = s
    return s


def _is_audio_only(vp):
    """★2026-10-26：判断这个 mp4 是不是「只有音频没有视频流」。

    背景（实测）：
      1714 个 mp4 里 189 个抽不出封面，ffmpeg 报
        "Output file does not contain any stream"
      ffprobe 一看：★流只有 aac,audio —— ★压根没有视频轨。
      抖音有些作品是纯音频/配音，下载器仍存成 .mp4 扩展名。

    ⇒ 抽不出帧是物理必然，不是失败。前端应该显示「♪ 纯音频」而不是空白封面。
      ★按 (路径, mtime, size) 缓存，避免每次 outlist 都起 ffprobe 进程。
    """
    if not vp or not os.path.exists(vp):
        return False
    try:
        st = os.stat(vp)
        key = vp
        hit = _AUDIO_ONLY_CACHE.get(key)
        if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
            return hit[2]
    except Exception:
        key = None
    # ★2026-10-26 修超时：原来每条都起 ffprobe 子进程（1526 条 = 数分钟），
    #   favlist/outlist 直接拖到 60 秒超时。改成只读离线清单（_纯音频清单.json，
    #   由 重建车间\_扫纯音频.py 一次生成），零子进程、毫秒级。
    res = False
    try:
        _s = _load_audio_only()
        if _s:
            res = vp.lower() in _s
    except Exception:
        res = False
    if key:
        try:
            _AUDIO_ONLY_CACHE[key] = (st.st_mtime, st.st_size, res)
        except Exception:
            pass
    return res


# ═══════════════════════════════════════════════════════════
# 统一日志中心（2026-10-26）
#
# 主人原话：「整套这个抖音收藏家的系统，日志系统为什么东一块西一块？
#   我在快速处理的里面看到日志是今天早上5点钟的。然后在 V2 的媒体库里，
#   没有看到日志，只有上面一个条幅样的。整个展开日志系统没有。
#   如果你要去调用系统的状态来修复的话，你是从哪里查日志呢？估计你都没地方查吧」
#
# 现状（实测）：日志散在 5 个地方，面板各读各的，用户看到的可能是几小时前的
#   logs\抖音工位9123.log        主服务（最新，含所有 HTTP 错误）
#   logs\流水-下载-*.log          下载流水（★面板读的是这个，所以看到早上的）
#   logs\流水-转写-*.log          转写流水
#   logs\服务看守.log             自愈
#   D:\DSH_Cache\cache\tmp\_*.log 一次性脚本日志（★用户根本看不到）
#
# 这个接口把它们统一列出来，带来源分类 + mtime + 大小，一条命令看全。
# ═══════════════════════════════════════════════════════════

# ★2026-10-26：LOG_DIR 常量指向旧项目 D:\SimonApp\douyin-downloader\logs（已失效），
#   实际日志现在写在本模块同目录的 logs\ 下 —— 这就是「面板看到早上 5 点日志」的一半原因。
_REAL_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
_OLD_LOG_DIR = LOG_DIR      # 保留：旧目录里可能还有历史日志，一并列出来

_LOG_SOURCES = [
    # (来源标识, 显示名, 目录, 通配, 说明)
    ("main",    "主服务",     _REAL_LOG_DIR,  "抖音工位9123.log", "★所有 HTTP 请求与错误，最新的一定在这里"),
    ("pipe",    "下载流水",   _REAL_LOG_DIR,  "流水-下载-*.log",   "每条视频的下载结果"),
    ("stt",     "转写流水",   _REAL_LOG_DIR,  "流水-转写-*.log",   "每条视频的转写结果"),
    ("guard",   "服务自愈",   _REAL_LOG_DIR,  "服务看守.log",      "9123/9977 挂了自动拉起"),
    ("worker",  "工人守护",   _REAL_LOG_DIR,  "工人守护.log",      "队列消费"),
    ("other",   "其他流水",   _REAL_LOG_DIR,  "流程*.log",         "整批流程输出"),
    ("err",     "错误输出",   _REAL_LOG_DIR,  "*.err.log",         "stderr（为空通常是好消息）"),
    ("script",  "一次性脚本", r"D:\DSH_Cache\cache\tmp", "_*.log",  "批量扫描/生成类脚本的输出"),
    ("old",     "旧项目遗留", _OLD_LOG_DIR,   "*.log",              "旧路径 D:\SimonApp 下的历史日志"),
]


def _logs_list():
    """列出所有日志文件，按 mtime 倒序。★这是"我该去哪查日志"的唯一答案。"""
    out = []
    for src, name, d, pat, desc in _LOG_SOURCES:
        try:
            import glob as _g
            for p in _g.glob(os.path.join(d, pat)):
                if not os.path.isfile(p):
                    continue
                try:
                    st = os.stat(p)
                except Exception:
                    continue
                out.append({
                    "src": src, "src_name": name, "desc": desc,
                    "name": os.path.basename(p), "path": p,
                    "mb": round(st.st_size / 1048576.0, 2),
                    "mtime": st.st_mtime,
                    "mtime_s": datetime.fromtimestamp(st.st_mtime).strftime("%m-%d %H:%M:%S"),
                    "age_min": int((time.time() - st.st_mtime) / 60),
                })
        except Exception:
            continue
    out.sort(key=lambda x: -x["mtime"])
    return out


def _logs_tail(path, n=300):
    """读日志末尾 n 行。大文件只读尾部，不整个加载。"""
    if not path or not os.path.isfile(path):
        return []
    try:
        st = os.path.getsize(path)
        # 后 512KB 足够装 300 行
        start = max(0, st - 512 * 1024)
        with open(path, "rb") as f:
            f.seek(start)
            raw = f.read()
        txt = raw.decode("utf-8", "replace")
        lines = txt.splitlines()
        if start > 0:
            lines = lines[1:]      # 第一行可能被截断
        return lines[-n:]
    except Exception as ex:
        return ["[读日志失败] %s" % ex]


# ═══════════════════════════════════════════════════════════════════
# ★2026-10-26 服务重启（主人要求：右上角一个按钮就能重启系统）
#
# 为什么需要：`抖音工位服务.py` 改了必须重启才生效。
#   顺带澄清一件他问的事 —— **大部分改动其实不用重启**：
#     · 抖音面板路由.py  按 mtime 热重载（服务.py:48 每次请求比对 mtime）
#     · 原型\原型.html   每次请求现读磁盘，改完刷新浏览器就有
#     · 抖音工位服务.py  ★这个必须重启（它就是服务本体）
#
# 做法（不能直接 os.execv，因为端口还占着）：
#   ① 先把这个响应发出去（调用方 sleep 0.8 秒再自杀，保证 JSON 到得了浏览器）
#   ② 起一个 detached 的 launcher：它睡 2.5 秒（等旧进程释放 9123）
#   ③ launcher 用同一个 sys.executable 重新执行 抖音工位服务.py
#
# ★window 纪律：CREATE_NO_WINDOW(0x08000000)，不是 DETACHED_PROCESS。
#   两个同时用会留孤儿 conhost（本机实测过的坑，nowindow_scan 里有记录）。
# ═══════════════════════════════════════════════════════════════════
_RESTART_LOCK = threading.Lock() if "threading" in dir() else None


def _restart_service(delay=2.5):
    """安排一次服务重启。立刻返回，真正的重启在后台线程里做。"""
    global _RESTART_LOCK
    try:
        import threading as _th
        if _RESTART_LOCK is None:
            _RESTART_LOCK = _th.Lock()
    except Exception:
        _RESTART_LOCK = None

    here = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(here, "抖音工位服务.py")
    if not os.path.exists(script):
        return {"ok": False, "error": "找不到 抖音工位服务.py：%s" % script}

    import sys as _sys
    exe = _sys.executable

    # launcher：睡够了再用同一个解释器重新起服务
    launch = (
        "import time, subprocess, sys\n"
        "time.sleep(%r)\n"
        "subprocess.Popen([%r, %r], cwd=%r, close_fds=True,\n"
        "                 creationflags=0x08000000,\n"
        "                 stdout=subprocess.DEVNULL,\n"
        "                 stderr=subprocess.DEVNULL)\n"
    ) % (delay, exe, script, here)

    def _go():
        try:
            time.sleep(0.8)          # 先让 HTTP 响应出去
            subprocess.Popen([exe, "-c", launch], cwd=here, close_fds=True,
                             creationflags=0x08000000,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            time.sleep(0.3)
            print("[restart] 已安排重启：新进程将在 %.1f 秒后接管 9123" % delay,
                  flush=True)
            os._exit(0)
        except Exception as ex:                    # noqa: BLE001
            print("[restart] 失败：%s" % ex, flush=True)

    try:
        import threading as _th
        _th.Thread(target=_go, daemon=True).start()
    except Exception as ex:                        # noqa: BLE001
        return {"ok": False, "error": str(ex)}

    return {"ok": True,
            "msg": "服务正在重启，约 %.0f 秒后自动回来（刷新页面即可）" % (delay + 1),
            "script": script,
            "note": "路由与 HTML 的改动本来不用重启；这个按钮是给 抖音工位服务.py 用的"}


def _logs_api(q):
    """GET /api/douyin/logs
         ?list=1                     → 全部日志清单（含 mtime / 大小 / 来源）
         ?src=main&tail=200          → 读某来源最新那份的末尾
         ?path=<绝对路径>&tail=300    → 读指定文件（★只允许在已知来源目录内）
    """
    # ★parse_qs 的值全是 list —— 统一取第一个，否则 "main" == ["main"] 永远 False
    def _g(k, d=""):
        v = q.get(k)
        if isinstance(v, (list, tuple)):
            return (v[0] if v else "") or d
        return (v or d)
    q = {"list": _g("list"), "src": _g("src"), "path": _g("path"), "tail": _g("tail")}

    if q.get("list") or (not q.get("src") and not q.get("path")):
        files = _logs_list()
        return {"ok": True, "files": files, "count": len(files),
                "hint": "按 mtime 倒序 —— 最新的一定在最上面。"
                        "★面板显示的时间旧 = 它读的不是主服务日志"}
    if q.get("path"):
        p = q.get("path")
        allowed = [os.path.abspath(d) for _, _, d, _, _ in _LOG_SOURCES]
        pa = os.path.abspath(p)
        if not any(pa.lower().startswith(a.lower()) for a in allowed):
            return {"ok": False, "error": "只允许读已知日志目录内的文件"}
        path = pa
        name = os.path.basename(pa)
    else:
        src = q.get("src")
        files = [f for f in _logs_list() if f["src"] == src]
        if not files:
            return {"ok": False, "error": "来源 %s 没有日志文件" % src}
        path, name = files[0]["path"], files[0]["name"]
    n = min(2000, max(20, int(q.get("tail") or 300)))
    lines = _logs_tail(path, n)
    return {"ok": True, "path": path, "name": name, "lines": lines,
            "count": len(lines), "tail": n}


def _folders_with_remain():
    """收藏夹列表 + 每个夹「还剩多少没下载完成」。

    ★2026-10-26 主人原话：
      「如果在收藏夹中已经全部下载完了，它这边应该把数量给降到 0，
        否则我哪知道你下没下完？现有的数量应该是指的还有多少没有下载完成？
        这个数据是要变动的，我好决定哪些继续下、哪些不下」

    ⇒ 原来只给总数（如 网络运营技术 count=379），看完还是不知道进度。
      现在给四个数：
        count  该夹总条数
        done   download_status=2 的条数
        remain count - done   ← ★主显示，下完自动归 0
        pct    done/count 百分比（前端画进度条用）

    ★数据源用 videos 表而不是 _fav_folders()：
      两者口径不同（_fav_folders 来自收藏夹同步台账，含已排除/已清理的），
      而「下没下完」必须以 videos.download_status 为准 —— 那是 rescan 用磁盘校正过的。
    """
    L = _ledger_mod()
    try:
        c = L.connect()
        rows = c.execute(
            "SELECT COALESCE(NULLIF(folder_name,''),'(未分类)') AS nm,"
            " COUNT(*) AS tot,"
            " SUM(CASE WHEN COALESCE(download_status,0)=2 THEN 1 ELSE 0 END) AS done"
            " FROM videos GROUP BY 1 ORDER BY COUNT(*) DESC").fetchall()
        out = []
        for r in rows:
            tot = int(r["tot"] or 0)
            done = int(r["done"] or 0)
            out.append({
                "name": r["nm"] or "(未分类)",
                "count": tot,
                "done": done,
                "remain": max(0, tot - done),
                "pct": round(100.0 * done / tot, 1) if tot else 0.0,
            })
        c.close()
        if out:
            return out
    except Exception:
        pass
    # 兜底：库读不到时退回原口径（至少不空白）
    fs = _fav_folders().get("folders", [])
    return [{"name": x.get("name") or "", "count": int(x.get("count") or 0),
             "done": 0, "remain": int(x.get("count") or 0), "pct": 0.0}
            for x in fs]


def _ledger_rescan(folder=None):
    """跑一次「磁盘 → 数据库」校正。这是修状态不一致的唯一入口。"""
    L = _ledger_mod()
    return L.rescan(folder)


# ── 视频理解（VLM）──────────────────────────────────────────────────────
# 主人 2026-10-10：「还有一个就是视频理解的那个模型，把它的模型控制也对接到
# 这个端口来。那个视频理解的要可以自己手动触发的，我要可以看到状态。也要可以
# 自动化的来做」
#
# 现状（本轮实测）：J:\抖音视频\_理解 目录**不存在** → 理解状态恒为 0。
# ⚠️ 2026-10-16 改：模型不再是「本机唯一视觉模型 qwen2.5vl:3b」——
#    主人已换成 Qwen3-VL-8B（llama.cpp :8081）。判定与调用一律经
#    `视频知识库\视觉后端.py`（唯一真源）；本文件只**转发 + 展示**。
#    历史教训（保留）：旧代码只查 Ollama /api/tags 里的 *vl*，
#    于是「8B 在跑」时面板显示「没有视觉模型」，手动触发直接被挡下。
# 这里只做「状态 + 触发 + 进度」，模型调用交给外部脚本 —— 因为 8GB 卡上
# 两条腿互斥，谁来持有权重必须由主人排程（或走 视觉后端.py 的 ensure_up），
# 不能在面板里偷偷抢。
VLM_DIRNAME = "_理解"
# 画面产物真实落点（视频知识库那套的约定，不是 J:\抖音视频\_理解）
VK_DIR = (r"G:\Users\Administrator\Documents\deepseek-harness"
          r"\default-workspace\视频知识库")
VK_VLM_DIR = os.path.join(VK_DIR, "数据", "vlm")
VGPUARD = os.path.join(VK_DIR, "显存守门.py")
VGUARD_STATE = os.path.join(VK_DIR, "数据", "守护状态.json")
VGUARD_LOG = os.path.join(VK_DIR, "logs")
VK_PY = r"F:\pyenvs\douyin\Scripts\python.exe"


def _vision_mod():
    """加载 视频知识库\\视觉后端.py —— 全仓库唯一的视觉模型判定处。

    ⚠️ 先登记 sys.modules 再 exec（本文件的老坑：朴素 module_from_spec
    会让每个请求拿到一份全新模块，模块级状态互不可见）。
    """
    if "视觉后端" in sys.modules:
        return sys.modules["视觉后端"]
    import importlib.util as _iu
    p = os.path.join(VK_DIR, "视觉后端.py")
    if not os.path.exists(p):
        return None
    _sp = _iu.spec_from_file_location("视觉后端", p)
    _mo = _iu.module_from_spec(_sp)
    sys.modules["视觉后端"] = _mo
    _sp.loader.exec_module(_mo)
    return _mo


def _nvidia():
    """显卡实时状态。读不到就回 None（不是错误）。

    ★2026-12-23：先走 NVML（进程内，无子进程、绝无窗口）；拿不到才退回
    nvidia-smi（带无窗标志，但本机实测仍可能闪，所以只作兜底）。
    """
    s = _gpu_stat()
    if s and s.get("mem_total"):
        return {"name": s.get("name") or "GPU",
                "used": int(s.get("mem_used") or 0),
                "total": int(s["mem_total"]),
                "util": int(s.get("util") or 0),
                "temp": int(s.get("temp") or 0)}
    try:
        p = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,memory.used,memory.total,utilization.gpu,"
             "temperature.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode != 0:
            return None
        f = [x.strip() for x in p.stdout.strip().split(",")]
        return {"name": f[0], "used": int(f[1]), "total": int(f[2]),
                "util": int(f[3]), "temp": int(f[4])}
    except Exception:
        return None


def _ollama_ps():
    """Ollama 当前驻留的模型 + 到期时间（判断"占不占显卡"）。

    ★2026-12-02：先探 11434 端口。没监听就直接回空 —— 否则每次都要
    干等约 2 秒 RST（实测 ConnectionRefused 2044ms），而这台机器上
    Ollama 平时就是没起的。"""
    import urllib.request
    if not _port_alive(11434):
        return []
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps",
                                    timeout=3) as r:
            return json.load(r).get("models") or []
    except Exception:
        return []


def _persistent_cache(key):
    """跨请求缓存盒。

    ★2026-12-02 关键认知：本模块被 `抖音工位服务.py` **每个请求 exec_module 一次**，
    所以模块级的 `_XXX_CACHE = {...}` 每个请求都是全新的空盒子 —— 缓存形同虚设。
    实测证据：给 _vlm_state 加 3 秒缓存、给 _vk_procs 加 5 秒缓存，
    改完接口耗时一点没降（仍 8~9 秒），就是因为缓存盒子活不过这一个请求。

    正确做法：把盒子挂在 sys.modules 上（按固定 key 复用），
    这样跨请求、跨模块重载都能活着。"""
    k = "_dy_pcache_" + str(key)
    box = sys.modules.get(k)
    if box is None:
        box = type(sys)(k)
        box.d = {}
        sys.modules[k] = box
    return box.d


_VK_CACHE = _persistent_cache("vk")
_VK_CACHE.setdefault("t", 0.0)
_VK_CACHE.setdefault("v", [])


def _vk_procs(ttl=5.0):
    """视频理解链上正在跑的进程（看画面/补字幕/视频理解）。

    ★2026-12-02：加 5 秒 TTL 缓存。实测这个函数单次 1.1~1.7 秒（三次
    powershell 冷启动），而 _vlm_state 一次请求里直接+间接调它 3 次
    （本函数 + _vk_guard 内 + _vk_external 内）→ 光这一项就 3.4 秒。
    进程列表 5 秒内不会变，缓存完全安全。
    """
    now = time.time()
    if _VK_CACHE["v"] and now - _VK_CACHE["t"] < ttl:
        return _VK_CACHE["v"]
    out = []
    # ★2026-12-23：改用 psutil 在进程内查，不再起 powershell。
    # 原来这条命令起一个 powershell（冷启动 1~3 秒），而这台机器上
    # 即使加 CREATE_NO_WINDOW 也仍会闪可见窗口，且 _vlm_state 一次请求调 3 次。
    try:
        import psutil as _psu
        for _p in _psu.process_iter(["pid", "name"]):
            try:
                _nm = (_p.info.get("name") or "").lower()
                if not _nm.startswith("python"):
                    continue
                _cl = " ".join(_p.cmdline() or "")
            except Exception:
                continue
            if not any(k in _cl for k in ("看画面", "补字幕", "视频理解", "一条龙")):
                continue
            kid = ("看画面" if "看画面" in _cl else
                   "补字幕" if "补字幕" in _cl else
                   "守护" if "一条龙" in _cl else "理解")
            out.append({"pid": _p.info.get("pid"), "kind": kid, "cmd": _cl[:180]})
        _VK_CACHE["t"] = time.time()
        _VK_CACHE["v"] = out
        return out
    except Exception:
        pass
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             # ⚠️ 2026-10-22 修误报：只认 **python 进程**。
             #    原来只按 CommandLine 匹配「视频理解」，结果把正在查看这个任务的
             #    electron / pwsh / 编辑器进程也算了进来（它们命令行里同样出现这四个字），
             #    页面就会显示「2 个理解任务在跑」，其实只有一个。
             "Get-CimInstance Win32_Process | Where-Object {"
             " $_.Name -match '^python' -and $_.CommandLine -match '看画面|补字幕|视频理解|一条龙' }"
             " | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=2,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        d = json.loads(p.stdout.strip() or "[]")
        if isinstance(d, dict):
            d = [d]
        for x in d:
            cl = x.get("CommandLine") or ""
            kid = ("看画面" if "看画面" in cl else
                   "补字幕" if "补字幕" in cl else
                   "守护" if "一条龙" in cl else "理解")
            out.append({"pid": x.get("ProcessId"), "kind": kid,
                        "cmd": cl[:180]})
        _VK_CACHE["t"] = time.time()
        _VK_CACHE["v"] = out
    except Exception:
        # ★2026-12-02：powershell 拉不起来/超时（这台机器有火绒 HIPS，
        #   实测经常跑满 timeout 才被掐）→ **保留上一轮结果**，
        #   绝不把「查不到」当成「没有进程」，也不让整接口跟着一起卡。
        return _VK_CACHE["v"] or []
    return out


def _vk_guard():
    """守护状态 + 它日志的尾巴（页面要能看出"现在到第几条"）。"""
    g = {}
    try:
        if os.path.exists(VGUARD_STATE):
            with open(VGUARD_STATE, "r", encoding="utf-8") as f:
                g = json.load(f) or {}
    except Exception:
        pass
    lines = []
    try:
        import glob as _g
        fs = sorted(_g.glob(os.path.join(VGUARD_LOG, "守护-*.log")))
        if fs:
            with open(fs[-1], "r", encoding="utf-8", errors="replace") as f:
                lines = [x.rstrip() for x in f.readlines()[-60:] if x.strip()]
    except Exception:
        pass
    g["log"] = lines
    g["log_file"] = fs[-1] if "fs" in dir() and fs else ""
    g["running"] = any(x for x in _vk_procs() if x["kind"] == "守护")
    return g


def _vk_external():
    """外部起的「视频理解」任务：进程 + 它的日志 + 从日志现算的真实进度。

    为什么要有这个（2026-10-22 主人问）：
    「为什么我没有在端口里看到任务进度，也没看到日志？是你自己另外发的独立的一个工作吗？」
    —— 答：是。从命令行直接起的 `视频理解.py` 绕过了面板的任务账本
    （数据/视频理解结果.json），面板只认那本账 → 活在人跑、页面全空、日志也没入口。
    这里改成按 **进程 + 日志** 现算，不再依赖账本：只要进程在，页面就看得见。
    """
    out = []
    procs = [p for p in _vk_procs() if p.get("kind") == "理解"]
    if not procs:
        return out
    import glob as _g
    logdir = os.path.join(HERE, "logs")
    try:
        cands = sorted(_g.glob(os.path.join(logdir, "*理解*.log")),
                       key=os.path.getmtime, reverse=True)
    except Exception:
        cands = []
    for p in procs:
        pid = p.get("pid")
        # 这个进程的启动时间（用来挑它自己的那份日志，而不是别人的）
        # ★2026-12-23：改用 psutil，不再起 powershell。
        st = None
        try:
            import psutil as _psu
            st = _psu.Process(int(pid)).create_time()
        except Exception:
            st = None
        lf = ""
        for c in cands:
            if st is None or os.path.getmtime(c) >= st - 120:
                lf = c
                break
        lines, cur, total, ok, bad = [], 0, 0, 0, 0
        stage = ""
        if lf:
            try:
                with open(lf, "r", encoding="utf-8", errors="replace") as f:
                    lines = [x.rstrip() for x in f.readlines()[-40:] if x.strip()]
            except Exception:
                pass
            for x in lines:
                m = re.search(r"\[(\d+)/(\d+)\]", x)
                if m:
                    cur, total = int(m.group(1)), int(m.group(2))
                if "完成" in x and "抽帧" not in x and "完成 " not in x[:2]:
                    pass
                if re.match(r"^\[\d{4}-\d\d-\d\d [\d:]+\]\s+完成", x) or " 完成 " in x:
                    ok += 1
                if "失败" in x and "不记为终态" not in x:
                    bad += 1
                if "[抽帧]" in x:
                    stage = "抽帧 %s" % (x.split("[抽帧]")[-1].strip()[:40])
                elif "就绪" in x and "等" in x:
                    stage = "等模型就绪"
        pct = round(cur * 100.0 / total, 1) if total else 0.0
        out.append({
            "pid": pid, "cmd": p.get("cmd", ""),
            "log_file": lf,
            "log": lines,
            "cur": cur, "total": total, "pct": pct,
            "ok": ok, "fail": bad, "stage": stage,
            "started": (datetime.fromtimestamp(st).strftime("%H:%M:%S")
                        if st else ""),
            "alive": True,
        })
    return out


_VLM_CACHE = _persistent_cache("vlm")
_VLM_CACHE.setdefault("t", 0.0)
_VLM_CACHE.setdefault("v", None)


def _port_alive(port, to=0.3):
    """本地端口是否在监听 —— 0.3 秒判死。

    ★2026-12-02 实测：连一个没监听的本地端口，Windows 要等约 2.05 秒才回
    RST（ConnectionRefused）。/vlm/state 一进去就同步连了 3 个死端口
    （视觉后端两条腿 + Ollama 11434），光等拒绝就 6.1 秒，
    再加上三次 powershell 冷启动 3.5 秒 → 整接口 12~17 秒，
    前端只等 2.5 秒，所以「理解」灯永远拿不到 model_alive、恒显离线。
    先探端口，没监听就别发请求，省掉这段纯等待。"""
    import socket
    s = socket.socket()
    s.settimeout(to)
    try:
        s.connect(("127.0.0.1", int(port)))
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def _vlm_state():
    """20 秒缓存外壳 —— 前端每 5 秒轮询一次，20 秒 TTL 能命中 3/4。

    ★2026-12-02：原来写 3 秒，可这个接口本身要 8 秒才算得完，
    每次调用间隔都超过 TTL，缓存永远不命中 —— 等于没加。
    现在 TTL 20 秒，并由后台守护线程周期性预热，用户看到的都是热缓存。
    """
    now = time.time()
    if _VLM_CACHE["v"] is not None and now - _VLM_CACHE["t"] < 20.0:
        return _VLM_CACHE["v"]
    try:
        v = _vlm_state_impl()
    except Exception:
        return _VLM_CACHE["v"] or {"ok": False, "model_alive": False}
    _VLM_CACHE["t"] = now
    _VLM_CACHE["v"] = v
    return v


def _ledger_counts_cached(ttl=30.0):
    """台账计数（流水线各阶段条数）—— 30 秒跨请求缓存。

    ★2026-12-02：`_ledger_mod().counts()` 冷启实测 9.6 秒（首次查库建索引），
    是 /vlm/state 剩下的最大一块。台账条数不需要秒级精确，30 秒缓存足够。"""
    box = _persistent_cache("ledger_counts")
    box.setdefault("t", 0.0)
    box.setdefault("v", None)
    now = time.time()
    if box["v"] is not None and now - box["t"] < ttl:
        return box["v"]
    try:
        v = _ledger_mod().counts()
    except Exception:
        v = {}
    box["t"] = now
    box["v"] = v
    return v


def _vlm_state_impl():
    """★ 视频理解状态页的全部数据源（主人 2026-10-10 要的"控制感"）。

    原话：「我在这边选择了一个模型，然后勾选它，然后选择做图片、视频理解。
    这个时候应该是弹出一个新页面来，让我可以看得到它的进度。或者说是看得到
    显卡的运行状态…理解完以后出的是什么东西我也不知道。而且这个图片理解模型
    需要像那个 CBP 模型一样，运行的时候运行，运行完了以后要可以释放，
    别一直占着显卡」

    所以这个接口一次给全五样：
      ① 显卡   —— 实时占用/温度/利用率
      ② 驻留   —— Ollama 里谁还赖在显存上、还有几分钟到期
      ③ 队列   —— 手动跑的那一队（数据/视频理解结果.json）
      ④ 守护   —— 后台自动补的那条线（守护状态.json + 日志尾）
      ⑤ 产物   —— 理解完到底出了什么文件（列真实路径 + 条数）
    """
    out = _read_ini_path()
    vd = os.path.join(out, VLM_DIRNAME)
    try:
        c = _ledger_counts_cached()
    except Exception:
        c = {}
    res = os.path.join(HERE, "数据", "视频理解结果.json")
    job = {"running": False, "done": 0, "total": 0, "cur": "", "items": [],
           "started": "", "rc": None}
    try:
        if os.path.exists(res):
            with open(res, "r", encoding="utf-8") as f:
                job.update(json.load(f))
    except Exception as ex:
        job["err"] = str(ex)

    # 模型可用性：两条腿都报（只列，不启动 —— 抢显存是主人的决定）
    vis = {"ok": False, "default": "", "backends": {}}
    try:
        V = _vision_mod()
        if V is not None:
            vis = V.probe_all()
    except Exception as ex:
        vis["error"] = str(ex)
    # models 保持老字段（前端在用）。
    # ⚠️ 2026-10-16 修：**默认那条腿的模型名永远报出来**，哪怕它此刻没在跑。
    #    旧写法是「没在跑就退回列 Ollama 的 *vl*」—— 结果默认明明是 8B，
    #    面板却显示 qwen3-vl:2b，看着像「换了模型没生效」。真实的运行状态在
    #    vision.backends[].alive 里，界面该看那个。
    default_model = ""
    if vis.get("default"):
        default_model = (vis.get("backends") or {}).get(vis["default"], {}).get("model") or ""
    models = [default_model] if default_model else []
    if not models:
        try:
            import urllib.request
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with op.open("http://127.0.0.1:11434/api/tags", timeout=5) as r:
                for m in (json.load(r).get("models") or []):
                    nm = m.get("name") or ""
                    if "vl" in nm.lower() or "vision" in nm.lower() \
                            or "llava" in nm.lower():
                        models.append(nm)
        except Exception:
            pass

    loaded = []
    for m in _ollama_ps():
        loaded.append({"name": m.get("name") or "",
                       "size": int(m.get("size_vram") or 0),
                       "expires": (m.get("expires_at") or "")[:19]})
    # 非 Ollama 那条腿的驻留 —— 它不在 /api/ps 里，要单独报。
    # ⚠️ 判据必须是「**真在跑**」（alive），不是「模型文件存在」——
    #    否则会把 Ollama 那条腿也列成常驻（check() 返回的是可用列表，不是驻留列表）。
    #    标签一律用这条腿自己的名字，别写死 "llama.cpp"。
    for k, b in ((vis.get("backends") or {}).items()):
        if k == "ollama":
            continue                       # Ollama 的驻留由上一条 _ollama_ps 负责
        if b.get("alive") and b.get("models"):
            tag = {"llamacpp": "llama.cpp"}.get(k, k)
            loaded.append({"name": "%s · %s" % (tag, b["name"]),
                           "size": 0,
                           "expires": "由进程持有（:%s）" % b.get("port")})

    # 产物实际条数（两处都数：视频知识库/数据/vlm + J:\抖音视频\_理解）
    art = []
    for d, tag in ((VK_VLM_DIR, "视频知识库"), (vd, "产物目录")):
        n = 0
        if os.path.isdir(d):
            n = len([f for f in os.listdir(d) if f.endswith(".json")])
        art.append({"dir": d, "tag": tag, "exists": os.path.isdir(d),
                    "count": n})
    # 最近 8 个产物（主人要"看得到出的是什么东西"）
    recent = []
    try:
        if os.path.isdir(VK_VLM_DIR):
            fs = sorted((os.path.join(VK_VLM_DIR, f)
                         for f in os.listdir(VK_VLM_DIR) if f.endswith(".json")),
                        key=os.path.getmtime, reverse=True)[:8]
            for p in fs:
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        j = json.load(f) or {}
                    r0 = j.get("result") or {}
                    recent.append({
                        "file": os.path.basename(p), "path": p,
                        "title": (j.get("title") or "")[:80],
                        "vlm": (j.get("vlm_file") or "")[:60],
                        "kb": (j.get("note_file") or "")[:60],
                        "frames": int(r0.get("frames_ok") or 0),
                        "mb": round(os.path.getsize(p) / 1024.0, 1),
                        "at": datetime.fromtimestamp(
                            os.path.getmtime(p)).strftime("%m-%d %H:%M")})
                except Exception:
                    pass
    except Exception:
        pass

    return {
        # ⚠️ 2026-10-22：产物真实落点是 VK_VLM_DIR（视频知识库\数据\vlm）。
        # 原来这里只报 J:\抖音视频\9123\_理解，那个目录压根不存在 → 页面写「理解目录还不存在」、
        # 产物列表却明明有东西，自相矛盾。现在有真目录就报真目录。
        "ok": True,
        "dir": (VK_VLM_DIR if os.path.isdir(VK_VLM_DIR) else vd),
        "exists": os.path.isdir(VK_VLM_DIR) or os.path.isdir(vd),
        "done": int(c.get("vlm", 0)), "doing": int(c.get("vlm_doing", 0)),
        "total": int(c.get("total", 0)),
        "models": models,
        "model": models[0] if models else "",
        "model_alive": bool((vis.get("backends") or {}).get(vis.get("default") or "", {}).get("alive")),
        # 2026-10-16 新增：两条腿的完整体检（谁在跑、哪个是默认、各自端口与模型）。
        # 前端可以只读 models/model（老字段不变），也可以画得更细。
        "vision": vis,
        "need_download": int(c.get("mp4", 0)) - int(c.get("vlm", 0)),
        "job": job,
        "gpu": _nvidia(),
        "loaded": loaded,
        "procs": _vk_procs(),
        "guard": _vk_guard(),
        "artifacts": art,
        "recent": recent,
        # ★ 2026-10-22：命令行起的「视频理解」任务不再隐形（进程 + 日志 + 现算进度）。
        "external": _vk_external(),
        "note": ("理解目录还不存在 —— 第一次跑会自动建。"
                 if not os.path.isdir(vd) else ""),
    }


def _vlm_release(model=""):
    """★ 把理解模型从显存上卸下来（主人："运行完了要可以释放，别一直占着显卡"）。

    2026-10-16 改：**两条腿都要能卸** —— 8B（llama.cpp :8081）是停进程，
    2B（Ollama）是发 keep_alive=0。两者语义不同，一律转发给 视觉后端.py。
    """
    V = _vision_mod()
    if V is None:
        return {"ok": False, "error": "找不到 视觉后端.py（%s）" % VK_DIR}
    out = []
    for bk in V.BACKENDS:
        try:
            if not V.model_ready(bk):
                continue
            r = V.release(bk)
            out.append({"backend": bk, "ok": bool(r.get("ok")),
                        "note": r.get("note") or r.get("released") or ""})
        except Exception as ex:                             # noqa: BLE001
            out.append({"backend": bk, "ok": False, "error": str(ex)[:200]})
    left = [x for x in out if not x.get("ok")]
    return {"ok": not left, "released": out, "gpu": _nvidia(),
            "msg": ("已释放：%s" % "、".join(x["backend"] for x in out if x.get("ok")))
                   if out else "当前没有视觉模型占着显存"}


def _vlm_log(kind="guard", n=200):
    """读日志尾：guard=守护，job=手动那一队。"""
    lines = []
    if kind == "guard":
        try:
            import glob as _g
            fs = sorted(_g.glob(os.path.join(VGUARD_LOG, "守护-*.log")))
            if fs:
                with open(fs[-1], "r", encoding="utf-8", errors="replace") as f:
                    lines = [x.rstrip() for x in f.readlines()[-n:]]
        except Exception as ex:
            lines = ["读取失败: %s" % ex]
    else:
        try:
            j = ST.get("job") or {}
            lines = list(j.get("log") or [])[-n:]
        except Exception as ex:
            lines = ["读取失败: %s" % ex]
    return {"ok": True, "kind": kind, "lines": [x for x in lines if x.strip()]}


def _vk_scan(limit=400):
    """扫真实产物，把台账的 vlm 状态对齐（主人要看到"已理解"是真的）。"""
    L = _ledger_mod()
    ok = set()
    if os.path.isdir(VK_VLM_DIR):
        for f in os.listdir(VK_VLM_DIR):
            if not f.endswith(".json"):
                continue
            try:
                with open(os.path.join(VK_VLM_DIR, f), "r",
                          encoding="utf-8") as fh:
                    r0 = (json.load(fh) or {}).get("result") or {}
                if r0.get("frames_ok"):
                    ok.add(os.path.splitext(f)[0])
            except Exception:
                pass
    if not ok:
        return {"ok": True, "matched": 0, "total": 0}
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "vk_fp", os.path.join(VK_DIR, "标题指纹.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        keyf = getattr(m, "key", None) or getattr(m, "指纹", None)
    except Exception:
        keyf = None
    c = L.connect()
    rows = c.execute("SELECT aweme_id,title,vlm_status,video_path FROM videos"
                     ).fetchall()
    n = 0
    for r in rows:
        if int(r["vlm_status"] or 0) == 2:
            continue
        t = r["title"] or ""
        k = keyf(t) if keyf else L.norm(t)
        if k and k in ok:
            c.execute("UPDATE videos SET vlm_status=2 WHERE aweme_id=?",
                      (r["aweme_id"],))
            n += 1
    c.commit()
    c.close()
    return {"ok": True, "matched": n, "total": len(ok)}


def _vlm_start(folder="ai", limit=5, model="", video_id="", backend="", ids=None,
               force=False):
    """手动触发视频理解。**一次只允许一个任务**（8GB 卡，见 AGENTS.md）。

    2026-10-16：模型改走 视觉后端.py 的默认（8B :8081）。
    可用性判据从「Ollama 里有没有 *vl*」改成「默认那条腿在不在、模型在不在」——
    旧判据正是「8B 在跑、面板却说没有视觉模型」的来源。
    """
    V = _vision_mod()
    out = _read_ini_path()
    st = _vlm_state()
    if st["job"].get("running"):
        return {"ok": False, "error": "已有理解任务在跑：%s" % st["job"].get("cur")}

    bk = backend or (V.DEFAULT_BACKEND if V else "llamacpp")
    if V is None:
        return {"ok": False, "error": "找不到 视频知识库\\视觉后端.py（%s）" % VK_DIR}
    bk = V.resolve_backend(bk) or V.DEFAULT_BACKEND   # 认实例键/端口/后端名三种写法
    names = V.check(bk)
    # 2026-10-22 主人要求：「我点了运行，你就要把视频理解的后端跟它对齐，
     # 自动把它开启」—— 所以这里**不再直接拒绝**，而是先自动拉起一次，
    # 拉不起来才如实报错（并说清是谁占着显存）。以前这里是「没就绪就 return」，
    # 表现就是点了运行什么都不发生 / 只弹一句让你自己去起后端。
    if names is None or not V.model_ready(bk):
        try:
            up = V.ensure_up(bk, log=lambda *_: None)
        except Exception as _ex:
            up = {"ok": False, "error": "拉起视觉后端时异常：%s" % _ex}
        names = V.check(bk)
        if names is None or not V.model_ready(bk):
            # ★ 2026-10-23：主腿起不来时自动换一条腿，不再直接失败。
            # 实测（本机 8GB 卡）：8081 那条 8B 腿在显存被桌面程序占到只剩
            # 几百 MB 时永远加载不出来 —— server-8081.log 停在
            # "llama threadpool init"，/health 一直 503；而 ollama 那条腿
            # model_ready=True 是好的。旧代码只会在死掉的主腿上反复
            # ensure_up 然后 return 错误，备用腿永远用不上，表现就是
            # 「点了开始理解，一点动静都没有」。
            _fallback = None
            for _k in (V.BACKENDS or {}):
                if _k == bk:
                    continue
                try:
                    if V.model_ready(_k):
                        _fallback = _k
                        break
                except Exception:                            # noqa: BLE001
                    pass
            if _fallback:
                _from, _to = bk, _fallback
                bk = _fallback
                names = V.check(bk)
                model = ""
                try:
                    print("[vlm] 主腿 %s 未就绪 → 自动降级到 %s"
                          % (_from, _to))
                except Exception:                            # noqa: BLE001
                    pass
            else:
                b = V.backend_of(bk) or {}
                g = (_vlm_state().get("gpu") or {})
                return {"ok": False, "backend": bk, "auto_up": up,
                        "error": ("视觉后端「%s」（%s）没就绪，自动拉起也没成功 —— %s。"
                                  "显卡 %s/%s MiB 已用（空闲 %s MiB，模型要 5~6GB），"
                                  "备用腿也不可用。先关掉一些占显卡的程序，"
                                  "或跑 python 视频知识库\\视觉后端.py up"
                                  % (bk, b.get("base", "?"),
                                     (up or {}).get("error")
                                     or (up or {}).get("note")
                                     or ("端口不通" if names is None
                                         else "模型不在（现有 %s）" % names),
                                     g.get("used", "?"), g.get("total", "?"),
                                     (g.get("total", 0) or 0) - (g.get("used", 0) or 0)))}
    if not model:
        model = V.default_model(bk)
    L = _ledger_mod()
    idset = set(str(x) for x in (ids or []))
    if idset:
        # 面板勾了具体条目就只做这些（2026-10-19）——
        # 以前只认 limit，按文件夹顺序截前 N 条，会做在没勾的条目上。
        # 2026-10-19 补丁：勾了 id 时**必须查全库**再按 id 过滤 ——
        # 以前固定查 folder='ai'，理解库选其他档位的条目会被静默漏掉
        #（表现为「排队 N 条」，实际只排进了 ai 档里的那几个）。
        # 重新理解（force）也走这条路：idset 命中即可，不受旧结果挡。
        q = L.query("all", "", 8000)
        limit = len(idset)
    else:
        q = L.query(folder or "ai", "", 8000)
    todo = []
    for it in q["rows"]:
        if idset and str(it["aweme_id"]) not in idset:
            continue
        if video_id and it["aweme_id"] != video_id:
            continue
        if not it["video_path"] or not os.path.exists(it["video_path"]):
            continue
        if idset and force:
            pass            # 重新理解：有意重跑，不挡
        elif int(it["vlm_status"] or 0) == 2:
            continue
        todo.append({"aweme_id": it["aweme_id"], "title": it["title"],
                     "video_path": it["video_path"],
                     "folder": it["folder_name"]})
        if len(todo) >= max(1, min(int(limit or 5), 200)):
            break
    if not todo:
        return {"ok": False, "error": "没有可理解的视频"
                                       "（要么没下载，要么都已经理解过了）"}

    os.makedirs(os.path.join(out, VLM_DIRNAME), exist_ok=True)
    qf = os.path.join(HERE, "数据", "视频理解队列.json")
    with open(qf, "w", encoding="utf-8") as f:
        json.dump(todo, f, ensure_ascii=False, indent=1)
    # 状态置 1（处理中）—— 让前端立刻能看到
    for t in todo:
        try:
            L.set_status(t["aweme_id"], "vlm", 1, note="理解排队中")
        except Exception:
            pass
    script = os.path.join(HERE, "视频理解.py")
    py = PYENV if os.path.exists(PYENV) else sys.executable
    cmd = [py, script, "--queue", qf, "--out", os.path.join(out, VLM_DIRNAME),
           "--backend", bk]
    if model:
        cmd += ["--model", model]
    _run_bg("vlm", "视频理解 · %d 条" % len(todo), cmd,
            cwd=DOUYIN_DIR, total=len(todo))
    return {"ok": True, "queued": len(todo), "queue_file": qf,
            "backend": bk, "model": model, "cmd": " ".join(cmd[-6:])}


# ── 单独处理（主人 2026-10-12）────────────────────────────────────────
# 原话：「我给你一个地址，你这边需要启动线性流程，用两个模型同时去处理这个视频
# 文件」「不用拼在一起」「存在一个文件夹里面」「文件夹名字就用那个视频文件的」
# 「这一套系统里面是不加 AI 的，它只需要线性的代码流程就可以了」
#
# 与采集流水线**完全隔离**：不读台账、不写知识库、不碰收藏夹那 300 条。
SOLO_STATE = os.path.join(HERE, "数据", "单独处理结果.json")
SOLO_SCRIPT = os.path.join(HERE, "单独处理.py")

# ── 监控台：队列 + 工位 + 心跳 + 模型体检 ─────────────────────────────
# 主人 2026-10-12：「我要你做一个可以监控处理整个流程的页面，端口页面，独立的页面」
# 「可以看到整个文件它的处理进度。比如说视频理解到了百分之几，模型是否在跑，
#   模型是否正常」「我后面要转的文件还很多」
#
# 队列由 `单独处理台.py` 维护（那是唯一写者）。网页这边**只读**，除入队/取消
# 走子进程调它。为什么不让网页自己写：AGENTS.md 已记 —— 网页服务器用
# `spec_from_file_location` 派发，**每个请求一个全新的模块对象**，模块级变量
# 写进去读不出来，表现是「接口 ok 但进度恒为 0」。所以状态一律落文件。
MON_QUEUE = os.path.join(HERE, "数据", "处理台队列.json")
MON_WORKER = os.path.join(HERE, "数据", "处理台工人.json")
MON_SCRIPT = os.path.join(HERE, "单独处理台.py")
STT_PROBE = "http://127.0.0.1:9977"
OLLAMA_PROBE = "http://127.0.0.1:11434"


def _solo_state():
    """页面要的三样：跑到哪一步、产物在哪、能不能打开。

    2026-10-12 加真进度：pct / phase / step / frames / frames_max /
    vlm_batch / vlm_batches / dur_s / target_frames —— 由 单独处理.py 逐帧逐批写，
    这里默认值补齐，页面按 pct 画条、按 step 显示「正在干什么」。
    """
    r = {"ok": True, "running": False, "step": "", "video": "", "out": "",
         "srt": "", "vlm": "", "error": "", "updated": "",
         "srt_segs": 0, "frames": 0,
         "pct": 0, "phase": "", "frames_max": 0, "dur_s": 0,
         "target_frames": 0, "vlm_batch": 0, "vlm_batches": 0,
         "stt_pct": None, "srt_note": "", "finished": ""}
    try:
        if os.path.exists(SOLO_STATE):
            with open(SOLO_STATE, "r", encoding="utf-8") as f:
                r.update(json.load(f))
    except Exception as ex:
        r["error"] = "读状态失败：%s" % ex
    out = r.get("out") or ""
    r["out_exists"] = bool(out) and os.path.isdir(out)
    # 产物大小/条数直接从磁盘取，不信状态文件的自述
    for key, ext in (("srt", ".srt"), ("vlm", ".md")):
        p = r.get(key) or ""
        r[key + "_ok"] = bool(p) and os.path.exists(p)
        r[key + "_kb"] = (round(os.path.getsize(p) / 1024.0, 1)
                          if r[key + "_ok"] else 0)
    if r["out_exists"]:
        try:
            r["files"] = sorted(os.listdir(out))
        except Exception:
            r["files"] = []
    else:
        r["files"] = []
    # 进程是否真在跑（状态文件可能停在 running=true 而进程已死）
    r["proc"] = 1 if r.get("running") and _solo_alive() else 0
    if r.get("running") and not r["proc"]:
        r["running"] = False
        r["step"] = (r.get("step") or "") + "（进程已退出）"
    # 2026-10-25（V3 阶段1.1）：状态文件可能是很久以前的任务留下的
    # （实测：内容 = 8 天前的微信小店任务）。页面若不做陈旧判断会误解。
    #
    # ★判「陈旧」必须看 finished（任务真正结束的时间），不能看 updated。
    #   实测踩到：finished=10-18，但 updated 被一个已结束的探测进程刷成了今天，
    #   于是只看 updated 会得出"0.7 小时前很新"的错误结论。
    r["stale"] = False
    r["age_hours"] = None          # updated 距今（最后写入多久前）
    r["finished_age_hours"] = None  # finished 距今（任务结束多久前）
    try:
        if r.get("updated"):
            r["age_hours"] = round(
                (datetime.now() - datetime.strptime(r["updated"], "%Y-%m-%d %H:%M:%S")
                 ).total_seconds() / 3600.0, 1)
        if r.get("finished"):
            _fh = round(
                (datetime.now() - datetime.strptime(r["finished"], "%Y-%m-%d %H:%M:%S")
                 ).total_seconds() / 3600.0, 1)
            r["finished_age_hours"] = _fh
            if not r.get("running") and _fh > 24:
                r["stale"] = True
    except Exception:
        pass
    # 心跳：进度条的「卡住」判据（§AGENTS 进度条三态）
    r["beat_age"] = None
    try:
        if r.get("updated") and r.get("running"):
            r["beat_age"] = int((datetime.now()
                                 - datetime.strptime(r["updated"], "%Y-%m-%d %H:%M:%S")
                                 ).total_seconds())
    except Exception:
        pass
    return r


def _solo_alive():
    # ★2026-12-23：psutil 进程内扫，不起 powershell
    try:
        import psutil as _psu
        for _p in _psu.process_iter(["pid", "name"]):
            try:
                if (_p.info.get("name") or "").lower() != "python.exe":
                    continue
                if "单独处理.py" in " ".join(_p.cmdline()):
                    return True
            except Exception:
                continue
        return False
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -like '*单独处理.py*' }).Count"],
            capture_output=True, timeout=20, creationflags=_no_window())
        return int((out.stdout or b"0").decode("utf-8", "replace").strip() or 0) > 0
    except Exception:
        return True          # 查不到就别谎报「已退出」


def _solo_start(video="", no_stt=False, no_vlm=False, model=""):
    v = (video or "").strip().strip('"').strip("'")
    if not v:
        return {"ok": False, "error": "请先填视频的完整路径"}
    if not os.path.isfile(v):
        return {"ok": False, "error": "找不到这个文件：%s" % v}
    if not v.lower().endswith((".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv",
                               ".ts", ".m4v", ".webm", ".mp3", ".wav", ".m4a")):
        return {"ok": False, "error": "这不是视频/音频文件：%s" % os.path.basename(v)}
    st = _solo_state()
    if st.get("running"):
        return {"ok": False, "error": "上一条还在跑（%s），等它结束再开"
                                      % (st.get("step") or "")}
    script = SOLO_SCRIPT
    if not os.path.exists(script):
        return {"ok": False, "error": "执行脚本不在：%s" % script}
    py = PYENV if os.path.exists(PYENV) else sys.executable
    cmd = [py, script, "--video", v]
    if no_stt:
        cmd.append("--no-stt")
    if no_vlm:
        cmd.append("--no-vlm")
    if model:
        cmd += ["--model", model]
    # 先把状态清干净，免得页面读到上一条的产物
    try:
        with open(SOLO_STATE, "w", encoding="utf-8") as f:
            json.dump({"running": True, "step": "启动中", "video": v, "out": "",
                       "srt": "", "vlm": "", "error": "",
                       "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")},
                      f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    _run_bg("单独处理", "单独处理 · %s" % os.path.basename(v)[:40], cmd,
            cwd=HERE, total=1)
    log_solo = os.path.join(HERE, "logs",
                            "单独处理-%s.log" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    return {"ok": True, "video": v, "log": log_solo,
            "out": os.path.join(os.path.dirname(v),
                                os.path.splitext(os.path.basename(v))[0])}


def _solo_open(folder=""):
    p = (folder or "").strip()
    if not p or not os.path.isdir(p):
        return {"ok": False, "error": "目录不存在：%s" % p}
    try:
        subprocess.Popen(["explorer", os.path.normpath(p)],
                         creationflags=_no_window())
        return {"ok": True, "opened": p}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


# ══════════════════════════════════════════════════════════════════════
# 监控台（主人 2026-10-12：「一个可以监控处理整个流程的页面」）
# ══════════════════════════════════════════════════════════════════════
def _read_json(p, default=None):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default if default is not None else {}


def _mon_stage():
    """模型体检 —— 主人要「模型是否在跑、模型是否正常」，就答这两条。

    ⚠️ 这里故意**不猜**：STT 探不通就是不通，Ollama 没模型就说没模型。
    2026-10-12 实测的坑写在这里，免得下次又白查一遍：
      本机 8GB 卡，桌面占掉 6.9GB（dwm/explorer/Explorer/微信/浏览器一长串），
      **只剩 1.1GB**。STT 的 medium 模型是 cuda/int8，塞不进去 ——
      它不报错，`/progressbar` 照样回 data=1「完成」，**但结果字符串长度是 0**。
      表现就是「秒回、空字幕、服务一声不吭」。这跟 GPU 上有没有 Ollama 无关，
      是桌面本身把显存吃完了。所以页面必须把显存数字摆出来。
    """
    out = {"stt": {"ok": False, "msg": "", "port": 9977},
           "vlm": {"ok": False, "msg": "", "models": [], "running": []},
           "gpu": {"used_mb": 0, "total_mb": 0, "free_mb": 0, "pct": 0}}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # ── STT（9977）：探不到就说探不到 ──
    try:
        t0 = time.time()
        opener.open(STT_PROBE + "/", timeout=4).read()
        out["stt"].update(ok=True, msg="端口在听 · %.0f ms" % ((time.time() - t0) * 1000))
    except urllib.error.HTTPError:
        out["stt"].update(ok=True, msg="端口在听（根路径回 HTTP 错误属正常）")
    except Exception as ex:
        out["stt"].update(ok=False, msg="连不上 9977：%s" % ex)

    # ── Ollama（11434）：模型清单 + 正在跑哪个 ──
    try:
        j = json.loads(opener.open(OLLAMA_PROBE + "/api/tags", timeout=6).read())
        out["vlm"]["models"] = sorted(m.get("name", "") for m in (j.get("models") or []))
        out["vlm"]["ok"] = bool(out["vlm"]["models"])
        out["vlm"]["msg"] = ("%d 个模型" % len(out["vlm"]["models"])) if out["vlm"]["models"] else "一个模型都没有"
    except Exception as ex:
        out["vlm"]["msg"] = "连不上 11434：%s" % ex
    try:
        j = json.loads(opener.open(OLLAMA_PROBE + "/api/ps", timeout=6).read())
        out["vlm"]["running"] = [{
            "name": m.get("name", ""),
            "vram_mb": int((m.get("size_vram") or 0) // 1048576),
            "expires": m.get("expires_at", ""),
        } for m in (j.get("models") or [])]
    except Exception:
        pass

    # ── 显存：STT 能不能跑，看这一行就够 ──
    # ★2026-12-23：同样改走 NVML，不再起 nvidia-smi。
    try:
        _s = _gpu_stat()
        if _s and _s.get("mem_total"):
            used = int(_s.get("mem_used") or 0)
            total = int(_s["mem_total"])
            free = max(0, total - used)
            out["gpu"].update(used_mb=used, total_mb=total, free_mb=free,
                              pct=round(100.0 * used / max(1, total), 1))
        else:
            o = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total,memory.free",
                 "--format=csv,noheader,nounits"],
                capture_output=True, timeout=10, creationflags=_no_window())
            parts = (o.stdout or b"").decode("utf-8", "replace").strip().split(",")
            if len(parts) >= 3:
                used, total, free = (int(x.strip()) for x in parts[:3])
                out["gpu"].update(used_mb=used, total_mb=total, free_mb=free,
                                  pct=round(100.0 * used / max(1, total), 1))
    except Exception:
        pass
    return out


def _job_log_tail(job, n=40):
    """把这一条任务自己的日志尾巴捞出来给页面看。

    ⚠️ 2026-10-12 主人报「TTS 的日志也没有出来」—— 真因就是这个函数不存在：
    工人（单独处理台.py）每条都把子进程 stdout 写进 logs\\单独处理-<jobid>.log，
    但 `_mon_state()` 只回队列字段，**从来不回日志**，所以页面上永远看不到逐行过程。
    日志按 job id 命名，队列里就有 id，不需要猜。
    """
    try:
        jid = job.get("id") or ""
        if not jid:
            return []
        p = os.path.join(HERE, "logs", "单独处理-%s.log" % jid)
        if not os.path.exists(p):
            return []
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            lines = [x.rstrip() for x in f.readlines() if x.strip()]
        return lines[-n:]
    except Exception:
        return []


def _pid_alive(pid):
    """PID 还在不在 —— tasklist 直查（快、不受 NO_PROXY 影响）。

    ⚠️ 2026-10-13：这一条是「页面显示在线、其实早死了」的根治。
    光看心跳时间戳不够 —— 工人 21:02:43 死了，心跳文件上 `alive:true` 一直挂着，
    主人看到的就是「完全没反应、也不报错」。
    """
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    try:
        o = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                           capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return str(pid) in (o.stdout or b"").decode("utf-8", "replace")
    except Exception:
        return False


def _mon_state():
    """页面 2 秒轮询一次的那个接口 —— 队列 + 工位 + 模型，一次给全。"""
    q = _read_json(MON_QUEUE, {"jobs": []})
    jobs = q.get("jobs") or []
    w = _read_json(MON_WORKER, {})
    # 心跳新不新：超 120 秒没动 = 卡住（页面据此把「运行中」改成「心跳已停」）
    age = None
    if w.get("ts"):
        try:
            age = round(max(0.0, time.time() - float(w["ts"])), 1)
        except Exception:
            age = None

    # ⚠️ 判活三条件：说 alive + **PID 真在进程表** + 心跳不超 120 秒。
    #    只看时间戳会让「已经死了但心跳文件没更新」的工人永远显示在线。
    said = bool(w.get("alive"))
    real = _pid_alive(w.get("pid")) if said else False
    alive = said and real and (age is None or age <= 120)
    if said and not real:
        w["note"] = "工人已退出（PID %s 不在了）" % (w.get("pid") or "?")
    elif said and not alive:
        w["note"] = "心跳已停 %d 秒" % int(age or 0)

    st = {"queued": 0, "running": 0, "done": 0, "failed": 0}
    for j in jobs:
        s = j.get("state")
        if s == "排队中":
            st["queued"] += 1
        elif s == "处理中":
            st["running"] += 1
        elif s == "已完成":
            st["done"] += 1
        elif s == "失败":
            st["failed"] += 1

    # 当前这条的实时百分比：以队列记录为准（工人每 2 秒刷一次）
    cur = None
    for j in jobs:
        if j.get("state") == "处理中":
            cur = j
            break

    # ── 「第 K / N 条」总进度（2026-10-13 主人点名要的）──
    #     K = 已完成 + 失败 + 1（若正有一条在跑，那它就是这个序号）
    #     N = 总数（完成的 + 失败的 + 在跑的 + 排队的）
    #     口径说明：这是**队列口径**，不含被主人手工移走的条目。
    done = st["done"] + st["failed"]
    total_n = len(jobs)
    k = done + (1 if st["running"] else 0)
    if total_n and k > total_n:
        k = total_n
    overall = {
        "k": k, "n": total_n,
        "pct": round(100.0 * done / total_n, 1) if total_n else 0.0,
        "done": st["done"], "failed": st["failed"],
        "queued": st["queued"], "running": st["running"],
    }

    # 正在跑的那条 → 带日志尾巴；没有在跑的 → 带最后一条的尾巴（好复盘）
    logjob = cur or (jobs[-1] if jobs else None)
    logtail = _job_log_tail(logjob) if logjob else []
    # ── 页面「单独处理」直接起的那条（不走队列）──
    # 主人 2026-10-12 报「TTS 日志也没出来」。根因：那条走 `_run_bg`，
    # 它的日志只在 ST["job"]["log"] 里（进程级注册表，跨请求可见），
    # 而这里原来只读队列文件的 log_tail，于是页面永远空。
    # ST 存在 sys.modules 里（见文件头），所以这里读得到 —— 直接兜进来。
    if not logtail:
        try:
            cur_job = ST.get("job") or {}
            lines = list(cur_job.get("log") or [])
            if lines:
                logtail = lines[-60:]
                logjob = {"name": cur_job.get("label") or cur_job.get("kind") or "任务"}
        except Exception:
            pass

    return {"ok": True, "now": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "worker": {"alive": alive, "pid": w.get("pid", 0),
                       "beat": w.get("beat", ""), "age": age,
                       "note": w.get("note", "")},
            "cur": cur, "stat": st, "jobs": jobs[-200:],
            "overall": overall,
            "log_tail": logtail,
            "log_job": (logjob or {}).get("name", "") if logjob else "",
            "total": len(jobs)}


def _mon_add(paths, model="", no_stt=False, no_vlm=False, outbase=""):
    """入队 —— 只调子进程，网页这边不写队列文件（单一写者原则）。

    2026-10-13：paths 现在也可以是**文件夹**（主人要「读这种子文件夹加视频的目录」），
    展开由 `单独处理台.py` 的 `_expand()` 做 —— 网页这层不复制那段逻辑，
    只把 outbase 原样传下去（统一输出目录）。
    """
    if isinstance(paths, str):
        paths = [paths]
    paths = [p for p in (paths or []) if str(p).strip()]
    if not paths:
        return {"ok": False, "error": "没有给路径"}
    py = PYENV if os.path.exists(PYENV) else sys.executable
    cmd = [py, MON_SCRIPT, "--add"] + [str(p) for p in paths]
    if (outbase or "").strip():
        cmd += ["--outbase", str(outbase).strip()]
    o = subprocess.run(cmd, cwd=HERE, capture_output=True, timeout=300,
                       creationflags=_no_window())
    txt = ((o.stdout or b"").decode("utf-8", "replace")
           + (o.stderr or b"").decode("utf-8", "replace"))
    q = _read_json(MON_QUEUE, {"jobs": []})
    return {"ok": True, "msg": txt.strip()[-2000:],
            "total": len(q.get("jobs") or [])}


def _mon_worker_start():
    """没工人就拉一个（常驻）。已有就什么都不做 —— 不能起两个，
    两个工人 = 两个视频同时跑 = 8GB 卡上两个模型抢显存 = 静默崩。"""
    # ★2026-12-23：psutil 进程内扫，不起 powershell
    n = 0
    try:
        import psutil as _psu
        for _p in _psu.process_iter(["pid", "name"]):
            try:
                if (_p.info.get("name") or "").lower() != "python.exe":
                    continue
                if "单独处理台.py" in " ".join(_p.cmdline()):
                    n += 1
            except Exception:
                continue
    except Exception:
        try:
            o = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                 "Where-Object { $_.CommandLine -like '*单独处理台.py*' }).Count"],
                capture_output=True, timeout=25, creationflags=_no_window())
            n = int((o.stdout or b"0").decode("utf-8", "replace").strip() or 0)
        except Exception:
            n = 0
    if n > 0:
        return {"ok": True, "already": True, "msg": "工人已经在跑（%d 个）" % n}
    py = PYENV if os.path.exists(PYENV) else sys.executable
    logf = open(os.path.join(HERE, "logs", "处理台工人.log"), "a",
                encoding="utf-8", errors="replace")
    subprocess.Popen([py, MON_SCRIPT, "--daemon"], cwd=HERE,
                     stdout=logf, stderr=subprocess.STDOUT,
                     creationflags=_no_window() | getattr(subprocess, "DETACHED_PROCESS", 0))
    return {"ok": True, "already": False, "msg": "已拉起工人"}


def _mon_act(action, jid=""):
    py = PYENV if os.path.exists(PYENV) else sys.executable
    if action == "clear":
        args = ["--clear"]
    elif action in ("cancel", "retry"):
        if not jid:
            return {"ok": False, "error": "没给任务号"}
        args = ["--" + action, jid]
    else:
        return {"ok": False, "error": "不认这个动作：%s" % action}
    o = subprocess.run([py, MON_SCRIPT] + args, cwd=HERE, capture_output=True,
                       timeout=60, creationflags=_no_window())
    try:
        return json.loads((o.stdout or b"{}").decode("utf-8", "replace"))
    except Exception:
        return {"ok": False, "error": ((o.stdout or b"") + (o.stderr or b"")).decode(
            "utf-8", "replace")[:300]}


def _mon_pick_files(folder=""):
    """给「浏览」用：列一个目录下的视频，省得手打长路径。"""
    d = (folder or "").strip().strip('"')
    if not d or not os.path.isdir(d):
        return {"ok": False, "error": "目录不存在：%s" % d, "files": []}
    exts = (".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".m4v", ".webm",
            ".mp3", ".wav", ".m4a", ".aac", ".flac")
    files = []
    try:
        for fn in sorted(os.listdir(d)):
            p = os.path.join(d, fn)
            if os.path.isfile(p) and fn.lower().endswith(exts):
                files.append({"name": fn, "path": p,
                              "mb": round(os.path.getsize(p) / 1048576.0, 1)})
    except Exception as ex:
        return {"ok": False, "error": str(ex), "files": []}
    return {"ok": True, "dir": d, "files": files}


# ══════════ STT 全量重跑 · 进度台（2026-10-28 并入 9123）══════════
# 主人原话：「把 9401 融合到这个 9123 的系统里面来，不要单独做一个端口了」。
# 做法：不代理 9401，直接把 `_stt进度台.py` 当模块用（build_state / suspend / resume），
#      页面也从它那里取，只把页面里的 API 路径改写成 9123 自己的命名空间。
# 为什么不用代理：代理要多一跳，而且页面里的相对路径 `/api/state` 会落到 9123 根上，
#      与拆书服务器自己的路由撞车 —— 改写成 `/api/douyin/stt/*` 才是干净的。
def _stt_prog_mod():
    """按 mtime 重载 _stt进度台.py（拆书服务器每个请求 exec_module 一次本模块，
    所以这里也照同样的规矩走：源码变了就重载，否则复用 sys.modules 里那份）。"""
    name = "dy_stt_progress"
    m = sys.modules.get(name)
    _p = os.path.join(HERE, "_stt进度台.py")
    try:
        _mt = os.path.getmtime(_p)
    except OSError:
        _mt = 0
    if m is not None and getattr(m, "_mtime", None) == _mt:
        return m
    try:
        import importlib.util as _iu
        _spec = _iu.spec_from_file_location(name, _p)
        m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(m)
        m._mtime = _mt
        sys.modules[name] = m
        return m
    except Exception:
        return None


def _one_stt_mod():
    """单视频 STT 引擎（按 mtime 重载，与 _stt_prog_mod 同一套规矩）。"""
    name = "dy_one_stt"
    m = sys.modules.get(name)
    _p = os.path.join(HERE, "单视频STT.py")
    try:
        _mt = os.path.getmtime(_p)
    except OSError:
        _mt = 0
    if m is not None and getattr(m, "_mtime", None) == _mt:
        return m
    try:
        import importlib.util as _iu
        _spec = _iu.spec_from_file_location(name, _p)
        m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(m)
        m._mtime = _mt
        sys.modules[name] = m
        return m
    except Exception:
        return None


def _one_stt_card():
    try:
        import importlib.util as _iu
        _p = os.path.join(HERE, "_one_stt_card.py")
        _spec = _iu.spec_from_file_location("dy_one_stt_card", _p)
        m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(m)
        return m.CARD
    except Exception as _ex:
        return ("<div style='color:#f85149;padding:12px'>单视频 STT 卡片加载失败：%s</div>"
                % str(_ex))


def _stt_state_merged():
    """★2026-11-06 修「两套状态互相矛盾」：`/stt/state` 与 `/stt/status` 现在返回同一份数据。

    旧病：/state 只问进度台（真实占卡的 Qwen3-ASR-1.7B 进程树），
          /status 只认 9977 的 faster-whisper（端口早已无监听）→
          一边报「在跑 448/1777」、一边报「service.alive=false / 本来就没在跑」。
          19301 与 9150 各取一边，主人看到的就是「两边的开关都控制不了」。

    权威源固定为 _stt进度台.build_state()；老 status 的 gpu / 日志 / 待补 /
    noaudio 作为附加字段并入，不再单独对外报「服务在不在」。
    进度台页面要的键（pid/alive/paused/done/total/recent/phase…）全部原样保留，
    控制台要的键（service/task/gpu/log_file/log_tail/pending…）也全部保留，
    所以两个路由可以安全地共用这一份，不必再各自算一遍。
    """
    m = _stt_prog_mod()
    if m is None:
        base = {"ok": False, "error": "进度台模块加载失败", "alive": False, "pid": 0}
    else:
        try:
            base = dict(m.build_state())
        except Exception as ex:
            base = {"ok": False, "error": str(ex)[:200], "alive": False, "pid": 0}

    extra = _stt_ctl_status_cached()
    sv = dict(extra.get("service") or {})
    real_alive = bool(base.get("alive"))
    real_pid = int(base.get("pid") or 0)
    # 9977 只作兼容标记，不许再冒充「STT 服务是否在跑」
    sv["legacy_9977_alive"] = bool(sv.get("alive"))
    sv["alive"] = bool(real_alive or sv.get("alive"))
    sv["pid"] = real_pid or sv.get("pid") or 0
    sv["engine"] = ("Qwen3-ASR-1.7B" if real_alive
                    else ("faster-whisper(9977, 兼容)" if sv["legacy_9977_alive"] else ""))
    sv["source"] = "进度台" if real_alive else ("9977-whisper" if sv["legacy_9977_alive"] else "")

    ctl_task = extra.get("task") or {}
    out = dict(base)
    out.update({
        "ok": bool(base.get("ok", True)),
        "service": sv,
        "task": ctl_task,                       # 老控制台任务状态，留作对照，不覆盖进度台字段
        "ctl_task": ctl_task,
        "gpu": extra.get("gpu"),
        "log_file": extra.get("log_file") or base.get("log") or "",
        "log_tail": extra.get("log_tail") or [],
        "noaudio_count": extra.get("noaudio_count", 0),
        "pending": extra.get("pending", 0),
        "at": extra.get("at") or base.get("now_full") or "",
        "stale_sec": extra.get("stale_sec"),
        "state_source": "merged",
    })
    return out


def _stt_page():
    """进度台页面 → 把它的 /api/* 改写成 9123 的命名空间。
    ⚠️ 页面里暂停/继续是 `'/api/'+a` 拼出来的，不单独改写这条就只改对一半。"""
    m = _stt_prog_mod()
    if m is None:
        return ("<!doctype html><meta charset=utf-8><h1>进度台模块读取失败</h1>"
                "<p>重建车间\\_stt进度台.py 读不出来，看服务日志。</p>")
    html = m.PAGE
    html = html.replace("'/api/state'", "'/api/douyin/stt/state'")
    html = html.replace("'/api/'+a", "'/api/douyin/stt/'+a")
    # ★2026-11-11 主人指令：「让 STT 可以走、指定某一个视频来做」——
    #   上面那块是「全量重跑进度台」（Qwen 全库，被手动总闸停着），跟博主批量下载
    #   这条链无关。这里并一块「单视频指挥卡片」，指定路径/任务号即转、进度可见。
    #   两块并存、互不干扰；卡片用绝对路径 API，不受上面字符串替换影响。
    return html + _one_stt_card()


def _autorun_mod():
    """自动续转守护模块（按 mtime 重载，单例线程挂 sys.modules 跨重载复用）。"""
    name = "dy_autorun"
    m = sys.modules.get(name)
    _p = os.path.join(HERE, "自动续转.py")
    try:
        _mt = os.path.getmtime(_p)
    except OSError:
        _mt = 0
    if m is not None and getattr(m, "_mtime", None) == _mt:
        return m
    try:
        import importlib.util as _iu
        _spec = _iu.spec_from_file_location(name, _p)
        m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(m)
        m._mtime = _mt
        sys.modules[name] = m
        return m
    except Exception:
        return None


def _ensure_autorun():
    """惰性自启动：任何一次 GET/POST 都确认守护线程在线。

    ★ 2026-11-11 主人硬指令「要让它可以自动化处理、不能每次我操作」。
      守护线程跑在 9123 常驻 pythonw 进程内（与单视频 STT inproc 同规矩），
      独立 spawn 的子进程会被执行环境回收。这里一进来就 ensure，
      路由按 mtime 热重载 → 新代码下一次请求即起，**不用重启 9123**。
      全程 try 包裹：守护出问题绝不拖垮页面路由。
    """
    try:
        m = _autorun_mod()
        if m:
            m.ensure_start()
    except Exception:
        pass


def _j_bytes(obj):
    return _j(obj).encode("utf-8")


def routes_get(path, query):
    q = parse_qs(query or "")
    _ensure_autorun()

    if path == "/favicon.ico":
        return (204, b"", "image/x-icon")

    # ── 自动续转状态（页面状态行读它，看得见「它在自动干活」）──────────
    if path == "/api/douyin/auto/state":
        m = _autorun_mod()
        return (200, _j_bytes(m.state() if m else
                              {"ok": False, "error": "自动续转模块加载失败"}),
                "application/json; charset=utf-8")

    # ══════════ 版本入口（2026-10-24 统一） ══════════
    #
    # 主人原话：「进 9123 只能看到老版本界面，新版本看不见；老版本可以先放一边，
    # 慢慢弃用，还是用新版本那个影片管理类的。」
    #
    # 定下的地址表（改之前先把依赖查清楚了，不是拍脑袋）：
    #   /                  → 302 → /douyin/v2   进端口直接看到新版媒体库
    #   /douyin/v2  /v2    → V2 媒体库海报墙（★ 新版主入口）
    #   /douyin            → V1 采集工位（老版，保留）
    #   /douyin/v21        → 302 → /douyin/v2   老地址兼容，旧书签照用
    #   /douyin/vlm        → 视频理解监视页（独立）
    #
    # ⚠️ 为什么 /douyin 不直接改成 V2：V2 页里那 9 个「采集工具」入口
    #    全部是 /douyin?tab=xxx 深链（原型.html:1009/1013），V1 面板自己也靠
    #    location.search 里的 tab 切页签（抖音面板.html:2633）。把 /douyin
    #    换成 V2，这 10 处入口会一起失效 —— 所以只把「根路径」指向新版，
    #    V1 的地址原样不动。
    if path in ("/v2", "/v2/", "/douyin/v2", "/douyin/v2/"):
        try:
            body = open(os.path.join(HERE, "原型", "原型.html"), "rb").read()
        except Exception as ex:
            body = ("媒体库页面读取失败: %s" % ex).encode("utf-8")
        return (200, body, "text/html; charset=utf-8")

    # 老地址 /douyin/v21 → 302 到新地址（旧书签、旧文档里的链接照用）
    # 2026-10-25 口径反转：v21 原本跳 /douyin/v2，现跟根路径一起改跳 /douyin
    # （主人明确 /douyin 是新版主界面，v2 降为旧版）。
    if path in ("/v21", "/v21/", "/douyin/v21", "/douyin/v21/"):
        return (302, b"", "text/plain; charset=utf-8",
                {"Location": "/douyin"})

    # ── STT 全量重跑 · 进度台（2026-10-28 并入，替代独立 9401 端口）──
    if path in ("/stt", "/stt/", "/douyin/stt", "/douyin/stt/"):
        return (200, _stt_page().encode("utf-8"), "text/html; charset=utf-8")

    # ★2026-11-06：/state 与 /status 统一走合并状态 —— 两个 URL 都保留（老调用方不用改），
    #   但内容一致，不再出现「一边说在跑、一边说本来就没在跑」。
    if path in ("/api/douyin/stt/state", "/api/douyin/stt/status"):
        return (200, _j(_stt_state_merged()).encode("utf-8"),
                "application/json; charset=utf-8")

    # 单视频 STT 状态（与全量重跑进度台分开，别把两条链的状态混在一起）
    if path == "/api/douyin/one_stt/state":
        m = _one_stt_mod()
        r = m.state() if m else {"ok": False, "error": "单视频 STT 模块加载失败"}
        return (200, _j(r).encode("utf-8"),
                "application/json; charset=utf-8")

    # ★2026-11-11：字幕批量导出「真下载」——浏览器点链接直接存文件。
    # 主人原话：「导出的功能也是假的，没东西生成」——旧版只开资源管理器、
    # 不产生下载，改成这里发字节 + Content-Disposition: attachment。
    if path == "/api/douyin/blog/get_export":
        p = unquote((q.get("p") or [""])[0])
        out_root = os.path.abspath(_read_ini_path())
        allow_root = os.path.dirname(out_root) or out_root
        ap = os.path.abspath(p or "")
        if not p or not (ap.lower().startswith(out_root.lower() + os.sep)
                         or ap.lower().startswith(allow_root.lower() + os.sep)):
            return (404, b"forbidden", "text/plain; charset=utf-8")
        if not os.path.isfile(ap) or not ap.lower().endswith((".txt", ".zip", ".srt")):
            return (404, b"not found", "text/plain; charset=utf-8")
        is_zip = ap.lower().endswith(".zip")
        ct = "application/zip" if is_zip else "text/plain; charset=utf-8"
        ext = "zip" if is_zip else "txt"
        return (200, open(ap, "rb").read(), ct,
                {"Content-Disposition":
                 "attachment; filename=douyin_srt_export." + ext})

    if path == "/api/douyin/img":
        # 给海报墙显示图文的图片 / 封面图。只允许读产物目录下（防目录穿越）。
        p = unquote((q.get("p") or [""])[0])
        if not p:
            return (404, b"no path", "text/plain; charset=utf-8")
        rp = os.path.abspath(p)
        root = os.path.abspath(_read_ini_path())
        if not rp.startswith(root):
            return (403, b"forbidden", "text/plain; charset=utf-8")
        if not os.path.isfile(rp):
            return (404, b"not found", "text/plain; charset=utf-8")
        ext = os.path.splitext(rp)[1].lower()
        ct = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
              ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "application/octet-stream")
        try:
            return (200, open(rp, "rb").read(), ct)
        except Exception as ex:
            return (500, str(ex).encode("utf-8"), "text/plain; charset=utf-8")

    # ══════════ STT 控制台（2026-10-26）══════════
    # 主人原话：「整套 STT 要有一个控制台，能暂停、能启动，而不是说只能放在那，
    # 什么都处理不了。」——在此之前它确实只有一个「启动」按钮，服务崩了也没人知道。
    # ★2026-10-29：这条原来也认 /douyin/stt，和上面「全量重跑进度台」的路径完全相同，
    #   先匹配先返回 ⇒ 这个控制台页面永远打不开（死路由）。改到 /douyin/sttctl 独立开。
    if path in ("/douyin/sttctl", "/douyin/sttctl/", "/sttctl", "/sttctl/"):
        try:
            body = open(os.path.join(HERE, "STT控制台.html"), "rb").read()
        except Exception as ex:
            body = ("STT 控制台读取失败: %s" % ex).encode("utf-8")
        return (200, body, "text/html; charset=utf-8")

    if path in ("/douyin", "/douyin/"):
        try:
            body = open(PAGE, "rb").read()
        except Exception as ex:
            body = ("抖音面板读取失败: %s" % ex).encode("utf-8")
        return (200, body, "text/html; charset=utf-8")

    # 视频理解监视页（独立页，主人要"弹出一个新页面看进度"）
    if path in ("/douyin/vlm", "/douyin/vlm/"):
        try:
            body = open(os.path.join(HERE, "视频理解监视.html"), "rb").read()
        except Exception as ex:
            body = ("监视页读取失败: %s" % ex).encode("utf-8")
        return (200, body, "text/html; charset=utf-8")

    # 理解产物：就地读一个 json 出来看（"理解完出的是什么东西"）
    if path == "/api/douyin/vlm/artifact":
        # ⚠️ routes_get 开头已经 q = parse_qs(query)，所以这里要用 q 不是 query。
        #    原来写成 `query.get(...) if isinstance(query, dict)` —— query 永远是
        #    字符串，条件恒假 → p 恒为 None → 恒 403。2026-10-10 实测踩到。
        p = (q.get("p") or [""])[0]
        p = unquote(p or "")
        # 只允许读理解产物目录里的东西（防目录穿越）
        rp = os.path.abspath(p)
        if not rp.startswith(os.path.abspath(VK_VLM_DIR)):
            return (403, b"forbidden", "text/plain; charset=utf-8")
        try:
            with open(rp, "r", encoding="utf-8") as f:
                return (200, f.read().encode("utf-8"),
                        "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/overview":
        return (200, _j(_overview()).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 总进度（按时间窗 × 阶段细分）—— 2026-10-23 主人要求 ──
    # ?win=today|7d|30d|all&limit=N
    if path == "/api/douyin/progress":
        try:
            _w = (q.get("win") or ["all"])[0] or "all"
            _lim = int((q.get("limit") or ["60"])[0] or 60)
            _lim = max(1, min(_lim, 500))
            return (200, _j(_progress(_w, _lim)).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-800:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/queue":
        return (200, _j(_queue()).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 登录态：本地判断 ──
    if path == "/api/douyin/login/state":
        return (200, _j(_login_state()).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 登录态：真连抖音验证（慢，约 1~3 秒）──
    if path == "/api/douyin/login/check":
        try:
            r = _login_probe_run("page")
            r["state"] = _login_state()   # 探活后再取一次，state 里就能带上 verified
        except Exception as ex:
            r = {"ok": False, "error": str(ex)}
        return (200, _j(r).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 扫码窗口的实时状态（前端轮询它）──
    if path == "/api/douyin/login/scan/status":
        return (200, _j({"ok": True, "state": _login_scan_status()}).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 挂机下载（收藏夹 → 时间倒序 → 逐条下载 → 有字幕就进知识库）──
    # 与「挂机采集」的区别：那条走分享口令（raw_favorites），这条直接用
    # favorite_page_items.video_id 拼 https://www.douyin.com/video/<id> 喂下载器
    # —— 实测不需要先跑口令采集（2026-10-09）。台账与进度都是落盘 JSON，
    # 所以页面刷新、服务重启都不丢。
    if path == "/api/douyin/pipeline":
        # ⚠️ 返回契约：**必须 (200, body_bytes, ctype)**，body 要 bytes
        #    （拆书服务器 _send(code, body, ctype="text/html…")）—— _j() 只给字符串，
        #    直接 return 它会 500（TypeError: %d format …）。2026-10-09 实测踩到。
        # ⚠️ query 形状也不定：可能是原始查询串，也可能是 parse_qs 的 dict，两种都接。
        try:
            def _one(k, dflt):
                v = query.get(k) if isinstance(query, dict) else parse_qs(query or "").get(k)
                if isinstance(v, (list, tuple)):
                    v = v[0] if v else None
                return v or dflt
            body = _j(_dl_pipeline(_one("folder", "ai"), _one("limit", "300"),
                                   _one("q", "")))
        except Exception:
            import traceback
            body = _j({"ok": False, "error": "pipeline 内部异常",
                       "tb": traceback.format_exc()[-1500:]})
        return (200, body.encode("utf-8"), "application/json; charset=utf-8")
    # ── 收藏夹全量索引表（主人 2026-10-09 要的那张「一直存在」的表）──
    if path == "/api/douyin/favlist":
        try:
            def _one(k, dflt):
                v = query.get(k) if isinstance(query, dict) else parse_qs(query or "").get(k)
                if isinstance(v, (list, tuple)):
                    v = v[0] if v else None
                return v or dflt
            body = _j(_favlist(_one("folder", "all"), _one("limit", "1500"),
                               _one("q", ""),
                               hide_done=_one("hide_done", "") in ("1", "true", "yes")))
        except Exception:
            import traceback
            body = _j({"ok": False, "error": "favlist 内部异常",
                       "tb": traceback.format_exc()[-1500:]})
        return (200, body.encode("utf-8"), "application/json; charset=utf-8")

    # ── 重要度手工调整（2026-10-26）─────────────────────────────────
    # 主人原话：「主要的是靠手工，就是我说的那个鼠标移到界面上面，
    #            是向上打箭头还是向下打箭头」
    #
    # 语义：
    #   videos.manual_rank  INTEGER DEFAULT 0
    #   ↑ = +1  ｜  ↓ = -1  ｜ 可以累加（点三次 ↑ = +3）
    #   ★它是排序的第一优先级（见 流水线台账.py:query 的 ORDER BY）
    #   时间的加分只是「默认起点」，手工一调就压过时间
    #
    # 请求：POST /api/douyin/rank
    #   {"ids": ["<aid>", ...], "delta": 1}     ← 增量（↑/↓）
    #   {"ids": [...], "set": 0}                ← 直接设（归零/置顶）
    # 返回：{"ok": true, "changed": N, "items": [{id, rank}]}
    if path == "/api/douyin/rank":
        try:
            import json as _json
            raw = data.get("body") or b""
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            req = _json.loads(raw.decode("utf-8") or "{}")
        except Exception as ex:
            return (200, _j({"ok": False, "error": "请求体不是 JSON：%s" % ex})
                    .encode("utf-8"), "application/json; charset=utf-8")

        ids = [str(x) for x in (req.get("ids") or []) if str(x).strip()]
        if not ids:
            return (200, _j({"ok": False, "error": "没给 ids"}).encode("utf-8"),
                    "application/json; charset=utf-8")

        # 增量优先；没给 delta 才看 set
        has_delta = "delta" in req
        has_set = "set" in req
        if not has_delta and not has_set:
            return (200, _j({"ok": False, "error": "delta 和 set 都没给"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        try:
            delta = int(req.get("delta") or 0)
            setv = int(req.get("set") or 0)
        except Exception:
            return (200, _j({"ok": False, "error": "delta/set 不是整数"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        # 防止误操作把值推到离谱的范围
        delta = max(-9, min(9, delta))
        setv = max(-99, min(99, setv))

        try:
            L = _ledger_mod()
            c = L.connect()
            changed, out = 0, []
            with c:
                for aid in ids:
                    if has_delta:
                        c.execute(
                            "UPDATE videos SET manual_rank=COALESCE(manual_rank,0)+?,"
                            " updated_at=datetime('now','localtime') WHERE aweme_id=?",
                            (delta, aid))
                    else:
                        c.execute(
                            "UPDATE videos SET manual_rank=?,"
                            " updated_at=datetime('now','localtime') WHERE aweme_id=?",
                            (setv, aid))
                    if c.total_changes:
                        row = c.execute("SELECT manual_rank FROM videos WHERE aweme_id=?",
                                        (aid,)).fetchone()
                        if row is not None:
                            out.append({"id": aid, "rank": int(row[0] or 0)})
            # total_changes 是累计值，用它判断条数会失真 → 单独数一遍
            changed = len(out)
            c.close()
            body = _j({"ok": True, "changed": changed, "items": out,
                       "mode": "delta" if has_delta else "set",
                       "applied": delta if has_delta else setv,
                       "note": "manual_rank 是排序第一优先级；↑=+1 ↓=-1"})
        except Exception:
            import traceback
            body = _j({"ok": False, "error": "写 manual_rank 失败",
                       "tb": traceback.format_exc()[-1500:]})
        return (200, body.encode("utf-8"), "application/json; charset=utf-8")

    # ── 台账校正（磁盘 → 数据库）—— 修「状态对不上」的唯一入口 ──
    if path == "/api/douyin/ledger/scan":
        try:
            L = _ledger_mod()
            body = _j(L.rescan())
        except Exception:
            import traceback
            body = _j({"ok": False, "error": "台账校正失败",
                       "tb": traceback.format_exc()[-1500:]})
        return (200, body.encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/ledger/stats":
        try:
            L = _ledger_mod()
            L.init()
            body = _j({"ok": True, "db": L.DB_PATH, "counts": L.counts()})
        except Exception as ex:
            body = _j({"ok": False, "error": str(ex)})
        return (200, body.encode("utf-8"), "application/json; charset=utf-8")

    # ── 同步电脑里的资源：只读盘点 + 上次结果 ──
    # 与「同步收藏夹」（去抖音拉数据）和「刷新列表」（重读数据库）是三件不同的事：
    # 这一件只扫本机磁盘、切帧、理解产物、Obsidian 笔记，和台账对账。
    if path == "/api/douyin/resources/scan":
        try:
            return (200, _j(_recon_mod().scan()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception:
            import traceback
            return (200, _j({"ok": False, "error": "资源盘点失败",
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/resources/last":
        try:
            return (200, _j(_recon_mod().last_report()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 视频理解库：列表（从台账读，不另建库）──
    if path == "/api/douyin/vlm/list":
        try:
            return (200, _j(_vlm_lib((q.get("filter") or ["todo"])[0],
                                     (q.get("q") or [""])[0],
                                     (q.get("limit") or ["500"])[0],
                                     (q.get("folder") or ["all"])[0],
                                     (q.get("scope") or ["auto"])[0])
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception:
            import traceback
            return (200, _j({"ok": False, "error": "理解库读取失败", "items": [],
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 视频理解库：看一条的理解结果 ──
    if path == "/api/douyin/vlm/result":
        try:
            return (200, _j(_vlm_result((q.get("id") or [""])[0])).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 视频理解（VLM）—— 状态可见 + 手动触发 + 可自动化 ──
    if path == "/api/douyin/vlm/state":
        try:
            body = _j(_vlm_state())
        except Exception:
            import traceback
            body = _j({"ok": False, "error": "vlm/state 内部异常",
                       "tb": traceback.format_exc()[-1500:]})
        return (200, body.encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/vlm/log":
        # 同 artifact：用 q（parse_qs 的结果），别用 query（那是原始字符串）
        _n = (q.get("n") or ["200"])[0]
        _kd = (q.get("kind") or ["guard"])[0]
        try:
            _n = int(_n)
        except Exception:
            _n = 200
        return (200, _j(_vlm_log(_kd or "guard", _n)).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/vlm/scan":
        try:
            body = _j(_vk_scan())
        except Exception as ex:
            body = _j({"ok": False, "error": str(ex)})
        return (200, body.encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/dl/state":
        # 面板要能"人工核对"：全量 items（不截断）+ 各状态计数 + 当前正在下什么
        # + 收藏夹清单。**别再只回最近 30 条** —— 那样主人没法逐条核对。
        led = os.path.join(HERE, "数据", "挂机下载台账.json")
        res = os.path.join(HERE, "数据", "挂机下载结果.json")
        out = {"ok": True, "ledger": 0, "result": None, "counts": {},
               "folders": [], "cur": "", "running": False, "log": ""}
        try:
            if os.path.exists(led):
                with open(led, "r", encoding="utf-8") as f:
                    out["ledger"] = len(json.load(f))
        except Exception as ex:
            out["ledger_err"] = str(ex)
        try:
            if os.path.exists(res):
                with open(res, "r", encoding="utf-8") as f:
                    r = json.load(f)
                out["result"] = r                       # items 全量回给面板
                cnt = {}
                for it in (r.get("items") or []):
                    k = it.get("state") or "?"
                    cnt[k] = cnt.get(k, 0) + 1
                out["counts"] = cnt
        except Exception as ex:
            out["result_err"] = str(ex)
        # 当前正在下什么：统一走 _dl_log_view（内存 job + 流水/挂机两种磁盘日志）
        try:
            _v = _dl_log_view(300)
            out["log"] = _v.get("file") or ""
            out["running"] = bool(_v.get("running"))
            out["cur"] = _v.get("cur") or ""
            out["dl"] = _v
        except Exception as ex:
            out["log_err"] = str(ex)
        # 收藏夹清单（主人要按收藏夹看）
        try:
            import sqlite3
            db = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
            if os.path.exists(db):
                cx = sqlite3.connect(db)
                try:
                    rows = cx.execute(
                        "select folder_name, count(*), max(found_at) "
                        "from favorite_page_items group by 1 order by 2 desc").fetchall()
                except Exception:
                    rows = cx.execute(
                        "select folder_name, count(*) from favorite_page_items "
                        "group by 1 order by 2 desc").fetchall()
                    rows = [(a, b, "") for a, b in rows]
                cx.close()
                out["folders"] = [{"name": a or "(未分类)", "n": b,
                                   "last": (c or "")[:19]} for a, b, c in rows]
        except Exception as ex:
            out["folders_err"] = str(ex)
        return (200, _j(out).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/dl/log":
        # 下载实时日志 + 进度（2026-11-04）：红框面板要看到「第几条/共几条、
        # 这条下了多少、失败原因是什么」。数据是内存 job 或磁盘日志的真实内容。
        try:
            _n = int((q.get("tail") or ["400"])[0])
        except Exception:
            _n = 400
        _n = max(20, min(_n, 2000))
        return (200, _j(_dl_log_view(_n)).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/job":
        return (200, _j(_job_view()).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/kb":
        r = _kb_list((q.get("q") or [""])[0], (q.get("status") or [""])[0],
                     int((q.get("limit") or ["200"])[0]))
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/kb/stats":
        return (200, _j(_kb_stats()).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/kb/detail":
        r = _kb_detail((q.get("id") or ["0"])[0])
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/srt":
        r = _srt_peek((q.get("p") or [""])[0])
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

        # ★2026-10-26 统一日志中心：一个地方看全部日志（主服务/流水/自愈/脚本）
    if path == "/api/douyin/logs":
        return (200, _j(_logs_api(q)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ★2026-10-26 主人：「要不要在右上角加一个按钮，就用来重启系统的？」
    # 为什么需要它：改 抖音工位服务.py 必须重启才生效（路由文件是按 mtime 热重载的，
    #   原型.html 每次请求现读磁盘 —— 这两个不用重启，但服务本体改了必须重启）。
    # 之前只能手工杀进程 + 手点启动，这里做成一次点击。
    # 做法：先回响应 → 起一个脱离父进程的 launcher（它睡 2 秒等端口释放）→ 自杀。
    # ★CREATE_NO_WINDOW + DETACHED_PROCESS 不能同时用（会留孤儿 conhost），
    #   这里只用 CREATE_NO_WINDOW（0x08000000）。
    if path == "/api/douyin/restart":
        return (200, _j(_restart_service()).encode("utf-8"),
                "application/json; charset=utf-8")
    if path == "/api/douyin/outlist":
        """产物列表 —— 按**视频**为单位（不是按文件），带字幕、大小、可播放标记。
        面板的「下载」页每条链接展开后看它、「整理」页也用它。"""
        return (200, _j(_media_list(q)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 单个视频的详情（展开行用）：字幕预览 + 知识库条目 + 同内容副本 ──
    if path == "/api/douyin/media":
        return (200, _j(_media_detail((q.get("p") or [""])[0])).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 视频流（点标题直接在浏览器里播）──
    if path == "/api/douyin/play":
        return _serve_video((q.get("p") or [""])[0])

    # ── 封面图（★2026-11-02）──
    # 为什么不能直接用 /api/douyin/play：_serve_video 只返 2 元组，
    # 抖音工位服务.py:414 就按默认 "video/mp4" 发字节 —— 实测拾取官方封面后
    # 图片被打成 video/mp4，<img> 不认（同一份文件走 play 路由 status=200 但 type=video/mp4）。
    # 这里显式带 MIME，与 /api/douyin/img 一致。
    if path == "/api/douyin/cover":
        _cp = unquote((q.get("p") or [""])[0] or "")
        if not _cp:
            return (404, b"no path", "text/plain; charset=utf-8")
        _cr = os.path.abspath(_cp)
        _root = os.path.abspath(_read_ini_path())
        if not _cr.lower().startswith(_root.lower()):
            return (403, b"forbidden", "text/plain; charset=utf-8")
        if not os.path.isfile(_cr):
            return (404, b"not found", "text/plain; charset=utf-8")
        _ct = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
               ".webp": "image/webp", ".gif": "image/gif",
               ".heic": "image/heic"}.get(
            os.path.splitext(_cr)[1].lower(), "image/jpeg")
        try:
            return (200, open(_cr, "rb").read(), _ct)
        except Exception as ex:
            return (500, str(ex).encode("utf-8"), "text/plain; charset=utf-8")

    # ── 知识库检索（AI 与面板共用同一入口）──
    if path == "/api/douyin/kb/search":
        return (200, _j(_kb_search(
            (q.get("q") or [""])[0],
            int((q.get("n") or ["20"])[0]),
            (q.get("mode") or ["fuse"])[0],
            (q.get("folder") or [""])[0])).encode("utf-8"),
            "application/json; charset=utf-8")

    # ── 向量知识库体检 ──
    if path == "/api/douyin/kb/vec":
        return (200, _j(_kb_vec_stats()).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 挂机采集：收藏夹列表 / 时间范围预扫 ──
    if path == "/api/douyin/batch/fav":
        return (200, _j(_fav_state()).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/batch/folders":
        return (200, _j(_fav_folders()).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── V2.1 资产：排除清单 / 属性表 / Wiki 任务 ──
    if path == "/api/douyin/asset/excluded":
        try:
            _A = _asset_mod()
            return (200, _j({"ok": True, "items": _A.excluded_list(
                int((q.get("limit") or ["2000"])[0]))}).encode("utf-8"),
                "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/asset/all":
        try:
            _A = _asset_mod()
            return (200, _j({"ok": True, "items": _A.get_all()}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/wiki/tasks":
        try:
            _A = _asset_mod()
            st = (q.get("status") or [""])[0]
            return (200, _j({"ok": True, "items": _A.wiki_tasks(
                st if st != "" else None,
                int((q.get("limit") or ["200"])[0]))}).encode("utf-8"),
                "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/batch/scan":
        return (200, _j(_fav_scan(
            (q.get("folder") or [""])[0],
            int((q.get("days") or ["30"])[0]),
            int((q.get("limit") or ["50"])[0]))).encode("utf-8"),
            "application/json; charset=utf-8")

    # ── Tabbit 连接器体检 ──
    if path == "/api/douyin/tabbit":
        try:
            tb = _tb_mod()
            # 不带 port = 逐个候选端口探（9333 优先，且必须 UA 是 Tabbit）。
            # **永远回一个数字**，探不到时回 PREFERRED_PORT —— 前端不许出现「端口 null」。
            raw = (q.get("port") or [""])[0]
            port = int(raw) if raw else None
            return (200, _j(tb.state(port)).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "port": 9333, "error": str(ex)})
                    .encode("utf-8"), "application/json; charset=utf-8")

    # ── 顶栏「同步收藏夹」状态徽章 ──
    if path == "/api/douyin/favsync/state":
        try:
            import importlib.util as _ilu
            _sp = _ilu.spec_from_file_location(
                "favsync", os.path.join(HERE, "收藏夹同步.py"))
            _m = _ilu.module_from_spec(_sp)
            _sp.loader.exec_module(_m)
            return (200, _j({"ok": True, "state": _m.read_state()}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 同步日志（2026-11-04 主人口径）──────────────────────────────
    # 主人：「最右侧有个小的日志框，看都看不清，把这个日志框挪过来」。
    # 这里给两样东西：① 日志数据接口 ② 一个占满屏宽的独立大页面。
    # 数据源是 收藏夹同步.py 每次状态变化追加的那份文本日志 —— 不读内存、
    # 不靠浏览器输出，进程挂了也照样能看到最后一行。
    if path == "/api/douyin/favsync/log":
        try:
            import datetime as _dtl
            _day = (q.get("day") or [""])[0] or _dtl.datetime.now().strftime("%Y%m%d")
            try:
                _n = int((q.get("tail") or ["400"])[0] or 400)
            except Exception:
                _n = 400
            _n = max(20, min(_n, 2000))
            _ddir = os.path.join(HERE, "数据")
            _lp = os.path.join(_ddir, "同步日志-%s.log" % _day)
            _lines = []
            if os.path.exists(_lp):
                with open(_lp, "r", encoding="utf-8", errors="replace") as _f:
                    _lines = _f.read().splitlines()[-_n:]
            _files = []
            try:
                _files = sorted([x for x in os.listdir(_ddir)
                                 if x.startswith("同步日志-") and x.endswith(".log")],
                                reverse=True)[:7]
            except Exception:
                _files = []
            _st = {}
            try:
                import importlib.util as _ilu4
                _sp4 = _ilu4.spec_from_file_location(
                    "favsync_l", os.path.join(HERE, "收藏夹同步.py"))
                _m4 = _ilu4.module_from_spec(_sp4)
                _sp4.loader.exec_module(_m4)
                _st = _m4.read_state() or {}
            except Exception as _e4:
                _st = {"err": str(_e4)}
            return (200, _j({"ok": True, "day": _day, "file": os.path.basename(_lp),
                             "exists": os.path.exists(_lp), "lines": _lines,
                             "files": _files, "state": _st}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 同步日志大页面（独立 URL，可直接钉在浏览器里）──
    if path in ("/douyin/synclog", "/douyin/log"):
        _html = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>同步日志 · 抖音工位</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#0b0e13;color:#d8dee9;
  font:14px/1.55 "Cascadia Mono",Consolas,"Microsoft YaHei",monospace}
#hd{padding:10px 14px;background:#121823;border-bottom:1px solid #223;position:sticky;top:0;z-index:5}
#row1{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
#st{font-size:17px;font-weight:700}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:7px;vertical-align:middle}
#meta{color:#7f8c9f;font-size:12.5px}
#ctl{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:8px}
button,select{background:#1b2431;color:#cfd8e3;border:1px solid #2c3a4d;border-radius:6px;
  padding:5px 10px;font:inherit;font-size:12.5px;cursor:pointer}
button:hover{background:#233043}
button.on{background:#1f6feb;border-color:#1f6feb;color:#fff}
#log{margin:0;padding:12px 14px 40vh;white-space:pre-wrap;word-break:break-all;font-size:14px}
.l{none}
.err{color:#ff7b72}
.warn{color:#e3b341}
.ok{color:#56d364}
.dim{color:#6b7684}
#empty{color:#6b7684;padding:24px 14px}
</style></head><body>
<div id="hd">
  <div id="row1"><span id="st">载入中…</span><span id="meta"></span></div>
  <div id="ctl">
    <button id="bPause">⏸ 暂停刷新</button>
    <button id="bErr">只看异常</button>
    <button id="bBottom">↓ 到最新</button>
    <select id="selDay"></select>
    <span class="dim" id="tip">每 2 秒自动刷新 · 数据源：重建车间\\数据\\同步日志-*.log</span>
  </div>
</div>
<pre id="log"></pre>
<script>
var paused=false, errOnly=false, curDay="", timer=null;
function el(id){return document.getElementById(id);}
function paint(st){
  /* 接口回的是「状态对象本身」；旧写法又取了一层 st.state，
     于是 s 变成字符串 "done"，s.at 撞到 Array.prototype.at → 显示 function at()。
     这里两种形态都兜住。 */
  var s=(st && typeof st.state==="object" && st.state) ? st.state : (st || {});
  var k=s.state||"unknown";
  var color={running:"#e3b341",done:"#56d364",failed:"#ff7b72",partial:"#e3b341"}[k]||"#6b7684";
  el("st").innerHTML='<span class="dot" style="background:'+color+'"></span>'+
    ({running:"正在同步",done:"已完成",failed:"失败",partial:"部分完成"}[k]||k);
  var bits=[];
  if(s.note)bits.push(s.note);
  if(s.current)bits.push("当前："+s.current+(s.current_total?("（声明 "+s.current_total+" 条）"):""));
  if(s.folders_total)bits.push("夹 "+((s.folders_done||0))+"/"+s.folders_total);
  bits.push("items="+(s.items||0)+" dup="+(s.dup||0)+" added="+(s.added||0)+" fail="+(s.fail||0));
  if(s.started_at)bits.push("开始 "+s.started_at);
  if(s.at)bits.push("最后更新 "+s.at);
  if(s.err)bits.push("错误："+String(s.err).slice(0,180));
  el("meta").textContent=bits.join(" · ");
}
function cls(l){
  if(/\\| failed \\||拉不到|失败|异常|错误|Traceback/.test(l)) return "err";
  if(/\\| partial \\||警告|跳过|未连上/.test(l)) return "warn";
  if(/\\| done/.test(l)) return "ok";
  return "";
}
function draw(d){
  paint(d.state);
  var files=d.files||[];
  if(files.length){
    var sel=el("selDay"), have=sel.getAttribute("data-sig")||"";
    var sig=files.join(",");
    if(have!==sig){
      sel.innerHTML=files.map(function(f){
        var m=f.match(/(\\d{8})/); var v=m?m[1]:"";
        return '<option value="'+v+'">'+f.replace("同步日志-","").replace(".log","")+'</option>';
      }).join("");
      sel.setAttribute("data-sig",sig);
      sel.value=curDay||d.day;
    }
  }
  var box=el("log");
  var lines=(d.lines||[]);
  if(!lines.length){ box.innerHTML='<span id="empty">今天还没有日志。点页面上的「同步收藏夹」跑一次，这里就会出现每一步。</span>'; return; }
  if(!d.exists){ box.innerHTML='<span id="empty">这个日期没有日志文件。</span>'; return; }
  var html=lines.map(function(l){
    var c=cls(l); if(errOnly && c!=="err" && c!=="warn") return "";
    return '<span'+(c?' class="'+c+'"':'')+'>'+l.replace(/&/g,"&amp;").replace(/</g,"&lt;")+'</span>';
  }).join("\\n");
  var atBottom=(window.innerHeight+window.scrollY)>=(document.body.scrollHeight-80);
  box.innerHTML=html;
  if(atBottom) window.scrollTo(0,document.body.scrollHeight);
}
function load(){
  if(paused) return;
  var u="/api/douyin/favsync/log?tail=600"+(curDay?("&day="+curDay):"");
  fetch(u).then(function(r){return r.json();}).then(function(d){
    if(!d.ok){ el("meta").textContent="接口错误："+(d.error||""); return; }
    if(!curDay) curDay=d.day;
    draw(d);
  }).catch(function(e){ el("meta").textContent="拉取失败："+e; });
}
el("bPause").onclick=function(){ paused=!paused; this.textContent=paused?"▶ 继续刷新":"⏸ 暂停刷新"; this.className=paused?"on":""; };
el("bErr").onclick=function(){ errOnly=!errOnly; this.className=errOnly?"on":""; load(); };
el("bBottom").onclick=function(){ window.scrollTo(0,document.body.scrollHeight); };
el("selDay").onchange=function(){ curDay=this.value; load(); };
load(); timer=setInterval(load,2000);
</script></body></html>"""
        return (200, _html.encode("utf-8"), "text/html; charset=utf-8")

    # ── 收藏夹清单（给 B1「指定范围」选择器用；GET）──
    # 从已同步的库里取 DISTINCT，秒出。不现场跑 --list-folders ——
    # 那个要连浏览器 + 60 秒超时，页面加载时调必卡。
    # 从没同步过的新夹不在这里；用「全部收藏夹」能把它带进来。
    if path == "/api/douyin/favsync/folders":
        try:
            # ★ 路径不写死：用 收藏夹同步.py 里的 FAV_DB 常量。
            # 第一次写死成「重建车间\数据\收藏夹.db」→ 库根本不在那儿，接口回 ok=False。
            import importlib.util as _ilu3
            _sp3 = _ilu3.spec_from_file_location(
                "favsync_f", os.path.join(HERE, "收藏夹同步.py"))
            _m3 = _ilu3.module_from_spec(_sp3)
            _sp3.loader.exec_module(_m3)
            import sqlite3 as _sq
            _c = _sq.connect(_m3.FAV_DB, timeout=10)
            _rows = _c.execute(
                "SELECT folder_id, folder_name, COUNT(*) AS n "
                "FROM favorite_page_items "
                "WHERE folder_id IS NOT NULL AND folder_id != '' "
                "GROUP BY folder_id, folder_name ORDER BY n DESC").fetchall()
            _c.close()
            _out = [{"id": r[0], "name": r[1] or "(未命名)", "items": r[2]}
                    for r in _rows]
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex),
                             "folders": []}).encode("utf-8"),
                    "application/json; charset=utf-8")
        return (200, _j({"ok": True, "count": len(_out), "folders": _out,
                         "note": "来自已同步的库；没同步过的新夹请用「全部」"
                         }).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 一键流水：状态徽章（2026-10-20）──
    if path == "/api/douyin/logs":
        # 结构化日志查询（2026-10-24 阶段 A · 2026-10-25 P0 加来源与裸日志）。
        # ?kind=download&vid=<id>&level=error&days=2&limit=200&q=超时
        # ?source=douyin|taobao      按项目过滤（新增）
        # ?raw=1&raw_lines=120       改读裸日志 重建车间\logs\*.log 尾部（新增）
        def _p(k, d=""):
            v = q.get(k)
            return (v[0] if isinstance(v, list) and v else (v or d)) or d
        try:
            if str(_p("raw", "0")) in ("1", "true", "yes"):
                r = _tail_logs(pattern_prefix=str(_p("file", "")),
                               lines=int(_p("raw_lines", "120") or 120),
                               q=str(_p("q")))
                return (200, _j(r).encode("utf-8"),
                        "application/json; charset=utf-8")
            r = _events_query(
                kind=str(_p("kind")),
                level=str(_p("level")),
                vid=str(_p("vid")),
                q=str(_p("q")),
                since=str(_p("since")),
                until=str(_p("until")),
                days=int(_p("days", "2") or 2),
                limit=int(_p("limit", "200") or 200),
                source=str(_p("source")))
            return (200, _j(r).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 只读总览（2026-10-25 P0-C）──────────────────────────────
    if path == "/api/douyin/dashboard":
        try:
            return (200, _j(_dashboard()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 收藏对账（2026-10-25 V3 阶段2）──────────────────────────
    # 数据源：douyin_kb.sqlite 的两张新表（reconcile_snapshot / favorite_missing）
    # 由 _对账_落库.py 写入；本接口只读，不改任何数据。
    if path in ("/api/douyin/reconcile", "/api/douyin/missing") \
            or path.startswith("/api/douyin/reconcile/"):
        try:
            import sqlite3 as _sq3
            _kb = r'G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite'
            _c = _sq3.connect("file:" + _kb.replace("\\", "/") + "?mode=ro", uri=True)
            _c.row_factory = _sq3.Row
            try:
                if path == "/api/douyin/reconcile":
                    _at = _c.execute(
                        "SELECT MAX(at) FROM reconcile_snapshot").fetchone()[0]
                    if not _at:
                        return (200, _j({"ok": True, "at": None, "folders": [],
                                         "note": "还没有对账快照，先跑 _对账_落库.py"}
                                        ).encode("utf-8"),
                                "application/json; charset=utf-8")
                    _rows = [dict(r) for r in _c.execute(
                        "SELECT * FROM reconcile_snapshot WHERE at=? "
                        "ORDER BY gap_declared DESC", (_at,))]
                    _sum = {k: sum((r.get(k) or 0) for r in _rows) for k in
                            ("declared", "enumerable", "ledger", "gap_declared")}
                    return (200, _j({"ok": True, "at": _at, "total": _sum,
                                     "folders": _rows}).encode("utf-8"),
                            "application/json; charset=utf-8")

                if path.startswith("/api/douyin/reconcile/"):
                    _fid = path.rsplit("/", 1)[-1]
                    _rows = [dict(r) for r in _c.execute(
                        "SELECT * FROM reconcile_snapshot WHERE folder_id=? "
                        "ORDER BY at DESC", (_fid,))]
                    _miss = [dict(r) for r in _c.execute(
                        "SELECT video_id,folder_name,title,found_at,file_exists,reviewed "
                        "FROM favorite_missing "
                        "WHERE folder_name=(SELECT folder_name FROM reconcile_snapshot "
                        "WHERE folder_id=? ORDER BY at DESC LIMIT 1) "
                        "ORDER BY found_at DESC", (_fid,))]
                    return (200, _j({"ok": True, "folder_id": _fid,
                                     "history": _rows, "missing": _miss,
                                     "missing_count": len(_miss)}).encode("utf-8"),
                            "application/json; charset=utf-8")

                # /api/douyin/missing
                _rv = (q.get("reviewed") or [""])[0]
                _sql = ("SELECT video_id,folder_name,title,found_at,missing_since,"
                        "download_status,subtitle_status,file_exists,reviewed,note "
                        "FROM favorite_missing")
                _args = ()
                if _rv in ("0", "1"):
                    _sql += " WHERE reviewed=?"
                    _args = (int(_rv),)
                _sql += " ORDER BY file_exists DESC, found_at DESC"
                _rows = [dict(r) for r in _c.execute(_sql, _args)]
                _withfile = sum(1 for r in _rows if r.get("file_exists"))
                return (200, _j({"ok": True, "count": len(_rows),
                                 "with_local_file": _withfile,
                                 "items": _rows}).encode("utf-8"),
                        "application/json; charset=utf-8")
            finally:
                _c.close()
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── V3 任务台账（2026-10-25）────────────────────────────────
    # GET  /api/douyin/tasks[?status=&kind=&target=&source=&limit=&next=1]
    # GET  /api/douyin/tasks/<id>
    # POST /api/douyin/tasks/<id>/cancel
    # POST /api/douyin/tasks/<id>/retry
    if path.startswith("/api/douyin/tasks"):
        try:
            import importlib.util as _ilu
            _sp = _ilu.spec_from_file_location(
                "task_ledger", os.path.join(HERE, "任务台账.py"))
            _TL = _ilu.module_from_spec(_sp)
            _sp.loader.exec_module(_TL)
            _json_hdr = "application/json; charset=utf-8"

            if path.startswith("/api/douyin/tasks/"):
                _rest = path[len("/api/douyin/tasks/"):].strip("/")
                _parts = [x for x in _rest.split("/") if x]
                _tid = _parts[0] if _parts else ""
                _act = _parts[1] if len(_parts) > 1 else ""
                # POST 由服务层另一段路由处理；本层（只读）也认 ?act=，
                # 这样 GET 就能触发取消/重试，不必依赖 POST 白名单。
                if not _act and (q.get("act") or [""])[0]:
                    _act = (q.get("act") or [""])[0]
                if _act == "cancel":
                    _TL.update_task(_tid, status="cancelled", stage="已取消")
                    return (200, _j({"ok": True, "task_id": _tid,
                                     "status": "cancelled"}).encode("utf-8"), _json_hdr)
                if _act == "retry":
                    _t = _TL.get_task(_tid)
                    if not _t:
                        return (200, _j({"ok": False, "error": "没有这个任务"}).encode("utf-8"),
                                _json_hdr)
                    _new = _TL.new_task(
                        _t["kind"], target=_t["target"] or "",
                        source=_t["source"] or "", parent_id=_t["parent_id"] or "",
                        priority=_t["priority"], detail={"retry_of": _tid})
                    return (200, _j({"ok": True, "task_id": _new,
                                     "retry_of": _tid}).encode("utf-8"), _json_hdr)
                if _act:
                    return (200, _j({"ok": False, "error": "未知动作 %r" % _act}).encode("utf-8"),
                            _json_hdr)
                _t = _TL.get_task(_tid)
                if not _t:
                    return (200, _j({"ok": False, "error": "没有这个任务"}).encode("utf-8"),
                            _json_hdr)
                _tree = _TL.tree(_tid) or {}
                _t["children"] = _tree.get("children", [])
                return (200, _j({"ok": True, "task": _t}).encode("utf-8"), _json_hdr)

            if (q.get("next") or [""])[0] == "1":
                _nx = _TL.next_queued(
                    now_running=int((q.get("running") or ["0"])[0]),
                    max_running=int((q.get("max") or ["1"])[0]))
                return (200, _j({"ok": True, "next": _nx}).encode("utf-8"), _json_hdr)

            _rows = _TL.list_tasks(
                status=(q.get("status") or [""])[0],
                kind=(q.get("kind") or [""])[0],
                target=(q.get("target") or [""])[0],
                source=(q.get("source") or [""])[0],
                limit=int((q.get("limit") or ["100"])[0]))
            return (200, _j({"ok": True, "count": len(_rows),
                             "stats": _TL.stats(), "items": _rows}).encode("utf-8"), _json_hdr)
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/flow/state":
        FLOW_STATE = os.path.join(HERE, "数据", "批量流水状态.json")
        st = {}
        try:
            with open(FLOW_STATE, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            st = {"state": "never"}
        st["_ctl"] = _flow_ctl_read()     # 当前挂着的控制指令（'' / pause / cancel）
        # 2026-10-24：本接口直出原始状态文件（不经过 _flow_view 的白名单），
        # 而 V2 前端读的正是这里 —— 所以「已跑多久 / 第几条 / 单条上限」必须
        # 在这一层补算，否则前端永远拿到 null，实测那次单条卡死 12 分钟页面
        # 只显示「执行中」，用户看不出它在空等。
        st["elapsed"] = _flow_elapsed(st)
        st.setdefault("current", st.get("i") or 0)
        st.setdefault("item_timeout", 90)
        # 2026-10-25：状态文件是「上次运行的结果」，不是「现在在跑什么」。
        # 前端把 note（"部分完成：2 项待做，仍缺 1 项"）当当前状态显示，
        # 而那份文件是 10-24 17:35 的残留 → 页面上永远挂着一个过期的告警。
        # 这里补算年龄并给 stale 标记，让前端能区分「刚跑完」和「一天前的旧账」。
        # 只加字段，不动 note/state 原值，老前端行为不变。
        try:
            import time as _t2
            _at = str(st.get("at") or "")
            _dt = _t2.mktime(_t2.strptime(_at, "%Y-%m-%d %H:%M:%S"))
            _age = (_t2.time() - _dt) / 3600.0
        except Exception:
            _age = None
        st["age_hours"] = round(_age, 1) if _age is not None else None
        _is_running = (st.get("state") or "") in ("running", "paused")
        # 运行中不看年龄（可能真的跑了几小时）；已结束的超过 2 小时就算旧账
        st["stale"] = bool(_age is not None and _age > 2 and not _is_running)
        if st["stale"]:
            st["stale_note"] = ("这份状态是 %.0f 小时前的旧记录，不是当前任务；"
                                "note 里的「待做/仍缺」是当时那一次的结果" % _age)
        return (200, _j({"ok": True, "state": st}).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 逐字稿工作流：任务列表 / 单任务明细 ──
    if path == "/api/douyin/wf/list":
        try:
            wf = _wf_mod()
            return (200, _j({"ok": True, "jobs": wf.list_jobs()}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/wf/get":
        return (200, _j(_job_view_simple((q.get("id") or [""])[0])).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 单独处理：状态（视频理解/字幕，跟采集流水线无关）──
    if path == "/api/douyin/solo/state":
        try:
            return (200, _j(_solo_state()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1000:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 单独处理：打开产物文件夹（主人要「输出一个地址给我」）──
    if path == "/api/douyin/solo/open":
        fp = (q.get("path") or [""])[0]
        return (200, _j(_solo_open(fp)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 监控台：一次拿全（队列 + 工位 + 模型体检）──
    if path == "/api/douyin/mon/state":
        try:
            return (200, _j(_mon_state()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1000:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 监控台：模型体检单独也能拿（页面顶栏每 30 秒刷一次）──
    if path == "/api/douyin/mon/models":
        try:
            return (200, _j(_mon_stage()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 监控台：列目录里的视频（给「浏览」用）──
    if path == "/api/douyin/mon/list":
        return (200, _j(_mon_pick_files((q.get("dir") or [""])[0])).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 进度板（迅雷式）：一条视频一行，下载/转写/理解/入库 四格独立进度（2026-10-22）──
    if path == "/api/douyin/board/state":
        try:
            _n = int((q.get("limit") or ["40"])[0] or 40)
            return (200, _j(_board_mod().state(_n)).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1000:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 分享链接快速处理：任务列表 + 心跳（前端 2 秒轮一次，重开页面即恢复）──
    if path == "/api/douyin/quick/state":
        try:
            return (200, _j(_quick_mod().quick_state()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 博主主页批量（2026-10-22）：批次列表 + 每批在快速处理里的真实进度 ──
    if path == "/api/douyin/blog/state":
        try:
            return (200, _j(_blog_mod().state()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/blog/detail":
        try:
            return (200, _j(_blog_mod().detail((q.get("bid") or [""])[0])).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    return None


def routes_post(path, query, body, ctype):
    try:
        data = json.loads(body.decode("utf-8")) if body else {}
    except Exception:
        data = {}
    _ensure_autorun()

    # ── 自动续转：手动跑一轮 / 改配置 / 重置某条达上限的重试计数 ──────
    if path in ("/api/douyin/auto/tick", "/api/douyin/auto/config",
                "/api/douyin/auto/reset"):
        m = _autorun_mod()
        if m is None:
            return (200, _j({"ok": False, "error": "自动续转模块加载失败"}
                            ).encode("utf-8"), "application/json; charset=utf-8")
        try:
            if path.endswith("/tick"):
                r = m.tick(force=bool(data.get("force")))
            elif path.endswith("/config"):
                r = {"ok": True, "config": m.save_config(data)}
            else:
                r = m.reset_one(str(data.get("id") or ""))
        except Exception as ex:
            r = {"ok": False, "error": str(ex)}
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # ── 单视频 STT：指定路径 / 任务号 / 一键补齐缺字幕（2026-11-11 主人指令）──
    # 与 /douyin/stt 页里「全量重跑暂停/继续」那条链完全分开：这块不碰总闸、
    # 不占显卡、不依赖 9977，专门解决「视频下好了字幕没出」。
    if path == "/api/douyin/one_stt/kick":
        # 下载 worker / ensure_three 只入队，靠这一下让 9123 常驻进程内
        # 起转写线程（幂等；已在跑就原样返回）
        m = _one_stt_mod()
        r = (m.start_inproc() if m else
             {"ok": False, "error": "单视频 STT 模块加载失败"})
        return (200, _j(r).encode("utf-8"),
                "application/json; charset=utf-8")
    if path in ("/api/douyin/one_stt/run", "/api/douyin/one_stt/missing"):
        m = _one_stt_mod()
        if m is None:
            return (200, _j({"ok": False, "error": "单视频 STT 模块加载失败"}
                            ).encode("utf-8"), "application/json; charset=utf-8")
        try:
            if path.endswith("/missing"):
                items = m.missing_from_quick()
            else:
                items = m.resolve(video=str(data.get("video") or ""),
                                  task=str(data.get("task") or ""))
            # ★2026-11-11：转写线程必须跑在 9123 常驻服务进程内；
            #   独立 spawn 的子进程会被执行环境在工具调用结束时整棵回收。
            r = m.enqueue_inproc(items)
            if not r.get("ok") and not items:
                r["error"] = ("没找到这条：视频路径不存在，或任务号下没有可转的 mp4"
                              if not path.endswith("/missing")
                              else "当前没有「有视频、没字幕」的任务")
        except Exception as ex:
            r = {"ok": False, "error": str(ex)}
        return (200, _j(r).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── STT 全量重跑：暂停 / 继续（2026-10-28 并入，替代 9401 端口）──
    # 宿主原话：「这个声音解读的这个功能一直保持常驻，到时候要一直看着状态」
    # ⇒ 必须能在面板里就地冻结/恢复，而不是去黑窗口里杀进程。
    if path in ("/api/douyin/stt/pause", "/api/douyin/stt/resume",
                "/api/douyin/stt/stop"):
        m = _stt_prog_mod()
        if m is None:
            return (200, _j({"ok": False, "msg": "进度台模块加载失败"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        # ★2026-10-29 修复：旧代码直接调 m.suspend(pid)/m.resume(pid) ——
        #   pid 文件里记的是启动器壳（.venv\Scripts\python.exe），只冻壳不冻子进程，
        #   真正跑模型的子进程照跑 ⇒ 主人「按了暂停没用」。
        #   现在统一走 m.do_action：整棵进程树 + 暂停标志 + 停止让显卡，一套逻辑两个入口。
        _act = path.rsplit("/", 1)[-1]
        try:
            _r = m.do_action(_act)
        except Exception as _ex:
            _r = {"ok": False, "msg": "动作失败: %s" % _ex}
        return (200, _j(_r).encode("utf-8"), "application/json; charset=utf-8")

    # ══════════ V2.1 媒体资产管理（2026-10-24）══════════
    # 这一段全部是**真动作**：写旁挂库 / 真删文件 / 真产生 Wiki 任务。
    # 前端不许再用 alert 冒充这里的任何一条。
    _A = None
    try:
        _A = _asset_mod()
    except Exception as _ex:
        return (200, _j({"ok": False, "error": "媒体资产模块加载失败: %s" % _ex}
                        ).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/asset/set":
        aid = str(data.get("aweme_id") or "").strip()
        if not aid:
            return (200, _j({"ok": False, "error": "缺 aweme_id"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        kw = {}
        unset = data.get("unset") or []
        for k in ("priority", "sort_order", "hidden", "cover_path",
                  "cover_source", "cover_status"):
            if k in data:
                kw[k] = data[k]
        if unset:
            try:
                _A.ensure()
                cc = _A.conn()
                for k in unset:
                    if k in _A.UPSERT_FIELDS:
                        cc.execute("UPDATE media_extra SET %s=NULL WHERE aweme_id=?" % k,
                                   (aid,))
                cc.commit()
                cc.close()
            except Exception as _ex:
                return (200, _j({"ok": False, "error": str(_ex)}).encode("utf-8"),
                        "application/json; charset=utf-8")
        r = _A.upsert(aid, **kw) if kw else _A.get(aid)
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/asset/access":
        r = _A.bump_access(str(data.get("aweme_id") or "").strip())
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/asset/order":
        r = _A.set_order(data.get("items") or [])
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/asset/exclude":
        r = _A.exclude(str(data.get("aweme_id") or "").strip(),
                       data.get("title") or "", data.get("reason") or "",
                       data.get("origin") or "user_delete")
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/asset/unexclude":
        r = _A.unexclude(str(data.get("aweme_id") or "").strip())
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/vlm/manual":
        # V2.1：「加入理解待办」的真接口 —— 原来是前端假按钮（只改 state，刷新即丢）。
        # 手动加入的绕过 5 秒有效语音规则与自己的目录范围（任务书第六节允许手动加入）。
        _act = str(data.get("action") or "add").strip()
        _ids = data.get("ids") or []
        if _act == "remove":
            r = _A.manual_remove(_ids)
        elif _act == "list":
            r = {"ok": True, "ids": sorted(_A.manual_ids())}
        else:
            r = _A.manual_add(_ids, data.get("note") or "手动加入")
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # ── 转移文件夹：把作品改到另一个收藏夹（videos + favorite_page_items + media_folder）──
    if path == "/api/douyin/fav/move":
        try:
            r = _fav_move(data.get("ids") or [], data.get("to") or {})
        except Exception as ex:
            r = {"ok": False, "error": str(ex)}
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/asset/batch":
        action = str(data.get("action") or "").strip()
        ids = data.get("ids") or []
        if not action:
            return (200, _j({"ok": False, "error": "缺 action"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        r = _asset_apply(ids, action, data.get("folder"),
                         dry=bool(data.get("dry")))
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/asset/cover":
        aid = str(data.get("aweme_id") or "").strip()
        if not aid:
            return (200, _j({"ok": False, "error": "缺 aweme_id"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        r = _cover_fetch(aid, force=bool(data.get("force")))
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/wiki/push":
        aid = str(data.get("aweme_id") or "").strip()
        r = _A.wiki_push(aid, data.get("title") or "",
                         data.get("srt_path") or "", data.get("vlm_path") or "",
                         data.get("reason") or "手动提交")
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/wiki/retry":
        r = _A.wiki_update(int(data.get("id") or 0), status=0, bump_retry=True)
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/wiki/scan":
        # 扫「已理解但还没进 Wiki 任务表」的作品，批量补任务（幂等）
        r = _wiki_scan()
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/wiki/sync":
        # 把待处理任务真推给 9150（端到端那一步）
        r = _wiki_sync(int(data.get("limit") or 50))
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # ── 队列：粘贴链接 ──
    if path == "/api/douyin/queue/add":
        lines = _split_links(data.get("text", ""))
        if not lines:
            return (200, _j({"ok": False, "error": "没找到链接"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        d = _ensure_links_store()
        # V3 优先级：0=手动单条 / 10=指定少量 / 30=指定收藏夹 / 50=批量 / 90=维护
        try:
            _prio = int(data.get("priority"))
        except (TypeError, ValueError):
            _prio = 50
        _src = str(data.get("source") or "manual_link")
        # 去重键：优先用条目里存的 key（新格式），老条目退回现算
        have = set()
        for i in d["items"]:
            have.add(i.get("key") or link_key(i.get("url") or ""))
        added, skipped, dups = 0, 0, []
        for ln in lines:
            k = link_key(ln)
            if k in have:
                skipped += 1
                # 告诉前端：这条为什么没收（同一视频已在队列/已下载过）
                for i in d["items"]:
                    if (i.get("key") or link_key(i.get("url") or "")) == k:
                        dups.append({"title": i.get("title") or "",
                                     "state": i.get("state") or "",
                                     "added_at": i.get("added_at") or ""})
                        break
                continue
            d["items"].append({
                "url": ln, "key": k, "title": _guess_title(ln), "state": "wait",
                "added_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "video": None, "srt": None, "error": None, "no_speech": False,
                "priority": _prio, "source": _src,
            })
            have.add(k)
            added += 1
        _dump_json(LINKS_JSON, d)
        return (200, _j({"ok": True, "added": added, "priority": _prio,
                         "skipped": skipped, "dups": dups[:5]}).encode("utf-8"),
                "application/json; charset=utf-8")

    # POST/GET /api/douyin/queue/priority  {"key":"...","priority":0}
    # 单条改优先级；也支持 {"all_wait":true,"priority":0} 把全部 wait 项改档
    if path == "/api/douyin/queue/priority":
        d = _ensure_links_store()
        try:
            _p = int(data.get("priority"))
        except (TypeError, ValueError):
            return (200, _j({"ok": False, "error": "priority 必须是整数"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        _k = str(data.get("key") or "").strip()
        n = 0
        if data.get("all_wait"):
            for it in d["items"]:
                if it.get("state") == "wait":
                    it["priority"] = _p
                    n += 1
        elif _k:
            # key 可以是三种形态：条目里存的 key / url 原文 / 现算的 link_key
            for it in d["items"]:
                _u = it.get("url") or ""
                if (it.get("key") == _k) or (_u == _k) or (link_key(_u) == _k):
                    it["priority"] = _p
                    n += 1
                    break
        else:
            return (200, _j({"ok": False, "error": "要 key 或 all_wait"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        _dump_json(LINKS_JSON, d)
        return (200, _j({"ok": True, "changed": n, "priority": _p}).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/queue/clear":
        d = _ensure_links_store()
        keep = [i for i in d["items"] if i.get("state") == "running"]
        _dump_json(LINKS_JSON, {"v": 1, "items": keep})
        return (200, _j({"ok": True}).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 登录：导入 cookie（粘贴 Cookie Editor 导出的 JSON）──
    if path == "/api/douyin/login/import":
        raw = (data.get("text") or "").strip()
        if not raw:
            return (200, _j({"ok": False, "error": "没有内容"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("imp_ck", IMPORT_PY)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            items = m.parse_anything(raw)
            a = _auth_mod()
            n, missing = a.save_cookies(items, source="面板粘贴导入")
            chk = a.check_alive()
            return (200, _j({"ok": True, "count": n, "missing": missing,
                             "alive": chk}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 登录：弹扫码窗口（独立浏览器，不影响正在用的浏览器）──
    if path == "/api/douyin/login/scan":
        if not os.path.exists(LOGIN_PY):
            return (200, _j({"ok": False, "error": "找不到 douyin_login.py"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        # 先清掉旧状态，免得读到上一次的结论
        try:
            if os.path.exists(LOGIN_STATUS):
                os.remove(LOGIN_STATUS)
        except Exception:
            pass
        try:
            # 故意不加 CREATE_NO_WINDOW —— 这里就是要让主人看见窗口
            subprocess.Popen([PYENV, LOGIN_PY], cwd=DOUYIN_DIR,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

        # 不能 Popen 成功就说 ok —— 等状态文件出现（最多 25 秒），
        # 真失败了（缺 chromium / 找不到浏览器）要如实报出来。
        for _ in range(50):
            time.sleep(0.5)
            st = _login_scan_status()
            if st.get("state") in ("running", "done", "failed",
                                   "timeout", "saved_unverified"):
                if st["state"] == "failed":
                    return (200, _j({"ok": False, "error": st.get("note", "启动失败"),
                                     "state": st}).encode("utf-8"),
                            "application/json; charset=utf-8")
                return (200, _j({"ok": True, "state": st,
                                 "note": "扫码窗口已弹出，用手机抖音扫一下；"
                                         "扫完窗口会自己关掉，然后点「检查登录态」确认"}).encode("utf-8"),
                        "application/json; charset=utf-8")
        return (200, _j({"ok": False,
                         "error": "25 秒内没等到窗口起来，可能浏览器启动很慢或失败了；"
                                  "去 D:\\SimonApp\\douyin-downloader 手动跑 douyin_login.py 看报错"}).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 登录：把 cookie 同步进 config.ini（下游管道读这里）──
    if path == "/api/douyin/login/sync":
        try:
            a = _auth_mod()
            a.sync_to_ini()
            return (200, _j({"ok": True,
                             "note": "已同步进 config.ini"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 下载：跑流水线 ──
    if path == "/api/douyin/download":
        mode = data.get("mode", "queue")
        only = data.get("url") or ""
        d = _ensure_links_store()
        targets = []
        if only:
            targets = [only]
        elif mode == "all":
            targets = [i["url"] for i in d["items"] if i.get("state") in ("wait", "failed")]
        else:
            targets = [i["url"] for i in d["items"] if i.get("state") == "wait"][:1]
        if not targets:
            return (200, _j({"ok": False, "error": "队列里没有待下载的链接"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        for i in d["items"]:
            if i["url"] in targets:
                i["state"] = "running"
        _dump_json(LINKS_JSON, d)

        # 写一个只含目标链接的清单，交给一个小的驱动脚本逐条跑
        drv = os.path.join(HERE, "抖音下载驱动.py")
        todo = os.path.join(DOUYIN_DIR, "_面板待下载.json")
        _dump_json(todo, {"urls": targets})
        cmd = [PYENV, drv, todo]
        r = _run_bg("download", "下载 %d 条" % len(targets), cmd,
                    total=len(targets),
                    env={"DOUYIN_OUT": _read_ini_path()})
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # ── 下载：只转字幕（补 STT） ──
    if path == "/api/douyin/stt_retry":
        drv = os.path.join(HERE, "抖音下载驱动.py")
        _raw = data.get("paths") or []
        if isinstance(_raw, str):        # 别让「字符串被逐字符迭代」变成静默 0 命中
            _raw = [_raw]
        paths = [str(p) for p in _raw if p]
        if paths:
            # 只补选中的这几条（2026-10-19）—— 以前无参数时扫整个产物目录
            todo = os.path.join(DOUYIN_DIR, "_面板补字幕.json")
            _dump_json(todo, {"videos": paths})
            r = _run_bg("srt", "补字幕（选中 %d 条）" % len(paths),
                        [PYENV, drv, "--srt-list", todo], total=len(paths))
        else:
            cmd = [PYENV, drv, "--srt-only", _read_ini_path()]
            r = _run_bg("srt", "补字幕（无字幕的视频）", cmd)
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # ══════════════ STT 控制台（2026-10-26）══════════════
    # 为什么要有：在此之前 STT 只有「启动」一个按钮，服务一旦崩掉，
    # 正在跑的补字幕会静默把每一条都判成"无音轨"（实测 45 个好视频被误标），
    # 而用户没有任何入口看到"它现在在干什么、卡在第几条、能不能停"。
    # 注：GET 的 /stt/status 在 routes_get 里（这里只有写动作）。
    if path == "/api/douyin/stt/action":
        act = str(data.get("action") or "").strip()
        return (200, _j(_stt_ctl_action(act, data)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 启动 STT 服务 ──
    if path == "/api/douyin/stt_start":
        if _stt_alive():
            return (200, _j({"ok": True, "note": "STT 已经在跑"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        try:
            subprocess.Popen(["cmd", "/c", STT_LAUNCHER], cwd=DOUYIN_DIR,
                             creationflags=_no_window(),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")
        for _ in range(30):
            time.sleep(1)
            if _stt_alive():
                return (200, _j({"ok": True, "note": "STT 已就绪"}).encode("utf-8"),
                        "application/json; charset=utf-8")
        return (200, _j({"ok": False, "error": "等了 30 秒 STT 还没起来，看 logs"}).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 知识库转换：豆包分析 ──
    if path == "/api/douyin/analyze":
        script = os.path.join(DOUYIN_DIR, "doubao_batch_collect.py")
        cmd = [PYENV, script, "--links", LINKS_JSON]
        if data.get("max"):
            cmd += ["--max", str(int(data["max"]))]
        cmd += ["--delay", str(int(data.get("delay", 10)))]
        r = _run_bg("analyze", "豆包分析（知识库转换）", cmd,
                    env={"PYTHONIOENCODING": "utf-8"})
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # ── 台账：校正（磁盘 → 数据库）──
    if path == "/api/douyin/ledger/scan":
        try:
            folder = str(data.get("folder") or "").strip() or None
            return (200, _j(_ledger_rescan(folder)).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 同步电脑里的资源：只读盘点（前端走 POST，与 GET 同一条实现）──
    if path == "/api/douyin/resources/scan":
        try:
            return (200, _j(_recon_mod().scan()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception:
            import traceback
            return (200, _j({"ok": False, "error": "资源盘点失败",
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 同步电脑里的资源：确认同步（先备份数据库，再只按有证据的方向改）──
    if path == "/api/douyin/resources/apply":
        try:
            return (200, _j(_recon_mod().apply()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception:
            import traceback
            return (200, _j({"ok": False, "error": "确认同步失败",
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 台账：手动改一个阶段状态（主人手工标记「这条我已下过」）──
    if path == "/api/douyin/ledger/set":
        try:
            L = _ledger_mod()
            r = L.set_status(str(data.get("video_id") or ""),
                             str(data.get("stage") or ""),
                             int(data.get("status") or 0),
                             data.get("path") or None,
                             data.get("note") or None)
            return (200, _j(r).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 视频理解：释放显存（主人："运行完了要可以释放，别一直占着显卡"）──
    if path == "/api/douyin/vlm/release":
        try:
            return (200, _j(_vlm_release(str(data.get("model") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 视频理解：手动触发（状态可见 + 可自动化）──
    if path == "/api/douyin/vlm/start":
        try:
            return (200, _j(_vlm_start(str(data.get("folder") or "ai"),
                                       data.get("limit") or 5,
                                       str(data.get("model") or ""),
                                       str(data.get("video_id") or ""),
                                       str(data.get("backend") or ""),
                                       ids=[str(x) for x in ((data.get("ids") if isinstance(data.get("ids"), list) else ([data["ids"]] if data.get("ids") else [])))],
                                       force=bool(data.get("force"))
                                       )
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 单独处理：状态（视频理解/字幕，跟采集流水线无关）──
    if path == "/api/douyin/solo/state":
        try:
            return (200, _j(_solo_state()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1000:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 单独处理：打开产物文件夹（主人要「输出一个地址给我」）──
    if path == "/api/douyin/solo/open":
        fp = (q.get("path") or [""])[0]
        return (200, _j(_solo_open(fp)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 单独处理：给一个视频路径，线性跑字幕 + 画面理解 ──
    if path == "/api/douyin/solo/start":
        try:
            return (200, _j(_solo_start(str(data.get("video") or ""),
                                        bool(data.get("no_stt")),
                                        bool(data.get("no_vlm")),
                                        str(data.get("model") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 监控台：入队 / 起工人 / 取消 / 重跑 / 清空 ──
    if path == "/api/douyin/mon/add":
        try:
            vs = data.get("videos")
            if not isinstance(vs, list):
                vs = [data.get("video") or ""]
            return (200, _j(_mon_add(vs, str(data.get("model") or ""),
                                     bool(data.get("no_stt")),
                                     bool(data.get("no_vlm")),
                                     str(data.get("outbase") or ""))).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1000:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/mon/worker":
        try:
            return (200, _j(_mon_worker_start()).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/mon/act":
        return (200, _j(_mon_act(str(data.get("action") or ""),
                                 str(data.get("id") or ""))).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 单独处理：给一个视频路径，线性跑字幕 + 画面理解 ──
    if path == "/api/douyin/solo/start":
        try:
            return (200, _j(_solo_start(str(data.get("video") or ""),
                                        bool(data.get("no_stt")),
                                        bool(data.get("no_vlm")),
                                        str(data.get("model") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 任务控制 ──
    if path == "/api/douyin/job/stop":
        # 带 slot 只停那一条链路（dl / srt / vlm / kb），不带则全停
        _sl = (data.get("slot") or (q.get("slot") or [""])[0] or "")
        return (200, _j(_stop_job(_sl)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 知识库：把现有字幕批量灌进 Obsidian + 向量库 ──
    if path == "/api/douyin/kb/build":
        return (200, _j(_kb_build(data)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 一键流水 (2026-10-20)：选中 ids × 勾选步骤，按序连跑 ──
    # 步骤：download 下载视频 / srt 生成转写 / kb 知识入库 / vlm 视频理解。
    # 幂等：每步开工前先重扫台账（磁盘是证据），已做过的跳过、只补缺的；
    # 跳过数与原因如实进去（不许悄悄做错对象）。
    # 不占 ST["job"] 单工位 —— 三个后台步骤用自己的 Popen 顺序等待，
    # 与面板上的手工下载/补字幕作业互不挤占；但同一时刻只允许一条流水。
    # ── 博主主页批量（2026-10-22 主人指令）：
    #    贴主页地址 → 抓最近 N 条（含置顶）→ 勾选 → 整段交给快速处理那条链路。
    #    本组只负责"抓清单/勾选/转手"，下载与字幕全部沿用 quick（同一执行体）。──
    if path == "/api/douyin/blog/preview":
        try:
            return (200, _j(_blog_mod().preview(str(data.get("link") or ""),
                                                int(data.get("limit") or 30))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/blog/pick":
        try:
            all_on = data.get("all")
            return (200, _j(_blog_mod().pick(str(data.get("bid") or ""),
                                             str(data.get("aid") or ""),
                                             1 if data.get("on", 1) else 0,
                                             None if all_on is None else int(all_on))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/blog/reorder":
        try:
            return (200, _j(_blog_mod().reorder(str(data.get("bid") or ""),
                                                data.get("aids") or [])
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/blog/start":
        try:
            j = ST.get("job")
            if j and not j.get("done") and str(j.get("kind") or "") in (
                    "dl", "download", "srt"):
                return (200, _j({"ok": False,
                                 "error": "下载/转写工位正被「%s」占用 —— 等它跑完再开"
                                          % (j.get("label") or j.get("kind") or "?")}
                                ).encode("utf-8"),
                        "application/json; charset=utf-8")
            return (200, _j(_blog_mod().start(str(data.get("bid") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/blog/drop":
        try:
            return (200, _j(_blog_mod().drop(str(data.get("bid") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ★2026-11-11 主人指令：每个标签记住主页地址 → 刷新能重抓新片并下载；
    #   状态条里的失败/半成品能清掉。两个动作都在 博主批量.py 里。
    if path == "/api/douyin/blog/refresh":
        try:
            return (200, _j(_blog_mod().refresh(str(data.get("bid") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/blog/clear_status":
        try:
            return (200, _j(_blog_mod().clear_status(
                                str(data.get("bid") or ""),
                                str(data.get("mode") or "failed"))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 分享链接快速处理（2026-10-20 主人指令）：
    #    粘贴口令 → 点一次 → 每条链接独立任务：下载+字幕，实时进度、可重试。
    #    与一键流水互斥（这里挡下载/转写工位占用；quick_start 内部再查一键流水）──
    if path == "/api/douyin/quick/start":
        try:
            j = ST.get("job")
            if j and not j.get("done") and str(j.get("kind") or "") in (
                    "dl", "download", "srt"):
                return (200, _j({"ok": False,
                                 "error": "下载/转写工位正被「%s」占用 —— 等它跑完再开快速通道"
                                          % (j.get("label") or j.get("kind") or "?")
                                 }).encode("utf-8"),
                        "application/json; charset=utf-8")
            return (200, _j(_quick_mod().quick_start(str(data.get("text") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1200:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/quick/retry":
        try:
            return (200, _j(_quick_mod().quick_retry(str(data.get("id") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ★2026-11-11 主人指令：勾选未开始/失败/缺字幕的条目 → 重新下载 + 自动 STT。
    if path == "/api/douyin/blog/process_selected":
        try:
            raw = data.get("aids") or []
            if isinstance(raw, str):
                raw = [raw]
            return (200, _j(_blog_mod().process_selected(
                                str(data.get("bid") or ""),
                                [str(a) for a in raw])
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-800:]}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ★2026-11-11 主人指令：多选已整理出来的字幕，统一导出成文件。
    #   只收产物目录内真实存在的 .srt/.txt；合成一份合并 txt（带标题分隔）
    #   + 一份 zip（保留每条原文件名）。不删原文件、不动任何状态。
    if path == "/api/douyin/blog/export_srt":
        try:
            raw = data.get("paths") or []
            if isinstance(raw, str):
                raw = [raw]
            # 允许根 = 产物根（9123）**及其父目录 J:\抖音视频**：
            #   _旧STT\_孤儿字幕\ 这类已整理字幕在产物根的兄弟目录，
            #   只认 9123 会把它们静默漏掉（实测 4 条只出 3 条）。
            #   仍严格限制在这块本机产物盘内、且必须是真实存在的 .srt/.txt。
            out_root = os.path.abspath(_read_ini_path())
            allow_root = os.path.dirname(out_root) or out_root
            seen, rows = set(), []
            for p in raw:
                ap = os.path.abspath(str(p or ""))
                if not (ap.lower().startswith(out_root.lower() + os.sep)
                        or ap.lower().startswith(allow_root.lower() + os.sep)):
                    continue
                if not os.path.isfile(ap) or os.path.getsize(ap) < 1:
                    continue
                if not ap.lower().endswith((".srt", ".txt")):
                    continue
                if ap.lower() in seen:
                    continue
                seen.add(ap.lower())
                rows.append(ap)
            if not rows:
                return (200, _j({"ok": False,
                                 "error": "没有可导出的字幕（勾的条目里没有真实存在的 srt 文件）"}
                                ).encode("utf-8"),
                        "application/json; charset=utf-8")
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            os.makedirs(out_root, exist_ok=True)
            merged = ["# 抖音字幕批量导出",
                      "生成时间: %s ｜ 共 %d 条" % (
                          datetime.now().strftime("%Y-%m-%d %H:%M:%S"), len(rows)), ""]
            zp = os.path.join(out_root, "字幕批量导出-%s.zip" % ts)
            import zipfile
            with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
                for i, ap in enumerate(rows, 1):
                    name = os.path.splitext(os.path.basename(ap))[0]
                    try:
                        with open(ap, "r", encoding="utf-8", errors="replace") as f:
                            txt = f.read()
                    except Exception as ex:
                        txt = "[读取失败: %s]" % ex
                    merged.append("## %03d %s" % (i, name))
                    merged.append("源文件: %s" % ap)
                    merged.append("")
                    merged.append(txt.strip())
                    merged.append("")
                    merged.append("---")
                    merged.append("")
                    # zip 内用「序号_原名」，重名也不覆盖
                    z.writestr("%03d_%s" % (i, os.path.basename(ap)), txt)
            mp = os.path.join(out_root, "字幕批量导出-%s.txt" % ts)
            with open(mp, "w", encoding="utf-8") as f:
                f.write("\n".join(merged))
            return (200, _j({"ok": True, "count": len(rows),
                             "merged": mp, "zip": zp}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/quick/open":
        try:
            return (200, _j(_quick_mod().quick_open(str(data.get("id") or ""),
                                                    str(data.get("what") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 2026-10-20 主令：归档（影片/零散知识）与删除（带文件清单确认）──
    if path == "/api/douyin/quick/archive":
        try:
            return (200, _j(_quick_mod().quick_archive(str(data.get("id") or ""),
                                                       str(data.get("target") or ""))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    if path == "/api/douyin/quick/delete":
        try:
            return (200, _j(_quick_mod().quick_delete(str(data.get("id") or ""),
                                                      bool(data.get("execute")))
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 一键流水：暂停 / 取消 / 恢复（2026-10-24 阶段 A 收尾）──────────────
    # ⚠️ 这三个必须在 routes_post 里（第一版误写进 routes_get，POST 上去 404）。
    # 语义（改之前先看清）：
    #   pause  → 写 pause 指令；后台在**下一个步骤边界**停下，state=paused。
    #            正在下载/转写的那一步**跑完才停**，不杀进程（杀=EPIPE）。
    #   cancel → 同上，但 state=cancelled；已成功落盘的 mp4 / srt / 理解稿
    #            **一律保留**，不回滚不删。
    #   resume → 清指令，把 paused 时留下的 ids + 未执行步骤交回前端，
    #            前端立刻再调一次 flow/start。幂等由 _worker 的 act(x)
    #            保证：做完的步骤自动 todo=0，不会重下。
    if path in ("/api/douyin/flow/pause", "/api/douyin/flow/cancel"):
        _cmd = "pause" if path.endswith("/pause") else "cancel"
        _why = str(data.get("reason") or "")
        if not _flow_ctl_set(_cmd, _why or ("用户点了"
                                            + ("暂停" if _cmd == "pause" else "取消"))):
            return (200, _j({"ok": False, "error": "写控制文件失败"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        _st = {}
        try:
            with open(os.path.join(HERE, "数据", "批量流水状态.json"),
                      encoding="utf-8") as f:
                _st = json.load(f) or {}
        except Exception:
            pass
        _running = (_st.get("state") == "running")
        _panel_lb("flow." + _cmd + ".req", "用户请求%s" % ("暂停" if _cmd == "pause" else "取消"),
            level="warn", was=str(_st.get("state") or ""), note=_why)
        return (200, _j({
            "ok": True, "cmd": _cmd, "was_running": _running,
            "note": (("已请求%s：当前步骤跑完就停，不会中断正在写的文件"
                      % ("暂停" if _cmd == "pause" else "取消"))
                     if _running else
                     "当前没有在跑的流水，指令已记录；下次开跑会自动清除"),
        }).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/flow/resume":
        _st = {}
        try:
            with open(os.path.join(HERE, "数据", "批量流水状态.json"),
                      encoding="utf-8") as f:
                _st = json.load(f) or {}
        except Exception:
            _st = {}
        if _st.get("state") not in ("paused", "cancelled", "failed", "blocked"):
            return (200, _j({"ok": False,
                             "error": "当前状态是 %s，没有可恢复的批"
                                      % (_st.get("state") or "never")}
                            ).encode("utf-8"), "application/json; charset=utf-8")
        _ids = [str(x) for x in (_st.get("ids_list") or []) if str(x)]
        if not _ids:
            return (200, _j({"ok": False,
                             "error": "原始选中条目没留下，无法恢复（请重新选一次）"}
                            ).encode("utf-8"), "application/json; charset=utf-8")
        _steps = [s for s in (_st.get("pending_steps") or _st.get("steps") or [])
                  if s in ("download", "srt", "kb", "vlm")]
        if not _steps:
            return (200, _j({"ok": False, "error": "没有待执行步骤"}
                            ).encode("utf-8"), "application/json; charset=utf-8")
        _flow_ctl_set("", "resume")          # 不清指令 → 开跑立刻又会被停下
        _panel_lb("flow.resume", "恢复批：%d 条 / %d 步（已完成的步骤会自动跳过）"
            % (len(_ids), len(_steps)), level="info",
            ids=len(_ids), steps=",".join(_steps))
        return (200, _j({"ok": True, "ids": _ids, "steps": _steps,
                         "note": "已清控制指令；请立刻再调 flow/start"
                        }).encode("utf-8"), "application/json; charset=utf-8")

    if path == "/api/douyin/flow/start":
        FLOW_STATE = os.path.join(HERE, "数据", "批量流水状态.json")

        def _nowiso():
            return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            cur = {}
            try:
                with open(FLOW_STATE, encoding="utf-8") as f:
                    cur = json.load(f)
            except Exception:
                cur = {}
            if cur.get("state") == "running":
                # 残影判定（2026-10-22）：上一次 WinError 32 中断后会留下
                # state=running 但 total/pid/done/step 全空的残影，白白挡住
                # 后续 3 小时（用户表现为"点了没反应，也不报错"）。
                _live = bool(cur.get("total") or cur.get("pid")
                             or cur.get("done") or cur.get("step"))
                _age = 9e9
                try:
                    _age = time.time() - datetime.strptime(
                        (cur.get("at") or "")[:19],
                        "%Y-%m-%d %H:%M:%S").timestamp()
                except Exception:
                    pass
                if _live and _age < 900:
                    return (200, _j({"ok": False,
                                     "error": "已有一条一键流水在跑（%s 起）—— 等它跑完再点"
                                              % (cur.get("started_at") or "?")
                                     }).encode("utf-8"),
                            "application/json; charset=utf-8")
                # 否则按残影处理：不挡路，往下走直接覆盖
            # 快速处理互斥（2026-10-20）：分享链接快速通道在跑就不开一键流水
            try:
                with open(os.path.join(HERE, "数据", "快速处理任务.json"),
                          encoding="utf-8") as f:
                    _qk = json.load(f)
            except Exception:
                _qk = {}
            if _qk.get("running") and (time.time() - (_qk.get("heartbeat") or 0)) < 120:
                return (200, _j({"ok": False,
                                 "error": "分享链接快速通道正在跑 —— 等它完成再开一键流水"
                                 }).encode("utf-8"),
                        "application/json; charset=utf-8")
            ids = [str(x) for x in (data.get("ids") or []) if str(x)]
            steps = [s for s in ("download", "srt", "kb", "vlm")
                     if s in (data.get("steps") or [])]
            # 下载画质（2026-10-23）：'max' = 最高可用（默认，历史行为不变）；
            # 1080 / 720 = 目标档，达标即取最小达标档，平台没有该档则退回最高可用
            # 并在每条结果里如实记实际分辨率（由 douyin_cli_pipeline 回报）。
            quality = _norm_quality(data.get("quality"))
            if not ids or not steps:
                return (200, _j({"ok": False,
                                 "error": "缺选中条目或没勾任何步骤"
                                 }).encode("utf-8"),
                        "application/json; charset=utf-8")

            def _fw(**kw):
                with _FLOW_LOCK:
                    st = {}
                    try:
                        with open(FLOW_STATE, encoding="utf-8") as f:
                            st = json.load(f)
                    except Exception:
                        st = {}
                    st.update(kw)
                    st["at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    _atomic_json(FLOW_STATE, st, indent=1)

            # ── 环境预检（2026-10-24 阶段 A）──────────────────────────
            #  2026-10-23 那次 345 条全败就是从这里漏出去的：CDP 握手超时
            #  但没人预先问，每条等 8 秒，46 分钟白烧。现在答不上来就不开跑。
            pf = _preflight(steps)
            if not pf["ok"]:
                _reasons = "；".join(b["reason"] for b in pf["blocked"])
                _fw(state="blocked", step_label="", current_step="",
                    note="环境预检不通过，已拒绝开跑（0 条未启动）：" + _reasons,
                    blocked=pf["blocked"], preflight=pf["checks"],
                    started_at=_nowiso(), finished_at=_nowiso(), results=[])
                _panel_lb("flow.blocked", "预检拦下：%s" % _reasons, level="warn")
                return (200, _j({"ok": False,
                                 "error": "环境预检不通过，已拒绝开跑（0 条未启动）：" + _reasons,
                                 "blocked": pf["blocked"],
                                 "checks": pf["checks"]}).encode("utf-8"),
                        "application/json; charset=utf-8")
            _fw(state="running", preflight=pf["checks"], blocked=[],
                route=pf.get("route") or "")
            # 开跑前清掉上一次遗留的暂停/取消指令（2026-10-24）。
            # 不清的话：上次点了暂停 → 下次一点开始就立刻又停，表现为"点了没反应"。
            _flow_ctl_set("", "开跑前清除旧指令")

            def _rows_for(idset):
                fl = _favlist("all", 8000, "")
                if not fl.get("ok"):
                    raise RuntimeError("读台账失败：%s" % fl.get("error"))
                return [x for x in (fl.get("items") or [])
                        if x.get("video_id") in idset]

            def _popen_wait(cmd, tag="proc", extra_env=None):
                """跑子进程并把输出**直接落日志文件**，不走管道。

                2026-10-22 实测事故（一次真实的数据丢失）：原来用
                `stdout=PIPE` + `readline()` 收进度，只要**读端先没了**
                （前端断开 / HTTP 超时 / 读循环出异常），子进程下一次
                `print` 就吃到 `WinError 10053`（或 BrokenPipe），
                **整个下载进程在中途消失** —— 留下来的证据是：
                  · 结果 json 停在 `target 871 / done 1`
                  · 台账只剩 数据\\挂机下载台账.json.tmp（os.replace 没走到）
                  · 面板从此永远显示「卡在第 1 条」
                改成写文件后：子进程只面对文件句柄，谁断开都伤不到它；
                面板仍从文件尾部读进度，显示效果一模一样。
                """
                logdir = os.path.join(HERE, "logs")
                os.makedirs(logdir, exist_ok=True)
                lf = os.path.join(logdir, "流水-%s-%s.log" % (
                    tag, datetime.now().strftime("%Y%m%d")))
                with open(lf, "a", encoding="utf-8", errors="replace") as fh:
                    fh.write("\n===== %s 开始 %s =====\n" % (
                        datetime.now().strftime("%H:%M:%S"),
                        " ".join(os.path.basename(x) if i == 0 else x
                                 for i, x in enumerate(cmd))))
                    fh.flush()
                    p = subprocess.Popen(
                        cmd, cwd=DOUYIN_DIR,
                        stdout=fh, stderr=subprocess.STDOUT,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0),
                        env=dict(os.environ, PYTHONIOENCODING="utf-8",
                                 **(extra_env or {})))
                pos = os.path.getsize(lf)
                last = time.time()
                _ctl_noted = ""
                while p.poll() is None:
                    time.sleep(1.0)
                    # 任务控制（2026-10-24 收尾）：这里**只记意图，绝不 p.terminate()**。
                    # 2026-10-23 18:00:52 实测过教训：杀掉正在跑的 Playwright
                    # 子进程，它下一次写管道就抛 EPIPE 把整个 node driver 带走。
                    # 安全边界 = 让当前步骤自然结束，控制指令在步骤边界生效。
                    _c = _flow_ctl_read()
                    if _c and _c != _ctl_noted:
                        _ctl_noted = _c
                        try:
                            with open(lf, "a", encoding="utf-8") as cf:
                                cf.write("── [任务控制] 收到「%s」：等当前步骤（%s）"
                                         "自然结束后生效；不终止正在写文件的进程 ──\n"
                                         % (("暂停" if _c == "pause" else "取消"), tag))
                        except Exception:
                            pass
                        _fw(state="running",
                            note="已请求%s：等当前步骤（%s）跑完再生效"
                                 % ("暂停" if _c == "pause" else "取消", tag))
                    try:
                        size = os.path.getsize(lf)
                        if size > pos:
                            last = time.time()
                            with open(lf, "r", encoding="utf-8",
                                      errors="replace") as rf:
                                rf.seek(pos)
                                chunk = rf.read()
                            pos = size
                            lines = [x for x in chunk.splitlines() if x.strip()]
                            if lines:
                                _fw(state="running",
                                    note="[%s] %s" % (tag, lines[-1][-150:]))
                    except Exception:
                        pass
                    # 卡死兜底：一条视频卡住时子进程还活着但不再产出，
                    # 原来的写法会一直等下去（整批永不结束）。超时就杀，
                    # 让这一条按失败落账、后面的照跑。
                    if _guard_idle(p, last):
                        try:
                            with open(lf, "a", encoding="utf-8") as gf:
                                gf.write("── [看门狗] %s 已 %d 分钟无新输出，"
                                         "判定卡死，终止子进程 ──\n"
                                         % (tag, int(IDLE_LIMIT / 60)))
                        except Exception:
                            pass
                        try:
                            p.wait(timeout=10)
                        except Exception:
                            pass
                        return -9
                return p.returncode

            STEP_LBL = {"download": "下载视频", "srt": "生成转写",
                        "kb": "知识入库", "vlm": "视频理解"}
            STAGE_HAS = {"download": "mp4", "srt": "srt", "kb": "kb", "vlm": "vd"}

            def _exempt_map():
                """免做判据（纯音乐/舞蹈/图文）：{aid: (skip_srt, skip_vlm, why)}。

                2026-10-22 主人要求：没声音的视频别再花时间转写与理解，
                直接当"已经做了"；图文类的文字就是内容，不做理解。
                真值由 重建车间\\免做判据.py 单点判定，本文件只消费。
                """
                try:
                    if HERE not in sys.path:
                        sys.path.insert(0, HERE)
                    import 免做判据 as _K
                    return _K.exempt_map()
                except Exception:
                    return {}

            def _worker():
                results = []
                try:
                    _fw(state="running", ids=len(ids), steps=steps,
                        ids_list=ids,          # 恢复要用原始条目，必须留下
                        total_steps=len(steps), step_idx=0, step_label="",
                        note="", started_at=_nowiso(), finished_at="")
                    for i, step in enumerate(steps):
                        # ── 任务控制闸门（2026-10-24 收尾）──────────────────
                        # 位置很关键：在【领取新步骤之前】判断，所以 paused/cancelled
                        # 一定发生在步骤边界上 —— 绝不在文件写到一半时切走。
                        _cmd = _flow_ctl_read()
                        if _cmd == "pause":
                            _fw(state="paused", step_label="",
                                pending_steps=steps[i:], step_idx=i,
                                note=("已暂停：当前步骤已结束，剩余 %d 步未开始"
                                      "（%s）" % (len(steps) - i,
                                                  "、".join(STEP_LBL.get(s, s)
                                                            for s in steps[i:]))),
                                results=results)
                            _panel_lb("flow.paused", "用户暂停，剩余 %d 步" % (len(steps) - i),
                                level="warn", pending=",".join(steps[i:]))
                            return
                        if _cmd == "cancel":
                            _fw(state="cancelled", step_label="", step_idx=i,
                                note=("已取消：当前步骤已结束，剩下 %d 步未执行；"
                                      "已完成的下载/字幕/理解结果全部保留"
                                      % (len(steps) - i)),
                                results=results, finished_at=_nowiso())
                            _panel_lb("flow.cancelled", "用户取消，剩余 %d 步" % (len(steps) - i),
                                level="warn")
                            return
                        lbl = STEP_LBL.get(step, step)
                        _fw(state="running", step_idx=i, current_step=step,
                            step_label=lbl, note="正在核对哪些条目缺这一步…")
                        EX = _exempt_map()      # 免做条目：转写与理解都按已完成算

                        def _ex(x):
                            h = x.get("has") or {}
                            if not h.get("mp4"):
                                return (False, False, "")
                            return EX.get(str(x.get("video_id") or ""),
                                          (False, False, ""))

                        def _need_srt(x):
                            h = x.get("has") or {}
                            return bool(h.get("mp4")) and not h.get("srt") \
                                and not _ex(x)[0]

                        def _need_vlm(x):
                            h = x.get("has") or {}
                            return bool(h.get("mp4")) and not h.get("vd") \
                                and not _ex(x)[1]

                        actions = {
                            "download": lambda x: not (x.get("has") or {}).get("mp4"),
                            "srt": _need_srt,
                            "kb": lambda x: (x.get("has") or {}).get("mp4") and (x.get("has") or {}).get("srt") and not (x.get("has") or {}).get("kb"),
                            "vlm": _need_vlm,
                        }
                        ever = {"download": lambda x: False,
                                "srt": lambda x: not (x.get("has") or {}).get("mp4"),
                                "kb": lambda x: not (x.get("has") or {}).get("mp4") or not (x.get("has") or {}).get("srt"),
                                "vlm": lambda x: not (x.get("has") or {}).get("mp4")}
                        act = actions.get(step)
                        ev = ever.get(step, lambda x: False)
                        rows = _rows_for(set(ids))
                        todo_ids, why_map = [], {}
                        for x in rows:
                            if act(x):
                                todo_ids.append(x)
                            else:
                                skipw = []
                                exr = _ex(x)
                                if step in ("srt", "vlm") and exr[1]:
                                    skipw.append("免做：" + (exr[2] or "无语音/图文"))
                                elif ev(x) and step != "download":
                                    skipw.append("前置缺失")
                                else:
                                    skipw.append(STAGE_HAS[step] + "已有")
                                why_map[x.get("video_id")] = "、".join(skipw)
                        skip = len(rows) - len(todo_ids)
                        rec = {"step": step, "label": lbl, "todo": len(todo_ids),
                               "skip": skip, "skipped": why_map, "note": ""}
                        if not todo_ids:
                            rec["note"] = "所选条目这一步都已做完"
                            results.append(rec)
                            _fw(state="running", results=results)
                            continue
                        _fw(state="running", results=results,
                            note="%s：要做 %d 条（跳过 %d 条）" % (lbl, len(todo_ids), skip))
                        # ★2026-11-04 主人指令：删掉的不要再下回来。
                        #   排除表是「主人主动删除 / 彻底清理」的唯一真源；同步会把
                        #   这些作品重新枚举进收藏夹，所以写队列这一步就先减掉，
                        #   队列文件里也不留它们的 ID（面板不会再把它们列成待下载）。
                        try:
                            _excl = _asset_mod().excluded_ids()
                            _n0 = len(todo_ids)
                            todo_ids = [t for t in todo_ids
                                        if str(t.get("video_id")) not in _excl]
                            if _n0 != len(todo_ids):
                                _fw(state="running", results=results,
                                    note="剔除 %d 条已删除作品（不再下载）"
                                         % (_n0 - len(todo_ids)))
                        except Exception:
                            pass
                        if step == "download":
                            qf = os.path.join(HERE, "数据", "下载队列.json")
                            os.makedirs(os.path.dirname(qf), exist_ok=True)
                            with open(qf, "w", encoding="utf-8") as f:
                                json.dump([t["video_id"] for t in todo_ids], f,
                                          ensure_ascii=False)
                            rc = _popen_wait([PYENV, os.path.join(HERE, "抖音挂机下载.py"),
                                              "--folder", "all",
                                              "--limit", str(len(todo_ids)),
                                              "--ids-file", qf], tag="下载",
                                             extra_env={"DOUYIN_QUALITY": quality})
                            rec["note"] = "下载进程退出码 %s" % rc
                            rec["quality"] = quality
                            # 熔断上报（2026-10-24 阶段 A）：下载器连续 N 条
                            # 基础设施错误会中止整批，这里把原因读出来，
                            # 后面的步骤据此直接收尾，不再空跑。
                            try:
                                with open(os.path.join(
                                        HERE, "数据", "挂机下载结果.json"),
                                        encoding="utf-8") as _f:
                                    _dr = json.load(_f)
                                if _dr.get("aborted"):
                                    rec["aborted"] = str(_dr["aborted"])
                                    rec["note"] += " ｜ ⛔ 已熔断"
                            except Exception:
                                pass
                            # ★2026-11-05 主人指令：下载明明全下完，面板却报
                            #   「仍缺 27 条」，逼得主人一次一次手动对标。
                            #   根因：下载器只落盘、从不回调写库；收尾的 rescan
                            #   按【标题指纹】匹配磁盘，而新文件名带 douyin_ 前缀、
                            #   多个视频共用同一标题、或干脆按标题命名 → 指纹对不上。
                            #   修法：按结果文件里的 video_id → 真实落盘路径精确回填，
                            #   磁盘存在才算数；幂等，重跑不重复写。
                            try:
                                with open(os.path.join(
                                        HERE, "数据", "挂机下载结果.json"),
                                        encoding="utf-8") as _f:
                                    _dr2 = json.load(_f)
                                _Lm = _ledger_mod()
                                _cc = _Lm.connect()
                                _nfix = 0
                                _nskip = 0
                                # 2026-11-05 二次校正：本批出现 11 条不同作品取到
                                # 同一个「魔兽世界」广告视频（MD5 全同）—— 取链串台。
                                # 若把错内容也回填 dl=2，它永远不会被重下，错误固化。
                                # 按内容 hash 去重：同一 hash 出现 >1 次整组判串台，
                                # 不回填，留给下一轮重下（队列只装这些 ID）。
                                import hashlib
                                _hg = {}
                                for _it in (_dr2.get("items") or []):
                                    _vp = _it.get("video") or ""
                                    if not _vp or not os.path.exists(_vp):
                                        continue
                                    try:
                                        with open(_vp, "rb") as _fh:
                                            _h = hashlib.md5(_fh.read()).hexdigest()
                                    except Exception:
                                        _h = _vp
                                    _hg.setdefault(_h, []).append(_it)
                                for _h, _grp in _hg.items():
                                    if len(_grp) > 1:
                                        _nskip += len(_grp)
                                        continue
                                    _it = _grp[0]
                                    _aid = str(_it.get("video_id")
                                               or _it.get("aid") or "")
                                    _vp = _it.get("video") or ""
                                    if not _aid:
                                        continue
                                    _cc.execute(
                                        "UPDATE videos SET download_status=2,"
                                        "video_path=?,updated_at=? "
                                        "WHERE aweme_id=?",
                                        (_vp, _nowiso(), _aid))
                                    _nfix += 1
                                _cc.commit()
                                _cc.close()
                                rec["note"] += (" ｜ 已回填 %d 条；%d 条内容撞车"
                                                "（疑似取链串台）留待重下"
                                                % (_nfix, _nskip))
                            except Exception as _e:
                                rec["note"] += " ｜ 状态回填未生效:%s" % _e
                        elif step == "srt":
                            todo_file = os.path.join(HERE, "数据", "_流水补字幕.json")
                            _dump_json(todo_file, {"videos": [t.get("video_path") or t.get("mp4") or t.get("video_id") for t in todo_ids]})
                            rc = _popen_wait([PYENV, os.path.join(HERE, "抖音下载驱动.py"),
                                              "--srt-list", todo_file], tag="转写")
                            rec["note"] = "转写进程退出码 %s" % rc
                        elif step == "kb":
                            r = _kb_build({"paths": [t.get("srt") for t in todo_ids]})
                            rec["note"] = ("灌库 %s（indexed %s / skipped %s）"
                                           % ("成功" if r.get("ok") else "失败",
                                              r.get("indexed"), r.get("skipped")))
                            if not r.get("ok"):
                                rec["note"] += "：" + (r.get("error") or "")
                        elif step == "vlm":
                            r = _vlm_start("all", len(todo_ids), "", "", "",
                                           ids=[t["video_id"] for t in todo_ids],
                                           force=False)
                            rec["note"] = ("已排 %s 条处理台" % r.get("queued")
                                           if r.get("ok")
                                           else "理解没跑起来：" + (r.get("error") or ""))
                        # 每步完工重扫台账，把「仍缺」数出来 —— 磁盘是证据
                        try:
                            _ledger_rescan(None)
                        except Exception:
                            pass
                        rows2 = _rows_for(set(ids))
                        still = sum(1 for x in rows2 if act(x))
                        rec["still_missing"] = still
                        # 2026-10-22：exit code 0 不等于干成了。下载器「没有要处理的
                        # 条目」也是 0，本步一条没成却记「完成」，主人看到的进度是假的。
                        if still:
                            if still >= len(todo_ids):
                                rec["warn"] = ("⚠ 一条都没成：要做 %d 条，仍缺 %d 条"
                                               % (len(todo_ids), still))
                            else:
                                rec["warn"] = "⚠ 仍缺 %d 条" % still
                        results.append(rec)
                        _fw(state="running", results=results)
                    _left = sum(r.get("still_missing", 0) for r in results)
                    _todo_total = sum(r.get("todo", 0) for r in results)
                    _warned = [r for r in results if r.get("warn")]
                    _aborted = [r for r in results if r.get("aborted")]
                    # ★ state 由数字决定，不由退出码决定（2026-10-24 阶段 A）。
                    #  2026-10-23 实测：345 条全败、新下 0，却写 state=done，
                    #  界面看着是「完成」—— 那正是铁律 18 说的虚假成功信号。
                    if _aborted:
                        _fw(state="failed", step_label="",
                            note="本批被熔断中止：%s" % _aborted[0].get("aborted"),
                            results=results, finished_at=_nowiso())
                    elif _todo_total and _left >= _todo_total:
                        _fw(state="failed", step_label="",
                            note=("一条都没成：全批 %d 项待做，仍缺 %d 项"
                                  "（退出码 0 不代表成功）" % (_todo_total, _left)),
                            results=results, finished_at=_nowiso())
                    elif _left:
                        _fw(state="partial", step_label="",
                            note=("部分完成：%d 项待做，仍缺 %d 项"
                                  % (_todo_total, _left)),
                            results=results, finished_at=_nowiso())
                    elif _warned:
                        _fw(state="partial", step_label="",
                            note="一键流水完成（有 %d 步带告警）" % len(_warned),
                            results=results, finished_at=_nowiso())
                    else:
                        _fw(state="done", step_label="", note="一键流水完成",
                            results=results, finished_at=_nowiso())
                except Exception as ex:
                    _fw(state="failed", note="流水中断：%s" % ex,
                        finished_at=_nowiso())

            threading.Thread(target=_worker, daemon=True).start()
            _fw(state="running", ids=len(ids), steps=steps, total_steps=len(steps),
                ids_list=ids,
                step_idx=0, step_label="", current_step="", note="",
                started_at=_nowiso(), finished_at="", results=[])
            return (200, _j({"ok": True, "ids": len(ids), "steps": steps,
                             "total_steps": len(steps)}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 清理视频：四步全做完就删 mp4，只留字幕与理解稿 ────────────────────
    #  2026-10-22 主人口径（选 A）：下载+转写+理解+入库 四步全绿的才删；
    #  「单独点了下载」的条目登记在 数据\保留视频.json，永不删。
    #  默认 dry —— 只出清单；带 apply=true 才真删，删前还要复核磁盘内容物。
    if path in ("/api/douyin/cleanup/plan", "/api/douyin/cleanup/apply"):
        try:
            if HERE not in sys.path:
                sys.path.insert(0, HERE)
            import 清理视频 as _CL
        except Exception as ex:
            return (200, _j({"ok": False, "error": "加载 清理视频.py 失败：%s" % ex}
                            ).encode("utf-8"), "application/json; charset=utf-8")
        ids = [str(x) for x in (data.get("ids") or []) if str(x)] or None
        limit = int(data.get("limit") or 0)
        if path.endswith("/plan"):
            return (200, _j(_CL.plan(ids=ids, limit=limit)).encode("utf-8"),
                    "application/json; charset=utf-8")
        r = _CL.apply(ids=ids, limit=limit, do_delete=bool(data.get("apply")))
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # 把条目登记为「单独下载、要永久保留」
    if path == "/api/douyin/cleanup/keep":
        try:
            if HERE not in sys.path:
                sys.path.insert(0, HERE)
            import 清理视频 as _CL
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")
        got = []
        for a in (data.get("ids") or []):
            _CL.keep_add(str(a), data.get("why") or "面板登记保留")
            got.append(str(a))
        return (200, _j({"ok": True, "kept": got}).encode("utf-8"),
                "application/json; charset=utf-8")

    # 手动拉起视觉后端（点运行就自动拉，这里留一个显式入口排查用）
    if path == "/api/douyin/vlm/up":
        V = _vision_mod()
        if V is None:
            return (200, _j({"ok": False, "error": "找不到 视觉后端.py"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        bk = V.resolve_backend(data.get("backend") or "") or V.DEFAULT_BACKEND
        try:
            up = V.ensure_up(bk, log=lambda *_: None)
        except Exception as ex:
            up = {"ok": False, "error": str(ex)}
        ok = (V.check(bk) is not None) and bool(V.model_ready(bk))
        return (200, _j({"ok": ok, "backend": bk, "up": up,
                         "ready": ok}).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 收藏夹清单：写一个开关（是否下载 / 转字幕 / 进知识库 / 做理解）──
    if path == "/api/douyin/favlist/pick":
        try:
            d = _picks()
            vid = str(data.get("video_id") or "")
            if not vid:
                return (200, _j({"ok": False, "error": "缺 video_id"}).encode("utf-8"),
                        "application/json; charset=utf-8")
            if data.get("clear"):
                d.pop(vid, None)
            else:
                cur = d.get(vid) if isinstance(d.get(vid), dict) else {}
                for k in ("dl", "srt", "kb", "vd"):
                    if k in data:
                        cur[k] = 1 if data.get(k) else 0
                d[vid] = cur
            p = _picks_save(d)
            return (200, _j({"ok": True, "video_id": vid, "pick": d.get(vid) or {},
                             "file": p, "total": len(d)}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 收藏夹清单：批量勾选（一档全选 / 清空）──
    if path == "/api/douyin/favlist/pick_bulk":
        try:
            d = _picks()
            ids = data.get("video_ids") or []
            if not isinstance(ids, list):
                ids = []
            if data.get("clear"):
                for v in ids:
                    d.pop(str(v), None)
            else:
                for k in ("dl", "srt", "kb", "vd"):
                    if k not in data:
                        continue
                    for v in ids:
                        v = str(v)
                        cur = d.get(v) if isinstance(d.get(v), dict) else {}
                        cur[k] = 1 if data.get(k) else 0
                        d[v] = cur
            p = _picks_save(d)
            return (200, _j({"ok": True, "changed": len(ids), "file": p,
                             "total": len(d)}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 收藏夹清单：按勾选开跑（挑着下载 —— 主人的「其他夹挑着下」）──
    if path == "/api/douyin/favlist/run":
        try:
            folder = str(data.get("folder") or "all")
            fl = _favlist(folder, 8000, "")
            if not fl.get("ok"):
                return (200, _j(fl).encode("utf-8"), "application/json; charset=utf-8")
            # 2026-10-18 新参数 ids：批量操作栏直接给 video_id 清单
            # （不传 = 旧逻辑，按 pick.dl 勾选推导）
            ids = data.get("ids") or []
            if not isinstance(ids, list):
                ids = []
            ids = [str(v) for v in ids if v]
            if not ids:
                ids = []
                for it in fl.get("items") or []:
                    pk = it.get("pick") or {}
                    if pk.get("dl") and not (it.get("has") or {}).get("mp4"):
                        ids.append(it["video_id"])
            # ★2026-11-04 主人指令：删掉的不要再下回来（同步后也不补回）。
            #   下载器端还会再减一次，这里先减，队列文件里不留已删除 ID。
            try:
                _excl = _asset_mod().excluded_ids()
                _n0 = len(ids)
                ids = [v for v in ids if str(v) not in _excl]
                if _n0 != len(ids):
                    _panel_lb("download.exclude", "剔除 %d 条已删除作品" % (_n0 - len(ids)),
                              before=_n0, after=len(ids))
            except Exception:
                pass
            if not ids:
                return (200, _j({"ok": False,
                                 "error": "选中的条目里没有「还没下载」的"
                                 }).encode("utf-8"),
                        "application/json; charset=utf-8")
            qf = os.path.join(HERE, "数据", "下载队列.json")
            os.makedirs(os.path.dirname(qf), exist_ok=True)
            with open(qf, "w", encoding="utf-8") as f:
                json.dump(ids, f, ensure_ascii=False)
            script = os.path.join(HERE, "抖音挂机下载.py")
            quality = _norm_quality(data.get("quality"))
            cmd = [PYENV, script, "--folder", folder, "--limit", str(len(ids)),
                   "--ids-file", qf]
            r = _run_bg("dl", "批量下载 · %s · %d 条 · %s" % (
                folder, len(ids), quality), cmd,
                        total=len(ids), env={"PYTHONIOENCODING": "utf-8",
                                             "DOUYIN_QUALITY": quality})
            r["ids"] = len(ids)
            r["quality"] = quality
            r["queue_file"] = qf
            return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 批量阶段重试（2026-10-18）：失败在哪个阶段就只补哪个 ──
    # items: [{vid, no_stt, no_vlm}] —— 字幕失败→只补字幕；理解失败→只补理解；
    # 下载失败走上面的 favlist/run。全部经处理台队列（单工位，防 8GB 卡双跑）。
    if path == "/api/douyin/batch/retry":
        try:
            items = data.get("items") or []
            if not isinstance(items, list) or not items:
                return (200, _j({"ok": False, "error": "没有条目"}
                               ).encode("utf-8"),
                        "application/json; charset=utf-8")
            # 从台账取每条的视频路径（阶段重试的原料是本地文件）
            L = _ledger_mod()
            byid = {}
            try:
                for it in (L.query("all", "", 8000).get("rows") or []):
                    byid[str(it.get("aweme_id"))] = it
            except Exception:
                pass
            vids, miss = [], []
            for it in items[:500]:
                vid = str(it.get("vid") or "")
                row = byid.get(vid)
                if not row or not row.get("video_path") \
                        or not os.path.exists(row.get("video_path") or ""):
                    miss.append(vid)
                    continue
                vids.append({"vid": vid, "path": row["video_path"],
                             "no_stt": bool(it.get("no_stt")),
                             "no_vlm": bool(it.get("no_vlm"))})
            if miss:
                return (200, _j({"ok": False,
                                 "error": ("其中 %d 条没有本地视频文件"
                                           "（先重试下载）" % len(miss)),
                                 "missing": miss[:20]}).encode("utf-8"),
                        "application/json; charset=utf-8")
            if not vids:
                return (200, _j({"ok": False, "error": "没有可重试的条目"}
                               ).encode("utf-8"),
                        "application/json; charset=utf-8")
            # 按阶段分组入处理台（同一条不重复入队：处理台 add 自己按路径去重）
            q_add, s_add, v_add = [], [], []
            for v in vids:
                if v["no_stt"] and v["no_vlm"]:
                    q_add.append(v["path"])
                elif v["no_stt"]:
                    s_add.append(v["path"])
                elif v["no_vlm"]:
                    v_add.append(v["path"])
                else:
                    q_add.append(v["path"])
            added = 0
            for lst, ns, nv in ((q_add, False, False), (s_add, True, False),
                                 (v_add, False, True)):
                if not lst:
                    continue
                o = subprocess.run(
                    [PYENV, MON_SCRIPT, "--add"] + lst
                    + (["--no-stt"] if ns else []) + (["--no-vlm"] if nv else []),
                    cwd=HERE, capture_output=True, timeout=300,
                    creationflags=_no_window())
                added += 1
            # 拉工人（没有就起）
            _mon_worker_start()
            return (200, _j({"ok": True, "queued": len(vids),
                              "groups": {"both": len(q_add),
                                         "srt_only": len(s_add),
                                         "vlm_only": len(v_add)}}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            import traceback
            return (200, _j({"ok": False, "error": str(ex),
                             "tb": traceback.format_exc()[-1000:]}
                            ).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 挂机下载：按收藏夹 + 时间倒序批量下载（不走口令采集）──
    if path == "/api/douyin/dl/start":
        script = os.path.join(HERE, "抖音挂机下载.py")
        folder = str(data.get("folder") or "ai")
        limit = int(data.get("limit") or 300)
        cmd = [PYENV, script, "--folder", folder, "--limit", str(limit)]
        if data.get("since"):
            cmd += ["--since", str(data["since"])]
        if data.get("dry_run"):
            cmd += ["--dry-run"]
        if data.get("kb_only"):
            cmd += ["--kb-only"]
        if data.get("kb") is False:
            cmd += ["--no-kb"]
        r = _run_bg("dl", "挂机下载 · %s · %d 条" % (folder, limit), cmd,
                    total=limit, env={"PYTHONIOENCODING": "utf-8"})
        return (200, _j(r).encode("utf-8"), "application/json; charset=utf-8")

    # ── 挂机采集：真的开跑（收藏夹 + 时间范围 → 逐字稿 → 知识库）──
    if path == "/api/douyin/batch/run":
        return (200, _j(_batch_run(data)).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 顶栏「同步收藏夹」：真连抖音 API（经 Tabbit CDP）拉收藏夹 ──
    if path == "/api/douyin/favsync/start":
        # 2026-10-24 B1：支持指定范围。
        #   data.folder_ids 缺省/None → 全量（老行为）
        #   []                        → 同步模块会拒绝，**绝不退化为全量**
        #   [id, id]                  → 只处理这些
        ids = None
        try:
            raw = data.get("folder_ids")
            if isinstance(raw, list):
                ids = [str(x).strip() for x in raw if str(x).strip()]
            elif isinstance(raw, str) and raw.strip():
                ids = [x.strip() for x in raw.split(",") if x.strip()]
        except Exception:
            ids = None

        # ★ 空选择在这里就拒掉，不等进线程 —— 线程里拒绝时接口已回 ok=True，
        # 前端会以为任务起了、实际什么都没发生（那就是"假成功"）。
        if ids is not None and len(ids) == 0:
            return (200, _j({"ok": False,
                             "error": "未选择任何收藏夹，已拒绝 —— "
                                      "不会退化为全量同步"}).encode("utf-8"),
                    "application/json; charset=utf-8")

        # 并发控制：已有同步在跑就不许再起一个
        # 重复点击 = 两个线程同时写同一个 db + 同一个 state 文件，必乱。
        # 判据用「state=running 且 at 距今 <30 分钟」—— at 是最后一次心跳时间，
        # 进程真死了 at 就不会再更新，30 分钟后自动放行。
        _cur = {}
        try:
            import importlib.util as _ilu2
            _sp2 = _ilu2.spec_from_file_location(
                "favsync_st", os.path.join(HERE, "收藏夹同步.py"))
            _m2 = _ilu2.module_from_spec(_sp2)
            _sp2.loader.exec_module(_m2)
            _cur = _m2.read_state() or {}
        except Exception:
            _cur = {}
        if _cur.get("state") == "running":
            _age = 999999
            try:
                _t = datetime.strptime(_cur.get("at") or "",
                                       "%Y-%m-%d %H:%M:%S")
                _age = (datetime.now() - _t).total_seconds()
            except Exception:
                pass
            if _age < 1800:
                return (200, _j({"ok": False, "state": "running",
                                 "error": "已有同步任务在跑（进程内互斥），"
                                          "等它结束或看进度",
                                 "note": _cur.get("note") or "",
                                 "at": _cur.get("at") or "",
                                 "age_sec": int(_age)}).encode("utf-8"),
                        "application/json; charset=utf-8")

        # ★2026-11-04 P0：任务 ID 在这里先生成，再传给后台线程。
        #   原来由线程内部生成、接口事后去读文件猜，实测会串号（同一次同步回出
        #   两个不同 ID）——「回给前端的 ID 必须就是这次任务的 ID」只能靠先定后传。
        _req_tid = "sync-%s-%04x" % (
            datetime.now().strftime("%Y%m%d-%H%M%S"),
            int(time.time() * 1000) % 0xFFFF)

        def _bg_sync(_ids=ids, _tid=_req_tid):
            _m = None
            _res = None
            try:
                import importlib.util as _ilu
                _sp = _ilu.spec_from_file_location(
                    "favsync_run", os.path.join(HERE, "收藏夹同步.py"))
                _m = _ilu.module_from_spec(_sp)
                _sp.loader.exec_module(_m)
                _res = _m.sync_all(folder_ids=_ids, task_id=_tid)
                # ★2026-11-09 主人口径：「点个同步收藏夹，其实就是应该开始
                #   下载了，最近几天的都要开始下载」。同步成功后自动把「最新
                #   收藏里还没下过的」排进下载队列（下载器按 page_index ASC
                #   = 最新优先）。限量默认 20 条，避免一次占满带宽；
                #   DOUYIN_SYNC_AUTODL=0 可关。
                if isinstance(_res, dict) and _res.get("ok"):
                    _on = (os.environ.get("DOUYIN_SYNC_AUTODL") or "1").strip() != "0"
                    try:
                        _n = max(1, min(200, int(os.environ.get(
                            "DOUYIN_SYNC_AUTODL_LIMIT") or "20")))
                    except Exception:
                        _n = 20
                    if _on:
                        _dl = os.path.join(HERE, "抖音挂机下载.py")
                        # ord（page_index）只在「单个夹内」有意义，跨夹比较会串，
                        # 所以自动下载改按 found_at（本轮同步入库时间）取最近几天
                        # 新收藏、还没下过的 —— 正是主人说的「最近几天的都要开始下」。
                        _since = (datetime.now() - timedelta(days=3)
                                  ).strftime("%Y-%m-%d")
                        _cmd = [PYENV, _dl, "--folder", "all",
                                "--limit", str(_n), "--order", "found",
                                "--since", _since, "--no-stt"]
                        _run_bg("dl", "同步后自动下载 · 最近收藏 %d 条" % _n,
                                _cmd, total=_n,
                                env={"PYTHONIOENCODING": "utf-8"})
            except Exception as ex:
                # ★2026-11-04：原来这里直接 `_m._write_state(...)`，一旦 exec_module
                #   本身失败 `_m` 还是 None ⇒ except 里再抛 NameError，状态永远停在 running。
                try:
                    if _m is None:
                        import importlib.util as _ilu3
                        _sp3 = _ilu3.spec_from_file_location(
                            "favsync_run2", os.path.join(HERE, "收藏夹同步.py"))
                        _m = _ilu3.module_from_spec(_sp3)
                        _sp3.loader.exec_module(_m)
                    _m._write_state(state="failed", note=str(ex))
                except Exception:
                    pass
        t = threading.Thread(target=_bg_sync, daemon=True)
        t.start()
        # ★2026-11-04 P0：接口要回真实 task_id（验收 01「后端真实创建任务并返回 ID」）。
        #   ⚠ 第一版踩过的坑：直接读 state.task_id 读到的是**上一轮**的 ID（实测
        #   新任务 sync-20261104-022813-f837 已开跑，接口却回了 sync-20261104-011525-d77c）。
        #   所以这里必须先记下起跑前的旧 ID，然后等它**变成别的值**才算数。
        _tid = _req_tid
        _deadline = time.time() + 3.0
        while time.time() < _deadline:
            try:
                _now_st = _m2.read_state() or {}
            except Exception:
                _now_st = {}
            if str(_now_st.get("task_id") or "") == _req_tid:
                break          # 后台已经用这个 ID 写入状态，返回即有据可查
            time.sleep(0.1)
        _scope = ("全部收藏夹" if ids is None
                  else ("指定 %d 个收藏夹" % len(ids) if ids
                        else "空选择（会被拒绝）"))
        return (200, _j({"ok": True, "scope": _scope, "folder_ids": ids,
                          "task_id": _tid,
                          "note": "同步已开始（%s），顶栏看进度" % _scope
                          }).encode("utf-8"),
                "application/json; charset=utf-8")

    # ── 逐字稿工作流：建任务并开跑 ──
    if path == "/api/douyin/wf/start":
        try:
            wf = _wf_mod()
            r = wf.start_job(
                label=data.get("label") or "",
                texts=data.get("text") or "",
                mode=data.get("mode") or "stt_only",
                folder=data.get("folder") or "ai",
                doubao_timeout=int(data.get("timeout") or 240),
                limit=int(data.get("limit") or 0))
            return (200, _j(r).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 在资源管理器里选中这个文件（面板「打开所在文件夹」）──
    if path == "/api/douyin/reveal":
        return (200, _j(_reveal(data.get("p") or "")).encode("utf-8"),
                "application/json; charset=utf-8")

    if path == "/api/douyin/wf/stop":
        try:
            wf = _wf_mod()
            r = wf.stop_job(data.get("id") or "")
            return (200, _j(r).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 知识库整理：改状态 / 分类 ──
    if path == "/api/douyin/kb/update":
        vid = int(data.get("id", 0))
        sets, args = [], []
        for k in ("status", "suggested_category", "analysis_summary",
                  "growth_reason"):
            if k in data:
                sets.append("%s=?" % k)
                args.append(data[k])
        if not sets:
            return (200, _j({"ok": False, "error": "没有要改的字段"}).encode("utf-8"),
                    "application/json; charset=utf-8")
        args.append(vid)
        try:
            c = _db()
            c.execute("UPDATE videos SET %s WHERE id=?" % ",".join(sets), args)
            c.commit()
            c.close()
            return (200, _j({"ok": True}).encode("utf-8"),
                    "application/json; charset=utf-8")
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")

    # ── 知识库整理：导出 Markdown ──
    if path == "/api/douyin/kb/export":
        out = _read_ini_path()
        rows = []
        try:
            c = _db()
            sql = ("SELECT title,url,author,analyzed_at,status,subtitle_path,"
                   "analysis_summary,transcript,suggested_category "
                   "FROM videos ORDER BY COALESCE(analyzed_at,collected_at) DESC")
            rows = [dict(r) for r in c.execute(sql)]
            c.close()
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")
        md = ["# 抖音知识库导出", "",
              "生成时间: %s ｜ 共 %d 条" % (
                  datetime.now().strftime("%Y-%m-%d %H:%M:%S"), len(rows)), ""]
        for i, r in enumerate(rows, 1):
            md.append("## %03d %s" % (i, r.get("title") or "(无标题)"))
            md.append("")
            md.append("- 作者: %s" % (r.get("author") or "—"))
            md.append("- 链接: %s" % (r.get("url") or "—"))
            md.append("- 状态: %s ｜ 分析于 %s" % (
                r.get("status") or "—", r.get("analyzed_at") or "—"))
            if r.get("suggested_category"):
                md.append("- 分类: %s" % r["suggested_category"])
            md.append("")
            if r.get("analysis_summary"):
                md.append("### 分析摘要")
                md.append("")
                md.append(r["analysis_summary"])
                md.append("")
            if r.get("transcript"):
                md.append("### 逐字稿")
                md.append("")
                md.append(r["transcript"])
                md.append("")
            md.append("---")
            md.append("")
        dest = os.path.join(out, "抖音知识库-导出-%s.md" %
                            datetime.now().strftime("%Y%m%d-%H%M%S"))
        try:
            os.makedirs(out, exist_ok=True)
            with open(dest, "w", encoding="utf-8") as f:
                f.write("\n".join(md))
        except Exception as ex:
            return (200, _j({"ok": False, "error": str(ex)}).encode("utf-8"),
                    "application/json; charset=utf-8")
        return (200, _j({"ok": True, "path": dest, "count": len(rows)}).encode("utf-8"),
                "application/json; charset=utf-8")

    return None
