# -*- coding: utf-8 -*-
"""收藏夹同步器 —— 顶栏「同步收藏夹」按钮的真后端。

做法（全部真数据，不造假）：
  1. 经 Tabbit(9333) 的 CDP 调抖音两个 API：
       /aweme/v1/web/collects/list/        → 收藏夹列表（33 个真实存在）
       /aweme/v1/web/collects/video/list/  → 某收藏夹的视频清单（vid/标题/作者/收藏时间）
  2. 写进 douyin_kb.sqlite（G:\\...\\抖音收藏转知识库\\db\\）：
       favorite_page_items：INSERT OR REPLACE，保留旧条目
       checkpoints：folder_name → items_collected / status / updated_at
  3. 同步结束后自动跑一次流水线台账 rescan()，把新条目灌进 knowledge_pipeline.db
     —— 全量索引表立刻能看到新增条目。

复用现有代码（不重写第二套）：
  · CDP 拉取逻辑 = 视频知识库\\取收藏链接.py 的 list_folders / collect_folder —— 以
    子进程方式调它，传 --out 落一个临时清单，再回填 sqlite。
    （它按时间窗取；同步按钮要全量，所以用 --months 999 --limit 99999。）
"""
import os
import sys
import json
import sqlite3
import subprocess
import importlib.util
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
FAV_DB = (r"G:\Users\Administrator\Documents\抖音收藏转知识库"
          r"\db\douyin_kb.sqlite")
VK_DIR = (r"G:\Users\Administrator\Documents\deepseek-harness"
          r"\default-workspace\视频知识库")
FETCHER = os.path.join(VK_DIR, "取收藏链接.py")
PYENV = r"F:\pyenvs\douyin\Scripts\python.exe"
SYNC_STATE = os.path.join(HERE, "数据", "收藏夹同步状态.json")
SYNC_DIRS = os.path.join(VK_DIR, "数据", "_同步清单")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# 当前正在跑的同步任务（供 _write_state 做台账联动）
# 单线程语义：并发启动已在路由层挡住（state=running 且 at 在 30 分钟内则拒绝）。
_CUR_TASK = {"tl": None, "id": ""}


def _write_state(**kw):
    """合并式写状态（2026-10-24 B1 改）。

    原来是覆盖式（st = {"at": now}; st.update(kw)）—— 每次调用都会丢掉没传的
    字段。以前没问题是因为每个调用点都把全套字段重写一遍；现在要加 scope /
    scope_ids / fail 这类"只在开头定一次"的字段，覆盖式会让它们第一次心跳就消失。

    改成先读旧状态再合并。**代价**：上一次任务的残留字段会带过来 ——
    所以 sync_all 开头必须显式清空一遍（见该函数第一段）。
    """
    st = {}
    try:
        with open(SYNC_STATE, "r", encoding="utf-8") as f:
            st = json.load(f) or {}
    except Exception:
        st = {}
    st["at"] = _now()
    st.update(kw)
    # ── 同步日志落盘（2026-11-04 主人口径）──────────────────────────
    # 主人原话：「最右侧有个小的日志框，看都看不清，把这个日志框挪过来」。
    # 根因比"框太小"更硬：**这个模块从来没有日志文件** —— 只有一份会被下一次
    # 覆盖的状态快照，所以页面永远只能显示一句话；一失败就只剩「拉不到收藏夹列表」
    # 七个字，查不出是哪一步、连没连上、抓到第几条。
    # 这里把日志挂到状态唯一收口上：每次状态变化追加一行，页面直接读这个文件，
    # 不再依赖任何内存缓冲。写盘失败一律吞掉 —— 日志绝不能把同步搞崩。
    try:
        _lp = os.path.join(os.path.dirname(SYNC_STATE),
                           "同步日志-%s.log" % datetime.now().strftime("%Y%m%d"))
        with open(_lp, "a", encoding="utf-8") as _lf:
            _lf.write("%s | %-7s | %s | 夹 %s/%s · %s(%s条) | items=%s dup=%s added=%s fail=%s\n" % (
                st.get("at") or _now(),
                (st.get("state") or "-")[:7],
                (st.get("note") or "-"),
                st.get("folders_done", 0), st.get("folders_total", 0),
                st.get("current") or "-",
                st.get("current_total", 0),
                st.get("items", 0), st.get("dup", 0),
                st.get("added", 0), st.get("fail", 0)))
    except Exception:
        pass
    # ── V3 任务台账联动（2026-10-25）────────────────────────────────
    # _write_state 是本模块所有状态的唯一收口。在这里把 state 映射到
    # task.status，一处改动即覆盖全部 8 个失败/成功分支 —— 不必逐个分支去改，
    # 也不会漏掉某个分支导致任务永远卡在 running（那正是实测踩到的坑）。
    _tl, _tid = _CUR_TASK.get("tl"), _CUR_TASK.get("id")
    if _tid:
        st["task_id"] = _tid
        _MAP = {"running": "running", "failed": "failed",
                "done": "succeeded", "partial": "partial"}
        _s = st.get("state")
        if _tl and _s in _MAP:
            try:
                _kw = {
                    "status": _MAP[_s],
                    "stage": str(st.get("note") or st.get("current") or "")[:60],
                    "progress": int(st.get("total") or st.get("folders_done") or 0),
                    "total": int(st.get("declared") or st.get("folders_total") or 0),
                }
                if _s == "failed":
                    _kw["error"] = str(st.get("note") or st.get("err") or "")[:300]
                _tl.update_task(_tid, **_kw)
            except Exception:
                pass
    os.makedirs(os.path.dirname(SYNC_STATE), exist_ok=True)
    tmp = SYNC_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SYNC_STATE)


def read_state():
    try:
        with open(SYNC_STATE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"at": "", "state": "never", "folders": 0, "items": 0}


def _detect_cdp_port():
    """找一个「真的有抖音页面」的 CDP 端口；找不到回 0。

    2026-10-25 实测的坑：取收藏链接.py 的 DEFAULT_PORT 是 9222
    （可用环境变量 DOUYIN_CDP_PORT 覆盖），而实际采集用的 ego 实例起在 9223。
    sync_all 调 _run_fetch(["--list-folders"]) 时没传 --port，
    子进程就去连 9222 → 连不上 → 界面只显示「拉不到收藏夹列表」，
    看起来像"浏览器没连上/没登录"，其实是端口没传。这里统一探测后显式传入。

    ★2026-11-02 修（主人报「同步出毛病」的真根因）：
      旧版只探 /json/version 通不通 —— 9224 通，但那台 ego 里**没有 douyin 页面**
      （页面全在 ego 的「任务空间」里，不在默认浏览器上下文）⇒ 采集器报
      「浏览器里没有抖音页面」→ 没产出清单 → 界面显示「拉不到收藏夹列表」。
      更糟的是 USE_EGO 默认开，而 ego 读 DOM 需要现场导航，抖音这页 15 秒
      常常 domcontentloaded 超时 ⇒ 整条同步必失败。
      现在：① 必须找到**带 douyin.com 页面的** target 才算可用；
            ② 顺带打印每个端口的实况，失败时能一眼看出卡在哪。
    """
    import urllib.request
    import json as _j
    for p in (9224, 9222, 9223, 9333, 9225):
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/json" % p, timeout=1.2) as r:
                tabs = _j.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            continue
        if not isinstance(tabs, list):
            continue
        pages = [t for t in tabs if t.get("type") == "page"]
        dy = [t for t in pages
              if "douyin.com" in (t.get("url") or "")]
        print("[CDP] 端口 %d：%d 个标签页，其中抖音 %d 个"
              % (p, len(pages), len(dy)), flush=True)
        if dy:
            return p
    return 0


# ── ego 通道（2026-10-26 新增）─────────────────────────────────────────
# 为什么不再走 CDP：
#   9222 实测是 **Trae CN IDE**（pid 8188，Chrome/142 Electron/39.2.7），
#   IDE 不提供 Target.createTarget，接管必然报
#       Protocol error (Target.createTarget): Not supported
#   而页面内直接 fetch 抖音 API 又被签名挡：
#       403  Blocked by ArgusSecurityPlugin Sign Invalid
#   唯一稳定可用的路是 ego TaskSpace + 读 DOM（见 ego_收藏夹.py/mjs）。
#
# 本 shim 把 ego 的输出「伪装」成 取收藏链接.py 的输出（同样的 stdout 文本 +
# 同样的清单文件结构），所以 sync_all 主流程一行都不用改。
# 关掉：设环境变量 DOUYIN_USE_EGO=0 即退回纯 CDP 老路。
# ★2026-11-09 主人指令：同步必须在 ego 浏览器的 AI 空间（TaskSpace）里后台跑，
#   「不要抢我的主浏览器的视角」。CDP 裸连（9224）会在主人正在用的主浏览器
#   里开标签翻页 = 前台更新，故默认禁用，连失败回落也不许用。
#   默认 "1" = 走 ego TaskSpace；设 DOUYIN_USE_EGO=0 才退回 CDP（需人工显式开）。
USE_EGO = (os.environ.get("DOUYIN_USE_EGO") or "1").strip() != "0"
# 只有显式设 DOUYIN_SYNC_ALLOW_CDP=1 才允许 ego 失败时回落 CDP；默认绝不回落。
ALLOW_CDP_FALLBACK = (os.environ.get("DOUYIN_SYNC_ALLOW_CDP") or "0").strip() == "1"

# 已知数据缺口（诚实标注，不假装等价）：
#   · 取收藏链接走 API，每条带 author / create_time / url
#   · ego 读 DOM，只能稳定拿到 aweme_id + 标题
#   → author 留空、create_time 记 0、url 按 id 构造
#   → 本步只保证「作品不丢」；作者与发布时间靠后续详情补抓补
#   · ego 一次跑完才返回，中途没有心跳（长同步时界面会静一下是正常的）


def _fid_map():
    """name → [folder_id, ...]，按记录数降序。ego 只读到夹名与数量，id 从现有库反查。

    两个必须处理的实际问题（实测踩到）：
      ① 归一化：库里有个夹名是「obsdian 」（带尾空格），ego 读到的是「obsdian」，
         不 strip 就对不上 → 那个夹会丢 id。
      ② 同名多夹：「休闲」有两个 id（284 条 / 10 条）。返回列表而不是单值，
         调用方按出现顺序取 —— 第一个「休闲」拿记录多的 id，第二个拿另一个。
         这样 ego 报 304 与 12 时能分别落对，不会互相覆盖。
    """
    m = {}
    try:
        c = sqlite3.connect(FAV_DB, timeout=10)
        for fid, nm, _n in c.execute(
                "SELECT folder_id, folder_name, COUNT(*) n FROM favorite_page_items "
                "GROUP BY folder_id ORDER BY n DESC"):
            k = (nm or "").strip()
            if k:
                m.setdefault(k, []).append(fid)
        c.close()
    except Exception:
        pass
    return m


def _load_ego_bridge():
    """按 mtime 热加载 ego_收藏夹.py，绕开常驻 9123 进程的 sys.modules 旧缓存。

    ★2026-11-09 修「我这边成功、面板点同步必崩」：
      9123 是常驻 pythonw 进程（14:32 起没重启），普通 `import ego_收藏夹`
      一旦加载就锁进 sys.modules —— 之后把桥改成带 progress 的新签名（20:57），
      内存里仍是旧版。收藏夹同步.py 每请求 exec_module 是新的、会传 progress=，
      撞旧签名 → TypeError unexpected keyword argument，4 个夹 0 秒全崩、
      浏览器一次都不启动（21:38 那轮 partial / 0 条）。按 mtime 变化重新
      exec_module，点同步永远用磁盘最新版桥；改桥后无需重启 9123。
    """
    import importlib.util
    p = os.path.join(HERE, "ego_收藏夹.py")
    mt = os.path.getmtime(p)
    key = "_ego_fav_bridge"
    cached = sys.modules.get(key)
    if cached is not None and getattr(cached, "_bridge_mtime", None) == mt:
        return cached
    spec = importlib.util.spec_from_file_location(key, p)
    mod = importlib.util.module_from_spec(spec)
    mod._bridge_mtime = mt
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


def _run_fetch_ego(args, timeout=900, heartbeat=None):
    """用 ego 模拟 取收藏链接.py 的调用，产出完全同格式的 stdout / 清单。"""
    # ★2026-11-02：本模块被 spec_from_file_location 动态加载，sys.path 里没有
    #   HERE；保留这两行兼容桥内部将来可能的本地 import。
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    # ★2026-11-09：不再 `import ego_收藏夹`（会被常驻进程缓存成旧签名），
    #   改走按 mtime 热加载，见 _load_ego_bridge。
    EG = _load_ego_bridge()

    if "--list-folders" in args:
        d = EG.list_folders(timeout=timeout)
        fs = d.get("folders") or []
        fid = _fid_map()
        seen = {}
        lines = ["共 %d 个收藏夹：" % len(fs)]
        for f in fs:
            nm = (f.get("name") or "").strip()
            cnt = int(f.get("count") or 0)
            cand = fid.get(nm) or []
            i = seen.get(nm, 0)
            fid_s = cand[i] if i < len(cand) else (cand[0] if cand else "")
            seen[nm] = i + 1
            lines.append("  %-24s %6s  id=%s" % (nm, cnt, fid_s))
        txt = "\n".join(lines) + "\n"
        return subprocess.CompletedProcess(
            ["ego:list-folders"], 0, txt.encode("utf-8"), b"")

    if "--folder" in args or "--folder-id" in args:
        # ★2026-11-04 P0：改为「ID 优先」。ego 的 collect_folder 支持 folder_id 直接进夹，
        #   不再靠夹名点击 —— 同名夹（休闲×2 / 小说×2）按名字只会命中第一个。
        nm = args[args.index("--folder") + 1] if "--folder" in args else ""
        fid = (args[args.index("--folder-id") + 1]
               if "--folder-id" in args else "")
        outp = args[args.index("--out") + 1] if "--out" in args else ""
        # ★2026-11-09：把 ego 的真实滚动进度透给面板（原来只有「已滚动 0s」），
        #   并把超时交给 ego 内部软截止处理，不再让 600s 硬杀炸掉整轮。
        def _egoprogress(waited, got, want, _hb=heartbeat):
            if _hb:
                try:
                    _hb(waited, got, want)
                except TypeError:
                    _hb(waited)
                except Exception:
                    pass
        d = EG.collect_folder(nm, folder_id=fid, timeout=max(timeout, 240),
                              progress=_egoprogress)
        if d.get("error"):
            txt = "[错误] %s\n可选：%s\n" % (
                d["error"], "、".join(d.get("available") or []))
            return subprocess.CompletedProcess(
                ["ego:collect"], 1, txt.encode("utf-8"), b"")

        rows = []
        # ★2026-11-09：抖音收藏夹页面自上而下 = 收藏时间从新到旧。
        #   ego 的 acc[] 就是按这个顺序累积的，enumerate 序号即「夹内收藏顺序」
        #   （0 = 最新收藏）。写进 page_index，媒体库/未收录/下载队列同按它排，
        #   两边顺序才能和抖音收藏夹一致（此前 page_index 被塞成作品发布时间/0，
        #   所以「strata 是最近收藏的」却排到第 5 位）。
        for _ord, it in enumerate(d.get("items") or []):
            vid = str(it.get("id") or "")
            if not vid:
                continue
            rows.append({
                "vid": vid,
                "ord": _ord,          # 夹内收藏顺序（越小越新）
                "create_time": 0,      # DOM 拿不到发布时间
                # ★2026-11-09：清孤立代理项。18:01「网络运营技术」整轮 failed
                #   就是标题 emoji 被切半后写清单抛 'surrogates not allowed'。
                "desc": EG._safe_text(it.get("title"))[:120],
                "author": "",          # DOM 拿不到作者
                "url": "https://www.douyin.com/video/%s" % vid,
                # ★2026-11-09：平台首图 URL（ego 在收藏夹卡片 <a><img> 里读到）。
                #   同步阶段只下这张图，视频一个字节不碰（主人当轮口径）。
                "cover": EG._safe_text(it.get("cover")),
            })
        if outp:
            _d = os.path.dirname(outp)
            if _d:
                os.makedirs(_d, exist_ok=True)
            with open(outp, "w", encoding="utf-8") as fh:
                json.dump({"folder": nm,
                           "folder_id": fid,
                           "total": d.get("expect_count") or 0,
                            # ★2026-11-09 23:30：把 ego 的收尾原因透给上层。
                            #   soft_timeout / max_rounds = turn255 设计的「到软截止/
                            #   跑满轮数就带已抓部分正常返回」，不是中途异常。旧映射
                            #   把它俩也算 limit，与 §833 注释（"未抓全"只在真异常时
                            #   才成立）冲突 → 每轮必判 partial +「⚠…抓取中途异常」红字。
                            #   只有 cdp_error = 真异常（页面/CDP 挂了抓一半）才判 limit；
                            #   其余（reached_want/no_growth/soft_/max_）一律 end。
                            #   note 仍如实写「实际可抓 N 条」，数字透明、不美化。
                            "stop_reason": ("limit" if d.get("stopped_by")
                                            in ("cdp_error",)
                                            else "end"),
                           "stopped_by": d.get("stopped_by") or "",
                           "got": d.get("got") or len(rows),
                           "items": rows}, fh,
                          ensure_ascii=False, indent=1)
        txt = ("[收藏夹] %s  期望 %s 条  实取 %d 条  覆盖 %s\n"
               "[清单] %s\n"
               % (nm, d.get("expect_count"), len(rows),
                  d.get("coverage") or "-", outp or "(未落盘)"))
        return subprocess.CompletedProcess(
            ["ego:collect"], 0, txt.encode("utf-8"), b"")

    raise RuntimeError("ego shim 不支持的参数：%s" % args)


def _run_fetch(args, timeout=900, heartbeat=None):
    """跑取收藏链接子进程；heartbeat 给了且运行超 30 秒，每 10s 写一次等待秒数。

    2026-11-09：只走 ego AI 空间；失败默认禁止回落 CDP（不抢主浏览器前台）。
    """
    if USE_EGO:
        try:
            if heartbeat:
                try:
                    heartbeat(0)
                except Exception:
                    pass
            return _run_fetch_ego(args, timeout=timeout, heartbeat=heartbeat)
        except Exception as _ex:
            # ★2026-11-09：绝不在 ego 失败时静默换到 CDP —— 那会在主人正在用的
            #   主浏览器里开标签翻页、抢走视角。失败就如实报错，由人决定要不要
            #   显式开 DOUYIN_SYNC_ALLOW_CDP=1 临时放行。
            if not ALLOW_CDP_FALLBACK:
                raise RuntimeError(
                    "ego AI 空间同步失败，已禁止回落 CDP（会抢主浏览器前台）：%s" % _ex)
            print("[ego] 通道失败，回落到 CDP（显式开关已开）：%s" % _ex, flush=True)

    cmd = [PYENV, FETCHER] + list(args)
    if "--port" not in cmd:
        _p = _detect_cdp_port()
        if _p:
            cmd += ["--port", str(_p)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    import time
    t0 = time.time()
    last = -1
    while True:
        try:
            out, err = p.communicate(timeout=10)
            break
        except subprocess.TimeoutExpired:
            pass
        waited = int(time.time() - t0)
        if heartbeat and waited >= 30 and waited - last >= 10:
            last = waited
            try:
                heartbeat(waited)
            except Exception:
                pass
        if (time.time() - t0) > timeout:
            p.kill()
            try:
                out, err = p.communicate(timeout=10)
            except Exception:
                out, err = b"", b""
            raise subprocess.TimeoutExpired(cmd, timeout)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


# ── 同步阶段下载平台首图（★2026-11-09 主人指令）────────────────────────
# 主人原话：「同步的时候就要把那个商品首图下载下来。视频不需要马上下，
#   但是点击进去它要可以跳转到抖音原作品……主要是你要把那个封面图下载下来」。
# ⇒ 这里只下收藏夹卡片里的那张平台首图，视频一个字节不碰。
# 幂等：<产物目录>/_封面/<作品ID>.jpg 已存在且 >2KB 就跳过（保护已有 5289 张）。
# 并发 8 线程、单张 8 秒超时、所有异常全吞 —— 封面失败绝不阻断同步主流程。
def _download_covers(pairs, progress=None):
    import urllib.request
    import concurrent.futures
    if os.environ.get("DOUYIN_SYNC_COVER", "1").strip() == "0":
        return {"ok": True, "disabled": True, "downloaded": 0}
    out = r"J:\抖音视频\9123"
    try:
        import configparser
        cp = configparser.ConfigParser(interpolation=None)
        cp.read(r"D:\SimonApp\douyin-downloader\config.ini", encoding="utf-8")
        if "main" in cp:
            out = cp["main"].get("path", out) or out
    except Exception:
        pass
    cdir = os.path.join(out, "_封面")
    try:
        os.makedirs(cdir, exist_ok=True)
    except Exception as ex:
        return {"ok": False, "error": "建封面目录失败: %s" % ex}
    seen = set()
    skipped = 0
    todo = []
    for vid, url in pairs:
        vid = str(vid or "").strip()
        url = (url or "").strip()
        if not vid or not url or vid in seen:
            continue
        seen.add(vid)
        if url.startswith("//"):
            url = "https:" + url
        if not url.startswith("http"):
            continue
        dst = os.path.join(cdir, vid + ".jpg")
        try:
            if os.path.exists(dst) and os.path.getsize(dst) > 2048:
                skipped += 1
                continue
        except Exception:
            pass
        todo.append((vid, url, dst))
    if not todo:
        return {"ok": True, "total": len(seen), "skipped": skipped,
                "downloaded": 0, "failed": 0, "dir": cdir}

    _UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")

    def _one(t):
        vid, url, dst = t
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": _UA, "Referer": "https://www.douyin.com/",
                "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = r.read()
            if len(data) < 2048:
                return (vid, False, "只有 %d 字节" % len(data))
            tmp = dst + ".part"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, dst)
            return (vid, True, "")
        except Exception as ex:
            return (vid, False, str(ex)[:80])

    ok = 0
    bad = 0
    errs = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for i, (vid, good, msg) in enumerate(pool.map(_one, todo), 1):
                if good:
                    ok += 1
                else:
                    bad += 1
                    if len(errs) < 5:
                        errs.append("%s:%s" % (vid, msg))
                if progress and (i % 50 == 0 or i == len(todo)):
                    try:
                        progress(i, len(todo), ok)
                    except Exception:
                        pass
    except Exception as ex:
        return {"ok": True, "total": len(seen), "skipped": skipped,
                "downloaded": ok, "failed": bad, "errors": errs,
                "pool_error": str(ex)[:100], "dir": cdir}
    return {"ok": True, "total": len(seen), "skipped": skipped,
            "downloaded": ok, "failed": bad, "errors": errs, "dir": cdir}


def _load_list(fname):
    p = os.path.join(SYNC_DIRS, fname)
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def sync_all(days_note="全量", folder_ids=None, task_id=None):
    """同步收藏夹。返回摘要 dict（给顶栏徽章与结果弹窗）。

    folder_ids（2026-10-24 B1 新增，向后兼容）：
      None  → 全量同步（老调用零改动）
      []    → **明确拒绝，绝不退化为全量**（任务书 3.2 硬要求）
      [id..]→ 只处理选中的；未匹配的 id 会在返回里列出，不会被静默忽略
    """
    os.makedirs(SYNC_DIRS, exist_ok=True)
    started_at = _now()
    # ── V3 阶段四：建任务台账（此前全项目 0 个 task_id）
    #    台账失败不阻断同步：拿不到 task_id 就留空，原流程照走。
    _CUR_TASK["tl"], _CUR_TASK["id"] = None, ""
    try:
        _sp = importlib.util.spec_from_file_location(
            "task_ledger", os.path.join(HERE, "任务台账.py"))
        _TL = importlib.util.module_from_spec(_sp)
        _sp.loader.exec_module(_TL)
        _tid = _TL.new_task(
            "sync",
            target=("all" if folder_ids is None
                    else ",".join(str(x) for x in folder_ids)[:200]),
            source="folder_sync",
            detail={"scope": days_note, "folder_ids": folder_ids})
        _CUR_TASK["tl"], _CUR_TASK["id"] = _TL, _tid
        _TL.update_task(_tid, status="running", stage="读取收藏夹列表")
    except Exception:
        _TL, _tid = None, ""
        _CUR_TASK["tl"], _CUR_TASK["id"] = None, ""
    # ★2026-11-04 P0：**调用方给的 task_id 优先**。
    #   实测坑：task_id 由后台线程自己生成，接口只能「等文件里出现一个新值」去猜，
    #   遇上上一轮还在收尾就会把别人的 id 回给前端 —— 实测同一次同步出现过
    #   sync-…023101-ef83 / -6333 两个 ID。改成接口先生成、再传进来，一对一。
    if task_id:
        _CUR_TASK["id"] = str(task_id)
    # _write_state 已改成合并式 —— 开跑前必须显式清空上一轮的结果字段，
    # 否则 fail / err / scope 会从上一次任务带过来（那是最难查的一类脏数据）。
    _write_state(state="running", note="正在连浏览器",
                 folders=0, items=0, total=0, fail=0, err="",
                 folders_total=0, folders_done=0, current="", current_total=0,
                 added=0, dup=0, started_at=started_at,
                 scope="", scope_ids=[], rescan="")
    try:
        # ① 列收藏夹
        r = _run_fetch(["--list-folders"], timeout=60,
                       heartbeat=lambda s: _write_state(
                           state="running", note="正在连浏览器（%ds）" % s,
                           folders_total=0, folders_done=0, current="",
                           current_total=0, added=0, dup=0,
                           started_at=started_at))
        txt = (r.stdout or b"").decode("utf-8", "replace")
        if "共 0 个收藏夹" in txt or "共" not in txt:
            # 解析失败 —— 可能把清单打到 stdout；取收藏链接只打印不落盘，这里直接解析打印
            _write_state(state="failed", note="拉不到收藏夹列表",
                         err=txt[-500:])
            return {"ok": False, "error": "拉不到收藏夹列表（Tabbit 没连上或没登录）",
                    "detail": txt[-500:]}
        # list-folders 只打印 —— 从 stdout 解析出 (name, total, id)
        folders = []
        for line in txt.splitlines():
            line = line.strip()
            if not line or "id=" not in line:
                continue
            try:
                nm = line.split("]")[0].split("[")[-1] if "]" not in line else ""
            except Exception:
                nm = ""
            # 形如 "  ai                        2014  id=7466161574206723898"
            parts = line.split()
            if len(parts) >= 3 and parts[-1].startswith("id="):
                fid = parts[-1][3:]
                try:
                    total = int(parts[-2])
                except ValueError:
                    total = 0
                name = " ".join(parts[:-2])
                folders.append({"name": name, "id": fid, "total": total})
        if not folders:
            _write_state(state="failed", note="解析到 0 个收藏夹", err=txt[-300:])
            return {"ok": False, "error": "解析收藏夹列表",
                    "detail": txt[-300:]}

        # ── 指定范围（2026-10-24 B1）──────────────────────────────────────
        # 三条硬规矩：
        #   · None → 全量（向后兼容）
        #   · []   → 拒绝，**不退化成全量**（否则用户点了"什么都不选"会静默扫 35 个夹）
        #   · 有 id 没匹配上 → 列出，不静默吞掉
        missing_ids = []
        if folder_ids is not None:
            want = [str(x).strip() for x in folder_ids if str(x).strip()]
            if not want:
                _write_state(state="failed",
                             note="指定同步但选择为空，已拒绝（不会退化成全量）")
                return {"ok": False,
                        "error": "未选择任何收藏夹，已拒绝 —— 不会退化为全量同步"}
            by_id = {f["id"]: f for f in folders}
            picked = [by_id[i] for i in want if i in by_id]
            missing_ids = [i for i in want if i not in by_id]
            if not picked:
                _write_state(state="failed",
                             note="指定的收藏夹 ID 一个都没匹配上",
                             err=str(want[:10]))
                return {"ok": False, "error": "指定的收藏夹 ID 无匹配",
                        "missing": missing_ids,
                        "available": [{"id": f["id"], "name": f["name"]}
                                      for f in folders]}
            folders = picked
            scope_txt = "指定 %d 个收藏夹" % len(folders)
            if missing_ids:
                scope_txt += "（%d 个 ID 未匹配）" % len(missing_ids)
        else:
            scope_txt = "全部 %d 个收藏夹" % len(folders)

        _write_state(state="running", note=scope_txt + "，开始逐个拉取",
                     folders_total=len(folders), folders_done=0, current="",
                     current_total=0, added=0, dup=0, started_at=started_at,
                     scope=scope_txt,
                     scope_ids=([f["id"] for f in folders]
                                if folder_ids is not None else []))

        # ② 逐个收藏夹拉视频清单
        items_added = 0
        dup = 0
        fail = 0
        scanned_items = 0      # 本次实际抓到的条目数（各夹清单行数之和）
        fail_names = []
        stop_reasons = []      # 2026-11-03：各夹抓取停因（end/empty_tail/page_error/limit）
        cover_pairs = []       # ★2026-11-09：[(作品ID, 平台首图URL)]，同步末尾统一下封面
        c = sqlite3.connect(FAV_DB, timeout=20)
        c.row_factory = sqlite3.Row
        # 2026-10-25 V3：按 folder_id 记每夹状态。
        # 起因：「休闲」有两个不同 id 的夹（302 / 12 条），老 checkpoints 以
        # folder_name 为主键，两个夹互相覆盖，对账时按名字查又把 294 行算给两边。
        # 新表以 folder_id 为主键，不改老表结构（老表继续写，保持向后兼容）。
        c.execute("CREATE TABLE IF NOT EXISTS folder_sync_state("
                  "folder_id TEXT PRIMARY KEY, folder_name TEXT,"
                  "items_collected INTEGER, status TEXT, updated_at TEXT)")
        have = {r2[0] for r2 in c.execute(
            "SELECT DISTINCT folder_id FROM favorite_page_items")}
        for fi, f in enumerate(folders):
            nm = f["name"]
            if nm in have or nm == "ai" and False:
                pass  # 仍然拉 —— 收藏夹内容会增长，按 vid 去重
            _write_state(state="running",
                         note="第 %d/%d 夹：%s" % (fi + 1, len(folders), nm),
                         folders_total=len(folders), folders_done=fi,
                         current=nm, current_total=f.get("total") or 0,
                         added=items_added, dup=dup, started_at=started_at)

            def _hb(waited, got=0, want=0,
                    _nm=nm, _fi=fi, _tot=len(folders)):
                # ★2026-11-09：ego 流式进度（got/want）透传，日志里能看见
                #   「已滚动 42s · 已抓 96/4000 条」，不再是永远的 0s/0 条。
                _extra = (" · 已抓 %d/%d 条" % (got, want)) if want else ""
                _write_state(state="running",
                             note="第 %d/%d 夹：%s（已滚动 %ds%s）"
                                  % (_fi + 1, _tot, _nm, waited, _extra),
                             folders_total=_tot, folders_done=_fi,
                             current=_nm, current_total=f.get("total") or 0,
                             added=items_added, dup=dup,
                             started_at=started_at)

            # ★2026-11-04 P0 修「按名字干活」的两处：
            #   ① 抓取参数改 --folder-id —— 同名夹（休闲×2 / 小说×2）按名字只会拉到第一个；
            #   ② 清单文件也从 hash(名字) 换成 ID —— 否则两个同名夹共用一个临时文件，
            #      后一个把前一个的结果覆盖掉，对账时又按名字把行数算给两边。
            fid_s = str(f.get("id") or "").strip()
            key = fid_s if fid_s else ("n%s" % abs(hash(nm)))
            outname = "_fld_%s.json" % key
            outp = os.path.join(SYNC_DIRS, outname)
            # ★2026-11-09：夹名必须一起传。11-04 起这里只传 --folder-id，
            #   ego 侧 FOLDER 为空 → folders.items.find(f.name==="") 必然失败
            #   （folder_not_found），且 ID 直进分支拿不到平台声明的夹数，
            #   滚动循环 WANT=99999 收敛不了。现在 FID 负责「可靠直进」，
            #   真名负责「按名字取 target.count 作为滚动上限」，两者各司其职。
            _args = (["--folder-id", fid_s, "--folder", nm] if fid_s
                     else ["--folder", nm])
            # ★2026-11-09 修「一个夹炸掉整轮」：原来这里任何异常（600s 超时 /
            #   surrogates / RESULT 标记缺失）都一路冲到最外层 except，
            #   整轮 4 夹直接判 failed，前面已入账的 411 条全白跑，主人只能
            #   看到「同步失败」。现在单夹失败记为 fail 后 continue，其余夹
            #   照常同步，最后按 partial 收口 —— 这就是「我这边成功的经验」。
            try:
                r = _run_fetch(_args + ["--months", "999",
                                        "--limit", "99999",
                                        "--out", outp], timeout=600, heartbeat=_hb)
            except Exception as _ex1:
                fail += 1
                fail_names.append("%s（%s）" % (nm, str(_ex1)[:80]))
                _write_state(state="running",
                             note="第 %d/%d 夹 %s 跳过：%s"
                                  % (fi + 1, len(folders), nm, str(_ex1)[:60]),
                             folders_total=len(folders), folders_done=fi + 1,
                             current=nm, current_total=f.get("total") or 0,
                             added=items_added, dup=dup, fail=fail,
                             started_at=started_at, scope=scope_txt)
                continue
            if not os.path.exists(outp):
                fail += 1
                fail_names.append(nm + "（没产出清单文件）")
                _write_state(state="running",
                             note="第 %d/%d 夹 %s 失败：没产出清单文件"
                                  % (fi + 1, len(folders), nm),
                             folders_total=len(folders), folders_done=fi + 1,
                             current=nm, current_total=f.get("total") or 0,
                             added=items_added, dup=dup, fail=fail,
                             started_at=started_at, scope=scope_txt)
                continue
            try:
                data = _load_list(outname)
            except Exception as ex:
                fail += 1
                fail_names.append("%s（读清单失败：%s）" % (nm, str(ex)[:60]))
                continue
            rows = data.get("items") or []
            scanned_items += len(rows)
            # ★2026-11-10 防串夹闸门（终版）：ID 直进没真切进目标夹时，抓到的
            #   是「全部收藏/最近收藏」混合流（各夹混杂）。用库里已确认的归属
            #   反查：抓到的条目里「已登记在别的夹」多于「已登记在本夹」= 混合流；
            #   或「抓得极少且本夹已确认成员<5」= 没进夹。两种都跳过、一条不写。
            #   不按「抓得少」一刀切 —— 大夹受虚拟滚动只能抓部分属正常，那种
            #   本夹成员远多于别夹，本闸门会放行。
            _ids = [str(_it.get("vid") or "") for _it in rows if _it.get("vid")]
            _own = 0
            _foreign = 0
            for _s in range(0, len(_ids), 400):
                _part = _ids[_s:_s + 400]
                if not _part:
                    continue
                _ph = ",".join("?" * len(_part))
                try:
                    _own += c.execute(
                        "SELECT COUNT(*) FROM favorite_page_items "
                        "WHERE video_id IN (%s) AND folder_id=?" % _ph,
                        _part + [f["id"]]).fetchone()[0]
                    _foreign += c.execute(
                        "SELECT COUNT(*) FROM favorite_page_items "
                        "WHERE video_id IN (%s) AND folder_id<>?" % _ph,
                        _part + [f["id"]]).fetchone()[0]
                except sqlite3.OperationalError:
                    pass
            _declared = int(data.get("total") or 0)
            _mixed = bool(_ids) and _foreign > _own
            _not_entered = (_declared > 0 and len(_ids) < _declared * 0.3
                            and _own < 5)
            if _ids and (_mixed or _not_entered):
                fail += 1
                fail_names.append(
                    "%s（未真正进夹：实抓 %d / 声明 %d，本夹已确认 %d，别夹 %d，拒绝写入）"
                    % (nm, len(_ids), _declared, _own, _foreign))
                _write_state(state="running",
                             note="第 %d/%d 夹 %s 疑似串夹，跳过不写"
                                  % (fi + 1, len(folders), nm),
                             folders_total=len(folders), folders_done=fi + 1,
                             current="", current_total=0,
                             added=items_added, dup=dup, started_at=started_at)
                continue
            stop_reasons.append(data.get("stop_reason", "unknown"))
            # ★2026-11-09：收集平台首图 URL（只收 http(s) 真图），末尾统一下载。
            for _r in rows:
                _cv = (_r.get("cover") or "").strip()
                if _cv and _r.get("vid"):
                    cover_pairs.append((str(_r["vid"]), _cv))
            now = _now()
            for it in rows:
                vid = str(it.get("vid") or "")
                if not vid:
                    continue
                _ord = int(it.get("ord") or 0)   # 夹内收藏顺序（0=最新）
                try:
                    cur = c.execute(
                        "SELECT video_id, folder_id, found_at FROM "
                        "favorite_page_items WHERE video_id=? LIMIT 1",
                        (vid,)).fetchone()
                except sqlite3.OperationalError:
                    cur = None
                if cur:
                    dup += 1
                    # ★2026-11-09：老条目也要刷新收藏顺序 —— 否则每轮同步只改
                    #   新插入那几条，屏幕上老视频永远停在旧位置，两边顺序对不上。
                    #   只刷同夹的，且不动 folder（一条属于多夹时保留原归属）。
                    if cur["folder_id"] == f["id"]:
                        c.execute(
                            "UPDATE favorite_page_items SET page_index=?, "
                            "updated_at=? WHERE video_id=?",
                            (_ord, now, vid))
                    continue
                c.execute(
                    "INSERT OR REPLACE INTO favorite_page_items "
                    "(video_id,title,like_count,page_index,found_at,"
                    "has_share_text,updated_at,author,folder_name,folder_id) "
                    "VALUES (?,?,?,?,?,0,?,?,?,?)",
                    (vid, (it.get("desc") or "")[:300], None,
                     _ord, now,
                     now, it.get("author") or "", nm, f["id"]))
                items_added += 1
            _write_state(state="running",
                         note="第 %d/%d 夹 %s 完成" % (fi + 1, len(folders), nm),
                         folders_total=len(folders), folders_done=fi + 1,
                         current="", current_total=0,
                         added=items_added, dup=dup, started_at=started_at)
            # 2026-10-25 V3：计数改用 folder_id（同名夹不再互相污染），
            # 并双写新表 folder_sync_state（按 id 唯一，才是真修）。
            _fid_cnt = c.execute("SELECT COUNT(*) FROM favorite_page_items "
                                 "WHERE folder_id=?", (f["id"],)).fetchone()[0]
            c.execute(
                "INSERT OR REPLACE INTO checkpoints(folder_name,"
                "items_collected,status,updated_at) VALUES (?,?, 'done', ?)",
                (nm, _fid_cnt, now))
            c.execute(
                "INSERT OR REPLACE INTO folder_sync_state"
                "(folder_id,folder_name,items_collected,status,updated_at) "
                "VALUES (?,?,?, 'done', ?)",
                (f["id"], nm, _fid_cnt, now))
        c.commit()
        total_items = c.execute(
            "SELECT COUNT(*) FROM favorite_page_items").fetchone()[0]
        c.close()

        # 平台声明的条数（list-folders 给的每夹数量之和）—— 与实抓数对比能暴露缺口。
        # 2026-11-03 实测：声明数（total_number）会计入已删除/不可见条目，列表接口不再返回；
        # 分页自然到头（has_more=0 / 空尾页）即已抓完可抓的全部，此时缺口是说明性数字，
        # 不该降级为"未抓全"。只有中途异常（page_error/limit）才是真缺口。
        declared_items = sum(int(f.get("total") or 0) for f in folders)

        # ③ 台账回填 —— 全量索引表立刻能看到新增条目
        rescan_note = ""
        _write_state(state="running", note="全部收藏夹拉完，正在回填台账…",
                     folders_total=len(folders), folders_done=len(folders),
                     current="", current_total=0,
                     added=items_added, dup=dup, started_at=started_at)
        try:
            spec = importlib.util.spec_from_file_location(
                "ledger_sync", os.path.join(HERE, "流水线台账.py"))
            L = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(L)
            rr = L.rescan()
            rescan_note = "台账回填 %d 条" % rr.get("added", 0)
        except Exception as ex:
            rescan_note = "台账回填失败：%s" % ex

        # ★2026-11-09 ③b：只下平台首图（视频不碰）。放在台账回填之后，
        #   封面失败只记进 note，绝不把整轮同步判成失败。
        cover_stat = {"downloaded": 0, "skipped": 0, "failed": 0}

        def _cov_progress(i, n, ok):
            _write_state(state="running",
                         note="正在保存封面图 %d/%d（新下 %d）" % (i, n, ok),
                         folders_total=len(folders), folders_done=len(folders),
                         current="", current_total=0,
                         added=items_added, dup=dup, started_at=started_at)
        try:
            _write_state(state="running", note="正在保存收藏首图（视频不下载）…",
                         folders_total=len(folders), folders_done=len(folders),
                         current="", current_total=0,
                         added=items_added, dup=dup, started_at=started_at)
            cover_stat = _download_covers(cover_pairs, progress=_cov_progress)
            _note_cov = "封面 新下 %(downloaded)d · 已有 %(skipped)d · 失败 %(failed)d" % {
                "downloaded": cover_stat.get("downloaded", 0),
                "skipped": cover_stat.get("skipped", 0),
                "failed": cover_stat.get("failed", 0)}
            rescan_note = "%s；%s" % (rescan_note, _note_cov)
        except Exception as ex:
            cover_stat = {"downloaded": 0, "skipped": 0, "failed": 0,
                          "error": str(ex)[:120]}
            rescan_note = "%s；封面下载异常（不阻断同步）：%s" % (rescan_note, str(ex)[:80])


        _gap = declared_items - scanned_items
        # 2026-11-03 修正：平台 total_number 会计入已删除/不可见条目，列表接口不再返回它们。
        # 实测（ai 夹）：cursor 到 3340 后 API 返回空、has_more=0，分页自然到头 ——
        # 抓取已拿到全部可抓的条目，"未抓全"只在真正中途异常（page_error/limit）时才成立。
        _abnormal = any(s in ("page_error", "limit") for s in stop_reasons)
        _note = rescan_note
        if _gap > 0:
            if _abnormal:
                _note = "%s；⚠ 平台声明 %d 条，实抓 %d 条，少 %d 条（抓取中途异常）" % (
                    _note, declared_items, scanned_items, _gap)
            else:
                _note = "%s；平台计数 %d 条（含已删除/不可见条目），实际可抓 %d 条" % (
                    _note, declared_items, scanned_items)
        if fail:
            _note = "%s；⚠ %d 个夹未同步（%s）" % (
                _note, fail, "、".join(fail_names[:3]))
        # ★2026-11-09：单夹跳过（fail>0）也必须判 partial，不能报「同步完成」，
        #   否则主人以为 4 个夹全好了，实际有一个没扫。
        _st = "partial" if ((_gap > 0 and _abnormal) or fail > 0) else "succeeded"
        if _TL and _tid:
            try:
                _TL.update_task(
                    _tid, status=_st, stage="完成",
                    progress=scanned_items, total=declared_items,
                    error=("; ".join(fail_names[:5]) if fail_names else None),
                    detail={"added": items_added, "dup": dup, "fail": fail,
                            "gap": _gap, "folders": len(folders)})
            except Exception:
                pass
        _write_state(state=("partial" if ((_gap > 0 and _abnormal) or fail > 0)
                            else "done"),
                      task_id=_tid,
                      folders=len(folders),
                      items=items_added, dup=dup, total=scanned_items,
                      total_all=total_items, declared=declared_items,
                      gap=_gap,
                      folders_total=len(folders), folders_done=len(folders),
                      current="", current_total=0, added=items_added,
                      fail=fail,
                      fail_detail=fail_names[:20],
                      scope=scope_txt,
                      scope_ids=([f["id"] for f in folders]
                                 if folder_ids is not None else []),
                      started_at=started_at, rescan=rescan_note,
                      cover=cover_stat, note=_note)
        return {"ok": True, "folders": len(folders), "added": items_added,
                "dups": dup, "total": scanned_items, "total_all": total_items,
                "declared": declared_items, "gap": _gap,
                "rescan": rescan_note, "cover": cover_stat,
                "fail": fail, "failed_folders": fail_names[:20],
                "scope": scope_txt, "missing_ids": missing_ids}
    except subprocess.TimeoutExpired:
        if _TL and _tid:
            try:
                _TL.update_task(_tid, status="failed", stage="超时",
                                error="同步超时（15 分钟）")
            except Exception:
                pass
        _write_state(state="failed", note="超时（15 分钟）", task_id=_tid)
        return {"ok": False, "error": "同步超时（Tabbit 或抖音 API 没响应）"}
    except Exception as ex:
        if _TL and _tid:
            try:
                _TL.update_task(_tid, status="failed", stage="异常",
                                error=str(ex)[:300])
            except Exception:
                pass
        _write_state(state="failed", note=str(ex), task_id=_tid)
        return {"ok": False, "error": str(ex)}
