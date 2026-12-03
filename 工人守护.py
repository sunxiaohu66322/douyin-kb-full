# -*- coding: utf-8 -*-
"""工人守护 —— 盯着处理台工人的死活，死了就拉起来接着跑。

主人原话（2026-10-13）：
    「要有一个维持住这个项目的一个程序啊，别到时候程序出错了，停掉了就停掉了。
      它应该会检测程序状态，有问题的话会把整个模型重新拉起来，按照之前的进度接着跑。
      而且注意这个项目写的时候不要有那种弹窗端口，直接后台运行」

它做三件事，**只这三件**：

  ① 工人不在 → 拉起来（`单独处理台.py --daemon`），接着跑队列里剩下的
  ② 模型服务不在 → 拉起来（STT 9977 / VLM 8080 或 11434）
  ③ 队列里那条「处理中」僵了 → 打回「排队中」，让工人重跑

⚠️ 三条设计约束（都是被坑出来的）
  · **不常驻**：由计划任务每 5 分钟叫一次，跑完就退。常驻的东西崩了没人知道
    （本机「知识库整理」当年就是这么死 14 天的）。
  · **不弹窗**：所有子进程一律 `CREATE_NO_WINDOW`，且**不重定向**（重定向要靠
    启动它的进程喂管道，那个进程一退子进程就吃 broken pipe 静默而死 ——
    2026-10-05 ComfyUI、2026-10-13 处理台工人，同一个病）。
  · **不重复拉起**：靠 `处理台工人.lock` 单例，抢不到锁的工人自己会退。

诊断：

    python 工人守护.py --check       # 只看不拉（体检）
    python 工人守护.py               # 体检 + 该拉的拉起来

日志：logs\\工人守护.log
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
LOGS = os.path.join(HERE, "logs")
QUEUE = os.path.join(DATA, "处理台队列.json")
WORKER = os.path.join(DATA, "处理台工人.json")
LOCK = os.path.join(DATA, "处理台工人.lock")
DLOG = os.path.join(LOGS, "工人守护.log")
TAB = os.path.join(HERE, "单独处理台.py")

# 这两个是「工人干活要用的」外部服务
STT = "http://127.0.0.1:9977"
# 视觉后端候选 —— **顺序就是优先级**，与 视频知识库\视觉后端.py 的 BACKENDS 一致。
# ⚠️ 2026-10-16 修：原来这里只有 [11434, 8080]，**8B 的 8081 根本不在里面** ——
#    于是「8B 在跑」时守护仍报「VLM 不在」，工人照旧往 Ollama 那条腿发请求。
#    现在两条腿都认，8081 排第一（它是当前默认）。
VLM_CAND = ["http://127.0.0.1:8081", "http://127.0.0.1:11434", "http://127.0.0.1:8080"]
# 8081 这条腿要的是**模型在里面**（/v1/models），不是端口活着 —— 只探端口会在
# 「进程起了但模型没加载完」时误判为可用。
VLM_LLAMACPP = "http://127.0.0.1:8081"
VLM_实例_KEY = "qwen3vl8b"

# 判定「这条僵住了」的阈值（秒）—— 一条视频最长约 15 分钟，给足余量
STUCK_S = 600
BEAT_STALE_S = 180


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(*a):
    line = "[%s] %s" % (now(), " ".join(str(x) for x in a))
    print(line, flush=True)
    try:
        os.makedirs(LOGS, exist_ok=True)
        # 单文件超 2MB 轮转，免得日志无限长
        if os.path.exists(DLOG) and os.path.getsize(DLOG) > 2 * 1024 * 1024:
            try:
                os.replace(DLOG, DLOG + ".old")
            except Exception:
                pass
        with open(DLOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tool_ok():
    """开工前先确认 ffmpeg / ffprobe 真能调起来。

    ⚠️ 2026-10-13：就是因为没这一关，守护拉起工人后**每条 2 秒失败、连废 12 条**，
    主人看到的是「进度条在动、但每条都标失败」。
    PATH 里那个含中文的 ffmpeg 目录，在守护拉起的进程里解析不出来 —— 见
    单独处理.py 的 `_resolve_tool()`。这里用**同一个解析逻辑**先验一遍。
    """
    py = sys.executable
    code = (
        "import importlib.util,sys,os,subprocess\n"
        "spec=importlib.util.spec_from_file_location('s', r'%s')\n"
        "m=importlib.util.module_from_spec(spec)\n"
        "sys.modules['s']=m\n"
        "spec.loader.exec_module(m)\n"
        "ok=True\n"
        "for name,exe in (('ffmpeg',m.FFMPEG),('ffprobe',m.FFPROBE)):\n"
        "    try:\n"
        "        p=subprocess.run([exe,'-version'],capture_output=True,timeout=30)\n"
        "        good=(p.returncode==0)\n"
        "    except Exception:\n"
        "        good=False\n"
        "    print(('OK ' if good else 'BAD ')+name+' -> '+str(exe))\n"
        "    ok=ok and good\n"
        "sys.exit(0 if ok else 1)\n"
    ) % os.path.join(HERE, "单独处理.py")
    try:
        p = subprocess.run([py, "-c", code], capture_output=True, timeout=120,
                           creationflags=no_window())
        out = (p.stdout or b"").decode("utf-8", "replace").strip()
        return p.returncode == 0, out
    except Exception as e:
        return False, "自检跑不起来：%s" % e


def pid_alive(pid):
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    try:
        o = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                           capture_output=True, timeout=15,
                           creationflags=no_window())
        return str(pid) in (o.stdout or b"").decode("utf-8", "replace")
    except Exception:
        return False


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def atomic_write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def http_ok(url, timeout=4):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= getattr(r, "status", 200) < 400
    except Exception:
        return False


# ── ① 工人 ──────────────────────────────────────────────────────────────
def worker_status():
    """工人到底在不在。**三条件缺一不可** —— 只看心跳文件会骗人。"""
    d = read_json(WORKER, {}) or {}
    pid = d.get("pid") or 0
    said = bool(d.get("alive"))
    real = pid_alive(pid) if said else False
    ts = d.get("ts") or 0
    age = round(time.time() - float(ts), 1) if ts else None

    ok = bool(said and real and (age is not None and age <= BEAT_STALE_S))
    why = ""
    if not said:
        why = "心跳文件说没在跑"
    elif not real:
        why = "PID %s 已不在进程表" % (pid or "?")
    elif age is None or age > BEAT_STALE_S:
        why = "心跳停了 %s 秒" % age
    return {"alive": ok, "pid": pid, "age": age, "why": why,
            "cur_name": d.get("cur_name") or "", "detail": d.get("detail") or ""}


def start_worker():
    """拉起工人。**直接跑脚本、不带任何包装** —— 包装层会被 cmd 引号地狱坑死。

    ⚠️ 这里**故意不重定向 stdout/stderr**：让子进程自己带着自己的控制台句柄
    （CREATE_NO_WINDOW 保证不弹窗）。父进程退出后它照样活。
    """
    if not os.path.exists(TAB):
        log("找不到处理台脚本：%s" % TAB)
        return None
    cmd = [sys.executable, TAB, "--daemon"]
    try:
        p = subprocess.Popen(cmd, cwd=HERE,
                             stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             creationflags=no_window())
        log("已拉起工人 PID %d" % p.pid)
        return p.pid
    except Exception as e:
        log("拉起工人失败：%s" % e)
        return None


# ── ② 模型服务 ──────────────────────────────────────────────────────────
def model_status():
    """STT 与 VLM 各在不在。

    ⚠️ 2026-10-16：8081（8B）与 11434（2B）**两条腿都认**，
    但判据不同 —— 8081 必须 `/v1/models` 里真有模型（只看端口会在
    「进程起了、权重还在加载」时误报可用），11434 看 /api/tags。
    """
    stt = http_ok(STT + "/", 3)
    vlm = None
    for u in VLM_CAND:
        if u == VLM_LLAMACPP:
            j = _get_json(u + "/v1/models", 4)
            if j and (j.get("data") or []):
                vlm = u
                break
            continue
        if http_ok(u + "/api/tags", 4):
            vlm = u
            break
    return {"stt": stt, "vlm": vlm}


def _get_json(url, timeout=5):
    """取一个 JSON。绕代理 —— 本会话 NO_PROXY 里那条畸形的 [::1] 会让 urllib 直接抛。"""
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:                                       # noqa: BLE001
        return None


def start_vlm():
    """把视觉后端拉起来 —— 走 视频知识库\\视觉后端.py 的 ensure_up（唯一判定处）。

    为什么不在本文件里直接拼命令行：8GB 卡上「起 8B 之前要先腾走别的模型」，
    这套互斥逻辑只有 实例.py 一份（AGENTS.md 铁律 4：判断只有一份）。
    """
    vk = os.path.join(os.path.dirname(HERE), "视频知识库", "视觉后端.py")
    if not os.path.exists(vk):
        log("找不到视觉后端入口：%s" % vk)
        return False
    try:
        p = subprocess.run([sys.executable, vk, "up"],
                           capture_output=True, timeout=300,
                           creationflags=no_window())
        out = ((p.stdout or b"") + (p.stderr or b"")).decode("utf-8", "replace")
        for ln in (out or "").strip().splitlines()[-6:]:
            log("  视觉后端 " + ln)
        return p.returncode == 0 and model_status()["vlm"] is not None
    except Exception as e:                                  # noqa: BLE001
        log("拉起视觉后端失败：%s" % e)
        return False


def start_stt():
    """拉起字幕服务。启动器优先；没有就直连 exe。"""
    cands = [
        r"D:\SimonApp\douyin-downloader\_启动STT.cmd",
        r"F:\stt-20250805\stt-server.exe",
    ]
    for c in cands:
        if os.path.exists(c):
            try:
                subprocess.Popen([c], cwd=os.path.dirname(c),
                                 stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 creationflags=no_window())
                log("已拉起 STT：%s" % c)
                return True
            except Exception as e:
                log("拉起 STT 失败（%s）：%s" % (c, e))
    log("找不到 STT 启动器，跳过（字幕那步会自己跳过，不影响画面理解）")
    return False


# ── ③ 僵住的任务 ────────────────────────────────────────────────────────
def requeue_stuck(dry=False):
    """把「处理中」但心跳早已不动的条目打回「排队中」。"""
    q = read_json(QUEUE)
    if not isinstance(q, dict) or not isinstance(q.get("jobs"), list):
        return 0
    n = 0
    for j in q["jobs"]:
        if j.get("state") != "处理中":
            continue
        ts = j.get("_beat_ts") or 0
        if ts and (time.time() - float(ts)) > STUCK_S:
            if not dry:
                j.update(state="排队中", pct=0, step="等待开工",
                         error="", detail="守护打回重排")
            n += 1
            log("  打回：%s（停在 %s 已 %d 秒）"
                % (j.get("name", "")[:40], j.get("step", ""),
                   int(time.time() - float(ts))))
    if n and not dry:
        atomic_write(QUEUE, q)
    return n


def queue_stat():
    q = read_json(QUEUE, {}) or {}
    jobs = q.get("jobs") or []
    st = {}
    for j in jobs:
        k = j.get("state") or "?"
        st[k] = st.get(k, 0) + 1
    return len(jobs), st


# ── main ────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只看不拉（体检）")
    ap.add_argument("--quiet", action="store_true", help="只在有问题时写日志")
    a = ap.parse_args()

    total, st = queue_stat()
    ws = worker_status()
    ms = model_status()

    pend = st.get("排队中", 0)
    busy = st.get("处理中", 0)

    if not a.quiet:
        log("体检：队列 %d 条 %s ｜ 工人 %s ｜ STT %s ｜ VLM %s"
            % (total, st, "在线 PID %s" % ws["pid"] if ws["alive"] else "不在（%s）" % ws["why"],
               "在线" if ms["stt"] else "不在", ms["vlm"] or "不在"))

    # 队列空了就什么都别做 —— 不打扰
    if pend == 0 and busy == 0:
        if not a.quiet:
            log("队列没有待办，收工")
        return 0

    acted = False

    # ① 僵住的重排
    n = requeue_stuck(dry=a.check)
    if n:
        acted = True
        if not a.check:
            log("已把 %d 条僵住的任务打回排队" % n)

    # ② 模型服务
    if not a.check:
        # ★2026-11-10 总开关唯一（主人当轮指令）：拉起前先认 19301 总停用闸，
        #   有闸就跳过本轮并记一行日志，别静默；不读闸会把手动关掉的腿又拉回来。
        _stop_dir = r"J:\AI\state\停用"

        def _stopped(key):
            return os.path.exists(os.path.join(_stop_dir, key + ".stop"))

        if not ms["stt"]:
            if _stopped("stt"):
                log("STT 9977 不在，但 stt.stop 总停用闸在 → 本轮跳过，不拉起")
            else:
                log("STT 9977 不在 → 拉起")
                start_stt()
        if not ms["vlm"]:
            # 视觉两条腿（8081 8B / 11434 Ollama）各自的停用闸都算数。
            if _stopped("ollama") or _stopped("llamacpp-qwen3vl8b"):
                log("视觉后端不在，但 ollama/8B 总停用闸在 → 本轮跳过，不拉起")
            else:
                # 2026-10-16 改：以前这里只写一行「交给模型守卫」，等于**没人管**。
                # 现在真去拉 —— 走 视觉后端.py 的 ensure_up（它会先腾走别的模型）。
                log("视觉后端不在（8081/11434 都没就绪）→ 拉起 8B")
                if start_vlm():
                    log("视觉后端已就绪：%s" % (model_status()["vlm"] or ""))
                else:
                    log("⚠️ 视觉后端没拉起来 —— 画面理解那步会失败，队列先别放活儿")
        elif not a.quiet:
            log("视觉后端在跑：%s" % ms["vlm"])

    # ③ 工人
    if not ws["alive"]:
        if a.check:
            log("工人不在（%s）—— 体检模式不动作" % ws["why"])
        else:
            # 先自检工具链 —— 缺 ffmpeg 就**不许**拉起工人，
            # 否则只会重复「每条 2 秒失败、连废一批」那种事故。
            good, detail = tool_ok()
            for ln in (detail or "").splitlines():
                log("  工具链 " + ln)
            if not good:
                log("⚠️ 工具链不齐（上面标 BAD 的那个）→ 不拉起工人，"
                    "免得又空转烧记录。请先修 ffmpeg 路径。")
                return 2
            log("工人不在（%s）→ 拉起" % ws["why"])
            start_worker()
            acted = True
    elif not a.quiet:
        log("工人在跑：%s ｜ %s" % (ws["cur_name"] or "(空闲)", ws["detail"] or ""))

    return 0


if __name__ == "__main__":
    sys.exit(main())
