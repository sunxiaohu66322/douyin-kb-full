# -*- coding: utf-8 -*-
"""
逐字稿工作流引擎 —— 主人定的真实流程

    ┌──────────────────────────────────────────────────────────┐
    │ 输入：一条抖音分享文本（含乱码口令前缀，原样）              │
    └──────────────────────┬───────────────────────────────────┘
                           ▼
              ① 豆包提取逐字稿（CDP/Playwright 驱动浏览器）
                 prompt 要求：只给逐字稿，严禁摘要/归纳/解读
                           │
                    ┌──────┴──────┐
                    ▼             ▼
              质量合格 ✅      不合格/无逐字稿 ❌
                    │             │
                    │             ▼
                    │      ② 下载视频 → ③ 本地 STT 转字幕
                    │             │
                    └──────┬──────┘
                           ▼
              ④ 规整进知识库（Obsidian 笔记 + 向量）

**这是主人在 2026-10-05 亲口确认的流程**，不是下载优先。
`doubao_transcribe.py`（2026-06-30 写的）已经实现了 ① 的质量门与重抽，
本模块把 ②③④ 接上，并做成可观察、可续跑、可调的后台任务。

设计约束：
  * **状态落盘**（jobs/*.json），进程重启不丢 —— 挂机跑一夜是主场景
  * **一步一记**，每条的每个阶段都有时间戳与结果，面板按它画进度
  * **豆包优先是省事不是省时间** —— 它成功就完全省掉下载+STT（一条 8 分钟）
"""

import os
import re
import sys
import json
import time
import threading
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DOUYIN_DIR = r"D:\SimonApp\douyin-downloader"
JOBS_DIR = os.path.join(HERE, "工作流任务")
sys.path.insert(0, DOUYIN_DIR)

# 进程级注册表（本模块每个请求会被重新 exec_module，不能放模块级变量）
_KEY = "_dy_workflow_state"
if _KEY not in sys.modules:
    sys.modules[_KEY] = {"jobs": {}, "lock": threading.Lock()}
WS = sys.modules[_KEY]


# ── 任务持久化 ──────────────────────────────────────────────────────────
def _job_path(jid):
    os.makedirs(JOBS_DIR, exist_ok=True)
    return os.path.join(JOBS_DIR, "%s.json" % jid)


def save_job(job):
    try:
        p = _job_path(job["id"])
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
    except Exception as ex:
        print("[工作流] 保存失败: %s" % ex)


def load_job(jid):
    try:
        with open(_job_path(jid), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def list_jobs(limit=20):
    if not os.path.isdir(JOBS_DIR):
        return []
    out = []
    for f in os.listdir(JOBS_DIR):
        if not f.endswith(".json"):
            continue
        try:
            with open(os.path.join(JOBS_DIR, f), "r", encoding="utf-8") as fh:
                j = json.load(fh)
            out.append({
                "id": j.get("id"), "label": j.get("label"),
                "state": j.get("state"), "total": len(j.get("items", [])),
                "counts": _counts(j),
                "started": j.get("started"), "finished": j.get("finished"),
                "mode": j.get("mode"),
            })
        except Exception:
            pass
    out.sort(key=lambda x: x.get("started") or "", reverse=True)
    return out[:limit]


def _counts(job):
    c = {"pending": 0, "doubao": 0, "stt": 0, "done": 0, "failed": 0, "skipped": 0}
    for it in job.get("items", []):
        st = it.get("state") or "pending"
        c[st] = c.get(st, 0) + 1
    return c


# ── 队列来源 ────────────────────────────────────────────────────────────
def parse_share(text):
    """一段分享文本 → 一条条原始口令（**保留乱码前缀**，豆包要原文）。"""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if "douyin.com" in line or "iesdouyin" in line:
            out.append(line)
        else:
            for u in re.findall(r"https?://[^\s<>\"']+", line):
                out.append(u)
    seen, uniq = set(), []
    for x in out:
        k = link_key(x)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(x)
    return uniq


def link_key(text):
    """稳定去重键：抖音短链/id，不拿整行（口令每次都不同）。"""
    m = re.search(
        r"https?://(?:v\.douyin\.com/[A-Za-z0-9_\-]+"
        r"|(?:www\.)?douyin\.com/video/(\d+)"
        r"|(?:www\.)?douyin\.com/note/(\d+))", text or "")
    if m:
        for g in m.groups():
            if g:
                return "id:" + g
        return "short:" + m.group(0).rstrip("/").lower()
    u = re.search(r"https?://[^\s<>\"']+", text or "")
    return "url:" + (u.group(0) if u else (text or "")[:80])


def guess_title(line):
    t = re.sub(r"\s*复制此链接.*", "", line)
    t = re.sub(r"#\s*[^#]+?(?=\s#|$)", "", t)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"^\s*[\d.]+\s+\S+\s+\d+/\d+\s+\S+\s+\S+/?\s*", "", t)  # 去乱码前缀
    t = re.sub(r"\s+", " ", t).strip()
    return t[:90] or line[:80]


# ── 阶段实现 ────────────────────────────────────────────────────────────
def _log(item, stage, msg, ok=None):
    item.setdefault("log", []).append({
        "t": datetime.now().strftime("%H:%M:%S"),
        "stage": stage, "msg": msg, "ok": ok,
    })
    item["log"] = item["log"][-80:]


# 豆包/浏览器动作统一走 douyin venv（playwright 只装在那里）
BROWSER_PY = r"F:\pyenvs\douyin\Scripts\python.exe"
DOUBAO_RUNNER = os.path.join(HERE, "_豆包单条.py")


def _run_browser_script(script, args, timeout=300):
    """在 douyin venv 里跑一个脚本，返回 (rc, stdout, stderr)。

    为什么要跨解释器：9100 服务跑在 Python 3.13，而 playwright 只装在
    F:\\pyenvs\\douyin。在 3.13 里 import playwright 直接 ModuleNotFoundError。
    """
    import subprocess
    py = BROWSER_PY if os.path.exists(BROWSER_PY) else sys.executable
    cmd = [py, script] + list(args)
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, cwd=DOUYIN_DIR,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return -9, "", "超时 %s 秒" % timeout
    except Exception as ex:
        return -1, "", str(ex)


def stage_doubao(item, timeout=240, cdp_port=None):
    """① 豆包提取逐字稿。成功返回文本，失败返回 None。

    走子进程（douyin venv）调 `_豆包单条.py`；子进程**默认接管主人的浏览器**
    （Tabbit，:9333）而不是自己开一个 —— 这样登录态是现成的。
    """
    if not os.path.exists(DOUBAO_RUNNER):
        _log(item, "doubao", "找不到 %s" % os.path.basename(DOUBAO_RUNNER), False)
        return None
    args = ["--share", item["raw"], "--timeout", str(timeout)]
    if cdp_port is not None:
        args += ["--cdp", str(cdp_port)]
    rc, out, err = _run_browser_script(
        DOUBAO_RUNNER, args, timeout=timeout + 180)
    text = ""
    reason = ""
    for line in (out or "").splitlines():
        if line.startswith("TRANSCRIPT_JSON:"):
            try:
                d = json.loads(line[len("TRANSCRIPT_JSON:"):])
                text = d.get("text") or ""
                reason = d.get("reason") or ""
            except Exception:
                pass
    if rc == 0 and text:
        _log(item, "doubao", "✅ 豆包给了逐字稿（%d 字）" % len(text), True)
        return text
    if rc == 2:
        _log(item, "doubao", "豆包未登录 → 请在浏览器里登录豆包（%s）" % reason, False)
    elif reason:
        _log(item, "doubao", "豆包未通过（%s）→ 转本地" % reason[:100], False)
    elif rc != 0:
        tail = (err or out or "").strip().splitlines()
        _log(item, "doubao", "豆包失败：%s" % (tail[-1][:120] if tail else "未知"), False)
    return None


def stage_download_stt(item, out_dir):
    """②③ 下载视频 + 本地 STT 转字幕。返回 (文本, 视频路径, 字幕路径)。"""
    try:
        import douyin_cli_pipeline as D
    except Exception as ex:
        _log(item, "stt", "下载模块加载失败: %s" % ex, False)
        return None, None, None
    _log(item, "stt", "开始下载视频…")
    try:
        r = D.pipeline(item["raw"])
    except Exception as ex:
        _log(item, "stt", "下载异常: %s" % ex, False)
        return None, None, None
    vp, sp = r.get("video_path"), r.get("subtitle_path")
    if vp:
        item["video_path"] = vp
    if sp:
        item["srt_path"] = sp
        try:
            txt = _read_srt(sp)
            if txt:
                _log(item, "stt", "✅ 本地 STT 出字幕（%d 字）" % len(txt), True)
                return txt, vp, sp
        except Exception as ex:
            _log(item, "stt", "读字幕失败: %s" % ex, False)
    err = r.get("error") or "未产出字幕"
    _log(item, "stt", "下载/转写失败: %s" % err, False)
    return None, vp, sp


def _read_srt(path):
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


def stage_kb(item, text, source):
    """④ 规整进知识库（Obsidian 笔记 + 向量）。"""
    try:
        import importlib.util as iu
        p = os.path.join(HERE, "抖音面板路由.py")
        sp = iu.spec_from_file_location("_wfroute", p)
        m = iu.module_from_spec(sp)
        sp.loader.exec_module(m)
        res = m.sync_result_to_kb({
            "subtitle_path": item.get("srt_path") or "",
            "video_path": item.get("video_path") or "",
            "url": item.get("url") or "",
            "desc": item.get("title") or "",
            "title": item.get("title") or "",
            "folder": item.get("folder") or "ai",
            "transcript": text,
            "author": "", "summary": "",
        })
    except Exception as ex:
        _log(item, "kb", "写知识库失败: %s" % ex, False)
        return False
    item["note_path"] = res.get("note") or ""
    _log(item, "kb", "✅ 已进知识库 %s" % (res.get("note") or ""), True)
    return True


# ── 主循环 ──────────────────────────────────────────────────────────────
def run_job(jid, doubao_first=True, doubao_timeout=240, limit=0, cdp_port=None):
    """跑一个任务。在后台线程里执行。"""
    job = load_job(jid)
    if not job:
        return
    job["state"] = "running"
    job["started"] = job.get("started") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_job(job)
    out_dir = job.get("out_dir") or r"J:\抖音视频"

    items = job["items"]
    if limit:
        items = items[:limit]
    for idx, item in enumerate(items, 1):
        if job.get("stop"):
            job["state"] = "stopped"
            save_job(job)
            return
        if item.get("state") in ("done", "skipped"):
            continue
        job["current"] = idx
        item["state"] = "running"
        item.setdefault("stage", {})
        save_job(job)

        text = None
        source = ""

        # ① 豆包优先
        if doubao_first:
            item["stage"]["doubao"] = "running"
            save_job(job)
            t0 = time.time()
            text = stage_doubao(item, timeout=doubao_timeout, cdp_port=cdp_port)
            item["stage"]["doubao"] = "ok" if text else "fail"
            item["doubao_ms"] = int((time.time() - t0) * 1000)
            if text:
                source = "doubao"
            save_job(job)

        # ②③ 豆包不行 → 下载 + 本地 STT
        if not text:
            item["stage"]["stt"] = "running"
            save_job(job)
            t0 = time.time()
            text, vp, sp = stage_download_stt(item, out_dir)
            item["stage"]["stt"] = "ok" if text else "fail"
            item["stt_ms"] = int((time.time() - t0) * 1000)
            if text:
                source = "stt"
            save_job(job)

        # ④ 进知识库
        if text:
            item["transcript"] = text
            item["source"] = source
            item["chars"] = len(text)
            item["stage"]["kb"] = "running"
            save_job(job)
            ok = stage_kb(item, text, source)
            item["stage"]["kb"] = "ok" if ok else "fail"
            item["state"] = "done" if ok else "failed"
            if not ok:
                item["error"] = "写知识库失败"
        else:
            item["state"] = "failed"
            item["error"] = "豆包没给逐字稿，本地下载+STT 也没成功"
        item["finished"] = datetime.now().strftime("%H:%M:%S")
        save_job(job)

    job["state"] = "done"
    job["finished"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    job["current"] = 0
    save_job(job)


def start_job(label, texts, mode="doubao_first", folder="ai",
              doubao_timeout=240, limit=0, out_dir=None, cdp_port=None):
    """建一个任务并后台开跑。返回 job dict。"""
    lines = parse_share("\n".join(texts) if isinstance(texts, list) else texts)
    if not lines:
        return {"ok": False, "error": "没找到链接"}
    jid = "wf" + datetime.now().strftime("%Y%m%d-%H%M%S")
    job = {
        "id": jid, "label": label or ("逐字稿 %d 条" % len(lines)),
        "mode": mode, "folder": folder, "out_dir": out_dir or r"J:\抖音视频",
        "state": "queued", "stop": False, "current": 0,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "started": "", "finished": "",
        "items": [{
            "raw": ln, "url": (re.search(r"https?://\S+", ln) or [""])[0]
                   if re.search(r"https?://\S+", ln) else "",
            "key": link_key(ln), "title": guess_title(ln),
            "folder": folder, "state": "pending", "stage": {},
            "log": [], "chars": 0, "source": "", "error": "",
            "video_path": "", "srt_path": "", "note_path": "",
        } for ln in lines],
    }
    save_job(job)
    with WS["lock"]:
        WS["jobs"][jid] = job
    th = threading.Thread(target=run_job, kwargs={
        "jid": jid, "doubao_first": (mode == "doubao_first"),
        "doubao_timeout": doubao_timeout, "limit": limit,
        "cdp_port": cdp_port}, daemon=True)
    th.start()
    return {"ok": True, "job": job}


def stop_job(jid):
    job = load_job(jid)
    if not job:
        return {"ok": False, "error": "没有这个任务"}
    job["stop"] = True
    save_job(job)
    return {"ok": True, "note": "已请求停止，跑完当前这条就停"}
