# -*- coding: utf-8 -*-
"""单视频 STT —— 指定哪条视频就转哪条，进度统一可控（2026-11-11 主人指令）。

为什么存在（查证结论，不是推测）：
  · `/douyin/stt` 原来挂的是「全量重跑进度台」= Qwen3-ASR-1.7B 全库 1580 条，
    被手动总闸 J:\\AI\\state\\停用\\stt.stop 停着，跟「博主批量下载」是两条链。
  · 下载链路的字幕走 9977 faster-whisper 服务，实测 9977 无监听；`快速处理.py`
    的 _launch_stt() 还会白等 90 秒 → 视频下完标 partial，「字幕永远不出」。
  · 上一轮前三条能出 srt，是 ensure_three 里手工用本地 CPU faster-whisper 补的，
    ensure_three 一停就不动了 —— 这就是「整个进度控制不了 / 只能指令」的根因。

本模块 = 唯一可指挥的单视频字幕引擎：不依赖 9977、不占显卡、不动 stt.stop。
  队列 数据\\单视频STT队列.json   [{video, srt?, task_id?}]
  状态 数据\\单视频STT状态.json   {running,pid,done,cur,step,recent[]}
  锁   数据\\单视频STT.drain.lock 单实例消费者
入口：
  enqueue(items)                     追加去重 + 拉起唯一 drain
  state()                            读状态 + 判活（供 /douyin/stt 页显示）
  resolve(video, task)               把「完整路径 / 任务号」解析成待办
  missing_from_quick()               扫快速处理任务.json 里所有「有视频无字幕」
  python 单视频STT.py --drain        队列消费者（唯一实例，模型只加载一次）
  python 单视频STT.py --state        打印状态
  python 单视频STT.py --video X      指定路径入队
  python 单视频STT.py --task q61     指定任务号入队
  python 单视频STT.py --missing      一键补齐所有缺字幕
"""
import os
import sys
import json
import time
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
QUEUE = os.path.join(DATA, "单视频STT队列.json")
STATE = os.path.join(DATA, "单视频STT状态.json")
QUICK = os.path.join(DATA, "快速处理任务.json")
LOCK = os.path.join(DATA, "单视频STT.drain.lock")
FFMPEG = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffmpeg.exe"
MODELS = r"F:\stt-20250805\models"
TMP = r"D:\DSH_Cache\cache\tmp"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
PY = r"C:\Python311\python.exe" if os.path.exists(r"C:\Python311\python.exe") else sys.executable
MAX_KEEP = 30


# ── 原子读写 ──────────────────────────────────────────────────────────────
def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _qlist(path):
    """队列永远是 list —— 外部若误写成 dict/单对象（PowerShell 单元素
    ConvertTo-Json 就会这样），归一成 [] 或单元素，绝不让它把 q[0]/q[:5] 弄崩。"""
    d = _load(path, [])
    if isinstance(d, list):
        return d
    if isinstance(d, dict) and d.get("video"):
        return [d]
    return []


def _log(st, msg):
    arr = st.setdefault("recent", [])
    arr.append({"ts": time.strftime("%H:%M:%S"), "msg": str(msg)[:200]})
    st["recent"] = arr[-MAX_KEEP:]


def _pid_alive(pid):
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


def _srt_time(t):
    h = int(t // 3600); m = int((t % 3600) // 60); s = t % 60
    return "%02d:%02d:%02d,%03d" % (h, m, int(s), int((s - int(s)) * 1000))


def _model_dir():
    cands = []
    for d, subs, files in os.walk(MODELS):
        if "model.bin" in files:
            cands.append(d)
    return cands[-1] if cands else "medium"


# ── 解析 / 枚举 ────────────────────────────────────────────────────────────
def _quick_tasks():
    return (_load(QUICK, {}) or {}).get("tasks", []) or []


def resolve(video="", task=""):
    """「视频完整路径」或「任务号」→ 待办列表。找得到任务就顺带带 task_id 回填。"""
    video = (video or "").strip().strip('"').strip("'")
    task = (task or "").strip()
    out = []
    if task:
        for t in _quick_tasks():
            if str(t.get("id") or "") == task:
                v = (t.get("video") or "").strip()
                if v and os.path.isfile(v):
                    out.append({"video": v, "srt": t.get("srt") or "",
                                "task_id": task})
                return out
        return out
    if not video:
        return out
    if os.path.isfile(video):
        tid = ""
        for t in _quick_tasks():
            if (t.get("video") or "").strip().lower() == video.lower():
                tid = str(t.get("id") or "")
                break
        out.append({"video": video, "srt": "", "task_id": tid})
    return out


def missing_from_quick():
    """所有「视频真实在、字幕缺/无效」的任务 —— 一键补齐的来源。"""
    out = []
    for t in _quick_tasks():
        v = (t.get("video") or "").strip()
        s = (t.get("srt") or "").strip()
        if not v or not os.path.isfile(v):
            continue
        if s and os.path.isfile(s) and os.path.getsize(s) > 200:
            continue
        out.append({"video": v, "srt": s, "task_id": str(t.get("id") or "")})
    return out


def scan_missing(root=None, limit=50, skip_dirs=("_旧", "图文视频"),
                 smallest_first=True, min_size=1024 * 1024):
    """扫磁盘找「有 mp4、没同名 srt」的片子 —— 全量补字幕的来源。

    ★2026-12-02 为什么要有它：
      原来全量补字幕靠 _批量识别.py（Qwen 1.7B 吃 GPU），可这台机器
      magnitude-inference.exe 常驻占掉 21GB 内存 + 大部分显存（实测
      7564/8192 MiB 已用），模型加载到「Loading checkpoint shards: 0%」
      就被 OOM 静默杀掉，err 里一个字都没有 —— 于是「1645 条缺字幕、
      一条都不转」。
      而这条 CPU 链路（faster-whisper / 不占显卡）今天已经连着转成 12 条，
      是同一台机器上唯一被证明能持续跑的方案。所以全量补齐改走这条路。

    ★2026-12-02 第二次修（实测 done=53 却只出 3 个短字幕）：
      按体积升序取，最小的那批全是「图文视频」目录里 19–31KB 的图集，
      ffprobe 实测**根本没有音轨**，转出来必然是「无语音」。
      所以：
        · 默认跳过「图文视频」目录（84 条图集，本来就没声音）
        · 默认跳过 < 1MB 的文件（227 条，绝大多数是无音轨的无效片）
      这两个过滤一加，进的才是真有话可转的片子。

    排序：小的先转 —— 几分钟内就能看到第一条字幕落盘，不必等一小时。
    """
    root = root or r"J:\抖音视频"
    out = []
    try:
        mp4s, srts = [], set()
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if not any(d.startswith(x) for x in skip_dirs)]
            for f in fns:
                low = f.lower()
                if low.endswith(".mp4"):
                    mp4s.append(os.path.join(dp, f))
                elif low.endswith(".srt"):
                    srts.add(os.path.join(dp, f[:-4]).lower())
        todo = []
        for v in mp4s:
            stem = v[:-4].lower()
            if stem in srts:
                continue
            s = v[:-4] + ".srt"
            # 已有但太小的 srt 也算缺（空字幕等于没转）
            if os.path.exists(s) and os.path.getsize(s) > 200:
                continue
            try:
                sz = os.path.getsize(v)
            except OSError:
                continue
            if min_size and sz < min_size:
                continue
            todo.append((sz, v, s))
        todo.sort(key=lambda x: x[0] if smallest_first else -x[0])
        for _sz, v, s in todo[:limit]:
            out.append({"video": v, "srt": s, "task_id": ""})
    except Exception:
        pass
    return out


def count_disk_missing(root=None):
    """只数数不返回列表（守护用来判断「还有多少要转」）。"""
    root = root or r"J:\抖音视频"
    mp4 = srt = 0
    try:
        stems, srs = set(), set()
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if not d.startswith("_旧")]
            for f in fns:
                low = f.lower()
                if low.endswith(".mp4"):
                    mp4 += 1
                    stems.add(os.path.join(dp, f[:-4]).lower())
                elif low.endswith(".srt"):
                    srt += 1
                    srs.add(os.path.join(dp, f[:-4]).lower())
        return {"mp4": mp4, "srt": srt, "missing": len(stems - srs)}
    except Exception:
        return {"mp4": 0, "srt": 0, "missing": -1}


# ── 入队 + 拉起唯一消费者 ──────────────────────────────────────────────────
def enqueue(items, spawn=True):
    norm = []
    for it in items or []:
        v = (it.get("video") or "").strip().strip('"')
        if v and os.path.isfile(v):
            norm.append({"video": v,
                         "srt": it.get("srt") or "",
                         "task_id": it.get("task_id") or ""})
    if not norm:
        return {"ok": False, "error": "没有可转的视频（文件不存在或没给路径）",
                "added": 0, "pending": len(_qlist(QUEUE))}
    q = _qlist(QUEUE)
    seen = {str(x.get("video") or "").lower() for x in q}
    add = []
    for x in norm:
        k = x["video"].lower()
        if k not in seen:
            seen.add(k)
            add.append(x)
            q.append(x)
    if add:
        _save(QUEUE, q)
    st = _load(STATE, {})
    _pid = int(st.get("pid") or 0)
    # ★2026-11-11 实测：两次连续提交各 spawn 一个 drain，两个进程互相
    #   `_load(STATE)/_save(STATE)` 全量覆盖 → 日志错乱、done 被冲成 1、
    #   第一条其实没转成。规矩改为：**已有活 drain 时只追加队列，绝不碰 STATE**
    #   （pending 由 state() 用队列实时算，入队提示由 API 返回值给前端）。
    # ★2026-11-13 修（q137 卡「视频到了、字幕没出」的真因）：
    #   inproc 线程跑在 9123 进程内，STATE.pid 恒为 0 → _pid_alive(0)=False，
    #   旧判据会把「明明有线程在跑」误判成「没有 drain」，于是每次入队都把
    #   STATE 重置回「排队中」，start_inproc 的判活随之失效。
    #   真判活统一看进程内线程对象；只有「别的进程里的独立 CLI drain」才用 pid。
    _th = _inproc_state().get("thread")
    _inproc_alive = _th is not None and _th.is_alive()
    _alive = bool(st.get("running")) and (_inproc_alive or _pid_alive(_pid))
    if _alive:
        # 只追加队列，绝不重置 STATE（重置会抹掉心跳/当前步，页面就永远显示排队中）
        return {"ok": True, "added": len(add), "pending": len(q),
                "skipped": len(norm) - len(add), "note": "已有识别在跑，追加到队尾"}
    # 新一轮：干净初始化，只起一个消费者
    st = {"running": True, "pid": 0, "done": 0, "cur": "",
          "step": "排队中（待转 %d 条）" % len(q), "recent": []}
    _log(st, "入队 %d 条（重复忽略 %d 条）" % (len(add), len(norm) - len(add)))
    _save(STATE, st)
    if spawn:
        _spawn()  # 仅 CLI --task/--video/--missing 用；页面/下载链走 inproc
    return {"ok": True, "added": len(add), "pending": len(q),
            "skipped": len(norm) - len(add)}


def _spawn():
    # ★2026-11-11 实测：本执行环境在工具调用结束时回收整棵 spawn 进程树，
    #   独立 drain 每次都无声死在「识别中」（隔离测试证明模型 5.3s 加载正常，
    #   是进程被回收，不是代码崩）。因此页面/下载链路一律走 inproc：
    #   转写线程跑在 9123 常驻服务进程内（pythonw 计划任务托管，不被回收）。
    #   这里保留 CLI --drain 用；stderr 落盘便于抓真因。
    try:
        os.makedirs(DATA, exist_ok=True)
        log = open(os.path.join(DATA, "单视频STT.drain.log"), "ab")
        log.write(("\n===== drain 启动 %s =====\n"
                   % time.strftime("%F %T")).encode("utf-8"))
        log.flush()
        subprocess.Popen([PY, os.path.abspath(__file__), "--drain"],
                         cwd=HERE, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT,
                         creationflags=NOWIN)
        return True
    except Exception:
        return False


def _inproc_state():
    """进程内单例线程登记处：路由用 spec_from_file_location 按 mtime 重载，
    模块级变量每次都是新的，所以挂 sys.modules 才能跨请求复用同一把锁/线程。"""
    key = "_dy_one_stt_inproc"
    if key not in sys.modules:
        import threading
        sys.modules[key] = {"lock": threading.Lock(), "thread": None}
    return sys.modules[key]


def start_inproc():
    """在**当前常驻进程内**起唯一转写线程（9123 服务调用这条，不被沙箱回收）。"""
    import threading
    s = _inproc_state()
    with s["lock"]:
        t = s.get("thread")
        # ★2026-11-12 僵死判活：线程对象还"活着"却没在推进（磁盘 STATE.running
        # 为 false 而队列非空）时，说明上一轮 drain 已卡住/退出但对象没清，
        # 旧的 is_alive() 会让 kick 恒返 already、队列永远转不动 → 另起一根。
        # ★2026-11-13 补（q137 真因）：还有一种更隐蔽的僵死 —— running=true、
        # 线程对象 is_alive() 也为真，但 STATE 卡在「排队中（待转 N 条）」
        # 几分钟不动（drain 根本没进 while）。旧判据只看 running=false，
        # 全被绕过。改为看 STATE 文件的「最后推进时间」：队列非空且
        #  ① running=false，或 ② 仍停在「排队中」且 >15s 未推进，
        #  或 ③ 任何状态 >300s 未推进（长视频 transcribe 期间不会超），
        # 一律判僵死 → 清 LOCK 另起。多起的一根会被 _drain_single 的
        # LOCK 立刻挡回（return False），不会双消费。
        try:
            _st = _load(STATE, {})
            _q = _qlist(QUEUE)
            _step = str(_st.get("step") or "")
            _age = (time.time() - os.path.getmtime(STATE)
                    if os.path.exists(STATE) else 0.0)
            _stale = bool(_q) and (
                (not _st.get("running"))
                or ("排队中" in _step and _age > 15)
                or (_age > 300)
            )
        except Exception:
            _stale = False
        if t is not None and t.is_alive() and not _stale:
            return {"ok": True, "already": True, "pid": os.getpid()}
        if _stale:
            # 旧线程若还卡着，先把它从登记表摘掉；LOCK 由下面统一清。
            s["thread"] = None
        if os.path.exists(LOCK):
            try:
                os.remove(LOCK)
            except Exception:
                pass
        t = threading.Thread(target=drain, name="one-stt-drain", daemon=True)
        s["thread"] = t
        t.start()
        return {"ok": True, "already": False, "pid": os.getpid(),
                "stale_healed": bool(_stale)}


def enqueue_inproc(items):
    """页面/下载链路统一入口：入队 + 在常驻进程内起线程跑。"""
    r = enqueue(items, spawn=False)
    if r.get("ok"):
        st = start_inproc()
        r["inproc"] = st
    return r


def enqueue_wake(items):
    """下载 worker / ensure_three 用：只把任务写进队列，再 ping 一下 9123
    常驻服务让它起 inproc 线程（自己绝不 spawn、绝不自转，避免被回收）。"""
    r = enqueue(items, spawn=False)
    try:
        import urllib.request
        req = urllib.request.Request(
            "http://127.0.0.1:9123/api/douyin/one_stt/kick",
            data=b"{}", headers={"Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            r["kick"] = resp.status
    except Exception as ex:
        r["kick"] = "9123 暂不可达：%s（队列已入，服务起来后会自动接上）" % str(ex)[:80]
    return r


def state():
    st = _load(STATE, {})
    q = _qlist(QUEUE)
    done = int(st.get("done") or 0)
    pending = len(q)
    total = done + pending
    pid = int(st.get("pid") or 0)
    running = bool(st.get("running"))
    # ★2026-11-11：inproc 线程的 pid 就是 9123 服务自身。Windows 上
    #   os.kill(自身pid, 0) 不可靠且危险（页面每 3s 轮询会误报已退出）。
    #   判活优先用「常驻进程内那根线程对象」，零副作用、最准。
    _th = _inproc_state().get("thread")
    if running and _th is not None and _th.is_alive():
        alive = True
    elif running and pid and pid != os.getpid() and _pid_alive(pid):
        alive = True        # 独立 CLI drain（别的进程）才用 pid 兜底
    else:
        alive = False
    # ★2026-12-02：「多久没有新动静」——供路由层守护判断线程是否僵死。
    #   长视频在转时 done 不涨、日志不写都属正常（164MB / medium CPU 要半小时），
    #   所以这里只报数字，判定与阈值（20 分钟）放在路由的 _bg_guards 里，
    #   短阈值会把正在转的活杀掉重来，那等于白干。
    idle_sec = None
    try:
        _rec = st.get("recent") or []
        if _rec:
            _ts = str(_rec[-1].get("ts") or "")
            _hh, _mm, _ss = [int(x) for x in _ts.split(":")]
            import datetime as _dt
            _now = _dt.datetime.now()
            _t = _now.replace(hour=_hh, minute=_mm, second=_ss, microsecond=0)
            if _t > _now:
                _t -= _dt.timedelta(days=1)
            idle_sec = int((_now - _t).total_seconds())
    except Exception:
        idle_sec = None
    st.update({
        "ok": True, "alive": alive, "pid": pid,
        "done": done, "pending": pending, "total": total,
        "idle_sec": idle_sec,
        "pct": (round(100.0 * done / total, 1) if total else (100.0 if done else 0.0)),
        "recent": (st.get("recent") or [])[-10:],
        "queue_head": [os.path.basename(str(x.get("video") or "")) for x in q[:5]],
        "engine": "faster-whisper medium / CPU int8（本机直转，不依赖 9977）",
    })
    if running and not alive:
        st["step"] = (st.get("step") or "") + "（进程已退出，可再点一次）"
    return st


# ── 回填快速处理任务（重新读最新，只改匹配的那条，合并语义）────────────────
def _backfill(item, srt_ok, no_speech=False, err=""):
    st = _load(QUICK, {})
    tasks = st.get("tasks", []) or []
    hit = 0
    for t in tasks:
        if item.get("task_id"):
            if str(t.get("id") or "") != item["task_id"]:
                continue
        else:
            if (t.get("video") or "").strip().lower() != item["video"].lower():
                continue
        v = (t.get("video") or "").strip()
        if not v or not os.path.isfile(v):
            continue
        if srt_ok:
            t["srt"] = item["srt"]
            t["state"] = "done"
            t["step"] = "完成（本地单视频 STT 补字幕）"
            t["pct"] = 100
            t["error"] = ""
            t["note"] = "单视频 STT 直转，不依赖 9977"
        elif no_speech:
            t["state"] = "done"
            t["step"] = "无语音视频（本就无字幕）"
            t["pct"] = 100
            t["error"] = ""
            t["note"] = "BGM/无语音：mp4 已到手，无字幕属预期"
        else:
            t["state"] = "partial"
            t["step"] = "半成品：视频到了、字幕没出"
            t["error"] = (err or "本地 STT 未产出字幕")[:160]
        hit += 1
    if hit:
        _save(QUICK, st)
    return hit


# ── 真正转一条 ────────────────────────────────────────────────────────────
def _cleanup_video_after_srt(mp4, srt):
    """★2026-12-02：字幕已出后，按目录规则删视频、留字幕+主图。

    清理目录：9123（博主主页/快速处理/视频库理解）、ai（AI 收藏夹）、
    网络运营技术（网络运营收藏夹）。其余收藏夹保留视频。
    与 _批量识别.py / 博主取流下载.py 同一套口径。"""
    folder = ""
    try:
        parts = str(mp4).replace("\\", "/").split("/")
        if "抖音视频" in parts:
            idx = parts.index("抖音视频")
            if idx + 1 < len(parts):
                folder = parts[idx + 1].lower()
    except Exception:
        pass
    if folder not in ("9123", "ai", "网络运营技术"):
        return "keep"
    jpg = str(mp4)[:-4] + ".jpg"
    try:
        if not (os.path.exists(jpg) and os.path.getsize(jpg) > 5000):
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(mp4),
                            "-frames:v", "1", "-q:v", "2", jpg],
                           timeout=90, creationflags=NOWIN,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    try:
        os.remove(str(mp4))
    except OSError:
        return "del_fail"
    return "deleted+img" if os.path.exists(jpg) else "deleted"


def _run_item(item, model_box, st):
    v = item["video"]
    srt = item.get("srt") or (os.path.splitext(v)[0] + ".srt")
    item["srt"] = srt
    st["cur"] = os.path.basename(v)
    st["step"] = "起步"
    _log(st, "开始：" + os.path.basename(v)[:60])
    _save(STATE, st)

    # 已有有效字幕 → 只回填，不重转
    if os.path.isfile(srt) and os.path.getsize(srt) > 200:
        st = _load(STATE, {})
        st["step"] = "已有字幕，直接回填任务"
        _log(st, "复用已有 srt：" + os.path.basename(srt)[:50])
        st["done"] = int(st.get("done") or 0) + 1
        _save(STATE, st)
        _backfill(item, True)
        return

    os.makedirs(TMP, exist_ok=True)
    wav = os.path.join(TMP, "_one_%d.wav" % int(time.time() * 1000))
    st = _load(STATE, {})
    st["step"] = "抽 16k 单声道音频"
    _save(STATE, st)
    r = subprocess.run([FFMPEG, "-y", "-i", v, "-vn", "-ac", "1",
                        "-ar", "16000", "-c:a", "pcm_s16le", wav],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300, creationflags=NOWIN)
    if not os.path.isfile(wav) or os.path.getsize(wav) < 8000:
        st = _load(STATE, {})
        st["step"] = "抽音频失败"
        _log(st, "ffmpeg 没出 wav（这条可能无音轨）")
        st["done"] = int(st.get("done") or 0) + 1
        _save(STATE, st)
        _backfill(item, False, no_speech=True)
        try:
            os.remove(wav)
        except Exception:
            pass
        return

    st = _load(STATE, {})
    st["step"] = "识别中（模型已加载·faster-whisper medium CPU）"
    _log(st, "模型已启动，开始识别：" + os.path.basename(str(item.get("video") or "")))
    _save(STATE, st)
    if model_box[0] is None:
        _s0 = _load(STATE, {})
        _s0["step"] = "正在加载模型（faster-whisper medium CPU int8）"
        _log(_s0, "首次加载模型，请稍候（约 5–10 秒）")
        _save(STATE, _s0)
        from faster_whisper import WhisperModel
        model_box[0] = WhisperModel(_model_dir(), device="cpu",
                                    compute_type="int8")
        _s1 = _load(STATE, {})
        _s1["step"] = "识别中（模型已加载·正在听写）"
        _log(_s1, "模型加载完成，开始识别")
        _save(STATE, _s1)
    segs, info = model_box[0].transcribe(wav, language="zh", beam_size=5,
                                         vad_filter=True)
    lines, n = [], 0
    for s in segs:
        n += 1
        txt = (s.text or "").strip()
        if txt:
            lines.append("%d\n%s --> %s\n%s\n"
                         % (n, _srt_time(s.start), _srt_time(s.end), txt))
    if lines:
        with open(srt, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    try:
        os.remove(wav)
    except Exception:
        pass

    st = _load(STATE, {})
    ok = bool(lines)
    st["step"] = "写 srt（%d 段）" % len(lines) if ok else "无可识别语音"
    st["done"] = int(st.get("done") or 0) + 1
    _log(st, ("出字幕 %s %d 段 %dB" % (os.path.basename(srt)[:40], len(lines),
                                       os.path.getsize(srt))) if ok
         else ("无语音：" + os.path.basename(v)[:50]))
    # ★2026-12-02/03 清理：字幕已落盘，或无语音/过短，都按目录规则处理 ——
    #   指定文件夹（9123/ai/网络运营技术）删视频留主图，其他收藏夹（明星同款等）保留。
    _act = _cleanup_video_after_srt(v, srt)
    if _act and _act != "keep":
        _log(st, "[清理] %s → %s" % (os.path.basename(v)[:40], _act))
    _save(STATE, st)
    _backfill(item, ok, no_speech=not ok)


# ── 队列消费者（唯一实例，模型进程内复用）────────────────────────────────
def _drain_single():
    if os.path.exists(LOCK):
        try:
            old = int(open(LOCK, encoding="utf-8").read().strip() or "0")
            if old and old != os.getpid() and _pid_alive(old):
                return False
        except Exception:
            pass
        try:
            os.remove(LOCK)
        except Exception:
            pass
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        return False
    return True


def drain():
    if not _drain_single():
        return 0
    model_box = [None]
    try:
        while True:
            q = _qlist(QUEUE)
            if not q:
                break
            # ★2026-12-02 小片优先：有人一次贴进 20 条，队首恰好是 164MB 的长视频，
            #   于是「done 一直是 0、看起来像卡死」，其实全在算一条大的。
            #   按文件体积升序取，几分钟就能看到第一条字幕落盘，长片排后面慢慢转。
            #   排序失败（路径不可达等）就退回原顺序，不影响转写。
            try:
                q = sorted(q, key=lambda x: (os.path.getsize(str(x.get("video") or ""))
                                             if os.path.exists(str(x.get("video") or ""))
                                             else 10 ** 12))
            except Exception:
                pass
            item = q[0]
            # 只移除这一条，不覆盖 enqueue 期间新追加的
            q2 = [x for x in _qlist(QUEUE)
                  if str(x.get("video") or "") != str(item.get("video") or "")]
            _save(QUEUE, q2)
            st = _load(STATE, {})
            st["running"] = True
            st["pid"] = os.getpid()
            st["step"] = "起步·正在启动模型"
            st["cur"] = os.path.basename(str(item.get("video") or ""))
            _log(st, "开始转写：" + st["cur"])
            _save(STATE, st)
            try:
                _run_item(item, model_box, st)
            except Exception as ex:
                st = _load(STATE, {})
                st["step"] = "失败"
                _log(st, "转写异常：" + str(ex)[:160])
                st["done"] = int(st.get("done") or 0) + 1
                _save(STATE, st)
                _backfill(item, False, err=str(ex))
    except Exception as ex:
        # 原生层若把整个进程打挂，这段不一定执行；但只要 Python 还在，
        # 就保证状态不永久卡「识别中」
        try:
            st = _load(STATE, {})
            st["running"] = False
            st["pid"] = 0
            st["step"] = "异常结束"
            _log(st, "drain 异常：" + str(ex)[:160])
            _save(STATE, st)
        except Exception:
            pass
    finally:
        st = _load(STATE, {})
        st["running"] = False
        st["pid"] = 0
        st["step"] = "空闲（队列已跑完）"
        st["cur"] = ""
        _log(st, "队列跑完，共完成 %d 条" % int(st.get("done") or 0))
        _save(STATE, st)
        try:
            os.remove(LOCK)
        except Exception:
            pass
    return 0


def main():
    a = sys.argv[1:]
    if "--drain" in a:
        return drain()
    if "--state" in a:
        print(json.dumps(state(), ensure_ascii=False, indent=1))
        return 0
    if "--video" in a:
        i = a.index("--video")
        v = a[i + 1] if i + 1 < len(a) else ""
        print(json.dumps(enqueue(resolve(video=v)), ensure_ascii=False))
        return 0
    if "--task" in a:
        i = a.index("--task")
        t = a[i + 1] if i + 1 < len(a) else ""
        print(json.dumps(enqueue(resolve(task=t)), ensure_ascii=False))
        return 0
    if "--missing" in a:
        print(json.dumps(enqueue(missing_from_quick()), ensure_ascii=False))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
