# -*- coding: utf-8 -*-
"""分享链接快速处理（2026-10-20 主人指令）。

主人的原话：粘贴分享口令 → 立刻下载 → 转出字幕 → 看得到每条到哪一步、产物在哪。
与收藏夹一键流水**互相独立**：不扫收藏夹、不进知识库、不跑视频理解；
共享下载器与 STT 资源时与一键流水互斥（双向都挡）。

真源：数据\\快速处理任务.json（每任务独立 id/状态/进度/产物路径，刷新页面可恢复）。
执行体：复用 抖音下载驱动.py <清单.json>（urls 模式，D.pipeline 全套解析/下载/字幕幂等），
        加 --no-kb（绝不写 Obsidian/向量库）。台账复用由 pipeline() 的
        DOUYIN_LEDGER_DB 分支完成：已有 mp4 就零下载零转写。
"""

import os
import re
import sys
import json
import time
import threading
import subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(_HERE, "数据", "快速处理任务.json")
TODO_FILE = os.path.join(r"D:\SimonApp\douyin-downloader", "_快速处理清单.json")
DRIVER = os.path.join(_HERE, "抖音下载驱动.py")
PYENV = r"F:\pyenvs\douyin\Scripts\python.exe"
FLOW_STATE = os.path.join(_HERE, "数据", "批量流水状态.json")
CREATE_NO_WINDOW = 0x08000000
PCT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)%")


def _routes():
    """按需加载抖音面板路由模块（复用 _split_links/link_key/_guess_title/STT 探活）。

    进程级缓存 + mtime 失效 —— 本模块会被按请求重新 exec，不缓存的话
    每个请求都要把 3900 行路由重载一遍；不失效的话改了路由要重启 9100。
    """
    import importlib.util as iu
    p = os.path.join(_HERE, "抖音面板路由.py")
    mt = os.path.getmtime(p) if os.path.exists(p) else 0
    m = sys.modules.get("_quick_routes_mod")
    if m is not None and sys.modules.get("_quick_routes_mod_mtime") == mt:
        return m
    spec = iu.spec_from_file_location("_quick_routes_mod", p)
    m = iu.module_from_spec(spec)
    spec.loader.exec_module(m)
    sys.modules["_quick_routes_mod"] = m
    sys.modules["_quick_routes_mod_mtime"] = mt
    return m


def _assets():
    """按需加载 抖音资产.py（进程级缓存 + mtime 失效，与 _routes 同一机制）。

    提供：upsert_from_result / archive_asset / delete_preview / delete_execute /
    sync_paths_after_move / drop_asset —— 归档与删除共用同一套资源判定。
    """
    import importlib.util as iu
    p = os.path.join(_HERE, "抖音资产.py")
    mt = os.path.getmtime(p) if os.path.exists(p) else 0
    m = sys.modules.get("_quick_assets_mod")
    if m is not None and sys.modules.get("_quick_assets_mod_mtime") == mt:
        return m
    spec = iu.spec_from_file_location("_quick_assets_mod", p)
    m = iu.module_from_spec(spec)
    spec.loader.exec_module(m)
    sys.modules["_quick_assets_mod"] = m
    sys.modules["_quick_assets_mod_mtime"] = mt
    return m


def _load():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"v": 1, "running": False, "heartbeat": 0, "note": "", "tasks": [], "seq": 0}


def _save(st):
    """原子写 —— tmp 名唯一 + 失败退避重试。

    2026-10-22：原来写死 `STATE_FILE + ".tmp"`，多线程/重复点击会撞车，
    再叠加 Windows 杀软对新文件的瞬时扫描，`os.replace` 会抛
    `WinError 32 另一个程序正在使用此文件`，整条快速通道起不来。
    """
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    data = json.dumps(st, ensure_ascii=False, indent=1)
    last = None
    for attempt in range(6):
        tmp = "%s.%d.%s.tmp" % (STATE_FILE, os.getpid(), os.urandom(4).hex())
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(data)
                f.flush()
            for k in range(8):
                try:
                    os.replace(tmp, STATE_FILE)
                    return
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
    sys.stderr.write("[WARN] _save 放弃: %s\n" % last)


def _flow_busy():
    try:
        import datetime as _dt
        with open(FLOW_STATE, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("state") == "running":
            # 流水最近 3 小时内有动静才挡路；残影（中断后没再更新）不挡
            t0 = _dt.datetime.strptime((d.get("at") or "")[:19],
                                       "%Y-%m-%d %H:%M:%S").timestamp()
            return (time.time() - t0) < 3 * 3600
    except Exception:
        pass
    return False


def touch_heartbeat(running=None):
    """★博主批量 start 单链路用：只刷新 running/heartbeat 两个字段。
    每次基于磁盘最新整包读-改-写，绝不覆盖别的链路刚落盘的 tasks/产物状态。
    守护靠 (running=True 且 heartbeat<120s) 让路，避免与 ensure_all 抢下载工位。"""
    st = _load()
    st["heartbeat"] = time.time()
    if running is not None:
        st["running"] = bool(running)
    _save(st)
    return True


def quick_start(text, blog="", blog_name="", start_worker=True):
    """blog/blog_name：博主批量转手时打标签，任务照跑同一条链路，只是能被分开显示。"""
    R = _routes()
    st = _load()
    now = time.time()
    if st.get("running") and (now - (st.get("heartbeat") or 0)) < 120:
        return {"ok": False, "error": "快速通道正在跑（看下方列表），跑完再提交"}
    if _flow_busy():
        return {"ok": False, "error": "收藏夹一键流水正在跑，等它完成再开快速通道"}
    # 心跳停了的旧运行 = 服务重启中断过：如实记账，然后接着用
    if st.get("running"):
        for t in st.get("tasks", []):
            if t.get("state") in ("running", "wait"):
                t["state"] = "failed"
                t["error"] = "服务重启中断（结果未知，可重试）"
        st["running"] = False

    lines = R._split_links(text or "")
    if not lines:
        return {"ok": False, "error": "没解析出任何抖音/B站链接 —— 检查粘贴内容"}
    hist = {}
    for t in st.get("tasks", []):
        if t.get("key"):
            hist.setdefault(t["key"], t)
    added, reused = 0, 0
    for ln in lines:
        key = R.link_key(ln)
        old = hist.get(key)
        if old and old.get("state") in ("done", "skipped") and (
                (old.get("srt") and os.path.exists(old["srt"]))
                or (old.get("video") and os.path.exists(old["video"]))):
            st["seq"] = int(st.get("seq", 0)) + 1
            st["tasks"].append({
                "id": "q%d" % st["seq"],
                "key": key, "raw": ln, "title": R._guess_title(ln),
                "state": "skipped", "step": "复用历史结果", "pct": None,
                "note": "这个链接之前已处理过，直接复用，不重复下载/转写",
                "video": old.get("video") or "", "srt": old.get("srt") or "",
                "error": "", "t_start": 0, "t_end": 0, "secs": old.get("secs") or 0,
                "aid": old.get("aid") or "", "media_type": old.get("media_type") or "视频",
                "cat": old.get("cat") or "未归档", "images_dir": old.get("images_dir") or "",
                "image_zip": old.get("image_zip") or "", "audio": old.get("audio") or "",
                "image_total": old.get("image_total") or 0,
                "image_ok": old.get("image_ok") or 0,
                "blog": blog, "blog_name": blog_name,
            })
            reused += 1
            continue
        st["seq"] = int(st.get("seq", 0)) + 1
        st["tasks"].append({
            "id": "q%d" % st["seq"],
            "key": key, "raw": ln, "title": R._guess_title(ln),
            "state": "wait", "step": "排队中", "pct": None, "note": "",
            "video": "", "srt": "", "error": "", "t_start": 0, "t_end": 0, "secs": 0,
            "aid": "", "media_type": "", "cat": "未归档", "images_dir": "",
            "image_zip": "", "audio": "", "image_total": 0, "image_ok": 0,
            "blog": blog, "blog_name": blog_name,
        })
        added += 1
    seq_n = int(st.get("seq", 0))
    st2 = _load()                      # 合并式落盘：只追加本次新任务，不整包覆盖
    st2["seq"] = max(int(st2.get("seq", 0)), seq_n)
    exist = {t.get("id") for t in st2.get("tasks", [])}
    st2.setdefault("tasks", []).extend(
        t for t in st["tasks"] if int(str(t.get("id"))[1:]) <= seq_n
        and t.get("id") not in exist)
    st = st2
    st["note"] = ""
    todo = [t for t in st["tasks"] if t["state"] == "wait"]
    for i, t in enumerate(todo):
        t["pos"] = i + 1
        t["batch_n"] = len(todo)
    st["note"] = ""
    _save(st)
    if todo and start_worker:
        threading.Thread(target=_worker, args=([t["id"] for t in todo],),
                         daemon=True).start()
    return {"ok": True, "added": added, "reused": reused, "total": len(st["tasks"])}


def _task_by_id(st, tid):
    for t in st.get("tasks", []):
        if t.get("id") == tid:
            return t
    return None


def quick_retry(tid):
    st = _load()
    now = time.time()
    if st.get("running") and (now - (st.get("heartbeat") or 0)) < 120:
        return {"ok": False, "error": "快速通道正在跑，跑完再重试"}
    if _flow_busy():
        return {"ok": False, "error": "收藏夹一键流水在跑，等它完成"}
    t = _task_by_id(st, tid)
    if not t:
        return {"ok": False, "error": "没有这条任务 id：%s" % tid}
    if t.get("state") == "running":
        return {"ok": False, "error": "这条正在跑"}
    t["state"] = "wait"
    t["step"] = "排队中"
    t["error"] = ""
    t["pct"] = None
    t["t_start"] = 0
    t["t_end"] = 0
    t["pos"] = 1
    t["batch_n"] = 1
    st["running"] = False
    _save(st)
    threading.Thread(target=_worker, args=([tid],), daemon=True).start()
    return {"ok": True, "id": tid}


def quick_open(tid, what):
    st = _load()
    t = _task_by_id(st, tid)
    if not t:
        return {"ok": False, "error": "没有这条任务"}
    path = ""
    if what == "video":
        path = t.get("video") or ""
    elif what == "srt":
        path = t.get("srt") or ""
    elif what == "zip":
        path = t.get("image_zip") or ""
    elif what == "audio":
        path = t.get("audio") or ""
    elif what == "folder":
        path = os.path.dirname(t.get("video") or t.get("srt") or "")
        if not path and t.get("images_dir"):
            path = t["images_dir"]
    elif what == "images":
        path = t.get("images_dir") or ""
    if not path or not os.path.exists(path):
        return {"ok": False, "error": "文件不存在：%s" % (path or "（还没有产物）")}
    try:
        if what == "folder" or os.path.isdir(path):
            import subprocess
            subprocess.Popen(["explorer", os.path.normpath(path)],
                             creationflags=CREATE_NO_WINDOW)
        else:
            os.startfile(path)
        return {"ok": True, "opened": path}
    except Exception as ex:
        return {"ok": False, "error": str(ex)}


_STALL_SEC = 180


def _reap_stalled(st, now=None):
    """惰性收敛僵尸运行态（2026-11-11 主人报「处理中但日志没动静」）。

    _worker 有 3 秒保活线程刷 heartbeat；心跳停 >180s == worker 已不在
    （实测 9123 服务重启 / 独立进程被回收都会留下 running=true + 一堆 wait）。
    只在 running=True 且心跳陈旧时动一次：把没结论的任务标成「中断·可重试」，
    写一条 note 让页面/状态条立刻有动静。幂等：收敛后 running=False，不再触发。
    只改状态记录，绝不删任何 mp4/srt。
    """
    now = now or time.time()
    if not st.get("running"):
        return st, None
    hb = float(st.get("heartbeat") or 0)
    age = now - hb
    if age <= _STALL_SEC:
        return st, None
    n = 0
    for t in st.get("tasks", []):
        if t.get("state") in ("wait", "running"):
            t["state"] = "failed"
            t["step"] = "中断·可重试"
            t["error"] = ("流水线心跳停了 %d 秒（worker 已不在），这条没跑完；"
                          "点重试即可继续" % int(age))
            t["t_end"] = now
            n += 1
    st["running"] = False
    st["note"] = ("⚠ 流水线中断回收：心跳停在 %s（%d 秒前），%d 条没跑完的已标"
                  "「可重试」；已下好的 mp4/srt 全在，一条没删"
                  % (time.strftime("%H:%M:%S", time.localtime(hb)), int(age), n))
    return st, n


def quick_state():
    st = _load()
    st, reaped = _reap_stalled(st)
    if reaped is not None:
        _save(st)
    c = {"wait": 0, "running": 0, "done": 0, "failed": 0, "partial": 0, "skipped": 0}
    for t in st.get("tasks", []):
        c[t.get("state", "failed")] = c.get(t.get("state", "failed"), 0) + 1
    hb = float(st.get("heartbeat") or 0)
    cur = ""
    for t in st.get("tasks", []):
        if t.get("state") == "running":
            cur = "[%s] %s" % (t.get("step") or "处理中",
                               (t.get("title") or "")[:30])
            break
    note = st.get("note") or ""
    return {"ok": True, "running": bool(st.get("running")),
            "heartbeat": hb,
            "heartbeat_age": round(time.time() - hb, 1) if hb else None,
            "stalled": (reaped is not None) or note.startswith("⚠"),
            "cur": cur, "note": note,
            "counts": c, "total": len(st.get("tasks", [])),
            "tasks": list(reversed(st.get("tasks", [])))}


def quick_archive(tid, target):
    """归档整条任务的产物到「影片 / 零散知识」：真实移动文件 + 同步全部引用路径。"""
    st = _load()
    t = _task_by_id(st, tid)
    if not t:
        return {"ok": False, "error": "没有这条任务 id：%s" % tid}
    if t.get("state") == "running":
        return {"ok": False, "error": "这条还在跑，跑完再归档"}
    if t.get("cat") == target:
        return {"ok": True, "already": True, "note": "已归档到%s，不重复移动" % target}
    if target not in ("影片", "零散知识"):
        return {"ok": False, "error": "归档目标只支持 影片 / 零散知识"}
    A = _assets()
    old_video, old_srt = t.get("video") or "", t.get("srt") or ""
    ok, moves, patch, err = A.archive_asset(t, target)
    if not ok:
        _merge_task_patch(st, t, {})
        return {"ok": False, "error": err, "moved": moves}
    for k, v in patch.items():
        if v:
            t[k] = v
    t["cat"] = target
    t["step"] = "已归档:%s" % target
    t["note"] = (t.get("note") or "")
    _save(st)
    aid = t.get("aid") or ""
    try:
        A.sync_paths_after_move(aid, t.get("video", ""), t.get("srt", ""),
                                t.get("images_dir", ""), t.get("image_zip", ""),
                                t.get("audio", ""),
                                old_video=old_video, old_srt=old_srt)
        A.set_category(aid, target)
    except Exception as ex:
        return {"ok": True, "moved": moves, "warn": "文件已移动，引用同步报错:%s" % ex}
    return {"ok": True, "moved": moves}


def _merge_task_patch(st, t, patch):
    _save(st)


def quick_delete(tid, execute=False):
    """删除任务及其专属资源：preview=清单+空间+共享标记；execute=真删。"""
    st = _load()
    t = _task_by_id(st, tid)
    if not t:
        return {"ok": False, "error": "没有这条任务 id：%s" % tid}
    A = _assets()
    if not execute:
        items = A.delete_preview(t)
        total = sum(i.get("size") or 0 for i in items)
        del_ok = [i for i in items if not i.get("shared") and not i.get("in_archive")
                  and not i.get("missing")]
        return {"ok": True, "preview": items, "total_size": total,
                "del_count": len(del_ok),
                "del_size": sum(i.get("size") or 0 for i in del_ok),
                "shared_count": len([i for i in items if i.get("shared")])}
    now = time.time()
    if st.get("running") and (now - (st.get("heartbeat") or 0)) < 120:
        return {"ok": False, "error": "快速通道正在跑，停稳再删"}
    removed, kept = A.delete_execute(t)
    st["tasks"] = [x for x in st.get("tasks", []) if x.get("id") != tid]
    _save(st)
    if t.get("aid"):
        try:
            A.drop_asset(t["aid"])
        except Exception:
            pass
    return {"ok": True, "removed": removed, "kept": kept}


# ── 工作线程 ──────────────────────────────────────────────────────────────
def _alive():
    try:
        R = _routes()
        return R._stt_alive()
    except Exception:
        return False


def _launch_stt():
    """STT 离线就按面板同一条路启动它，最多等 90 秒。

    ★2026-11-11：面板的 R.STT_LAUNCHER(qi-dong-STT.cmd) 里写死
      F:\\stt-20250805\\stt-server.exe —— 全盘实测该文件根本不存在，
      所以每次「STT 服务 40 秒内没起来」，视频照下字幕全丢。
      真实引擎是 start.py（由 launch_stt_auto.bat 用 C:\\Python311 拉起）。
    """
    import subprocess
    launcher = r"F:\stt-20250805\launch_stt_auto.bat"
    if not os.path.exists(launcher):
        return False, "STT 启动脚本不在：%s" % launcher
    try:
        subprocess.Popen(["cmd", "/c", launcher], cwd=r"F:\stt-20250805",
                         creationflags=CREATE_NO_WINDOW,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as ex:
        return False, str(ex)
    for _ in range(90):
        time.sleep(1)
        if _alive():
            return True, ""
    return False, "STT 服务 90 秒内没起来（看 F:\\stt-20250805 日志 / 重建车间\\logs）"


def _worker(todo_ids):
    R = _routes()
    st = _load()
    tasks = [t for t in st.get("tasks", []) if t.get("id") in set(todo_ids)
             and t.get("state") == "wait"]
    last_save = [0.0]
    tasks_set = set(todo_ids)

    def _merge_save(force=False, running=True):
        """合并写：只把**本批任务**整条替换进盘上最新状态，绝不整包覆盖。

        2026-10-20 实测教训：worker 握着启动时的整包快照反复 _save，
        跑长任务期间别的请求新加的任务会被这份旧快照整批抹掉（8 条缩回 4 条）。
        """
        now = time.time()
        if not force and now - last_save[0] <= 1.0:
            return
        st2 = _load()
        tlist = st2.setdefault("tasks", [])
        idx = {t.get("id"): i for i, t in enumerate(tlist)}
        for t in tasks:
            i = idx.get(t["id"])
            if i is None:
                tlist.append(t)
            else:
                tlist[i] = t
        st2["heartbeat"] = now
        if running is not None:
            st2["running"] = running
        _save(st2)
        last_save[0] = now

    if not tasks:
        st = _load()
        st["running"] = False
        _save(st)
        return
    _merge_save(True)  # running=True 记到盘上（合并写，不动他批任务）

    # STT 按需启动：不静默卡住；起不来也继续跑（视频能下，半成品会如实标注）
    if not _alive():
        ok, err = _launch_stt()
        if not ok:
            st3 = _load()
            st3["note"] = "STT 服务没起来：%s —— 视频照下，出不了字幕" % err
            _save(st3)

    by_raw = {t["raw"]: t for t in tasks}
    todo = [{"urls": [t["raw"] for t in tasks]}]
    try:
        with open(TODO_FILE, "w", encoding="utf-8") as f:
            json.dump(todo[0], f, ensure_ascii=False)
    except Exception as ex:
        for t in tasks:
            t["state"] = "failed"
            t["step"] = "失败"
            t["error"] = "写清单失败：%s" % ex
        _merge_save(True, running=False)
        return

    stsave = _merge_save

    # 心跳保活：STT 转写期间驱动可能几分钟不吐一行 —— 没这条线程，
    # 心跳会停在最后一行输出上，快速通道被误判成「断了」，会重开第二条驱动。
    _ka_stop = threading.Event()

    def _keepalive():
        while not _ka_stop.wait(3.0):
            try:
                _merge_save(True)
            except Exception:
                pass

    threading.Thread(target=_keepalive, daemon=True).start()

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["DOUYIN_LEDGER_DB"] = os.path.join(_HERE, "数据", "knowledge_pipeline.db")
    buf = ""
    cur = [None]  # 当前正在跑的任务对象

    try:
        p = subprocess.Popen(
            [PYENV, DRIVER, "--no-kb", TODO_FILE],
            cwd=os.path.dirname(TODO_FILE), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW)
    except Exception as ex:
        for t in tasks:
            t["state"] = "failed"
            t["step"] = "失败"
            t["error"] = "启动下载器失败：%s" % ex
        _merge_save(True, running=False)
        return

    def handle(line):
        line = line.strip()
        if not line:
            return
        m = re.match(r"^\[(\d+)/(\d+)\]\s*(.*)", line)
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(tasks):
                cur[0] = tasks[idx]
                cur[0]["state"] = "running"
                cur[0]["step"] = "解析链接"
                cur[0]["t_start"] = time.time()
            return
        t = cur[0]
        if line.startswith("[解析]") or line.startswith("[详情]"):
            if t:
                t["step"] = "获取视频信息"
        elif line.startswith("[复用]"):
            if t:
                t["step"] = "复用台账已有视频"
                t["note"] = line[4:].strip()[:120]
        elif line.startswith("[下载]") or line.startswith("[yt-dlp]"):
            if t:
                t["step"] = "下载中"
                pm = PCT_RE.search(line)
                if pm:
                    t["pct"] = float(pm.group(1))
        elif line.startswith("[图片]") or line.startswith("[图片失败]") or \
                line.startswith("[完成] 图片") or line.startswith("[完成] 音频"):
            if t:
                t["media_type"] = "图文"
                pm = re.match(r"^\[图片(?:失败)?\]\s*(\d+)/(\d+)", line)
                if pm:
                    d_, n_ = int(pm.group(1)), int(pm.group(2))
                    t["step"] = "下载图片 %d/%d" % (d_, n_)
                    t["pct"] = round(d_ / n_ * 100, 1) if n_ else None
                elif line.startswith("[完成] 图片"):
                    t["step"] = "打包图片"
                elif line.startswith("[完成] 音频"):
                    t["audio"] = line.split(":", 1)[-1].strip()
                    t["step"] = "音频已到手"
        elif line.startswith("[完成] 视频已保存"):
            if t:
                t["video"] = line.split(":", 1)[-1].strip()
                t["pct"] = 100
                t["step"] = "出字幕"
        elif line.startswith("[完成] 视频用台账"):
            if t:
                t["step"] = "出字幕（复用视频）"
        elif line.startswith("[跳过] 已有字幕"):
            if t:
                t["step"] = "字幕（沿用磁盘已有）"
        elif line.startswith("[平台字幕]"):
            if t:
                t["step"] = "抓平台字幕"
        elif line.startswith("[STT]") or line.startswith("[警告] STT"):
            if t:
                t["step"] = "转写中"
        elif line.startswith("RESULT "):
            try:
                r = json.loads(line[len("RESULT "):].strip())
            except Exception:
                return
            tgt = by_raw.get(r.get("url") or "") or t or (tasks[0] if tasks else None)
            if not tgt:
                return
            tgt["video"] = r.get("video") or tgt.get("video") or ""
            tgt["srt"] = r.get("srt") or ""
            if r.get("aweme_id") and not tgt.get("aid"):
                tgt["aid"] = r.get("aweme_id")
            if r.get("media_type") == "image":
                tgt["media_type"] = "图文"
                tgt["video"] = ""   # 图文无 mp4 —— retry 后清掉旧的轮播视频残留
                tgt["srt"] = ""     # 图文字幕走音频 STT，RESULT 里没有就如实空
                tgt["images_dir"] = r.get("image_dir") or ""
                tgt["image_zip"] = r.get("image_zip") or ""
                tgt["audio"] = r.get("audio_path") or ""
                tgt["image_total"] = r.get("image_total") or 0
                tgt["image_ok"] = r.get("image_ok") or 0
            tgt["t_end"] = time.time()
            tgt["secs"] = round(tgt["t_end"] - (tgt.get("t_start") or tgt["t_end"]), 1)
            _is_gallery = r.get("media_type") == "image"
            if r.get("ok") and (_is_gallery or r.get("srt") or r.get("no_speech")):
                tgt["state"] = "done"
                if _is_gallery:
                    tgt["step"] = "完成（图文）"
                    tgt["pct"] = 100
                    if not tgt.get("srt"):
                        tgt["note"] = (r.get("no_speech")
                                       and "图文音频无可识别语音（纯 BGM），如实标注"
                                       or r.get("note") or r.get("audio_srt_err") or "")
                    if tgt.get("image_zip"):
                        tgt["note"] = ((tgt.get("note") + " " if tgt.get("note") else "")
                                       + "图片包:%s" % os.path.basename(tgt["image_zip"]))
                elif r.get("no_speech"):
                    tgt["step"] = "无语音视频（本就无字幕）"
                    tgt["pct"] = 100
                    tgt["note"] = "BGM/纯字幕视频，mp4 已到手，无字幕属预期"
                else:
                    tgt["step"] = "完成"
                    tgt["pct"] = 100
            elif r.get("ok"):
                tgt["state"] = "partial"
                tgt["step"] = "半成品：视频到了、字幕没出"
                tgt["error"] = r.get("error") or "字幕未产出"
            elif r.get("partial"):
                tgt["state"] = "partial"
                tgt["step"] = ("半成品：图片 %s/%s 成功，可重试补图"
                               % (tgt.get("image_ok") or 0, tgt.get("image_total") or 0)) \
                    if _is_gallery else "半成品"
                tgt["error"] = r.get("error") or ""
            else:
                tgt["state"] = "partial" if (tgt.get("video")
                                             and os.path.exists(tgt["video"])) else "failed"
                tgt["step"] = "半成品：视频到了、字幕没出" if tgt["state"] == "partial" else "失败"
                tgt["error"] = r.get("error") or "未知错误"
            tgt["desc"] = (r.get("desc") or "")[:80]
            # 资产登记（归档/删除/共享判定共用底座）；登记失败不挡流程
            try:
                _assets().upsert_from_result(r, title=tgt.get("desc") or tgt.get("title") or "",
                                             source="quick")
            except Exception:
                pass
            if cur[0] is tgt:
                cur[0] = None
        elif t and PCT_RE.search(line) and t.get("step") == "下载中":
            pm = PCT_RE.search(line)
            if pm:
                t["pct"] = float(pm.group(1))

    try:
        fd = p.stdout.fileno()
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf += chunk.decode("utf-8", "replace")
            for sep in ("\r\n", "\n", "\r"):
                buf = buf.replace(sep, "\n")
            parts = buf.split("\n")
            buf = parts.pop()
            for ln in parts:
                handle(ln)
            stsave()
    finally:
        _ka_stop.set()
        try:
            p.wait(timeout=10)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    if buf.strip():
        handle(buf)
    # 收账：没等到 RESULT 的标记为失败（对影子副本改，合并写回）
    for t in tasks:
        if t.get("state") in ("wait", "running"):
            t["state"] = "failed"
            t["step"] = "失败"
            t["error"] = t.get("error") or "下载器结束但没回报这条的结果"
            t["t_end"] = time.time()
    _merge_save(True, running=False)

    # ★2026-11-11 主人硬指令：「视频下载下来了以后没法启动 STT 导出字幕 /
    #   整个进度控制不了」。根因：9977 服务 DOWN，driver 逐条标 partial 就收工，
    #   字幕那半边永远没人接。这里在 worker 收尾把本批所有「有 mp4、缺 srt」
    #   的任务自动排进「单视频 STT」本地 CPU 队列（不依赖 9977、不占显卡），
    #   转完由它回填 quick 任务；/douyin/stt 页能逐条看进度。
    #   只读排入，失败不拖累下载主流程。
    try:
        import importlib.util as _iu
        _p = os.path.join(_HERE, "单视频STT.py")
        _sp = _iu.spec_from_file_location("_quick_one_stt", _p)
        _M = _iu.module_from_spec(_sp)
        _sp.loader.exec_module(_M)
        _todo = []
        for t in tasks:
            v = (t.get("video") or "").strip()
            s = (t.get("srt") or "").strip()
            if v and os.path.isfile(v) and not (
                    s and os.path.isfile(s) and os.path.getsize(s) > 200):
                _todo.append({"video": v, "srt": s,
                              "task_id": str(t.get("id") or "")})
        if _todo:
            # 只入队 + 唤醒 9123 常驻服务内的转写线程；worker 自己不跑 STT
            # （独立子进程会被执行环境回收，实测无声死在识别中）
            _M.enqueue_wake(_todo)
    except Exception:
        pass
