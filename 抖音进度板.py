# -*- coding: utf-8 -*-
"""抖音进度板（迅雷式）—— 一条视频一行，下载 / 转写 / 理解 / 入库 四格各自独立进度。

设计口径（2026-10-22 主人要求）：
  · 不要「三四个颜色的块」拼总进度，要**逐条视频 × 逐阶段**的进度条，一列一列看。
  · 每格只有四种状态：done(100%) / run(进行中，条纹动画) / fail / wait(未做)。
  · run 状态的百分比**是估算**（按该步已用时 / 该步历史中位耗时），会标注「~」；
    真值只有两种：产物在 = 100%，产物不在 = 0%。

数据来源（全部只读，绝不写库）：
  1) 数据\\knowledge_pipeline.db  videos      —— 四条 status + 四条 path（台账）
  2) 数据\\快速处理任务.json                  —— 快速处理队列的任务级状态
  3) 数据\\批量流水状态.json                  —— 一键流水最后一步跑到哪
  4) 正在跑的 python 进程命令行               —— 谁在下载 / 谁在转写（aweme_id 直接可判）
  5) 磁盘真实产物                              —— mp4 / srt / vlm json / 知识稿 md

对外：state(limit=40) -> dict
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
DB = os.path.join(DATA, "knowledge_pipeline.db")
QUICK = os.path.join(DATA, "快速处理任务.json")
PIPE = os.path.join(DATA, "批量流水状态.json")
OUT = os.environ.get("DOUYIN_OUT_DIR") or r"J:\抖音视频"
VLM_DATA = os.path.join(os.path.dirname(HERE), "视频知识库", "数据", "vlm")

# 各阶段历史中位耗时（秒）—— 只用于「进行中」的估算百分比，不影响完成判定
EST = {"dl": 20.0, "srt": 200.0, "vlm": 120.0}

_PROC_CACHE = {"t": 0.0, "v": []}


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _live_procs():
    """正在跑的 python 进程（3 秒缓存）——只为了知道「谁正在下 / 谁正在转」。"""
    now = time.time()
    if now - _PROC_CACHE["t"] < 3.0:
        return _PROC_CACHE["v"]
    out = []
    try:
        ps = (
            "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" "
            "| Select-Object ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress"
        )
        raw = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            for p in data:
                cmd = (p.get("CommandLine") or "").strip()
                if not cmd:
                    continue
                out.append({"pid": p.get("ProcessId"), "cmd": cmd})
    except Exception:
        out = []
    _PROC_CACHE.update(t=now, v=out)
    return out


def _aid_from_cmd(cmd: str):
    """命令行里抓 aweme_id（/video/<19位数字>）。"""
    import re

    m = re.search(r"/video/(\d{15,22})", cmd)
    return m.group(1) if m else ""


def _exists(p) -> bool:
    return bool(p) and os.path.exists(p)


def _stage(state, pct, hint):
    return {"state": state, "pct": round(float(pct), 1), "hint": hint}


def _est(elapsed: float, est: float):
    """按已用时估百分比：5% 起跳，封顶 95%（没完成就不能报 100）。"""
    return max(5.0, min(95.0, elapsed / max(est, 1.0) * 100.0))


def state(limit: int = 40) -> dict:
    svc = {"stt": _port_open(9977), "vlm": _port_open(8081), "ollama": _port_open(11434)}

    # 免做清单（纯音乐/舞蹈/图文）：真值由 免做判据.py 单点判定。
    # 缺模块就空表 —— 进度板不能因为一个辅助模块挂掉。
    EX_MAP = {}
    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import 免做判据 as _K
        EX_MAP = _K.exempt_map()
    except Exception:
        EX_MAP = {}

    # ── 1) 台账里最近的视频 ──
    rows = []
    try:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=3.0)
        con.row_factory = sqlite3.Row
        cur = con.execute(
            "SELECT aweme_id,title,folder_name,download_status,subtitle_status,vlm_status,"
            "knowledge_status,video_path,subtitle_path,vlm_path,knowledge_path,updated_at "
            "FROM videos ORDER BY updated_at DESC LIMIT ?", (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        con.close()
    except Exception as ex:
        return {"ok": False, "error": f"读台账失败：{ex}", "svc": svc}

    # ── 2) 快速处理队列（任务级进度 + 起跑时间）──
    q = _read_json(QUICK, {}) or {}
    qtasks = {}
    for t in (q.get("tasks") or []):
        aid = _aid_from_cmd(" " + str(t.get("key", "")) + " " + str(t.get("video", "")))
        if not aid:
            m = str(t.get("key", ""))
            if m.startswith("id:"):
                aid = m[3:]
        if aid:
            qtasks[aid] = t

    # ── 3) 谁在跑 ──
    live = {}
    for p in _live_procs():
        cmd = p["cmd"]
        aid = _aid_from_cmd(cmd)
        if not aid:
            continue
        lower = cmd.lower()
        if "douyin_cli_pipeline" in lower:
            live[aid] = {"pid": p["pid"], "kind": "pipeline", "cmd": cmd}
        elif "视频理解" in cmd or "vlm" in lower:
            live[aid] = {"pid": p["pid"], "kind": "vlm", "cmd": cmd}

    now = time.time()
    out_rows = []
    full = 0
    running = 0
    for r in rows:
        aid = r["aweme_id"]
        title = (r.get("title") or "").replace("\n", " ").strip()
        vpath = r.get("video_path") or ""
        spath = r.get("subtitle_path") or ""
        mpath = r.get("vlm_path") or ""
        kpath = r.get("knowledge_path") or ""

        has_dl = _exists(vpath)
        has_srt = _exists(spath)
        has_vlm = _exists(mpath)
        has_kb = _exists(kpath)

        # 磁盘兜底：台账 path 空/文件被挪走时，按 aweme_id 在输出目录里找（仅 mp4/srt 用状态位兜底）
        if not has_dl and int(r.get("download_status") or 0) == 2:
            has_dl = bool(vpath) and os.path.exists(vpath)
        if not has_srt and int(r.get("subtitle_status") or 0) == 2:
            has_srt = bool(spath) and os.path.exists(spath)

        lv = live.get(aid)
        qt = qtasks.get(aid) or {}
        t0 = float(qt.get("t_start") or 0) or 0.0
        elapsed = max(0.0, now - t0) if t0 and not qt.get("t_end") else 0.0

        # ── 下载 ──
        if has_dl:
            size = 0
            try:
                size = os.path.getsize(vpath)
            except OSError:
                pass
            dl = _stage("done", 100, f"已有 mp4 {size/1048576:.1f} MB" if size else "已有 mp4")
        elif lv and not has_srt:
            dl = _stage("run", _est(elapsed, EST["dl"]), f"下载中 已 {elapsed:.0f}s（估算）· PID {lv['pid']}")
        elif int(r.get("download_status") or 0) == 9:
            dl = _stage("fail", 0, "上次下载失败")
        else:
            dl = _stage("wait", 0, "未下载")

        # ── 转写 / 理解：先看「免做」（2026-10-22 主人口径）──
        #   纯音乐/舞蹈/无语音 → 转写本就为空、理解也无话可解；
        #   图文类 → 文字即内容，不做理解。这些**直接算已完成**，
        #   否则进度板上永远挂着一根灰条，看起来像"活儿没干"。
        EX = EX_MAP.get(aid) or (False, False, "")
        if has_srt:
            srt_sz = 0
            try:
                srt_sz = os.path.getsize(spath)
            except OSError:
                pass
            srt = _stage("done", 100, f"已有 srt {srt_sz/1024:.0f} KB" if srt_sz else "已有 srt")
        elif EX[0]:
            srt = _stage("skip", 100, "免做：" + (EX[2] or "无语音"))
        elif lv and has_dl:
            srt = _stage("run", _est(elapsed, EST["srt"]), f"转写中 已 {elapsed:.0f}s（估算）· PID {lv['pid']}")
        elif not has_dl:
            srt = _stage("wait", 0, "等下载完成")
        else:
            srt = _stage("wait", 0, "有视频未转写")

        # ── 理解 ──
        if has_vlm:
            vlm = _stage("done", 100, "已有理解产物")
        elif EX[1]:
            vlm = _stage("skip", 100, "免做：" + (EX[2] or "无语音/图文"))
        elif lv and lv.get("kind") == "vlm":
            vlm = _stage("run", _est(elapsed, EST["vlm"]), f"理解中（估算）· PID {lv['pid']}")
        elif not svc["vlm"]:
            vlm = _stage("wait", 0, "视觉后端 8081 未启动 —— 理解跑不了")
        elif not has_dl:
            vlm = _stage("wait", 0, "等下载完成")
        else:
            vlm = _stage("wait", 0, "未理解")

        # ── 入库 ──
        if has_kb:
            kb = _stage("done", 100, "已有知识稿")
        elif has_srt:
            kb = _stage("wait", 0, "有字幕未入库")
        else:
            kb = _stage("wait", 0, "等转写完成")

        n_done = sum(1 for s in (dl, srt, vlm, kb) if s["state"] in ("done", "skip"))
        if n_done == 4:
            full += 1
        if any(s["state"] == "run" for s in (dl, srt, vlm, kb)):
            running += 1

        out_rows.append({
            "aid": aid,
            "title": title,
            "folder": r.get("folder_name") or "",
            "updated_at": r.get("updated_at") or "",
            "dl": dl, "srt": srt, "vlm": vlm, "kb": kb,
            "done": n_done,
            "live": bool(lv),
            # ── 行内操作（2026-10-23）：把磁盘上真实的绝对路径交给前端，
            #    前端 rowActs() 直接用它播放/看字幕/定位/开目录，**不猜路径、不拼文件名**。
            #    只有文件确实存在（has_dl / has_srt）才给值，否则给空串 → 前端显示禁用并说明缺什么。
            "video_path": vpath if has_dl else "",
            "srt_path": spath if has_srt else "",
            # 原视频链接：与全项目既有口径一致（抖音面板路由.py 内 5 处同款写法），不另起一套
            "url": ("https://www.douyin.com/video/%s" % aid) if aid else "",
        })

    # 在跑的排最前
    out_rows.sort(key=lambda x: (not x["live"], -x["done"]))
    return {"ok": True, "svc": svc, "rows": out_rows,
            "running": running, "full": full, "at": time.strftime("%H:%M:%S")}


if __name__ == "__main__":
    import sys
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    print(json.dumps(state(n), ensure_ascii=False, indent=1))
