# -*- coding: utf-8 -*-
"""
Tabbit 浏览器连接器 —— 直接接管主人正在用的浏览器

为什么用 Tabbit 而不是新开一个 Chrome（主人的判断是对的）：
  * 主人日常就在 Tabbit 里，**抖音/豆包的登录态都在那儿**
  * 新开 Playwright 的 Chromium 是**另一个全新 profile** —— 什么都得重登
  * Tabbit 装了**影刀RPA 扩展**（有 cookies/debugger/nativeMessaging 权限）
  * 主人开着 34 个标签，新开一个窗口反而更乱

⚠️ 关键前提（2026-10-05 实测）：
  **Tabbit 必须以 `--remote-debugging-port=<port>` 启动**，否则 CDP 连不上。
  实测 Tabbit 当前命令行**没有**这个参数，而 9222 是被 **Trae CN** 占的
  （`Trae CN.exe --enable-logging --remote-debugging-port=9222`）。
  所以默认用 **9333**，避开 9222。

启动方式（主人手动，我不改他的快捷方式）：
    "D:\\Users\\Administrator\\AppData\\Local\\Tabbit\\Application\\Tabbit.exe" ^
        --remote-debugging-port=9333

连上之后：
  * 复用现有标签页，或新开一个（同 profile，登录态自动共享）
  * 按 URL 匹配「抖音」「豆包」标签
  * 所有操作走 CDP（Runtime.evaluate / Page.navigate），不模拟键鼠
    —— **不会抢主人的鼠标键盘**（这是老的 pyautogui 方案最大的毛病）
"""

import os
import sys
import json
import time
import urllib.request
import urllib.error

# ⚠️ 2026-10-18 实测再修正：9222 上跑的又是 Trae CN（TraeCN/1.107.1），
#    Tabbit 当前进程**没带**调试端口 —— 谁活着用谁会连到 Trae 身上。
#    规则改成：候选端口逐个探，且**必须确认 UA 是 Tabbit** 才算接管成功；
#    探到 Trae 跳过继续找。PREFERRED_PORT 回 9333（Tabbit 专用）。
DEFAULT_PORT = 9222          # 2026-10-22 实测：9222 就是主人的 Tabbit
PREFERRED_PORT = 9222        # ★ 探不到时回这个给前端显示
PORT_CANDIDATES = (9222, 9333, 9223, 9224, 9225)
TABBIT_EXE = (r"D:\Users\Administrator\AppData\Local\Tabbit"
              r"\Application\Tabbit.exe")

# ⚠️ 浏览器自动化必须跑在 douyin venv 里 —— **不是 9100 那个 Python 3.13**。
# 实测（2026-10-05）：playwright 1.63.0 只装在 F:\pyenvs\douyin，
# 9100 的 3.13 里没有（那里只有 requests / websockets）。
# 所以任何需要 Playwright 的动作都由这个解释器以子进程方式跑。
PYENV_BROWSER = r"F:\pyenvs\douyin\Scripts\python.exe"
DOUYIN_DIR = r"D:\SimonApp\douyin-downloader"


def browser_python():
    """返回能跑 Playwright 的解释器；没有就退回当前解释器。"""
    return PYENV_BROWSER if os.path.exists(PYENV_BROWSER) else sys.executable


def has_playwright(py=None):
    """这个解释器能不能 import playwright。"""
    import subprocess
    py = py or browser_python()
    try:
        r = subprocess.run(
            [py, "-c", "import playwright;print(playwright.__version__ if "
                       "hasattr(playwright,'__version__') else 'ok')"],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0, (r.stdout or r.stderr or "").strip()[:120]
    except Exception as ex:
        return False, str(ex)[:120]


def _base(port=DEFAULT_PORT):
    return "http://127.0.0.1:%d" % port


def probe(port=DEFAULT_PORT, timeout=3):
    """探测这个端口上是不是一个可用的 CDP 浏览器。返回信息 dict。"""
    try:
        with urllib.request.urlopen(_base(port) + "/json/version",
                                    timeout=timeout) as r:
            v = json.loads(r.read().decode("utf-8", "replace"))
        return {"ok": True, "port": port, "browser": v.get("Browser", ""),
                "ua": v.get("User-Agent", ""),
                "ws": v.get("webSocketDebuggerUrl", "")}
    except Exception as ex:
        return {"ok": False, "port": port, "error": str(ex)}


def tabs(port=DEFAULT_PORT, timeout=5):
    """列出所有页面标签。"""
    try:
        with urllib.request.urlopen(_base(port) + "/json/list",
                                    timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return []


def find_tab(keyword, port=DEFAULT_PORT):
    """按 URL/标题找标签，返回第一个匹配的。"""
    for t in tabs(port):
        if t.get("type") != "page":
            continue
        u = (t.get("url") or "").lower()
        ti = (t.get("title") or "").lower()
        if keyword.lower() in u or keyword.lower() in ti:
            return t
    return None


def detect_port(timeout=2):
    """在候选端口里找活着的 CDP 浏览器，返回 (port, probe_dict)。

    全都探不到时返回 (None, 最后一个失败结果)。
    这是「面板永远说连不上」那类问题的根治办法 —— 不再假设端口。
    """
    last = None
    for p in PORT_CANDIDATES:
        r = probe(p, timeout=timeout)
        if r.get("ok"):
            return p, r
        last = r
    return None, last


def state(port=DEFAULT_PORT):
    """连接器体检：端口通不通、有没有抖音/豆包标签、是不是 Tabbit。

    port 传 None 或不传 = 自动探测；传具体数字 = 只试那个端口。
    """
    if not port:
        port, _p = detect_port()
        if not port:
            # ⚠️ 探不到时**不能**回 port=None —— 前端会渲染成「端口 null 上没有浏览器」，
            # 主人读到的是个没意义的字。回固定首选端口 + 试过哪些，前端才说得清。
            return {
                "ok": False,
                "port": PREFERRED_PORT,
                "tried": list(PORT_CANDIDATES),
                "error": "候选端口 %s 上都没有可控制的浏览器"
                         % (", ".join(str(x) for x in PORT_CANDIDATES)),
                "hint": ("Tabbit 没开调试端口。完全退出 Tabbit 后，用这条命令重开：\n"
                         '"%s" --remote-debugging-port=9222' % TABBIT_EXE),
                "exe": TABBIT_EXE, "exe_exists": os.path.exists(TABBIT_EXE),
                "is_tabbit": False,
            }
    p = probe(port)
    if not p.get("ok"):
        return {
            "ok": False, "port": int(port), "error": p.get("error"),
            "tried": [int(port)],
            "hint": ("Tabbit 没开调试端口。完全退出 Tabbit 后，用这条命令重开：\n"
                     '"%s" --remote-debugging-port=%d' % (TABBIT_EXE, port)),
            "exe": TABBIT_EXE, "exe_exists": os.path.exists(TABBIT_EXE),
            "is_tabbit": False,
        }
    ua = (p.get("ua") or "")
    lst = tabs(port)
    ps = [t for t in lst if t.get("type") == "page"]
    # 2026-10-22 实测：Tabbit 的 UA / Browser 全是标准 Chrome 串（Chrome/148…），
    # 永远不含 "Tabbit" —— 所以原来那句 UA 判定恒为 False，面板一直显示"不是 Tabbit"。
    # 改成认**用途特征**：这个端口上有没有抖音/豆包页面。
    # 主人真正关心的是"连上的是不是那个有登录态的浏览器"，不是进程叫什么名字。
    _has_dy = bool(find_tab("douyin.com", port))
    _has_db = bool(find_tab("doubao.com", port))
    return {
        "ok": True, "port": int(port), "browser": p.get("browser"),
        "is_tabbit": ("Tabbit" in ua or "Tabbit" in (p.get("browser") or "")
                      or _has_dy or _has_db),
        "ua": ua[:120],
        "pages": len(ps),
        "douyin_tab": _has_dy,
        "doubao_tab": _has_db,
        "titles": [{"title": (t.get("title") or "")[:50],
                    "url": (t.get("url") or "")[:90]} for t in ps[:10]],
        "exe": TABBIT_EXE,
    }


def launch_hint(port=DEFAULT_PORT):
    """给主人复制粘贴用的重启命令。"""
    return '"%s" --remote-debugging-port=%d' % (TABBIT_EXE, port)


# ── 用 Playwright 的 CDP 接管（拿到断开连接的能力）──────────────────────
class Tabbit:
    """接管 Tabbit。用 `with Tabbit() as tb: ...`。

    ⚠️ 用 connect_over_cdp 而**不是** launch —— 后者会新开一个隔离浏览器，
    登录态全无（那正是主人不想看到的）。
    """

    def __init__(self, port=DEFAULT_PORT):
        self.port = port
        self.pw = None
        self.browser = None
        self.ctx = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        p = probe(self.port)
        if not p.get("ok"):
            raise RuntimeError(
                "Tabbit 没开调试端口（%d）。先用这条命令重启 Tabbit：\n%s"
                % (self.port, launch_hint(self.port)))
        self.pw = sync_playwright().start()
        # connect_over_cdp 接管**已有浏览器**，不新开、不动 profile
        self.browser = self.pw.chromium.connect_over_cdp(
            "http://127.0.0.1:%d" % self.port)
        self.ctx = (self.browser.contexts[0] if self.browser.contexts
                    else self.browser.new_context())
        return self

    def __exit__(self, *a):
        # 只断开连接，**不关浏览器** —— 主人还在用
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        try:
            if self.pw:
                self.pw.stop()
        except Exception:
            pass

    def page_for(self, url_contains, create_url=None, wait=6):
        """找到（或新开）指定站点页面。"""
        for pg in self.ctx.pages:
            try:
                if url_contains in (pg.url or ""):
                    return pg
            except Exception:
                continue
        if not create_url:
            return None
        pg = self.ctx.new_page()
        try:
            pg.goto(create_url, wait_until="domcontentloaded", timeout=30000)
        except Exception:
            pass
        time.sleep(wait)
        return pg

    def new_tab(self, url, wait=5):
        pg = self.ctx.new_page()
        try:
            pg.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception:
            pass
        time.sleep(wait)
        return pg
