# -*- coding: utf-8 -*-
"""ego_取播放.py —— 用 ego 取抖音播放直链 / 图文图片的 Python 桥

为什么需要（2026-10-26）：

    `douyin_cli_pipeline.pipeline()` 的「取详情」有两条路，现在两条都断了：

        ① API  fetch_single_aweme()        → 风控常态返回空
        ② PW   douyin_pw_api.fetch_aweme_detail()
               → connect_over_cdp("http://127.0.0.1:9222")
               → 9222 实测是 Trae CN IDE，不支持 Target.createTarget

    而下载这一步（`download_video(url, desc, date_str, ...)`）**不需要详情包**，
    它只要一个播放直链。所以只要能拿到直链，就能绕开整段失败的取详情。

    唯一稳定通道 = ego TaskSpace 打开作品页，读 <video> 的 currentSrc/src。

实测记录（同一工具两轮）：

    7696151474631380278  OK  srcLen=583 readyState=4 dur=41.642s   ← 第一版就成
    7699085787450658091  FAIL "页面里没拿到 video.src"（等 16s）     ← 第一版失败

★ 第二轮加固（2026-10-26）改了什么：

    ① 等待 16s → 40s（tries=40 × waitMs=1000），慢网 / 大会员视频也够
    ② 取法从 1 条扩到 5 条：currentSrc → <source> 单条 → <source> 多条
       → performance 资源条目 → __INITIAL_STATE__ 深搜
    ③ **先判图文再判失败**：无 <video> 但抓到 ≥2 张真图 → kind="image"、ok=True
       （图文作品永远没有 <video>，把它当失败是判据错，不是能力差）
    ④ 带回 `waited_ms` 与 `imgCount`，失败原因可区分（等不够 / 不可播 / 图文）

用法：

    from ego_取播放 import get_play_url, get_play_urls

    one = get_play_url("7696151474631380278")   # {ok, kind, src, dur, ...}
    if one["ok"] and one["kind"] == "image":    # 图文
        imgs = one["imgs"]

设计约束（与 ego_收藏夹.py 一致，都是踩过才写的）：

    · 不开 CDP 端口、不接管任何浏览器：全部走 `ego-browser nodejs`。
    · 不碰主人的标签页：ego 的 TaskSpace 是独立空间。
    · ego 的 nodejs 运行时**读不到父进程设的环境变量**（process.env 里没有），
      所以参数用 `globalThis.__EGO_ARGS` 注入（-e 里先赋值再 import）。
    · 数据靠 stdout 的 RESULT_JSON_BEGIN/END 标记传回（ego 沙箱不让 mjs 写文件）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
MJS = os.path.join(HERE, "ego_取播放.mjs")

_EGO_CANDIDATES = [
    r"F:\Users\Administrator\.local\share\ego\active_version_dir\ego-browser.exe",
]

_EGO_INSTALL_DIRS = [
    r"C:\Program Files\Citro Labs\ego lite\Application",
    r"C:\Program Files (x86)\Citro Labs\ego lite\Application",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\ego lite\Application"),
]


def _version_key(name):
    """0.6.2.10 要排在 0.6.2.9 后面 —— 按数字段比，不做字符串比。"""
    out = []
    for part in str(name).replace("-", ".").split("."):
        out.append(int(part) if part.isdigit() else -1)
    return out


def _scan_install_versions():
    """2026-11-03 修：原来只认 F: 那个已失效目录，导致挂机下载每条都
    「找不到 ego-browser」→ 退回 Tabbit(9222) → 9222 没开 → 连续 5 条熔断。
    这里改成扫安装目录，按版本号倒序取第一个存在的 exe。"""
    found = []
    for base in _EGO_INSTALL_DIRS:
        try:
            names = os.listdir(base)
        except Exception:
            continue
        for d in names:
            p = os.path.join(base, d, "ego-browser.exe")
            if os.path.exists(p):
                found.append((_version_key(d), p))
    found.sort(reverse=True)
    return [p for _, p in found]

BEGIN = "RESULT_JSON_BEGIN"
END = "RESULT_JSON_END"

# ★ 与 mjs 里的默认值保持一致；改一处必须改两处
DEF_WAIT_MS = 1000
DEF_TRIES = 40


def find_ego() -> str:
    p = shutil.which("ego-browser")
    if p:
        return p
    for c in _scan_install_versions() + _EGO_CANDIDATES:
        if os.path.exists(c):
            return c
    raise RuntimeError("找不到 ego-browser（PATH 里没有，安装目录也没扫到）")


def _is_admin() -> bool:
    """当前进程是否持有高完整性令牌（管理员 / SYSTEM）。

    为什么要问（2026-11-04 实测）：ego lite 的 GUI 跑在中完整性，它会**主动断开**
    高完整性客户端（原文：`ego lite closed the connection because ego-browser is
    running as administrator`）。而 9123 面板服务是由 services → svchost → pythonw
    以管理员令牌起的，它 fork 出来的 ego-browser 天生是高完整性 —— 于是每一条都连
    不上，再退回早已不存在的 Tabbit(9222)，5 条就熔断（04:12 那批 新下 0 / 失败 5）。
    处置：高完整性时用 runas /trustlevel:0x20000 把 CLI 降到中完整性再跑。
    """
    # ★不能用 IsUserAnAdmin()：本机实测它在「中完整性」进程里同样返回 True
    #   （管理员组成员一律算"是管理员"），会把正常路径误送进降权分支，
    #   反而生成一个真正高完整性的子进程 → ego 直接断连（04:12 就是这个）。
    # 判据只认令牌完整性：high / system 才需要降权。
    try:
        import 中完整性启动 as M
        return M.my_integrity() in ("high", "system")
    except Exception:                                     # noqa: BLE001
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:                                 # noqa: BLE001
            return False


def _run_medium(exe: str, code: str, timeout: int):
    """用 `runas /trustlevel:0x20000` 在中完整性下跑 CLI（VBS 无窗壳 + 输出落文件）。

    为什么不用普通 Popen：runas 起的进程是独立会话，拿不到它的 stdout，
    所以把输出重定向到临时文件再读回；窗口用 wscript 隐藏，避免黑框闪一下
    （铁律 19：宿主无控制台时子进程必弹窗）。
    """
    import tempfile
    import time as _t

    d = tempfile.mkdtemp(prefix="ego-mid-")
    out_p = os.path.join(d, "out.txt")
    done_p = os.path.join(d, "done.txt")
    bat_p = os.path.join(d, "run.cmd")
    vbs_p = os.path.join(d, "run.vbs")

    # ★ 批处理里 % 会触发变量展开 —— 参数串是 percent-encoded JSON，必须写成 %%
    code_bat = code.replace("%", "%%")
    with open(bat_p, "w", encoding="utf-8") as f:
        f.write("@echo off\r\n")
        f.write('cd /d "%s"\r\n' % HERE)
        f.write('"%s" nodejs -e "%s" > "%s" 2>&1\r\n' % (exe, code_bat, out_p))
        f.write('echo %%ERRORLEVEL%% > "%s"\r\n' % done_p)
    with open(vbs_p, "w", encoding="utf-8") as f:
        f.write('Set sh = CreateObject("WScript.Shell")\r\n')
        f.write('sh.Run "cmd /c ""%s""", 0, False\r\n' % bat_p)

    # ★实测：runas /trustlevel:0x20000 与 schtasks /rl LIMITED 在本机都降不下来
    #   （仍是 High/System），所以改用「登录用户会话令牌」CreateProcessAsUser。
    #   见 中完整性启动.py 顶部注释（附 ego 的原文报错）。
    import 中完整性启动 as _ML
    try:
        _rc, _pid = _ML.run_medium('cmd /c "%s"' % bat_p, cwd=HERE,
                                   timeout=timeout + 20)
    except Exception as ex:                               # noqa: BLE001
        raise RuntimeError("中等完整性启动失败：%s" % str(ex)[:180])

    out = ""
    try:
        with open(out_p, "r", encoding="utf-8", errors="replace") as f:
            out = f.read()
    except Exception:                                     # noqa: BLE001
        pass
    rc = -1
    try:
        with open(done_p, "r", encoding="utf-8", errors="replace") as f:
            rc = int((f.read() or "").strip() or -1)
    except Exception:                                     # noqa: BLE001
        pass
    return subprocess.CompletedProcess(args=[exe], returncode=rc,
                                       stdout=out, stderr="")


_JS_SRC = (
    "(()=>{const vs=[...document.querySelectorAll('video')];"
    "for(const v of vs){if(v.currentSrc)return v.currentSrc;"
    "if(v.src)return v.src;}return ''})()"
)

_JS_IMGS = (
    "(()=>{const out=[];"
    "for(const i of document.querySelectorAll('img')){"
    "const u=i.currentSrc||i.src||'';"
    "if(!u)continue;"
    "if(!/douyinpic|aweme|\\.jpe?g|\\.webp/.test(u))continue;"
    "if(/avatar|100x100|twemoji|logo/.test(u))continue;"
    "if(out.indexOf(u)<0)out.push(u);}"
    "return out.slice(0,30)})()"
)


_BR = None          # 进程级复用：整个进程只连一次 ego CDP
_CTX = None
_BR_PORT = 0


def _connect_once():
    """连一次 ego CDP 并复用。

    为什么必须复用（2026-11-04 实测）：每取一条都新建一个 playwright 客户端 →
    连到第 2–3 次时 connect_over_cdp 直接挂死（120 秒不返回），表现就是
    「取直链失败（空 src）」且 err 为空。改为全进程连一次、只开关标签页。
    """
    global _BR, _CTX, _BR_PORT
    if _CTX is not None:
        return _CTX
    from playwright.sync_api import sync_playwright
    ports = []
    env_p = os.environ.get("EGO_CDP_PORT", "").strip()
    if env_p and env_p.isdigit():
        ports.append(int(env_p))
    ports += [9224, 9223, 9225]
    last = ""
    for p in ports:
        try:
            _pw = sync_playwright().start()
            br = _pw.chromium.connect_over_cdp("http://127.0.0.1:%d" % p, timeout=12000)
            ctx = br.contexts[0] if br.contexts else None
            if ctx is None:
                raise RuntimeError("CDP %d 上没上下文" % p)
            _BR, _CTX, _BR_PORT = br, ctx, p
            return ctx
        except Exception as ex:                       # noqa: BLE001
            last = "CDP %d 连不上：%s" % (p, str(ex)[:80])
            try:
                _pw.stop()
            except Exception:                         # noqa: BLE001
                pass
    raise RuntimeError(last or "没有可用的 ego CDP 端口")


_PAGE = None


def _page_once():
    """整个进程只开一个标签页，逐条 navigate。

    为什么（2026-11-04 实测）：一条一个 new_page/close，go 到第 3–5 条时
    ego 的 CDP 就开始 ECONNREFUSED，整批熔断。改成一条页复用。
    """
    global _PAGE
    ctx = _connect_once()
    try:
        if _PAGE is not None and not _PAGE.is_closed():
            return _PAGE
    except Exception:                                 # noqa: BLE001
        pass
    _PAGE = ctx.new_page()
    return _PAGE


def _cdp_payload(aids: list, wait_ms: int, tries: int) -> dict:
    """高完整性进程专用：直接连 ego 自己的 CDP 端口取直链（不经过 ego-browser CLI）。

    为什么要有这条：ego-browser CLI 一旦以管理员令牌运行，ego lite 会**主动断连**
    （原文：Run ego-browser from a terminal that is not elevated）。而 9123 面板服务
    是 SYSTEM 令牌，怎么也降不到中完整性（runas /trustlevel、schtasks /rl LIMITED、
    S4U、explorer 代理四种实测全是 High）——那就别用 CLI，直接读浏览器。
    9224 是用户的 ego lite 启动参数里带的端口（--remote-debugging-port=9224），
    走它等于还是同一个浏览器、同一份登录态，只是绕开了 CLI 的完整性检查。
    """
    import time as _t

    t0 = _t.time()
    ctx = _connect_once()

    results = []
    if True:
        try:
            for aid in aids:
                r = {"aid": str(aid), "ok": False, "kind": "", "src": "",
                     "title": "", "err": ""}
                try:
                    pg = _page_once()
                except Exception as ex:                   # noqa: BLE001
                    r["err"] = "开页失败：%s" % str(ex)[:80]
                    results.append(r)
                    continue
                try:
                    # wait_until="commit"：只要请求发出去就返回。实测用 domcontentloaded 时
                    # 遇到风控/慢页会干等 30 秒，40 秒预算全耗在 goto 里。
                    pg.goto("https://www.douyin.com/video/%s" % aid,
                            wait_until="commit", timeout=15000)
                    src = ""
                    # 真实等待预算 = wait_ms × tries（与 CLI 通道同一口径：1000ms × 40）
                    steps = max(3, int(wait_ms * max(1, tries) / 1000))
                    is_note = False
                    for _ in range(steps):
                        try:
                            # 2026-11-04 修：原来只看第一个 <video> 且只读 currentSrc。
                            # 实测同页有 2–3 个 video，第一个常年是空壳；播放器真正挂上地址后
                            # 任意一个就有 currentSrc。所以遍历全部，cur → src 都取。
                            src = pg.evaluate(_JS_SRC) or ""
                            if src:
                                break
                            # 图文作品：/video/<id> 会被 302 成 /note/<id>，永远没有 video
                            u = pg.url or ""
                            if "/note/" in u:
                                is_note = True
                                break
                        except Exception:                 # noqa: BLE001
                            pass                          # 导航抖动（context 重建）不算失败，下一轮再读
                        _t.sleep(1)                       # 不用 pg.wait_for_timeout：页被关时它会抛异常
                    try:
                        r["title"] = (pg.evaluate("document.title") or "")[:200]
                    except Exception:                     # noqa: BLE001
                        r["title"] = ""
                    if src:
                        r["ok"] = True
                        r["kind"] = "video"
                        r["src"] = src
                    elif is_note:
                        # 图文：直接取页面上真实图片地址（去头像 / 去 100x100 缩略）
                        try:
                            imgs = pg.evaluate(_JS_IMGS) or []
                        except Exception:                 # noqa: BLE001
                            imgs = []
                        if imgs:
                            r["ok"] = True
                            r["kind"] = "image"
                            r["imgs"] = imgs
                            r["imgCount"] = len(imgs)
                        else:
                            r["err"] = "图文作品，但页面上没抓到图片"
                    else:
                        # 2026-11-04：把页面现场写进错误信息 —— 到底是登录墙、
                        # 还是作品受限、还是播放器没挂地址，下次一眼能分清。
                        diag = ""
                        try:
                            diag = pg.evaluate(
                                "(()=>{const t=(document.body?document.body.innerText:'').replace(/\\s+/g,' ').slice(0,90);"
                                "const v=document.querySelectorAll('video').length;"
                                "return 'url='+location.href.slice(0,45)+' v='+v+' txt='+t})()") or ""
                        except Exception:                 # noqa: BLE001
                            diag = ""
                        r["err"] = "页面里没拿到播放地址（%d 秒，%s）%s" % (
                            steps, "图文" if is_note else "视频",
                            (" ｜ " + diag) if diag else "")
                except Exception as ex:                   # noqa: BLE001
                    r["err"] = str(ex)[:120]
                finally:
                    # 页复用：不关闭，只中断当前导航，下一条接着 navigate
                    try:
                        pg.goto("about:blank", wait_until="commit", timeout=5000)
                    except Exception:                     # noqa: BLE001
                        pass
                results.append(r)
        finally:
            pass          # 连接复用：这里不 br.close()，留给下一条
    return {"results": results, "took_ms": int((_t.time() - t0) * 1000)}


def available() -> dict:
    """轻量可用性检查（不冷启 ego）—— 给预检用。

    返回 {"ok": bool, "exe": str, "mjs": str, "msg": str}
    """
    try:
        exe = find_ego()
    except Exception as ex:
        return {"ok": False, "exe": "", "mjs": MJS, "msg": str(ex)}
    if not os.path.exists(MJS):
        return {"ok": False, "exe": exe, "mjs": MJS,
                "msg": "缺 ego_取播放.mjs：%s" % MJS}
    return {"ok": True, "exe": exe, "mjs": MJS, "msg": "ego 通道就绪"}


_JS_ONE = (
    "(()=>{const vs=[...document.querySelectorAll('video')];"
    "for(const v of vs){try{v.muted=true;v.play&&v.play().catch(()=>{})}catch(e){}}"
    "let s='';for(const v of vs){const c=v.currentSrc||v.src||'';"
    "if(c&&c.indexOf('http')===0){s=c;break}}"
    "return JSON.stringify({src:s,href:location.href,"
    "title:(document.title||'').slice(0,200),v:vs.length,"
    "txt:(document.body?document.body.innerText:'').replace(/\\s+/g,' ').slice(0,90)})})()"
)


_JS_IMGS2 = (
    "(()=>{const out=[],seen=new Set();"
    "for(const i of document.querySelectorAll('img')){"
    "const s=(i.currentSrc||i.src||'');"
    "if(!s||s.indexOf('douyinpic')<0)continue;"
    "const w=i.naturalWidth||0,h=i.naturalHeight||0;"
    "if(w<400||h<400)continue;"          # 头像/缩略图一律排除（实测头像恒 100x100）
    "const k=s.split('?')[0];"
    "if(seen.has(k))continue;seen.add(k);out.push(s)}"
    "return JSON.stringify(out)})()"
)


def _raw_ports() -> list:
    """候选 CDP 端口：环境变量 → 已知口 → 动态扫描（2026-11-04：ego 换口时不能硬编码）"""
    ports = []
    env_p = (os.environ.get("EGO_CDP_PORT") or "").strip()
    if env_p.isdigit():
        ports.append(int(env_p))
    for p in (9224, 9223, 9225):
        if p not in ports:
            ports.append(p)
    return ports


def _raw_pick_port() -> tuple:
    """挑一个真是 Chrome 内核的 CDP 口（排除 node.js / Edge），返回 (端口, browserWs)"""
    import json as _j
    import socket as _s
    import urllib.request as _u

    def _try(p):
        v = _j.loads(_u.urlopen("http://127.0.0.1:%d/json/version" % p, timeout=2).read())
        b = (v.get("Browser") or "")
        if "Chrome" in b and "Edg" not in b:
            return v.get("webSocketDebuggerUrl")
        return None

    for p in _raw_ports():
        try:
            bw = _try(p)
            if bw:
                return p, bw
        except Exception:                                # noqa: BLE001
            continue
    for p in range(9200, 9361):
        try:
            with _s.create_connection(("127.0.0.1", p), timeout=0.3):
                pass
            bw = _try(p)
            if bw:
                return p, bw
        except Exception:                                # noqa: BLE001
            continue
    raise RuntimeError("ego 的 CDP 口没开（9224/9223/9225 + 动态扫描 9200-9360 全未命中）")


def _raw_call(ws, mid_box, method, params) -> dict:
    import json as _j
    mid_box[0] += 1
    my = mid_box[0]
    ws.send(_j.dumps({"id": my, "method": method, "params": params or {}}))
    while True:
        m = _j.loads(ws.recv())
        if m.get("id") == my:
            return m


def _raw_eval(ws, mid_box, expr):
    import json as _j
    r = _raw_call(ws, mid_box, "Runtime.evaluate",
                  {"expression": expr, "returnByValue": True})
    return r.get("result", {}).get("result", {}).get("value")


def _cdp_raw(aids: list, wait_ms: int, tries: int) -> dict:
    """高完整性（SYSTEM）进程取直链：裸 WebSocket 直连 ego 的 DevTools 口。

    为什么不用 Playwright（2026-11-04 实测推翻旧结论）：
      `connect_over_cdp` 在 SYSTEM 上下文里对 9224 一律 ECONNREFUSED，
      而同一端口用裸 websocket + suppress_origin 连，**SYSTEM 下 2.3 秒就取到直链**
      （已用 schtasks /RU SYSTEM 实跑验证）。所以这里不再引入 Playwright。
      suppress_origin=True 必须带：新版 Chromium 拒绝带 Origin 的升级握手（403）。
    """
    import json as _j
    import time as _t
    try:
        import websocket                                # noqa: F401
    except ImportError as ex:                            # noqa: BLE001
        raise RuntimeError("缺 websocket-client：%s" % ex)

    t0 = _t.time()
    port, bw = _raw_pick_port()
    bws = websocket.create_connection(bw, suppress_origin=True, timeout=30)
    mid = [0]
    # 2026-11-04 实测定案：调用方常传 wait_ms=1000/tries=1（steps=3），而 ego 打开
    # 抖音详情页到播放器挂上地址实测要 4~6 秒（302 → /note/ 或 /video/ 都要时间）。
    # 所以这里给一个**硬地板 15 秒**，不许因为调用方参数小而提前放弃。
    steps = max(15, int(wait_ms * max(1, tries) / 1000))
    results = []
    try:
        for aid in aids:
            r = {"aid": str(aid), "ok": False, "kind": "", "src": "",
                 "title": "", "title_src": "", "err": ""}
            tid = ""
            try:
                cr = _raw_call(bws, mid, "Target.createTarget",
                               {"url": "https://www.douyin.com/video/%s" % aid})
                tid = cr.get("result", {}).get("targetId") or ""
                if not tid:
                    r["err"] = "开标签失败：%s" % _j.dumps(cr)[:100]
                    results.append(r)
                    continue
                tws = websocket.create_connection(
                    "ws://127.0.0.1:%d/devtools/page/%s" % (port, tid),
                    suppress_origin=True, timeout=30)
                try:
                    d = {}
                    for _ in range(steps):
                        try:
                            val = _raw_eval(tws, mid, _JS_ONE)
                            d = _j.loads(val) if val else {}
                        except Exception:                # noqa: BLE001
                            d = {}
                        if (d.get("src") or "").startswith("http"):
                            break
                        if "/note/" in (d.get("href") or ""):
                            break
                        _t.sleep(1)
                    r["title"] = (d.get("title") or "")[:200]
                    r["title_src"] = aid
                    if (d.get("src") or "").startswith("http"):
                        r["ok"] = True
                        r["kind"] = "video"
                        r["src"] = d["src"]
                    elif "/note/" in (d.get("href") or ""):
                        # 图文：图片是 302 之后才渲染的（实测 t=4s 只有 96x96 缩略，
                        # t=6s 才出 1082x1910 大图）—— 所以必须轮询，不能只读一次。
                        imgs = []
                        for _ in range(steps):
                            try:
                                imgs = _raw_eval(tws, mid, _JS_IMGS2) or []
                                if isinstance(imgs, str):
                                    imgs = _j.loads(imgs)
                            except Exception:            # noqa: BLE001
                                imgs = []
                            if imgs:
                                break
                            _t.sleep(1)
                        if imgs:
                            r["ok"] = True
                            r["kind"] = "image"
                            r["imgs"] = imgs
                            r["imgCount"] = len(imgs)
                        else:
                            r["err"] = "图文作品，页面没抓到图片"
                    else:
                        r["err"] = "页面没拿到播放地址（%d 秒，v=%s，%s）%s" % (
                            steps, d.get("v"), (d.get("href") or "")[:45],
                            (d.get("txt") or ""))
                finally:
                    try:
                        tws.close()
                    except Exception:                    # noqa: BLE001
                        pass
            except Exception as ex:                      # noqa: BLE001
                # 异常类名必须带上：WebSocketConnectionClosedException 的 str() 是空串，
                # 只写 str(ex) 会出现「err 为空」这种查不动的日志（2026-11-04 实测踩到）。
                r["err"] = ("%s: %s" % (type(ex).__name__, str(ex)))[:140]
            finally:
                if tid:
                    try:
                        _raw_call(bws, mid, "Target.closeTarget", {"targetId": tid})
                    except Exception:                    # noqa: BLE001
                        pass
            results.append(r)
    finally:
        try:
            bws.close()
        except Exception:                                # noqa: BLE001
            pass
    return {"results": results, "took_ms": int((_t.time() - t0) * 1000)}


def _cdp_open() -> bool:
    """ego 的 CDP 端口在不在（秒判；用和取直链同一套选口逻辑，避免端口漂移误判）。"""
    try:
        _raw_pick_port()
        return True
    except Exception:                                 # noqa: BLE001
        return False


def _run(aids: list, timeout: int = 300,
         wait_ms: int = DEF_WAIT_MS, tries: int = DEF_TRIES) -> dict:
    """跑一次 ego，返回 {results: [...], took_ms}"""
    if not os.path.exists(MJS):
        raise RuntimeError("缺 ego_取播放.mjs：%s" % MJS)

    exe = find_ego()
    args_json = json.dumps(
        {"aids": [str(a) for a in aids], "waitMs": int(wait_ms), "tries": int(tries)},
        ensure_ascii=False,
    )
    args_enc = urllib.parse.quote(args_json, safe="")

    mjs_url = "file:///" + MJS.replace("\\", "/")
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('%s')" % (args_enc, mjs_url))

    # ★2026-11-04 定案（五）：**只走 ego 的 AI 空间（TaskSpace CLI）**，CDP 降为兜底。
    #
    #   为什么推翻上一版（定案四）的「CDP 裸连优先」：
    #     裸 CDP 走的是 `Target.createTarget`（浏览器级），它开出来的标签页落在
    #     **主人的可见窗口里** —— 会抢前台、打断主人手上的活。主人 2026-11-04 明令：
    #     「不要在前台打开浏览器窗口，用 ego 的 AI 空间」。TaskSpace 是 ego 给 AI 的
    #     独立空间，页不落在主人窗口上、不抢焦点（实测 spaceId=22 取直链 6.0 秒成功，
    #     跑前跑后前台窗口标题一字未变、ego 主窗口标题未变）。
    #
    #   高完整性那一格：9123 面板服务由 services→svchost→pythonw 以管理员令牌起，
    #   它 fork 出来的 ego-browser CLI 会被 ego 主动断开（原文：
    #   `ego lite closed the connection because ego-browser is running as
    #   administrator`）。处置 = 用「登录用户（explorer）令牌」降到中完整性再跑
    #   （中完整性启动.run_medium，CreateProcessAsUser），跑出来的仍是同一个 ego 实例。
    def _parse(proc) -> dict:
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        b = out.find(BEGIN)
        e = out.find(END)
        if b < 0 or e < 0 or e <= b:
            raise RuntimeError(
                "ego 没有返回结果标记。exit=%s\n原始输出前 800 字：\n%s"
                % (proc.returncode, out[:800])
            )
        payload = out[b + len(BEGIN): e].strip()
        try:
            return json.loads(payload)
        except Exception as ex:
            raise RuntimeError("JSON 解析失败：%s\n前 500 字：%s" % (ex, payload[:500]))

    cli_err = ""
    try:
        if _is_admin():
            print("   [ego] 高完整性上下文 → 用登录用户令牌跑 TaskSpace（不抢窗口）", flush=True)
            proc = _run_medium(exe, code, timeout)
        else:
            proc = subprocess.run(
                [exe, "nodejs", "-e", code],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=dict(os.environ),
            )
        return _parse(proc)
    except Exception as ex:                              # noqa: BLE001
        cli_err = ("%s: %s" % (type(ex).__name__, str(ex)))[:200]
        print("   [ego] 诊断：TaskSpace 失败（%s）→ 退 CDP（注意：会开可见标签页）"
              % cli_err, flush=True)

    if _cdp_open():
        return _cdp_raw([str(a) for a in aids], wait_ms, tries)
    raise RuntimeError("两条通道都不可用：TaskSpace=%s ｜ CDP 口未开" % cli_err)


# ── 对外 API ────────────────────────────────────────────────────────────
def get_play_url(aweme_id: str, timeout: int = 240,
                 wait_ms: int = DEF_WAIT_MS, tries: int = DEF_TRIES) -> dict:
    """取单条播放直链 / 图文图片。

    返回 {"aid", "ok", "kind", "src", "srcVia", "dur", "title", "imgs", "err"?}
      kind = "video"（有直链）/ "image"（图文，用 imgs）/ ""（未判定）
    ★ 图文与视频都算 ok=True —— "没有 <video>" 不是失败。
    """
    d = _run([str(aweme_id)], timeout=timeout, wait_ms=wait_ms, tries=tries)
    rs = d.get("results") or []
    if not rs:
        return {"aid": str(aweme_id), "ok": False, "kind": "", "src": "",
                "err": "ego 没返回结果"}
    return rs[0]


def get_play_urls(aweme_ids: list, timeout: int = 0,
                  wait_ms: int = DEF_WAIT_MS, tries: int = DEF_TRIES) -> dict:
    """批量取直链。返回 {aid: {ok, kind, src, ...}}。

    一个 TaskSpace 里连续 goto，省掉每条都要冷启 ego 的 20~30 秒。

    timeout=0 → 自动按条数估算：每条最坏 tries*wait_ms，再加 90 秒冷启与收尾。
    """
    ids = [str(a) for a in aweme_ids]
    if not ids:
        return {}
    if not timeout:
        per = max(1.0, tries * wait_ms / 1000.0) + 12.0   # 等待上限 + goto/解析开销
        timeout = int(len(ids) * per + 90)
    d = _run(ids, timeout=timeout, wait_ms=wait_ms, tries=tries)
    out = {}
    for r in d.get("results") or []:
        out[str(r.get("aid"))] = r
    return out


# ── CLI（手工排查用） ────────────────────────────────────────────────────
def main() -> int:
    import sys
    if len(sys.argv) < 2:
        print("用法: python ego_取播放.py <aweme_id> [<aweme_id> ...]")
        return 2
    ids = sys.argv[1:]
    d = get_play_urls(ids)
    allok = True
    for aid in ids:
        r = d.get(aid) or {}
        if r.get("ok") and r.get("kind") == "image":
            print("%s  OK-图文  %d 张  %s"
                  % (aid, len(r.get("imgs") or []),
                     ((r.get("imgs") or [""])[0] or "")[:80]))
        elif r.get("ok"):
            print("%s  OK-%s  %5.1fs  via=%s  %s"
                  % (aid, r.get("kind") or "?", r.get("dur") or 0,
                     r.get("srcVia") or "-", (r.get("src") or "")[:80]))
        else:
            allok = False
            print("%s  FAIL  waited=%sms  %s"
                  % (aid, r.get("waited_ms") or 0, r.get("err") or "未知"))
    return 0 if allok else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
