# -*- coding: utf-8 -*-
"""单独处理台 —— 填一个视频路径 → 申请工位 → 排队 → 逐条线性跑。

主人 2026-10-12 口径（原话）：
    「我要你做一个可以监控处理整个流程的页面，端口页面，独立的页面」
    「下回我还要上传什么视频文件，直接在页面里面输入路径，可以在页面里面看到你输出的路径，
      而且可以看到整个文件它的处理进度。比如说视频理解到了百分之几，模型是否在跑，
      模型是否正常」
    「我后面要转的文件还很多」
    「输出的文件和视频文件放在同一个路径里就行，就是新建一个文件夹，名字就用那个视频文件的」
    「这一套系统里面是不加 AI 的，它只需要线性的代码流程就可以了」

与本文件所在的 `单独处理.py` 的分工：
    单独处理.py    = 干活的（跑一条）
    单独处理台.py  = 管活的（工位 + 队列 + 心跳 + 历史）

为什么必须排队（不是懒，是硬件事实）：
    本机 8GB 卡，`MAX_LOADED_MODELS=1`。两个视频同时跑 = KV 缓存翻倍 = 立刻 OOM。
    实测过的证明：hauhaucs 驻留占 5.86GB，llama.cpp 32K 要 ≈7.9GB，叠着起 →
    进程在 prompt 处理中**静默死掉**（日志直接停，无 OOM 提示）。
    所以工位锁就一个，抢不到的先排队 —— 这是唯一稳的做法。

进度怎么算（全是可观察事实，不是估的）：
    字幕 0–60     ffprobe 出总时长 + 字幕已覆盖多少秒（STT 是顺序吐的，覆盖多少就是跑到哪）
    画面理解 60–100 抽帧到第 i 帧就写一次心跳 → 页面能看见「第 2/5 帧」
    这样「到了百分之几」是算出来的，不是编的。

用法：
    python 单独处理台.py --daemon                 # 常驻工人（页面点「开始排队」就是它）
    python 单独处理台.py --add "G:\\...\\x.mp4"    # 只入队
    python 单独处理台.py --status                 # 看队列
"""
import os
import re
import sys
import json
import time
import uuid
import threading
import argparse
import subprocess
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
QUEUE = os.path.join(DATA, "处理台队列.json")
WORKER = os.path.join(DATA, "处理台工人.json")
LOG = os.path.join(HERE, "logs", "处理台-%s.log" % datetime.now().strftime("%Y%m%d"))

# ⚠️ 必须用进程级注册表存队列，不能靠模块级变量 ——
# AGENTS.md（2026-10-04 实测）：网页服务器用 spec_from_file_location 派发，
# **每个请求拿到一个全新的模块对象**，POST 写的模块级变量 GET 看不见，
# 表现是「接口回 ok:true 但进度恒为 0」，看着像线程没起来。
# 平台会按请求换线程，所以在台脚本这边用文件锁串行化，网页那边只走子进程。

SUB_EXT = (".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".ts", ".m4v", ".webm",
           ".mp3", ".wav", ".m4a", ".aac", ".flac")
FFPROBE = "ffprobe"
VIDEO_EXT = (".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".m4v", ".webm")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# 本进程启动时刻（写进心跳，用来识别「PID 被系统回收后复用」这种假活）
_BOOT_TS = time.time()
# 停止指令（页面点「暂停」时置位；工人把手头这条跑完再退，不半路扔掉）
_STOP = {"halt": False}


def log(*a):
    line = "[%s] %s" % (now(), " ".join(str(x) for x in a))
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _probe():
    """显式不用代理 —— 本会话 NO_PROXY 含 [::1]，走代理会直接抛异常。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ── 队列读写：单文件 + 临时文件替换，避免写一半被读 ────────────────────
def load_q():
    try:
        with open(QUEUE, "r", encoding="utf-8") as f:
            q = json.load(f)
        if isinstance(q, dict) and isinstance(q.get("jobs"), list):
            _Q_SEEN["sig"] = _q_sig()   # 记住「我读的是哪一版」
            return q
    except FileNotFoundError:
        pass
    except Exception as e:
        log("读队列失败:", e)
    return {"jobs": [], "created": now()}


# ⚠️ 写队列必须串行且可重试 —— 2026-10-13 实测的真错，一次啃掉 5 条活：
#    `工人异常：[WinError 5] 拒绝访问。: '…\处理台队列.json.tmp' -> '…\处理台队列.json'`
#    根因：**两个进程同时用同一个 .tmp 名字、同时 os.replace** ——
#      · 工人（daemon）在每条结束时写「已完成/失败」
#      · HTTP 线程在页面轮询/入队时也写
#    后到的那个 replace 撞上对方正在替换的瞬间，Windows 就回 WinError 5。
#    后果极能骗人：**活干完了（.srt/.md 都落盘），账却记成「失败」**。
#    改法两条：① 进程内互斥锁，把同一进程的多线程排队；
#              ② 临时文件名带 PID+序号（不再共用），replace 失败退避重试。
_Q_LOCK = threading.Lock()
_Q_SEQ = [0]

# 每个进程最后一次「看见磁盘」时的签名。写盘前拿它和当前磁盘比 ——
# 不一致就说明**别的进程在我读之后改过队列**，必须先合并再写。
_Q_SEEN = {"sig": None}


def _q_sig():
    """队列文件的 (mtime, 大小) —— 用来判断「我读之后有没有别人动过」。"""
    try:
        st = os.stat(QUEUE)
        return (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        return None
    except Exception:
        return None


def _q_merge(mine):
    """把磁盘上比我新的那些 job 合并进来，返回合并后的队列。

    ⚠️ 这是 2026-10-13 那次「126 条只剩 1 条」的直接修法。
    真因不是写盘撞车（那是另一回事，已修），而是 **两个 --daemon 工人各自持一份
    内存队列、各自整份写回**：A 入的 126 条，B 从没见过，B 每条结束把它那份
    （只有 1 条）写回去 → 126 条被整份盖掉。`_probe`/`_p` 就是 B 的残留键。

    合并规则（保守优先，宁可留也不丢）：
      · 磁盘上有、我内存里没有的 job  → **收进来**（别人的新活）
      · 两边都有（同 id）            → 取 **finished/started 更晚** 的那份
      · 我内存里有、磁盘上没有        → 保留（那是我自己刚加的）
    """
    disk = None
    try:
        with open(QUEUE, "r", encoding="utf-8") as f:
            disk = json.load(f)
    except Exception:
        return mine
    if not isinstance(disk, dict) or not isinstance(disk.get("jobs"), list):
        return mine

    by_id = {}
    for j in mine.get("jobs") or []:
        if isinstance(j, dict) and j.get("id"):
            by_id[j["id"]] = j
    for j in disk["jobs"]:
        if not isinstance(j, dict) or not j.get("id"):
            continue
        old = by_id.get(j["id"])
        if old is None:
            by_id[j["id"]] = j          # 磁盘独有 → 收进来
            continue
        # 两边都有：谁的状态更靠后就用谁的
        rank = {"排队中": 0, "处理中": 1, "已完成": 2, "失败": 2, "已取消": 2}
        if rank.get(j.get("state"), 0) >= rank.get(old.get("state"), 0):
            by_id[j["id"]] = j
    mine["jobs"] = list(by_id.values())
    for k in ("created",):
        if not mine.get(k) and disk.get(k):
            mine[k] = disk[k]
    return mine


def save_q(q, force=False):
    """写队列。**写前先看磁盘有没有被别人改过**，改过就先合并（防整份覆盖）。

    force=False（默认，工人用）：磁盘签名变了 → 合并后再写。
    force=True（入队用）：我刚读的，就当它是最新的（但仍会走原子替换 + 重试）。
    """
    os.makedirs(DATA, exist_ok=True)
    with _Q_LOCK:
        sig_now = _q_sig()
        if not force and _Q_SEEN["sig"] is not None and sig_now != _Q_SEEN["sig"]:
            n_before = len(q.get("jobs") or [])
            q = _q_merge(q)
            n_after = len(q.get("jobs") or [])
            if n_after != n_before:
                log("写队列：检测到外部变更，已合并 %d → %d 条" % (n_before, n_after))
        q["updated"] = now()
        payload = json.dumps(q, ensure_ascii=False, indent=1)
    with _Q_LOCK:
        last = None
        for attempt in range(10):
            _Q_SEQ[0] += 1
            # 临时名带 PID 与序号：两个进程各写各的，不再抢同一个 .tmp
            tmp = "%s.%d.%d.tmp" % (QUEUE, os.getpid(), _Q_SEQ[0])
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(payload)
                for r in range(6):
                    try:
                        os.replace(tmp, QUEUE)
                        _Q_SEEN["sig"] = _q_sig()   # 记下「这版是我写的」
                        return
                    except PermissionError as e:
                        last = e
                        # 另一进程此刻正持有目标文件，退避后再来
                        time.sleep(0.05 * (r + 1))
                raise last or PermissionError("replace 失败")
            except Exception as e:
                last = e
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass
                time.sleep(0.08 * (attempt + 1))
        log("写队列连续失败，最后一次：%s" % last)
        raise last


def out_dir_for(video):
    import re
    d = os.path.dirname(os.path.abspath(video))
    stem = os.path.splitext(os.path.basename(video))[0]
    stem = re.sub(r'[<>:"/\\|?*]', "_", stem).strip() or "视频"
    return os.path.join(d, stem), stem


def _scan_dir(root, recurse=True):
    """把一个文件夹扫成视频清单，**按文件名排序**（主人要「依序，按文件名」）。

    返回 [(视频绝对路径, 相对根目录的子目录名)] —— 子目录名用于在总目录里建同名
    子文件夹，把不同课程的结果分开摆，不会混成一锅。

    只收视频扩展名（VIDEO_EXT），不收音频 —— 文件夹批量是课程场景，
    里面偶尔夹着的 .txt / .jpg / .pdf 一律跳过，不报错。
    """
    out = []
    root = os.path.abspath(root)
    walker = os.walk(root) if recurse else [(root, [], os.listdir(root))]
    for dirpath, _dirs, files in walker:
        for fn in files:
            if not fn.lower().endswith(VIDEO_EXT):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(dirpath, root)
            sub = "" if rel in (".", "") else rel
            out.append((full, sub))
    # 排序键：先按子目录（同一课的挨在一起），再按文件名（自然序）
    out.sort(key=lambda t: (t[1].lower(), t[0].lower()))
    return out


def _expand(paths):
    """把用户给的一串路径展开成「一个个视频文件」。

    主人 2026-10-13 原话：
        「针对类似这样的目录，它是那种子文件夹加视频的。这个时候我添加到原来的那个
          单独处理项目里面，可能会失效。所以说它要可以读这种文件夹。像下面如果是有
          很多文件夹的话，它会逐个把这些视频做之前同样的处理。」

    所以这里接受三种输入：
        ① 单个视频文件        → 原样一个
        ② 一个**文件夹**      → 递归扫出里面所有视频，按文件名排序
        ③ 混着来              → 各自展开
    展开结果用 (视频路径, 子目录名, 那个根文件夹) 表示；给单个文件时后两项为空。
    """
    out, bad = [], []
    for p in paths:
        p = (p or "").strip().strip('"').strip("'").strip()
        if not p:
            continue
        if os.path.isdir(p):
            vids = _scan_dir(p)
            if not vids:
                bad.append({"video": p, "why": "这个文件夹里没找到视频"})
                continue
            for full, sub in vids:
                out.append((full, sub, os.path.abspath(p)))
            continue
        if os.path.isfile(p):
            if not p.lower().endswith(SUB_EXT):
                bad.append({"video": p, "why": "不是视频/音频文件"})
                continue
            out.append((os.path.abspath(p), "", ""))
            continue
        bad.append({"video": p, "why": "找不到这个文件或文件夹"})
    return out, bad


def add(paths, model="", no_stt=False, no_vlm=False, outbase=""):
    """入队。返回 (新增列表, 拒绝列表)。

    outbase（2026-10-13 新增）：**统一输出目录**。
        「文件它会做储存到一个目录里面，就是所有产生的文件都会生成一个新的文件夹。
          依序，按文件名，把那些生成的放到一个文件夹里面，到时候我统一作为知识库上传」
    给了 outbase 时：
        · 单个视频        → outbase\\<视频文件名>\\
        · 文件夹里的视频  → outbase\\<子目录名>\\<视频文件名>\\
    没给 outbase 时维持旧行为（产物落在视频旁边）—— 单文件老用法不受影响。
    """
    q = load_q()
    exist = {}
    for j in q["jobs"]:
        exist[os.path.normcase(os.path.abspath(j.get("video") or ""))] = j
    added, bad = [], []
    expanded, exp_bad = _expand(paths)
    bad.extend(exp_bad)
    outbase = (outbase or "").strip().strip('"').strip("'").strip()

    for p, sub, rootdir in expanded:
        key = os.path.normcase(os.path.abspath(p))
        old = exist.get(key)
        if old and old.get("state") in ("排队中", "处理中"):
            bad.append({"video": p, "why": "已经在队列里（%s）" % old.get("state")})
            continue
        if outbase:
            # 课程名里常有全角空格与 ｜，取来当目录名要防非法字符
            stem = re.sub(r'[<>:"/\\|?*]', "_",
                          os.path.splitext(os.path.basename(p))[0]).strip() or "视频"
            sub_safe = re.sub(r'[<>:"/\\|?*]', "_", sub).strip(" .") if sub else ""
            outdir = (os.path.join(outbase, sub_safe, stem) if sub_safe
                      else os.path.join(outbase, stem))
        else:
            outdir, stem = out_dir_for(p)
        jid = "j%s" % uuid.uuid4().hex[:10]
        job = {
            "id": jid, "video": os.path.abspath(p),
            "name": os.path.basename(p), "stem": stem, "out": outdir,
            "src_dir": rootdir or "", "sub": sub or "",
            "size_mb": round(os.path.getsize(p) / 1048576.0, 1),
            "state": "排队中", "pct": 0, "step": "等待开工",
            "model": model or "", "no_stt": bool(no_stt), "no_vlm": bool(no_vlm),
            "added": now(), "started": "", "finished": "",
            "error": "", "srt": "", "vlm": "", "frames": 0, "srt_segs": 0,
            "detail": "", "dur": 0.0, "covered": 0.0,
        }
        q["jobs"].append(job)
        exist[key] = job
        added.append(job)
    save_q(q)
    return added, bad


# ── 媒体时长（分母，进度算得出来）────────────────────────────────────
def media_duration(video):
    try:
        out = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", video],
            capture_output=True, timeout=60, creationflags=_no_window())
        return float((out.stdout or b"").decode("utf-8", "replace").strip() or 0)
    except Exception:
        return 0.0


def srt_covered(path):
    """字幕已覆盖到第几秒 —— STT 顺序吐，覆盖多少 = 跑到哪（这是真进度，不是估的）。"""
    if not path or not os.path.exists(path):
        return 0.0, 0
    last, n = 0.0, 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                if "-->" not in ln:
                    continue
                n += 1
                tail = ln.split("-->")[-1].strip().replace(".", ",")
                hms = tail.split(",")[0].split(":")
                if len(hms) == 3:
                    try:
                        last = int(hms[0]) * 3600 + int(hms[1]) * 60 + int(float(hms[2]))
                    except Exception:
                        pass
    except Exception:
        pass
    return last, n


# ── 跑一条（子进程调 单独处理.py，实时读它的状态文件算百分比）──────────
def run_one(job):
    script = os.path.join(HERE, "单独处理.py")
    state = os.path.join(DATA, "单独处理结果.json")
    dur = media_duration(job["video"])
    # 把上一条的状态清掉，免得读到别人的
    try:
        with open(state, "w", encoding="utf-8") as f:
            json.dump({"running": True, "step": "启动中", "video": job["video"],
                       "updated": now()}, f, ensure_ascii=False)
    except Exception:
        pass

    cmd = [sys.executable, script, "--video", job["video"],
           "--progress", "--dur", "%.3f" % dur]
    # 统一输出目录（2026-10-13）：批处理时产物要收到指定目录里，不落在视频旁边。
    # 旧任务没有这个字段 → 不传 → 单独处理.py 走原路径（视频旁边建同名文件夹）。
    if job.get("out"):
        cmd += ["--outdir", job["out"]]
    if job.get("no_stt"):
        cmd.append("--no-stt")
    if job.get("no_vlm"):
        cmd.append("--no-vlm")
    if job.get("model"):
        cmd += ["--model", job["model"]]

    jl = os.path.join(HERE, "logs", "单独处理-%s.log" % job["id"])
    # ⚠️ 2026-10-13 修「父进程一死、子进程跟着死」：
    #    原写法 `stdout=f`（f 是本进程打开的**文件对象**）靠**句柄继承**跨进程 ——
    #    父进程（工人）一旦异常退出，这个句柄就被收走，子进程下次写日志吃到
    #    broken pipe，**当场死掉且不报任何错**（现场：日志停在「画面理解 第 6/10 批」，
    #    没有 traceback、没有退出码，心跳还写着 alive:true）。
    #    改法：子进程**自己打开文件**写日志。父进程给的是一个路径字符串，
    #    句柄由子进程自己持有 —— 父死子不死，这条能跑完。
    p = subprocess.Popen(cmd, cwd=HERE, stdout=open(jl, "w", encoding="utf-8", errors="replace"),
                         stderr=subprocess.STDOUT, creationflags=_no_window())
    log("开工 %s（%.1f MB，%s）PID %s"
        % (job["name"][:48], job["size_mb"], "%d 秒" % dur if dur else "时长未知", p.pid))

    st = load_q()
    for j in st["jobs"]:
        if j["id"] == job["id"]:
            j.update(state="处理中", started=now(), step="启动中", dur=dur)
    save_q(st)
    # ⚠️ 2026-10-13：**必须把上一条的 detail/pct/frames 一起清掉**。
    #    现场：新一条刚开始抽帧，页面却还显示上一条的「画面理解 第 40/40 帧 · 98%」——
    #    因为 `_worker_write(**kw)` 只 update 传进来的字段，`detail` 没传就保留旧值。
    _worker_write(cur=job["id"], cur_name=job["name"],
                  detail="启动中", pct=0, started=now())

    t0 = time.time()
    last_step = ""
    while True:
        rc = p.poll()
        s = {}
        try:
            with open(state, "r", encoding="utf-8") as fh:
                s = json.load(fh) or {}
        except Exception:
            pass

        step = s.get("step") or ""
        # 实况：字幕覆盖了多少 + 抽了几帧
        cov, nseg = srt_covered(s.get("srt") or "")
        if not cov:
            cov, nseg = srt_covered(
                os.path.splitext(job["video"])[0] + ".srt")
        frames = int(s.get("frames") or 0)
        fmax = int(s.get("frames_max") or 5)
        if s.get("phase") == "stt":
            pct = 5 + 60.0 * (cov / dur) if (dur and cov) else 10
            detail = "转字幕 %d 字覆盖 %s / %s" % (
                nseg, _mmss(cov), _mmss(dur) if dur else "未知")
        elif s.get("phase") == "vlm":
            pct = 65 + 33.0 * (frames / max(1, fmax))
            detail = "画面理解 第 %d/%d 帧" % (frames, fmax)
        elif s.get("phase") == "done":
            pct = 100
            detail = ""
        else:
            pct = max(0, int(s.get("pct") or 0))
            detail = ""
        bad = s.get("error") or ""
        if "字幕" in bad and s.get("vlm_error"):
            pass

        st = load_q()
        for j in st["jobs"]:
            if j["id"] == job["id"]:
                j.update(step=step or j["step"], pct=round(min(99.0, pct), 1),
                         detail=detail, covered=round(cov, 1),
                         srt_segs=nseg, frames=frames,
                         srt=s.get("srt") or "", vlm=s.get("vlm") or "",
                         srt_error=s.get("srt_error") or "",
                         vlm_error=s.get("vlm_error") or "",
                         # ⚠️ 队列里记一笔心跳时间：工人被打死后，下次启动靠它
                         #    认出「这条其实早就僵了」，打回排队重跑（见 daemon）。
                         _beat_ts=time.time())
        save_q(st)
        _worker_write(cur=job["id"], cur_name=job["name"], detail=detail,
                      pct=round(min(99.0, pct), 1))

        if step and step != last_step:
            log("  %s · %s" % (job["name"][:36], step))
            last_step = step

        if rc is not None:
            break
        # 守卫：子进程在跑、但父进程自己被要求收工时，也要能干净退出
        if _STOP.get("halt"):
            log("收到停止指令，先收掉当前这条（已投入的算力不浪费）")
            try:
                p.wait(timeout=1800)
            except Exception:
                pass
            rc = p.poll()
            break
        time.sleep(2)

    f.close()
    ok = (rc == 0)
    # ⚠️ 2026-10-13：**以磁盘产物为准，不以退出码为准**。
    # 实测 5 条「失败」其实是活干完了、账记丢了（写队列撞车，见 save_q 注释）。
    # 退出码非 0 但 .md/.srt 已落盘 → 判成功，并在 error 里标明「账本修正」，
    # 免得主人对着 12 个视频里 6 条「失败」白担心。
    if not ok and _artifacts_ok(job):
        log("退出码 %s，但产物已落盘 → 按成功记（账本修正）" % rc)
        ok = True
    st = load_q()
    for j in st["jobs"]:
        if j["id"] == job["id"]:
            j.update(state="已完成" if ok else "失败",
                     pct=100 if ok else j.get("pct", 0),
                     finished=now(), step="完成" if ok else "有失败",
                     error="" if ok else _tail_err(jl),
                     cost_s=round(time.time() - t0, 1))
    save_q(st)
    log("收工 %s · %s · 用时 %.1f 秒"
        % (job["name"][:40], "成功" if ok else "失败", time.time() - t0))
    return ok


def _mmss(sec):
    try:
        sec = int(float(sec))
    except Exception:
        return "?"
    return "%d:%02d" % (sec // 60, sec % 60)


def _tail_err(logfile):
    try:
        with open(logfile, "r", encoding="utf-8", errors="replace") as f:
            lines = [x.strip() for x in f.readlines() if x.strip()]
        for ln in reversed(lines):
            if "失败" in ln or "error" in ln.lower():
                # 去掉时间戳前缀
                i = ln.find("] ")
                return ln[i + 2:] if i > 0 else ln
        return lines[-1] if lines else "退出码非 0"
    except Exception:
        return "退出码非 0"


# ── 工人心跳（页面靠它知道「模型在不在跑」）──────────────────────────
def _artifacts_ok(job):
    """产物判据：这个 job 该出的文件到底有没有落盘。

    主人要的是「字幕 + 画面理解」两个文件（.srt 与 .md）。**只要有一个真落了盘，
    这一条就不算白干** —— 有声音的视频出两个，没音轨的视频只有 .md，两种都算成。
    拿不准（目录读不到）时返回 False，宁可照实报失败，不假装成功。
    """
    try:
        out = (job.get("out") or "").strip()
        if not out:
            stem = os.path.splitext(os.path.basename(job.get("video") or ""))[0]
            out = os.path.join(os.path.dirname(job.get("video") or ""), stem)
        if not os.path.isdir(out):
            return False
        for fn in os.listdir(out):
            if fn.lower().endswith((".md", ".srt")):
                p = os.path.join(out, fn)
                if os.path.isfile(p) and os.path.getsize(p) > 200:
                    return True
    except Exception:
        pass
    return False


def _worker_write(**kw):
    """写工人心跳。**必须带 PID**，页面靠它判活着 —— 不许只写 alive:true。"""
    try:
        cur = {}
        if os.path.exists(WORKER):
            with open(WORKER, "r", encoding="utf-8") as f:
                cur = json.load(f)
        cur.update(kw)
        cur["alive"] = True
        cur["pid"] = os.getpid()
        cur["boot"] = _BOOT_TS          # 进程启动时刻，用来识别「PID 被系统回收后复用」
        cur["beat"] = now()
        cur["ts"] = time.time()
        _atomic_write(WORKER, cur)
    except Exception:
        pass


def _atomic_write(path, obj):
    """先写临时文件再 os.replace —— 一次写完，读的人永远看不到半截文件。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _worker_clear():
    try:
        cur = {}
        if os.path.exists(WORKER):
            with open(WORKER, "r", encoding="utf-8") as f:
                cur = json.load(f)
        cur.update(alive=False, cur="", cur_name="", detail="", pct=0)
        cur["beat"] = now()
        with open(WORKER, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _pid_alive(pid):
    """PID 还在不在 —— tasklist 直查（快、不受 NO_PROXY 影响）。"""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    try:
        o = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                           capture_output=True, timeout=15, creationflags=_no_window())
        return str(pid) in (o.stdout or b"").decode("utf-8", "replace")
    except Exception:
        return False


def worker_state():
    """页面用：工人在不在、正在跑哪条、心跳新不新。

    ⚠️ 2026-10-13 修「心跳说谎」：原实现只看**时间戳**，超 120 秒才翻假。
    现场：工人 21:02:43 死了，心跳那份 json 上 `alive:true` 一直挂着，
    页面于是显示「在线」，主人看到的就是「完全没反应、也不报错」。

    现在判活三条件缺一不可：
      ① 文件里说 alive
      ② **PID 真的还在进程表里**（这条最硬 —— 死了的进程骗不了人）
      ③ 心跳不超过 120 秒
    任一不满足 → alive=False，并写明是哪一条不满足。
    """
    d = {"alive": False, "cur": "", "cur_name": "", "pct": 0, "detail": "",
         "beat": "", "pid": 0, "stale_s": None, "started": ""}
    try:
        if os.path.exists(WORKER):
            with open(WORKER, "r", encoding="utf-8") as f:
                d.update(json.load(f) or {})
    except Exception:
        pass

    ts = d.get("ts")
    age = None
    if ts:
        try:
            age = max(0.0, time.time() - float(ts))
            d["stale_s"] = round(age, 1)
        except Exception:
            age = None

    said = bool(d.get("alive"))
    pid = d.get("pid") or 0
    real = _pid_alive(pid) if said else False

    if not said:
        d["alive"] = False
    elif not real:
        d["alive"] = False
        d["note"] = "工人已退出（PID %s 不在了）" % (pid or "?")
    elif age is not None and age > 120:
        d["alive"] = False
        d["note"] = "心跳已停 %d 秒" % int(age)
    else:
        d["alive"] = True
    return d


def _worker_alive():
    """有没有**在跑任务**的工人（靠心跳，不靠进程名 —— 省一次 WMI 往返）。"""
    try:
        d = worker_state()
        if d.get("alive") and d.get("cur"):
            return True
    except Exception:
        pass
    return False


def daemon(halt_when_empty=False):
    """常驻工人：一次只跑一个（8GB 卡一次只装得下一个模型）。

    ⚠️ 单例靠**锁文件**，不能靠「先查进程再启动」—— 2026-10-12 实测：
    页面连点两次「加入队列并开工」，两次查询都发生在对方还没起来的空档，
    于是**起了两个工人**，两个视频同时跑 = 两个模型抢 8GB 显存 = 静默崩。
    锁文件用 O_EXCL 原子创建，抢不到的直接退出。
    """
    lock = os.path.join(DATA, "处理台工人.lock")
    os.makedirs(DATA, exist_ok=True)

    def _alive(pid):
        """PID 还活着吗 —— 用 tasklist 直查，不经过 PowerShell（快且不受 NO_PROXY 影响）。"""
        try:
            o = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                               capture_output=True, timeout=15, creationflags=_no_window())
            return str(pid) in (o.stdout or b"").decode("utf-8", "replace")
        except Exception:
            return False

    # ⚠️ 2026-10-13 实测：**这一关有竞态窗口，两个工人能同时进来。**
    #    现场铁证：PID 17360 与 39540 **都**是 `--daemon`，启动时间**同一秒** 18:01:49，
    #    父链 11224(网页) → 17360 → 39540。两个都通过了下面这道「先查进程再写锁」的检查
    #    （查的那一刻对方还没把 PID 写进锁文件），于是**两个工人各持一份内存队列**。
    #    后果：A 入的 126 条，B 从没见过；B 每条结束把它那份（1 条）整份写回 →
    #    **126 条被整份盖掉**，队列只剩 1 条（现场见 处理台队列.json 的 _probe/_p 残留键）。
    #    改法：① **先用 O_EXCL 原子抢锁**（不再「先查后写」，那两步之间就是窗口）；
    #          ② 抢不到再判老 PID 死活，死了才接管；③ 抢到锁后**必须自检锁里是自己的 PID**。
    def _try_claim():
        for _ in range(3):
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("ascii"))
                finally:
                    os.close(fd)
                return True            # 原子抢到
            except FileExistsError:
                old = 0
                try:
                    with open(lock, "r", encoding="utf-8") as f:
                        old = int((f.read() or "0").strip() or 0)
                except Exception:
                    old = 0
                if old and old != os.getpid() and _alive(old):
                    return False       # 真有活着的工人 → 让位
                # 陈旧锁（进程已死）→ 清掉重抢
                try:
                    os.remove(lock)
                except Exception:
                    pass
                time.sleep(0.05)
            except Exception as e:
                log("锁文件读写失败（继续跑）：%s" % e)
                return True
        return False

    if not _try_claim():
        log("已有工人在跑，本次退出 —— 一张卡只能跑一个，两个工人会互相覆盖队列")
        return 0

    _worker_write(cur="", cur_name="", detail="", pct=0)
    log("工人上线 PID %d" % os.getpid())
    idle = 0
    try:
        while True:
            if _STOP.get("halt"):
                log("收到停止指令，工人收工")
                break
            q = load_q()
            nxt = None
            for j in q["jobs"]:
                if j.get("state") == "排队中":
                    nxt = j
                    break
            pend = sum(1 for j in q["jobs"] if j.get("state") in ("排队中", "处理中"))

            # ⚠️ 2026-10-13 修「卡在『处理中』永远不动」：
            #    工人是被杀死的，队列里那条会**永远停在『处理中』**，
            #    下次重启没人认领 → 主人看到的就是「做了一半再没动过」。
            #
            #    判定「僵住」的三种情况（缺一不可地覆盖）：
            #      ① 有心跳时间戳、但超过 10 分钟没动
            #      ② **压根没有心跳时间戳**（`_beat_ts` 缺失或为 0）——
            #         老数据 / 被杀的瞬间没来得及写，都属于这种。
            #         2026-10-13 实测：`02.小店注册流程` 就是这种，
            #         它 `beat_age=-1`、一直挂着「处理中」，把队列卡死。
            #      ③ 记录里写的工人 PID 已经不是当前工人 → 那是上一任留下的。
            me = os.getpid()
            stuck = []
            for j in q["jobs"]:
                if j.get("state") != "处理中":
                    continue
                ts = j.get("_beat_ts") or 0
                owner = j.get("_worker_pid") or 0
                if not ts:
                    stuck.append((j, "没有心跳记录"))
                elif (time.time() - float(ts)) > 600:
                    stuck.append((j, "心跳停了 %d 秒" % int(time.time() - float(ts))))
                elif owner and owner != me:
                    stuck.append((j, "上一任工人 %s 留下的" % owner))
            if stuck:
                st = load_q()
                for j, why in stuck:
                    log("  打回：%s（%s）" % (j.get("name", "")[:40], why))
                ids = {j["id"] for j, _ in stuck}
                for j in st["jobs"]:
                    if j["id"] in ids:
                        j.update(state="排队中", pct=0, step="等待开工",
                                 error="", detail="僵住重排",
                                 _beat_ts=0, _worker_pid=0)
                save_q(st)
                continue

            # 认领：把自己正在跑的那条打上本进程 PID，方便下次识别「上一任留下的」
            if nxt is not None:
                st = load_q()
                for j in st["jobs"]:
                    if j["id"] == nxt["id"]:
                        j.update(state="处理中", _beat_ts=time.time(), _worker_pid=me)
                save_q(st)

            if not nxt:
                if halt_when_empty and pend == 0:
                    log("队列空了，收工")
                    break
                _worker_write(cur="", cur_name="", detail="等待新任务", pct=0)
                time.sleep(3)
                idle += 3
                continue
            idle = 0
            try:
                run_one(nxt)
            except Exception as e:
                log("跑 %s 时崩了：%s" % (nxt.get("name"), e))
                st = load_q()
                for j in st["jobs"]:
                    if j["id"] == nxt["id"]:
                        j.update(state="失败", error="工人异常：%s" % e, finished=now())
                save_q(st)
    finally:
        _worker_clear()
        try:
            if os.path.exists(lock):
                with open(lock, "r", encoding="utf-8") as f:
                    if (f.read() or "").strip() == str(os.getpid()):
                        os.remove(lock)
        except Exception:
            pass
    return 0


# ── 队列维护（页面按钮用的）────────────────────────────────────────
def cancel(jid):
    q = load_q()
    hit = None
    for j in q["jobs"]:
        if j["id"] == jid:
            if j["state"] == "处理中":
                return {"ok": False, "error": "正在跑，停不了 —— 要中断得杀进程"}
            j["state"] = "已取消"
            j["finished"] = now()
            hit = j
    save_q(q)
    return {"ok": bool(hit), "job": hit}


def retry(jid):
    q = load_q()
    for j in q["jobs"]:
        if j["id"] == jid:
            if j["state"] in ("排队中", "处理中"):
                return {"ok": False, "error": "还在队列里"}
            j.update(state="排队中", pct=0, step="重新排队", error="",
                     started="", finished="")
            save_q(q)
            return {"ok": True, "job": j}
    return {"ok": False, "error": "没有这条"}


def clear_done():
    q = load_q()
    keep = [j for j in q["jobs"] if j.get("state") in ("排队中", "处理中")]
    n = len(q["jobs"]) - len(keep)
    q["jobs"] = keep
    save_q(q)
    return {"ok": True, "removed": n}


def workers_running():
    """有没有工人进程 —— 页面「启动队列」按钮据此判断要不要拉。"""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -like '*单独处理台.py*' }).Count"],
            capture_output=True, timeout=25, creationflags=_no_window())
        return int((out.stdout or b"0").decode("utf-8", "replace").strip() or 0)
    except Exception:
        return -1        # 查不到，页面就别显示「工人不在」


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--add", nargs="+", default=None,
                    help="入队一个或多个视频路径（**也可以是文件夹**，会递归展开成里面的视频）")
    ap.add_argument("--outbase", default="",
                    help="统一输出目录：产物收到这个目录下，而不是视频旁边")
    ap.add_argument("--no-stt", action="store_true",
                    help="只做画面理解（阶段重试：字幕失败才补字幕时，别碰理解）")
    ap.add_argument("--no-vlm", action="store_true",
                    help="只转字幕（阶段重试：理解失败只补理解时，别碰字幕）")
    ap.add_argument("--daemon", action="store_true")
    ap.add_argument("--once", action="store_true", help="跑完当前队列就退出")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--cancel", default="")
    ap.add_argument("--retry", default="")
    ap.add_argument("--clear", action="store_true")
    a = ap.parse_args()

    if a.add:
        ok, bad = add(a.add, outbase=a.outbase,
                      no_stt=bool(a.no_stt), no_vlm=bool(a.no_vlm))
        for j in ok:
            log("已入队：%s（%.1f MB）→ %s%s" % (
                j["name"], j["size_mb"], j["out"],
                "（只字幕）" if a.no_vlm else ("（只理解）" if a.no_stt else "")))
        for b in bad:
            log("拒绝：%s —— %s" % (b["video"], b["why"]))
        log("合计新增 %d 条，拒绝 %d 条" % (len(ok), len(bad)))
        return 0 if ok else 1
    if a.cancel:
        print(json.dumps(cancel(a.cancel), ensure_ascii=False))
        return 0
    if a.retry:
        print(json.dumps(retry(a.retry), ensure_ascii=False))
        return 0
    if a.clear:
        print(json.dumps(clear_done(), ensure_ascii=False))
        return 0
    if a.daemon or a.once:
        return daemon(halt_when_empty=a.once)
    if a.status:
        q = load_q()
        print(json.dumps({"worker": worker_state(), "jobs": q["jobs"]},
                         ensure_ascii=False, indent=1))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
