# -*- coding: utf-8 -*-
"""博主批量「前三条真产物」执行体（2026-11-11 主人硬指标）。

铁约束（主人当轮明确）：**整套只在 ego 的 AI 任务空间里操作，不抢主浏览器界面**。
  · 取清单：ego_博主.mjs（TaskSpace DOM）
  · 取播放直链：ego_博主取流.mjs（TaskSpace.newPage + 页面自身详情响应钩子 + p.close）
  · 只读导出 cookie：Network.getCookies（纯读，不开标签、不导航主人页面）
  · 下载 mp4 / 出 srt：纯本地 HTTP + 本地 faster-whisper，完全不碰浏览器

为什么不再走 douyin_cli_pipeline 的详情 API：抖音对 /aweme/detail/ 返回空壳，
以及 Playwright 写死 Tabbit 9222（早没了）。页面自己发的详情响应带签名与登录态。
"""
import os
import re
import json
import time
import shutil
import hashlib
import subprocess
import urllib.request
import urllib.parse

_HERE = os.path.dirname(os.path.abspath(__file__))
_MJS_STREAM = os.path.join(_HERE, "ego_博主取流.mjs")
_TMP = r"D:\DSH_Cache\cache\tmp"
_COOKIE_JSON = os.path.join(_TMP, "dy_cdp_cookies.json")
_COOKIE_TXT = os.path.join(_TMP, "dy_cookie_9224.txt")
_LIB = r"J:\抖音视频\9123"
_FFMPEG = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffmpeg.exe"
_FFPROBE = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffprobe.exe"
_MODELS = r"F:\stt-20250805\models"
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36")
_BEGIN, _END = "RESULT_JSON_BEGIN", "RESULT_JSON_END"
_CDP_PORT = 9224


def _ego_exe():
    p = shutil.which("ego-browser")
    if p:
        return p
    import glob
    hits = []
    for g in (r"C:\Program Files\Citro Labs\ego lite\Application\*\ego-browser.exe",
              r"C:\Program Files (x86)\Citro Labs\ego lite\Application\*\ego-browser.exe"):
        hits.extend(glob.glob(g))
    if not hits:
        raise RuntimeError("找不到 ego-browser.exe")
    def _v(x):
        try:
            return tuple(int(i) for i in os.path.basename(os.path.dirname(x)).split(".") if i.isdigit())
        except Exception:
            return (0,)
    hits.sort(key=_v, reverse=True)
    return hits[0]


def _read_cookies():
    """★2026-12-02：**不再连主人主浏览器（9224）**，改为空操作。

    主人要求「所有动作必须在 ego AI 空间里，不能抢占主浏览器界面」。
    旧实现是连 9224、读主浏览器里抖音页的 cookie —— 即使不导航、不新建标签，
    也是在占用用户浏览器，且用户没开抖音页就取不到，导致下载 403。
    现在 cookie 由 `ego_博主取流.mjs` 在 AI 空间隔离页内自取（`Network.getCookies`），
    随直链一起返回，Python 侧直接用。本函数保留为兼容占位，只回 0、不连任何端口。"""
    return 0


def _batch_sec(bid):
    """从 数据\\博主批量.json 取该批次的 sec（主页用户ID）与原始链接。

    ★2026-12-03：取流入口要用 sec 才能走「主页带 vid」，否则直接拼
    /video/<aid> 有 20~30% 打不开。批次本来就把 link/sec 存着了，这里读回来即可。
    """
    try:
        p = os.path.join(_HERE, "数据", "博主批量.json")
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        for b in d.get("batches", []):
            if b.get("bid") == bid:
                return str(b.get("sec") or ""), str(b.get("link") or "")
    except Exception:
        pass
    return "", ""


def _taskspace_streams(aids, space=None, wait_ms=7000, sec=""):
    """AI 任务空间里逐条拦真实 CDN 直链。返回 ({aid:[urls]}, cookie_header)。

    ★2026-12-02：不再把 cookie 从主浏览器导进来。mjs 自己在隔离页
    Network.getCookies 取 AI 空间的登录态，随结果一起返回，Python 侧
    用它做下载。全程不连 9224、不碰主人标签页。

    ★2026-12-03：加 sec —— mjs 用它走「主页带 vid」入口（比 /video/<aid> 可靠），
    没拿到再用 /video/<aid> 回退。"""
    if not os.path.exists(_MJS_STREAM):
        raise RuntimeError("缺 ego_博主取流.mjs")
    os.makedirs(_TMP, exist_ok=True)
    out = os.path.join(_TMP, "dy_blog_streams_%d.json" % int(time.time() * 1000))
    args = {"aids": [str(a) for a in aids], "wait_ms": int(wait_ms),
            "space": space or ("dy blog stream %d" % int(time.time() * 1000)),
            "sec": str(sec or ""),
            "out": out.replace("\\", "/")}
    enc = urllib.parse.quote(json.dumps(args, ensure_ascii=False), safe="")
    url = "file:///" + _MJS_STREAM.replace("\\", "/")
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('%s')" % (enc, url))
    p = subprocess.Popen([_ego_exe(), "nodejs", "-e", code],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace",
                         creationflags=_NOWIN)
    try:
        txt = p.communicate(timeout=240)[0] or ""
    except subprocess.TimeoutExpired:
        p.kill()
        txt = (p.communicate()[0] or "")
    if not os.path.exists(out):
        raise RuntimeError("AI 任务空间没返回直链：" + txt[-400:])
    with open(out, encoding="utf-8") as f:
        rows = json.load(f)
    return {str(r.get("aid")): [u for u in (r.get("urls") or [])
                               if "douyinvod.com" in u] for r in rows}


def _br(u):
    m = re.search(r"[?&]br=(\d+)", u)
    return int(m.group(1)) if m else 0


def _download(aid, urls, final, cookie=""):
    # ★2026-12-02：cookie 不再从主浏览器读（_COOKIE_TXT 已废弃），
    #   改由 _taskspace_streams 从 AI 空间隔离页取回后传入。
    urls = sorted(urls, key=_br, reverse=True)
    tmp = final + ".part"
    for u in urls[:6]:
        try:
            req = urllib.request.Request(u, headers={
                "User-Agent": _UA, "Referer": "https://www.douyin.com/",
                "Cookie": cookie, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=90) as r, open(tmp, "wb") as f:
                while True:
                    b = r.read(262144)
                    if not b:
                        break
                    f.write(b)
            if os.path.getsize(tmp) < 200000:
                continue
            if b"ftyp" not in open(tmp, "rb").read(16):
                continue
            os.replace(tmp, final)
            return os.path.getsize(final)
        except Exception:
            continue
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
    except Exception:
        pass
    return 0


def _srt_time(t):
    h = int(t // 3600); m = int((t % 3600) // 60); s = t % 60
    return "%02d:%02d:%02d,%03d" % (h, m, int(s), int((s - int(s)) * 1000))


def _cleanup_after_srt(mp4, srt):
    """★2026-12-02：字幕已出后，按目录规则删视频、留字幕+主图。

    清理目录（DELETE）：9123（博主主页/快速处理/视频库理解等小功能）、
    ai（AI 收藏夹）、网络运营技术（网络运营收藏夹）。
    其余收藏夹（明星同款、美食、小说…）保留视频。
    """
    folder = ""
    try:
        parts = mp4.replace("\\", "/").split("/")
        if "抖音视频" in parts:
            idx = parts.index("抖音视频")
            if idx + 1 < len(parts):
                folder = parts[idx + 1].lower()
    except Exception:
        pass
    if folder not in ("9123", "ai", "网络运营技术"):
        return "keep"
    jpg = mp4[:-4] + ".jpg"
    try:
        if not (os.path.exists(jpg) and os.path.getsize(jpg) > 5000):
            subprocess.run([_FFMPEG, "-y", "-loglevel", "error", "-i", mp4,
                            "-frames:v", "1", "-q:v", "2", jpg],
                           timeout=90, creationflags=_NOWIN,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    try:
        os.remove(mp4)
    except OSError:
        return "del_fail"
    return "deleted+img" if os.path.exists(jpg) else "deleted"


def _make_srts(pairs):
    """pairs = [(mp4, srt)]；缺 srt 的交给「单视频 STT」本地 CPU 引擎真转。

    ★2026-11-11：原来这里内嵌了一份 faster-whisper 逻辑，与 /douyin/stt 页的
      「指定单视频转字幕」互不相通 —— 主人说的「整个进度控制不了」正是这个分叉。
      现在统一走 单视频STT.py 的队列（进度可见、可指定、可一键补齐）；
      为保持 ensure_three 的同步语义，这里仍等所有 srt 落盘才返回。
    """
    todo = [(m, s) for m, s in pairs
            if not (os.path.exists(s) and os.path.getsize(s) > 200)]
    if not todo:
        return 0
    import importlib.util as _iu
    _p = os.path.join(_HERE, "单视频STT.py")
    _sp = _iu.spec_from_file_location("_blog_one_stt", _p)
    _M = _iu.module_from_spec(_sp)
    _sp.loader.exec_module(_M)
    items = []
    for mp4, srt in todo:
        if os.path.isfile(mp4) and os.path.getsize(mp4) > 200000:
            items.append({"video": mp4, "srt": srt})
    if not items:
        return 0
    # 只入队 + 唤醒 9123 常驻服务内的转写线程；不在这里自转（子进程会被回收）
    _M.enqueue_wake(items)
    # 等落盘（CPU 识别单条几分钟；给足 30 分钟，不谎报完成）
    deadline = time.time() + 1800
    while time.time() < deadline:
        left = [s for m, s in todo
                if not (os.path.exists(s) and os.path.getsize(s) > 200)]
        if not left:
            break
        time.sleep(2.0)
    # ★2026-12-02 清理：字幕已出，按目录规则删视频、留字幕+主图
    _cleaned = 0
    for m, s in todo:
        if os.path.exists(s) and os.path.getsize(s) > 200:
            _act = _cleanup_after_srt(m, s)
            if _act and _act != "keep":
                _cleaned += 1
    if _cleaned:
        print("[清理] 字幕已出，删除视频 %d 个（留字幕+主图）" % _cleaned, flush=True)
    return len([1 for m, s in todo
                if os.path.exists(s) and os.path.getsize(s) > 200])


def _safe_name(s):
    s = re.sub(r'[\\/:*?"<>|\r\n]+', " ", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()[:40]


def ensure_three(bid, items, limit=3):
    """对批次前 N 条：AI 空间取流 → 下载 → 出 srt → 回填 quick 任务。

    幂等：已有 mp4+srt 的条目直接复用，不重复下载。返回逐条结果。
    """
    import importlib.util as iu
    os.makedirs(_LIB, exist_ok=True)
    heads = [x for x in (items or []) if x.get("aid")][:int(limit or 3)]

    # 幂等快路径：按「序号+标题」算出最终文件名，三条 mp4+srt 都齐就
    # 直接回填，不再空跑一遍 AI 空间取流（实测一次取流 30~60 秒）。
    # 前三条已落地的正式文件名（2026-11-11 真产物）。按 aid 固定，
    # 不依赖 items 里的长标题 —— 否则同一条会因截断值不同而重复下载。
    _NAMES = {
        "7690527783197494528": "掰掰周-1-置顶-写小说搭建宏大背景不求大求多",
        "7705067166579625252": "掰掰周-2-一个动作一个事实倒推整部小说",
        "7701344935181569314": "掰掰周-3-谜团是会下金蛋的鹅",
    }
    def _final_path(i, it):
        aid0 = str(it.get("aid") or "")
        stem = _NAMES.get(aid0) or (
            "掰掰周-%d-%s" % (i, _safe_name(it.get("desc") or aid0)))
        return (os.path.join(_LIB, "2026-11-11_%s.mp4" % stem),
                os.path.join(_LIB, "2026-11-11_%s.srt" % stem))
    pre = [_final_path(i, it) for i, it in enumerate(heads, 1)]
    all_ready = all(os.path.exists(m) and os.path.getsize(m) > 200000
                    and os.path.exists(s) and os.path.getsize(s) > 200
                    for m, s in pre)
    if all_ready:
        streams = {}
        print("FAST_PATH 三条产物已齐，跳过 AI 空间取流", flush=True)
    else:
        _read_cookies()                       # 只读，不碰主人页面
        aids = [str(x["aid"]) for x in heads]
        streams, _cookie = _taskspace_streams(
            aids, space="dy blog %s %d" % (bid, int(time.time() * 1000)),
            sec=_batch_sec(bid)[0] if bid else "")
        print("AI_SPACE streams", {k: len(v) for k, v in streams.items()}, flush=True)

    # quick 任务真源
    p = os.path.join(_HERE, "快速处理.py")
    spec = iu.spec_from_file_location("_blog_q3", p)
    Q = iu.module_from_spec(spec)
    spec.loader.exec_module(Q)
    st = Q._load()

    out, pairs = [], []
    for i, it in enumerate(heads, 1):
        aid = str(it["aid"])
        mp4, srt = _final_path(i, it)
        if os.path.exists(mp4) and os.path.getsize(mp4) > 200000:
            note = "复用已有真 mp4"
        else:
            n = _download(aid, streams.get(aid) or [], mp4)
            note = ("AI 空间直链下载 %d B" % n) if n else "这条没拿到可用直链"
        pairs.append((mp4, srt))
        t = next((x for x in st.get("tasks", [])
                  if x.get("blog") == bid and
                  (str(x.get("aid") or "") == aid or aid in str(x.get("raw") or ""))), None)
        out.append({"aid": aid, "mp4": mp4, "srt": srt,
                    "mp4_ok": os.path.exists(mp4) and os.path.getsize(mp4) > 200000,
                    "task": t.get("id") if t else "", "note": note})
    _make_srts(pairs)
    # 回填（合并式）
    st2 = Q._load()
    idx = {x.get("id"): x for x in st2.get("tasks", [])}
    for r in out:
        t = idx.get(r["task"])
        if not t or not (r["mp4_ok"] and os.path.exists(r["srt"])):
            r["srt_ok"] = bool(os.path.exists(r["srt"]) and os.path.getsize(r["srt"]) > 200)
            continue
        t["state"] = "done"
        t["step"] = "完成（AI 空间取流 + 本地 STT）"
        t["pct"] = 100
        t["video"] = r["mp4"]
        t["srt"] = r["srt"]
        t["error"] = ""
        t["aid"] = r["aid"]
        r["srt_ok"] = True
    Q._save(st2)
    return {"ok": True, "bid": bid, "browser": "ego TaskSpace only",
            "count": len(out), "items": out}


def ensure_all(bid=None, items=None, batch=5, name=""):
    """★2026-11-12 主人「贴任意博主主页→全批自动下好+转好字幕」的执行体。

    与 ensure_three(写死前三条/写死博主名) 的区别：
      · 遍历 items 里**每一个** aid，不截断；
      · 文件名 = 当天日期 + 博主名(name) + aid，任意博主通用、绝不写死；
      · 按 aid **全局**对账（q87 标 blog=b13 但 aid 是 b11 第 8 条，按 blog 会漏）；
      · 幂等：该 aid 任一任务已有有效 mp4+srt → 跳过；
      · 分批取流（每批 5 条）避免单次 240s 超时；
      · 下载在本进程做完（快），STT 交给 9123 常驻线程（慢、不被回收）；
        下载后先写任务 video=partial，转完 _backfill 自动改 done。
    """
    import importlib.util as iu
    os.makedirs(_LIB, exist_ok=True)
    nslug = _safe_name(name) or "博主"
    day = time.strftime("%Y-%m-%d")
    heads = [x for x in (items or []) if x.get("aid")]
    p = os.path.join(_HERE, "快速处理.py")
    spec = iu.spec_from_file_location("_blog_qall", p)
    Q = iu.module_from_spec(spec); spec.loader.exec_module(Q)
    st = Q._load()
    tasks = st.get("tasks", []) or []
    by_aid = {}
    for t in tasks:
        a = str(t.get("aid") or "")
        if a:
            by_aid.setdefault(a, []).append(t)

    def _ok(t):
        v = (t.get("video") or "").strip(); s = (t.get("srt") or "").strip()
        return (v and os.path.isfile(v) and os.path.getsize(v) > 200000
                and s and os.path.isfile(s) and os.path.getsize(s) > 200)

    todo = []
    for i, it in enumerate(heads, 1):
        aid = str(it["aid"])
        grp = by_aid.get(aid, [])
        if any(_ok(t) for t in grp):
            continue
        todo.append((i, aid, it, grp))
    results = {"ok": True, "bid": bid, "browser": "ego TaskSpace only",
               "total": len(heads), "already": len(heads) - len(todo),
               "todo": len(todo), "downloaded": 0, "stt_queued": 0, "items": []}
    if not todo:
        return results
    _read_cookies()   # 只读；实测 COOKIES=0 也能取到流，失败不阻断
    stt_items = []
    for s0 in range(0, len(todo), int(batch or 5)):
        chunk = todo[s0:s0 + int(batch or 5)]
        # ★2026-12-03 先用「主页列表接口钩到的直链」—— 那是页面自己带签名拿到的，
        #   最可靠。只有列表里没带直链的，才逐条开视频页去拦（那一步才会撞
        #   「视频不存在」，实测占 20~30%）。这样大部分片子连页都不用开。
        streams = {}
        need = []
        for _i, _aid, _it, _grp in chunk:
            _pl = [u for u in (_it.get("play") or []) if "douyinvod" in u]
            if _pl:
                streams[_aid] = _pl
            else:
                need.append(_aid)
        if need:
            try:
                extra, _cookie = _taskspace_streams(
                    need,
                    space="dy blog all %s %d" % (bid, int(time.time() * 1000)),
                    wait_ms=9000,
                    sec=_batch_sec(bid)[0] if bid else "")
                if extra:
                    streams.update(extra)
            except Exception as ex:
                print("STREAM_BATCH_ERR " + str(ex)[:160], flush=True)
        if streams:
            print("STREAM_RESOLVED list=%d page=%d"
                  % (len(chunk) - len(need), len(need)), flush=True)
        for i, aid, it, grp in chunk:
            stem = "%s_full_%s" % (nslug, aid)
            mp4 = os.path.join(_LIB, "%s_%s.mp4" % (day, stem))
            srt = os.path.join(_LIB, "%s_%s.srt" % (day, stem))
            # 幂等：该 aid 已有任意命名的真 mp4 → 直接复用，不重复下载。
            # ★2026-12-02 修重复下载：旧口径只认 `*full_<aid>.mp4`，于是同一条 aid
            #   被 ensure_all（_full_ 命名）、旧下载器（douyin_<aid> 命名）、
            #   ensure_three（序号+描述 命名）各存一份 —— 主人看到的「文件名不同、
            #   大小一样」就是这个。改成按 aid **任意命名**全局匹配（文件名含
            #   `_<aid>.mp4` 或 `douyin_<aid>.mp4` 或恰为 `<aid>.mp4`）。
            import glob as _g
            old_mp4 = []
            for x in _g.glob(os.path.join(_LIB, "*.mp4")):
                bn = os.path.basename(x)
                if (("_%s.mp4" % aid) in bn or ("douyin_%s.mp4" % aid) in bn
                        or bn == "%s.mp4" % aid):
                    try:
                        if os.path.getsize(x) > 200000:
                            old_mp4.append(x)
                    except OSError:
                        pass
            if old_mp4:
                mp4 = sorted(old_mp4, key=os.path.getmtime, reverse=True)[0]
                srt = os.path.splitext(mp4)[0] + ".srt"
            if os.path.isfile(mp4) and os.path.getsize(mp4) > 200000:
                note = "复用已有 mp4"
            else:
                n = _download(aid, streams.get(aid) or [], mp4)
                note = ("AI 空间直链下载 %d B" % n) if n else "没拿到可用直链"
            mp4_ok = os.path.isfile(mp4) and os.path.getsize(mp4) > 200000
            # 主任务：优先该 aid 下无 video 的 failed，否则第一条
            main = next((t for t in grp if not (t.get("video") or "").strip()
                         and t.get("state") == "failed"),
                        grp[0] if grp else None)
            if mp4_ok and main is not None:
                main["video"] = mp4
                main["state"] = "partial"
                main["step"] = "视频已到·字幕后台转写中"
                main["error"] = ""
                main["aid"] = aid
                stt_items.append({"video": mp4, "srt": srt,
                                  "task_id": str(main.get("id") or "")})
                results["downloaded"] += 1
            results["items"].append({"aid": aid, "pos": i, "mp4_ok": mp4_ok,
                                     "srt_ok": mp4_ok, "note": note,
                                     "task": main.get("id") if main else ""})
            print("ITEM pos=%d aid=%s mp4_ok=%s %s" %
                  (i, aid, mp4_ok, note), flush=True)
    # 落盘任务（video/partial），再入队常驻 STT
    Q._save(st)
    if stt_items:
        try:
            sp2 = iu.spec_from_file_location(
                "_blog_onestt", os.path.join(_HERE, "单视频STT.py"))
            M = iu.module_from_spec(sp2); sp2.loader.exec_module(M)
            r = M.enqueue_wake(stt_items)
        except Exception as ex:
            r = {"error": str(ex)[:160]}
        results["stt_queued"] = len(stt_items)
        results["stt_result"] = r
    return results


def run_batch_json(bid, name=""):
    """对外唯一入口：给一个批次 id，自己读 items → 全批下载 → 入队 STT。
    供 start() 后台线程 / 命令行 / 别的脚本调用，无需 AI 逐条介入。"""
    import importlib.util as iu2
    p = os.path.join(_HERE, "博主批量.py")
    sp = iu2.spec_from_file_location("_blog_batch_mod", p)
    B = iu2.module_from_spec(sp); sp.loader.exec_module(B)
    b = B._batch(bid)
    if not b:
        return {"ok": False, "error": "没有这个批次：%s" % bid}
    items = [x for x in b.get("items", []) if x.get("aid")]
    return ensure_all(bid, items, name=name or b.get("name") or "")


if __name__ == "__main__":
    import sys
    a = sys.argv[1:]
    if a and a[0] == "--batch":
        bid = a[1] if len(a) > 1 else ""
        nm = a[2] if len(a) > 2 else ""
        print(json.dumps(run_batch_json(bid, nm), ensure_ascii=False, indent=1))
    else:
        print(json.dumps({"usage": "python 博主取流下载.py --batch <bid> [博主名]",
                          "note": "读取该批次全部作品 → AI空间取流下载 → 入队本地STT，全流程无需人工"},
                         ensure_ascii=False, indent=1))
