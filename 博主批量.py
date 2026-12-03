# -*- coding: utf-8 -*-
"""博主主页批量采集（2026-10-22 主人指令）。

主人原话：「我只要输入这个博主他的主页，他就可以把包括置顶的三条视频在内、
往下算有多少条视频、默认是 30 条，视频的地址全都抓取下来，一条条进去抓下来，
然后把这个地址通过新的链路全都下载下来。其实这条链路就是一条复制的那个快速
处理的链路。只不过他们不是在一个页面里面，核心还是一样的东西。」

所以本模块**只做两件事**：
  ① 抓列表 —— 经 Tabbit(CDP) 在抖音页面里 fetch /aweme/v1/web/aweme/post/，
     翻页到够 N 条为止；置顶（is_top=1）排在前、按 aweme_id 去重
     （抖音会把置顶视频同时留在时间线里，不去重会重复下载）。
  ② 转手 —— 把勾选的链接整段交给 快速处理.quick_start(text, blog=批次id)，
     下载/字幕/进度/重试/归档全部沿用那一条链路，本模块不重复实现。

真源：数据\\博主批量.json（每个批次一条，含清单、勾选、状态）。
口径：默认 30 条（含置顶 3 条在内往下数），可选 20/30/50/100/全部。
前置：Tabbit 带调试端口（9333 优先，退回 9222）且已登录抖音、有抖音页面。
"""

import os
import re
import sys
import json
import time
import shutil
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(_HERE, "数据", "博主批量.json")
# 参数必须用「长串」——2026-10-22 实测：短串（只有 device_platform/aid/channel）
# 抖音照回 status=0、但**不返回置顶**（n=20，is_top 全 0）；换成真实 web 客户端那一整套
# 参数才回 n=23（20 条新 + 3 条置顶，is_top=1）。这是本模块最容易踩的坑。
PAGE = ("device_platform=webapp&aid=6383&channel=channel_pc_web&update_version_code=170400"
        "&pc_client_type=1&version_code=170400&version_name=17.4.0&cookie_enabled=true"
        "&screen_width=1920&screen_height=1080&browser_language=zh-CN&browser_platform=Win32"
        "&browser_name=Chrome&browser_version=148.0.0.0&browser_online=true&engine_name=Blink"
        "&engine_version=148.0.0.0&os_name=Windows&os_version=10&cpu_core_num=16"
        "&device_memory=8&platform=PC")
API_POST = "https://www.douyin.com/aweme/v1/web/aweme/post/"
API_PROFILE = "https://www.douyin.com/aweme/v1/web/user/profile/other/"
PAGE_SIZE = 20
MAX_PAGES = 40          # 兜底：最多翻 40 页（≈800 条），防接口异常时无限翻
PORTS = [9222, 9333]   # 2026-10-22：9222 实测是 Tabbit
_LOCK = threading.Lock()


# ── 状态文件 ────────────────────────────────────────────────────────────
def _load():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            d.setdefault("batches", [])
            d.setdefault("seq", 0)
            return d
        except Exception:
            pass
    return {"v": 1, "seq": 0, "batches": []}


def _save(st):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def _batch(bid):
    for b in _load().get("batches", []):
        if b.get("bid") == bid:
            return b
    return None


def _patch(bid, **kw):
    with _LOCK:
        st = _load()
        for b in st.get("batches", []):
            if b.get("bid") == bid:
                b.update(kw)
                _save(st)
                return b
    return None


# ── CDP：连浏览器、在抖音页面里发请求 ──────────────────────────────────
class _CDP:
    def __init__(self, ws):
        self.ws = ws
        self.mid = 0

    def _call(self, method, params, timeout=40):
        self.mid += 1
        my = self.mid
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        dl = time.time() + timeout
        while time.time() < dl:
            try:
                self.ws.settimeout(2)
                r = json.loads(self.ws.recv())
            except Exception:
                continue
            if r.get("id") != my:
                continue
            return r.get("result", {})
        return {}

    def eval_js(self, expr, timeout=40):
        res = self._call("Runtime.evaluate",
                         {"expression": expr, "returnByValue": True,
                          "userGesture": True, "awaitPromise": True,
                          "timeout": timeout * 1000}, timeout)
        return res.get("result", {}).get("value")

    def fetch(self, url, timeout=40):
        """在页面里 fetch（credentials:include 带登录态），返回解析后的 JSON 或 None。"""
        js = ("(async function(){try{var r=await fetch(%s,{credentials:'include'});"
              "var t=await r.text();return JSON.stringify({ok:r.ok,status:r.status,body:t});}"
              "catch(e){return JSON.stringify({ok:false,error:e.message});}})()"
              % json.dumps(url))
        val = self.eval_js(js, timeout)
        if not val:
            return None
        try:
            env = json.loads(val)
        except Exception:
            return None
        if not env.get("ok"):
            return None
        try:
            return json.loads(env["body"])
        except Exception:
            return None


def _port_alive(port):
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port, timeout=2).read()
        return True
    except Exception:
        return False


def _pick_port():
    env = (os.environ.get("DOUYIN_CDP_PORT") or "").strip()
    if env.isdigit() and _port_alive(int(env)):
        return int(env)
    for p in PORTS:
        if _port_alive(p):
            return p
    return 0


def _targets(port):
    try:
        return json.loads(urllib.request.urlopen(
            "http://127.0.0.1:%d/json" % port, timeout=6).read())
    except Exception:
        return []


def _find_douyin(port):
    for t in _targets(port):
        if t.get("type") == "page" and "douyin.com" in (t.get("url") or ""):
            return t.get("webSocketDebuggerUrl")
    return None


def _new_tab(port, url):
    """开一个标签页（Chrome 新版只认 PUT）。返回 ws url 或 None。"""
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:%d/json/new?%s" % (port, urllib.parse.quote(url, safe="")),
            method="PUT")
        d = json.loads(urllib.request.urlopen(req, timeout=10).read())
        return d.get("webSocketDebuggerUrl")
    except Exception:
        return None


def _connect():
    """连到浏览器里的抖音页面（没有就开一个）。返回 (CDP, 端口)。"""
    import websocket
    port = _pick_port()
    if not port:
        raise RuntimeError(
            "连不上浏览器调试端口（试过 9333 / 9222）。请把 Tabbit 用 "
            "--remote-debugging-port=9333 启动，并登录抖音。")
    ws_url = _find_douyin(port)
    if not ws_url:
        ws_url = _new_tab(port, "https://www.douyin.com/")
        if not ws_url:
            raise RuntimeError(
                "浏览器在 %d 端口上活着，但没有抖音页面、也开不出新页。" % port)
        time.sleep(3)
        ws_url = _find_douyin(port) or ws_url
    # suppress_origin 必须：新版 Chromium 会 403 掉带 origin 的 WebSocket 握手
    ws = websocket.create_connection(ws_url, timeout=60, suppress_origin=True)
    return _CDP(ws), port


# ── 解析主页地址 ────────────────────────────────────────────────────────
_SEC_RE = re.compile(r"/user/([A-Za-z0-9_\-]{20,})")
_SECQ_RE = re.compile(r"[?&]sec_uid=([A-Za-z0-9_\-]+)")
# 「分享主页」复制出来的是「中文说明 + 短链」一整段，直接当 URL 用会被抖音
# 当成搜索词（2026-10-22 实测跳到 douyin.com/user/<中文URL编码>）。必须先抠链接。
_URL_RE = re.compile(r"https?://[^\s\u4e00-\u9fff，。、；：！？（）【】「」“”'\"<>]+")

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")


def _extract_url(s):
    """整段分享文案 → 只取里面第一条 http(s) 链接。"""
    m = _URL_RE.search(s or "")
    if not m:
        return ""
    return m.group(0).rstrip(".,;:)]}\"'>")


def _sec_in(txt):
    """从一段地址里抠 sec_uid（/user/xxx 或 ?sec_uid=xxx 两种形态）。"""
    m = _SEC_RE.search(txt or "")
    if not m:
        m = _SECQ_RE.search(txt or "")
    return m.group(1) if m else ""


def _resolve_short(url, hops=4):
    """服务端跟随短链，返回 (落地地址, 途经地址列表)。

    为什么不在浏览器里 fetch：v.douyin.com 与 douyin.com 跨域，页面内 fetch
    直接 ERR:Failed to fetch（2026-10-22 实测）；而服务端拿 302 的 Location
    就够 —— 短链一跳落到 iesdouyin.com/share/user/<sec_uid>?…，登录都不用。
    """
    class _NoRedir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    op = urllib.request.build_opener(_NoRedir)
    cur, trail = url, []
    for _ in range(hops):
        try:
            r = op.open(urllib.request.Request(cur, headers={"User-Agent": _UA}), timeout=8)
            trail.append(r.geturl())
            return r.geturl(), trail
        except urllib.error.HTTPError as e:
            loc = (e.headers.get("Location") if e.headers else "") or ""
            trail.append(loc or cur)
            if not loc:
                return cur, trail
            nxt = urllib.parse.urljoin(cur, loc)
            if nxt == cur:
                return cur, trail
            cur = nxt
        except Exception:
            return cur, trail
    return cur, trail


_RESOLVE_MJS = os.path.join(_HERE, "ego_解析短链.mjs")


def _ego_resolve_short(url):
    """在 ego 的 AI 任务空间里解析短链，返回最终 URL。

    ★2026-12-03：替代旧的 `/json/new` 方案（那个会在主人浏览器里开标签页）。
    全部走 TaskSpace 隔离页，跳完读 location.href 即关，不碰主人任何标签。"""
    if not os.path.exists(_RESOLVE_MJS):
        return ""
    args = json.dumps({"url": url,
                       "space": "dy resolve %d" % int(time.time() * 1000)})
    enc = urllib.parse.quote(args, safe="")
    mjs_url = "file:///" + _RESOLVE_MJS.replace("\\", "/")
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('%s')" % (enc, mjs_url))
    try:
        p = subprocess.Popen([_ego_exe(), "nodejs", "-e", code],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW",
                                                   0x08000000))
        try:
            txt = p.communicate(timeout=90)[0] or ""
        except subprocess.TimeoutExpired:
            p.kill()
            txt = (p.communicate()[0] or "")
    except Exception:
        return ""
    b, e = "RESULT_JSON_BEGIN", "RESULT_JSON_END"
    if b in txt and e in txt:
        try:
            d = json.loads(txt[txt.index(b) + len(b):txt.index(e)].strip())
            return str(d.get("url") or "")
        except Exception:
            pass
    return ""


def parse_user(link):
    """从各种形态里抠 sec_uid。

    支持：完整主页地址 / 分享短链 v.douyin.com/xxx / iesdouyin 分享页 /
    「分享主页」复制出的整段文案（中文说明 + 短链）/ 直接贴 sec_uid。
    """
    s = (link or "").strip()
    if not s:
        raise ValueError("没给主页地址")
    cand = _extract_url(s) or s
    # ① 长链、分享页：地址里本来就带 sec_uid
    sec = _sec_in(cand) or _sec_in(s)
    if sec:
        return sec
    # ② 直接贴 sec_uid
    if re.match(r"^MS4wLjABAAAA[A-Za-z0-9_\-]+$", s):
        return s
    # ③ 短链：服务端跟 302
    if "douyin.com" in cand:
        final, trail = _resolve_short(cand)
        for f in trail + [final]:
            sec = _sec_in(f)
            if sec:
                return sec
        # ④ 兜底：在 ego 的 AI 任务空间里跳完读地址栏。
        #    ★2026-12-03 主人指令：「所有浏览器动作必须在 ego AI 空间里，不要抢主界面」。
        #    旧实现走 `/json/new` 在主人浏览器开标签页 → 导航 → Page.close，
        #    这就是「获取链接时占用我浏览器」的根源。现在换成 TaskSpace 隔离页。
        try:
            here = _ego_resolve_short(cand)
            sec = _sec_in(here)
            if sec:
                return sec
            if here:
                final = here
        except Exception:
            pass
        raise ValueError(
            "这个地址没跳到博主主页（解析到：%s）。最稳的办法：在浏览器里打开它，"
            "地址栏会变成 www.douyin.com/user/MS4w... 这种长地址，复制那个再贴。"
            % (final or "空")[:120])
    raise ValueError("认不出这个地址里的博主 ID —— 请贴 https://www.douyin.com/user/MS4w... 这种主页链接")


# ── ego 任务空间：读博主主页 DOM 拿作品清单 ────────────────────────────
# ★2026-11-11 全链路改造（主人报「整套流程走不下去」）：
#   旧版走 Tabbit CDP 9222/9333 + 页面内 fetch /aweme/v1/web/aweme/post/。
#   两个断点，各自都足以让「内容刷新」第一步直接 failed：
#     ① 9222/9333 实测均拒绝连接（ego 浏览器实际在 9224，且页面在任务空间里）；
#     ② 页面内直接 fetch 抖音 API 会被
#        "Blocked by ArgusSecurityPlugin Sign Invalid"(403) 挡（缺 a_bogus 签名），
#        ego_收藏夹.mjs 开头有实证，改端口也照样 403。
#   实测唯一可用通道 = ego TaskSpace + 读 DOM（不受签名限制、自动带登录态）。
#   目标博主「掰掰周」页探针：首屏 27 个作品链接、置顶在第一条、
#   封面/标题齐全、真作品 UL 19 条 vs 推荐位 8 条 —— 按「卡片最多的 UL」取，
#   不把别人的视频混进清单。
EGO_MJS = os.path.join(_HERE, "ego_博主.mjs")
_EGO_BEGIN = "RESULT_JSON_BEGIN"
_EGO_END = "RESULT_JSON_END"


def _ego_exe():
    """按版本号降序找 ego-browser.exe（与 ego_收藏夹.py 同一套口径）。"""
    p = shutil.which("ego-browser")
    if p:
        return p
    import glob
    hits = []
    for g in (r"C:\Program Files\Citro Labs\ego lite\Application\*\ego-browser.exe",
              r"C:\Program Files (x86)\Citro Labs\ego lite\Application\*\ego-browser.exe"):
        hits.extend(glob.glob(g))
    if not hits:
        raise RuntimeError("找不到 ego-browser.exe（PATH 与 Program Files 都没扫到）")

    def _v(p):
        try:
            return tuple(int(x) for x in os.path.basename(os.path.dirname(p)).split(".") if x.isdigit())
        except Exception:
            return (0,)
    hits.sort(key=_v, reverse=True)
    return hits[0]


def _ego_fetch(url, limit, space, timeout=200):
    """跑一次 ego_博主.mjs，解析 stdout 里的 RESULT JSON。

    参数走 globalThis.__EGO_ARGS —— ego 的 nodejs 运行时读不到父进程自设的
    环境变量（ego_收藏夹.py 2026-10-26 实测），且 -e 里必须纯 ASCII 一行。
    """
    if not os.path.exists(EGO_MJS):
        raise RuntimeError("缺 ego_博主.mjs：%s" % EGO_MJS)
    args = json.dumps({"url": url, "limit": int(limit or 30), "space": space,
                       "max_rounds": 40, "soft_ms": 150000}, ensure_ascii=False)
    enc = urllib.parse.quote(args, safe="")
    mjs_url = "file:///" + EGO_MJS.replace("\\", "/")
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('%s')" % (enc, mjs_url))
    p = subprocess.Popen(
        [_ego_exe(), "nodejs", "-e", code],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        creationflags=_CREATE_NO_WINDOW)
    lines = []

    def _reader():
        try:
            for ln in p.stdout:
                lines.append(ln)
        except Exception:
            pass

    th = threading.Thread(target=_reader, daemon=True)
    th.start()
    t0 = time.monotonic()
    while p.poll() is None:
        if time.monotonic() - t0 > timeout:
            p.kill()
            try:
                p.wait(timeout=10)
            except Exception:
                pass
            break
        time.sleep(0.25)
    th.join(timeout=5)
    out = "".join(lines)
    b, e = out.find(_EGO_BEGIN), out.find(_EGO_END)
    if b < 0 or e < 0 or e <= b:
        raise RuntimeError("ego 没有返回清单（exit=%s）：%s"
                           % (p.returncode, out[-800:]))
    try:
        d = json.loads(out[b + len(_EGO_BEGIN):e].strip())
    except Exception as ex:
        raise RuntimeError("ego 清单 JSON 解析失败：%s" % ex)
    if not d.get("ok"):
        raise RuntimeError("博主主页一条作品都没读到（页面可能需要登录 / 地址失效）")
    return d


# ── 抓作品列表（对外契约不变）──────────────────────────────────────────
def fetch_posts(sec, limit, bid=None):
    """返回 (rows, nickname, port)。rows 字段与旧版完全一致，前端不用改。

    DOM 路线拿不到「发布日期 / 时长」—— 如实留空，不编。其余字段：
      置顶由卡片文案「置顶」判定；图文由 /note/ 判定；标题取卡片文案。
    """
    url = "https://www.douyin.com/user/%s?from_tab_name=main" % sec
    space = "dyblog-%d" % int(time.time() * 1000)
    d = _ego_fetch(url, limit, space)
    plays = d.get("plays") or {}
    rows, seen = [], set()
    for x in d.get("items", []):
        aid = str(x.get("id") or "")
        if not aid or aid in seen:
            continue
        seen.add(aid)
        rows.append({
            "aid": aid,
            # 与历史成功批次口径一致：一律 /video/<aid> 交给快速处理，
            # douyin_cli_pipeline 按 aweme_id 取详情，图文会自行分流。
            "url": "https://www.douyin.com/video/%s" % aid,
            "desc": (x.get("title") or "").strip()[:160],
            "top": 1 if x.get("top") else 0,
            "date": "",
            "type": "图文" if x.get("kind") == "note" else "视频",
            "dur": 0,
            "author": d.get("nickname") or "",
            # ★2026-12-03：主页列表接口里带出来的真实播放地址。
            #   有它就不用逐条开视频页（那一步会撞「视频不存在」）。
            "play": [u for u in (plays.get(aid) or []) if "douyinvod" in u][:4],
        })
        if limit and len(rows) >= limit:
            break
        if bid and len(rows) % 10 == 0:
            _patch(bid, note="抓取中：ego 已读到 %d 条" % len(rows))
    return rows, (d.get("nickname") or ""), 0


# ── 对外：抓清单（预览）────────────────────────────────────────────────
def preview(link, limit=30):
    """建批次并在后台抓列表；立刻返回 bid，页面轮询 state 看进度。"""
    limit = int(limit or 30)
    if limit not in (20, 30, 50, 100, 0):
        limit = 30
    sec = parse_user(link)
    with _LOCK:
        st = _load()
        st["seq"] = int(st.get("seq", 0)) + 1
        bid = "b%d" % st["seq"]
        b = {"bid": bid, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "link": link,
             "sec": sec, "name": "", "limit": limit, "state": "collecting",
             "note": "正在连浏览器…", "err": "", "items": [], "taken": 0}
        st["batches"].append(b)
        # 只留最近 40 个批次，旧的自动清（清单本身在任务记录里还有）
        st["batches"] = st["batches"][-40:]
        _save(st)
    threading.Thread(target=_collect_worker, args=(bid, link, sec, limit), daemon=True).start()
    return {"ok": True, "bid": bid, "sec": sec}


def _collect_worker(bid, link, sec, limit):
    try:
        rows, nickname, _port = fetch_posts(sec, limit, bid=bid)
        if not rows:
            _patch(bid, state="failed", note="",
                   err="这个博主一条作品都没取到（私密账号 / 无作品 / 登录态失效）")
            return
        for it in rows:
            it["pick"] = 1
        _patch(bid, state="preview", items=rows, taken=len(rows),
               name=nickname or ("博主 " + sec[-6:]),
               note="抓到 %d 条（置顶 %d 条），勾选后点开始处理 · ego 任务空间 DOM 读取"
                    % (len(rows), len([x for x in rows if x["top"]])),
               err="")
    except Exception as ex:
        _patch(bid, state="failed", note="", err=str(ex))


# ── 对外：勾选 / 开始 / 删除 ────────────────────────────────────────────
def pick(bid, aid="", on=1, all_on=None):
    b = _batch(bid)
    if not b:
        return {"ok": False, "error": "没有这个批次：%s" % bid}
    with _LOCK:
        st = _load()
        for x in st.get("batches", []):
            if x.get("bid") != bid:
                continue
            if all_on is not None:
                for it in x.get("items", []):
                    it["pick"] = 1 if all_on else 0
            else:
                for it in x.get("items", []):
                    if it.get("aid") == aid:
                        it["pick"] = 1 if on else 0
            _save(st)
            return {"ok": True, "picked": len([i for i in x.get("items", []) if i.get("pick")])}
    return {"ok": False, "error": "没改动"}


def start(bid):
    """把勾选的作品整段交给快速处理那条链路（同一个执行体、同一份任务记录）。

    ★2026-11-12 主人硬指标：贴任意博主主页 → 全批自动抓清单 → 逐条自动下载
      → 自动指定 STT → 自动回填，整条脚本自己走完，不用 AI 一条条介入。
      旧 quick_start 走 douyin_cli_pipeline 的 /aweme/detail/（被抖音风控返回
      空壳）→ 全失败。这里在 quick_start 落库之后，起后台线程跑
      「博主取流下载.ensure_all」：TaskSpace 拦页面自身详情响应拿 CDN 直链
      → 下**全批** mp4 → 入队 9123 常驻本地 STT → _backfill 自动逐条改 done。
      博主名/日期全部参数化，换任何博主都不用改代码。
    """
    b = _batch(bid)
    if not b:
        return {"ok": False, "error": "没有这个批次：%s" % bid}
    if b.get("state") == "failed":
        return {"ok": False, "error": "这个批次没抓到列表：%s" % (b.get("err") or "")}
    items = [x for x in b.get("items", []) if x.get("pick")]
    if not items:
        return {"ok": False, "error": "一条都没勾 —— 先勾要处理的视频"}
    import importlib.util as iu
    p = os.path.join(_HERE, "快速处理.py")
    spec = iu.spec_from_file_location("_blog_quick", p)
    Q = iu.module_from_spec(spec)
    spec.loader.exec_module(Q)
    text = "\n".join(x["url"] for x in items)
    r = Q.quick_start(text, blog=bid, blog_name=b.get("name") or "")
    if not r.get("ok"):
        return r
    _patch(bid, state="running",
           note="已交给快速处理：新任务 %s 条、复用历史 %s 条"
                % (r.get("added", 0), r.get("reused", 0)))

    def _hard_all():
        # ★2026-11-12 复现修复（新博主「二明砸」b14）：
        # 旧实现先 quick_start 起老 worker（逐条撞 /aweme/detail 风控、把 30 条
        # 刷成 failed 并反复 _merge_save），本线程又跑 ensure_all（AI 空间真取流、
        # 确实已下出 mp4），两边并发写同一份 快速处理任务.json → 页面假失败。
        # 现在 quick_start(start_worker=False) 只落库、不起老 worker，本线程是唯一
        # 写账本的执行体；期间持续 touch_heartbeat 让守护让路，收尾再恢复。
        import importlib.util as iu2
        import threading as _th
        beating = _th.Event()

        def _loadQ():
            pp = os.path.join(_HERE, "快速处理.py")
            sp = iu2.spec_from_file_location(
                "_blog_q_hb_%d" % _th.get_ident(), pp)
            QQ = iu2.module_from_spec(sp); sp.loader.exec_module(QQ)
            return QQ

        def _beat():
            while not beating.wait(3):
                try:
                    _loadQ().touch_heartbeat(running=True)
                except Exception:
                    pass

        try:
            _loadQ().touch_heartbeat(running=True)  # 立即置位，守护首轮就让路
            _th.Thread(target=_beat, daemon=True).start()
            p2 = os.path.join(_HERE, "博主取流下载.py")
            sp2 = iu2.spec_from_file_location("_blog_stream_mod", p2)
            S = iu2.module_from_spec(sp2)
            sp2.loader.exec_module(S)
            res = S.ensure_all(bid, items, name=b.get("name") or "")
            _patch(bid, note="全批硬闭环：AI 空间取流 → 真 mp4 → 本地 STT（下载 %d / 入队 %d / 跳过已完成 %d）"
                             % (res.get("downloaded", 0), res.get("stt_queued", 0),
                                res.get("already", 0)))
        except Exception as ex:
            _patch(bid, note="全批硬闭环异常：%s" % str(ex)[:160])
        finally:
            beating.set()
            try:
                _loadQ().touch_heartbeat(running=False)  # 收尾：守护恢复
            except Exception:
                pass


    threading.Thread(target=_hard_all, daemon=True).start()
    return {"ok": True, "added": r.get("added"), "reused": r.get("reused"),
            "total": r.get("total"), "queued": len(items),
            "hard_all": "running"}


def reorder(bid, aids):
    """按 aids 给的顺序重排清单 —— 这就是「处理顺序」。

    主人要的：拖第 9 个到最上面，它就成为第一个下载/解析的。
    start() 按 items 顺序生成链接行，所以**重排 items 就等于改处理顺序**。
    不在 aids 里的条目原样落到末尾（防前端漏传导致条目丢失）。
    """
    if isinstance(aids, str):
        aids = [aids]
    aids = [str(a or "") for a in (aids or [])]
    with _LOCK:
        st = _load()
        for b in st.get("batches", []):
            if b.get("bid") != bid:
                continue
            items = b.get("items") or []
            if not items:
                return {"ok": False, "error": "这个批次没有清单"}
            pos = {a: i for i, a in enumerate(aids) if a}
            idx = {it.get("aid"): i for i, it in enumerate(items)}
            items = sorted(items, key=lambda it: pos.get(
                it.get("aid"), 10 ** 6 + idx.get(it.get("aid"), 0)))
            b["items"] = items
            _save(st)
            return {"ok": True, "n": len(items),
                    "head": [x.get("aid") for x in items[:3]]}
    return {"ok": False, "error": "没有这个批次：%s" % bid}


def drop(bid):
    """扔掉这个批次的清单（已进入快速处理的任务不受影响，它们在那边有自己的记录）。"""
    with _LOCK:
        st = _load()
        n0 = len(st.get("batches", []))
        st["batches"] = [x for x in st.get("batches", []) if x.get("bid") != bid]
        _save(st)
        return {"ok": True, "removed": n0 - len(st["batches"])}


def refresh(bid):
    """★2026-11-11 主人指令：「刷新这个博主的主页，就可以有新的视频获取，然后进行下载」。

    与页面顶部那个「刷新」不同：那个只重读本机状态；这个是**拿批次里已存的
    主页地址（sec/link）真去抖音重抓一遍**。每个标签的主页地址本来就存在
    博主批量.json 里（link + sec），这里只是补上「用它再抓」的动作。

    做的事：
      ① 用存的 sec 调 fetch_posts（ego 任务空间 DOM，不抢主浏览器）重抓最近 N 条
      ② 与本批已有 items 按 aid 比对，找出新作品（新的置顶/新发的都在最前）
      ③ 新片插到清单最前面并自动勾上，老条目原样保留（含各自 pick / 顺序）
      ④ 只把「新片」的链接交给快速处理 quick_start，重新排队下载 + 出字幕
      ⑤ 后台异步跑，立刻返回；页面轮询 state 看进度，不卡住点击
    """
    b = _batch(bid)
    if not b:
        return {"ok": False, "error": "没有这个批次：%s" % bid}
    sec = b.get("sec") or ""
    link = b.get("link") or ""
    if not sec and not link:
        return {"ok": False, "error": "这个批次没记下主页地址，删掉它重新贴一次"}
    if not sec:
        try:
            sec = parse_user(link)
        except Exception as ex:
            return {"ok": False, "error": "主页地址解析失败：%s" % ex}
    # 正在抓取就别并发再抓一次
    if b.get("state") == "collecting":
        return {"ok": False, "error": "这个批次正在抓取，等它抓完再刷新"}
    limit = int(b.get("limit") or 30)
    _patch(bid, note="刷新中：正在用记下的主页地址重抓列表…", err="")

    def _worker():
        try:
            rows, nickname, _port = fetch_posts(sec, limit, bid=bid)
            if not rows:
                _patch(bid, note="刷新完成：这次没读到作品（登录态 / 风控 / 私密账号）",
                       err="")
                return
            with _LOCK:
                st = _load()
                cur = None
                for x in st.get("batches", []):
                    if x.get("bid") == bid:
                        cur = x
                        break
                if cur is None:
                    return
                old = cur.get("items") or []
                have = {str(it.get("aid") or "") for it in old}
                fresh = [x for x in rows if str(x.get("aid") or "") not in have]
                for x in fresh:
                    x["pick"] = 1
                # 新片在前，老条目（含勾选/顺序）原样跟在后面
                cur["items"] = fresh + old
                cur["taken"] = len(cur["items"])
                cur["picked"] = len([i for i in cur["items"] if i.get("pick")])
                cur["name"] = nickname or cur.get("name") or ""
                cur["state"] = cur.get("state") or "preview"
                if cur["state"] == "failed":
                    cur["state"] = "preview"
                if not fresh:
                    cur["note"] = "刷新完成：主页 %d 条，没有新作品" % len(rows)
                    _save(st)
                    return
                cur["note"] = ("刷新完成：新增 %d 条新作品，已排到最前面并自动下载"
                               % len(fresh))
                cur["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                _save(st)
            # 只把新片交给快速处理（老任务不动、不重复下载）
            import importlib.util as iu
            p = os.path.join(_HERE, "快速处理.py")
            spec = iu.spec_from_file_location("_blog_refresh_q", p)
            Q = iu.module_from_spec(spec)
            spec.loader.exec_module(Q)
            text = "\n".join(x["url"] for x in fresh)
            try:
                r = Q.quick_start(text, blog=bid,
                                  blog_name=nickname or b.get("name") or "")
            except Exception as ex:
                _patch(bid, note="新片已入清单，但排队下载没成功：%s" % str(ex)[:120])
                return
            if not r.get("ok"):
                _patch(bid, note="新片已入清单，下载没排上：%s"
                                 % (r.get("error") or "未知")[:120])
        except Exception as ex:
            _patch(bid, note="刷新异常：%s" % str(ex)[:160], err="")

    threading.Thread(target=_worker, daemon=True).start()
    return {"ok": True, "bid": bid, "sec": sec[-8:],
            "note": "已用记下的主页地址重新抓取，新作品会自动排到最前并下载"}


def clear_status(bid, mode="failed"):
    """★2026-11-11 主人指令：「底下那些出错的视频，状态条里面的内容也要可以清除」。

    清掉「快速处理任务.json」里这个批次**失败/半成品**的任务记录，逐条状态条
    立刻变干净。**只删状态记录，不删磁盘上的 mp4/srt**；有真产物的
    done/skipped 一律保留（否则已下好的片子在页面上会莫名消失）。
    mode: failed（清 failed+partial）| all（连 done/skipped 一起清，只留清单）
    ★2026-11-11：只认这两个值，其它一律拒绝 —— 防前端传错/探针误触发真删。
    """
    mode = (mode or "failed").strip().lower()
    if mode not in ("failed", "all"):
        return {"ok": False, "error": "mode 只能是 failed 或 all，收到 %r" % mode}
    import importlib.util as iu
    p = os.path.join(_HERE, "快速处理.py")
    spec = iu.spec_from_file_location("_blog_clear_q", p)
    Q = iu.module_from_spec(spec)
    spec.loader.exec_module(Q)
    st = Q._load()
    drop_states = {"failed", "partial"} if mode != "all" else {
        "failed", "partial", "done", "skipped", "wait", "running"}
    before = len(st.get("tasks", []))
    kept = [t for t in st.get("tasks", [])
            if not (str(t.get("blog") or "") == bid
                    and (t.get("state") or "") in drop_states)]
    removed = before - len(kept)
    if removed:
        st["tasks"] = kept
        st["note"] = "已清除批次 %s 的 %d 条失败/半成品状态（文件保留）" % (bid, removed)
        Q._save(st)
    # 批次自己的 state 也归位，别停在 running 让进度条一直挂着
    _patch(bid, state="preview",
           note="已清除 %d 条失败/半成品状态；视频文件都还在，可重新勾选处理"
                % removed)
    return {"ok": True, "removed": removed, "kept": len(kept), "mode": mode}


def process_selected(bid, aids):
    """★2026-11-11：「选择那些未开始的，让整套系统启动 STT，下载好然后处理」。
    分三条路：有 mp4 缺 srt→直接排单视频 STT；没 mp4→quick_start 重下
    （worker 收尾自动补字幕）；已完成且有字幕→跳过。
    """
    bb = _batch(bid)
    if not bb:
        return {"ok": False, "error": "没有这个批次：%s" % bid}
    chosen = {str(a) for a in (aids or [])}
    items = [x for x in (bb.get("items") or [])
             if str(x.get("aid") or "") in chosen]
    if not items:
        return {"ok": False, "error": "没有选中的条目"}
    import importlib.util as iu
    p = os.path.join(_HERE, "快速处理.py")
    spec = iu.spec_from_file_location("_blog_proc_q", p)
    Q = iu.module_from_spec(spec)
    spec.loader.exec_module(Q)
    st = Q._load()
    rank = {"done": 6, "skipped": 5, "running": 4, "partial": 3,
            "wait": 2, "failed": 1}
    by_aid = {}
    for t in st.get("tasks", []):
        if str(t.get("blog") or "") != bid:
            continue
        a = str(t.get("aid") or "")
        if not a:
            continue
        old = by_aid.get(a)
        if old is None or rank.get(t.get("state"), 0) > rank.get(old.get("state"), 0):
            by_aid[a] = t
    need_srt, need_dl = [], []
    for it in items:
        a = str(it.get("aid") or "")
        t = by_aid.get(a) or {}
        v = t.get("video") or ""
        s = t.get("srt") or ""
        has_v = bool(v and os.path.isfile(v))
        has_s = bool(s and os.path.isfile(s) and os.path.getsize(s) > 200)
        if has_v and has_s:
            continue
        if has_v:
            need_srt.append({"video": v,
                             "srt": s or (os.path.splitext(v)[0] + ".srt"),
                             "task_id": t.get("id") or ""})
        else:
            need_dl.append(it)
    n_srt = 0
    if need_srt:
        p2 = os.path.join(_HERE, "单视频STT.py")
        sp = iu.spec_from_file_location("_blog_proc_stt", p2)
        M = iu.module_from_spec(sp)
        sp.loader.exec_module(M)
        n_srt = int((M.enqueue_wake(need_srt) or {}).get("added") or 0)
    n_dl, note = 0, ""
    if need_dl:
        st2 = Q._load()
        aids2 = {str(x.get("aid") or "") for x in need_dl}
        st2["tasks"] = [t for t in st2.get("tasks", [])
                        if not (str(t.get("blog") or "") == bid
                                and str(t.get("aid") or "") in aids2
                                and (t.get("state") in
                                     ("failed", "partial", "wait", "running")))]
        Q._save(st2)
        text = "\n".join(str(x.get("url") or "") for x in need_dl if x.get("url"))
        rr = Q.quick_start(text, blog=bid, blog_name=bb.get("name") or "")
        if not rr.get("ok"):
            note = "下载没排上：%s" % str(rr.get("error") or "")[:110]
        else:
            n_dl = int(rr.get("added") or 0)
            # ★2026-11-11 实测：quick_start 新建的任务**不带 aid**，而逐条表按
            #   aid 对账 → 主人勾了「未开始」再刷新，页面仍显示未开始（勾了没动静）。
            #   这里按链接把 aid 回填到刚新建的任务上，进度立刻对得上。
            url2aid = {}
            for x in need_dl:
                u = str(x.get("url") or "").strip()
                if u and x.get("aid"):
                    url2aid[u] = str(x["aid"])
                    m = re.search(r"/video/(\d+)", u)
                    if m:
                        url2aid[m.group(1)] = str(x["aid"])
            if url2aid:
                try:
                    st3 = Q._load()
                    hit = 0
                    for t in st3.get("tasks", []):
                        if str(t.get("blog") or "") != bid or t.get("aid"):
                            continue
                        raw = str(t.get("raw") or "").strip()
                        a = url2aid.get(raw)
                        if not a:
                            m = re.search(r"/video/(\d+)", raw)
                            a = url2aid.get(m.group(1)) if m else None
                        if not a:
                            for k, v in url2aid.items():
                                if k and k in raw:
                                    a = v
                                    break
                        if a:
                            t["aid"] = a
                            hit += 1
                    if hit:
                        Q._save(st3)
                except Exception:
                    pass
    return {"ok": True, "added": n_dl + n_srt,
            "download": n_dl, "stt": n_srt,
            "note": note or ("已启动：%d 条重新下载（下完自动补字幕）、%d 条直接补字幕"
                             " ｜ 进度看上方状态行" % (n_dl, n_srt))}


def state():
    """批次列表 + 每批在快速处理里的真实进度（按 blog 标签对账）。

    ★2026-11-11 修「新建博主没标签 / 点开看不到逐条状态 / 产物打不开」：
      旧版只在 preview/collecting 批次带 items，running 批次被压成一行历史小字，
      前端既没有可点的标签，也没有「这个博主哪条下好了、哪条没下好」的表格。
      现在所有批次一律带 items，且每条按 aid 挂 quick 任务的真实状态与产物路径。
    """
    st = _load()
    tasks = []
    qs = {}
    try:
        import importlib.util as iu
        p = os.path.join(_HERE, "快速处理.py")
        spec = iu.spec_from_file_location("_blog_quick_s", p)
        Q = iu.module_from_spec(spec)
        spec.loader.exec_module(Q)
        qs = Q.quick_state() or {}        # ★ 会惰性收敛僵尸运行态
        tasks = qs.get("tasks") or []
    except Exception:
        tasks = []
    by_b = {}
    by_aid = {}
    by_url = {}
    _rank = {"done": 6, "skipped": 5, "running": 4, "partial": 3,
             "wait": 2, "failed": 1}
    def _tk(t):
        return {
            "tid": t.get("id") or "", "state": t.get("state") or "failed",
            "step": t.get("step") or "", "pct": t.get("pct"),
            "video": t.get("video") or "", "srt": t.get("srt") or "",
            "error": t.get("error") or "", "url": t.get("raw") or "",
        }
    for t in tasks:
        bid = t.get("blog") or ""
        if not bid:
            continue
        c = by_b.setdefault(bid, {"wait": 0, "running": 0, "done": 0, "partial": 0,
                                  "failed": 0, "skipped": 0, "total": 0})
        c[t.get("state") or "failed"] = c.get(t.get("state") or "failed", 0) + 1
        c["total"] += 1
        # 链接兜底：quick_start 新任务可能暂时没 aid，用 url 也能挂回逐条表
        u = str(t.get("raw") or "").strip()
        if u:
            k = (bid, u)
            old = by_url.get(k)
            if old is None or _rank.get(t.get("state"), 0) > _rank.get(old.get("state"), 0):
                by_url[k] = _tk(t)
        aid = str(t.get("aid") or "")
        if not aid:
            continue
        # 同批同 aid 重试会有多条任务 —— 只留状态最好的那条，
        # 免得磁盘已有产物却显示成失败。
        k = (bid, aid)
        old = by_aid.get(k)
        if old is None or _rank.get(t.get("state"), 0) > _rank.get(old.get("state"), 0):
            by_aid[k] = _tk(t)
    out = []
    for b in reversed(st.get("batches", [])):
        bid = b.get("bid")
        d = {k: v for k, v in b.items() if k != "items"}
        d["progress"] = by_b.get(bid, {"wait": 0, "running": 0, "done": 0,
                                       "partial": 0, "failed": 0,
                                       "skipped": 0, "total": 0})
        d["picked"] = len([i for i in b.get("items", []) if i.get("pick")])
        items = []
        for it in b.get("items", []):
            x = dict(it)
            tk = by_aid.get((bid, str(it.get("aid") or "")))
            if not tk:
                u = str(it.get("url") or "").strip()
                tk = by_url.get((bid, u)) if u else None
            if tk:
                x["task"] = tk
            items.append(x)
        d["items"] = items
        out.append(d)
    # ★2026-11-11：把流水线真实心跳/当前条/中断提示带出来，页面据此显示
    #   「处理中还是僵尸态」。没有这条，页面只能看布尔 running，永远说处理中。
    pipe = {
        "running": bool(qs.get("running")),
        "heartbeat": qs.get("heartbeat") or 0,
        "heartbeat_age": qs.get("heartbeat_age"),
        "stalled": bool(qs.get("stalled")),
        "cur": qs.get("cur") or "",
        "note": qs.get("note") or "",
        "counts": qs.get("counts") or {},
    }
    return {"ok": True, "batches": out, "pipeline": pipe}

def detail(bid):
    b = _batch(bid)
    if not b:
        return {"ok": False, "error": "没有这个批次"}
    return {"ok": True, "batch": b}
