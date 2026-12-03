# -*- coding: utf-8 -*-
"""ego_收藏夹.py —— 用 ego 读抖音收藏夹的 Python 桥

为什么需要它（2026-10-26）：

    原来 `取收藏链接.py` 走 Playwright + CDP 端口（9222/9223/9333）。
    实测 9222 是 **Trae CN IDE**（pid 8188，Electron 39.2.7），不是浏览器 ——
    IDE 不提供 `Target.createTarget`，接管必然失败：

        Protocol error (Target.createTarget): Not supported

    而在页面内直接 fetch 抖音 API 也不行，被签名校验挡：

        403  Blocked by ArgusSecurityPlugin Sign Invalid

    唯一稳定可用的通道是 **ego TaskSpace + 读 DOM**（不受签名限制）。
    本文件把那条通道封成一个 Python API，供上层直接调。

用法：

    from ego_收藏夹 import list_folders, collect_folder

    fs = list_folders()                  # [{name, count}, ...]
    items = collect_folder("ai")         # {folder, expect_count, got, items:[{id,title}]}

    python ego_收藏夹.py list             # 命令行：列夹
    python ego_收藏夹.py collect ai       # 命令行：进夹拿作品

设计约束：

    · 不开 CDP 端口、不接管任何浏览器：全部走 `ego-browser nodejs`。
    · 不改主人的浏览器标签：ego 的 TaskSpace 是自己独立的空间。
    · ego 沙箱不让 mjs 写文件（实测 fs.writeFileSync 失败），
      所以数据靠 **stdout 的 RESULT_JSON_BEGIN/END 标记** 传回。
    · 超时给足：开页面 + 等 5 秒 + 滚动加载 6 次 ≈ 20 秒，给 120 秒。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MJS = os.path.join(HERE, "ego_收藏夹.mjs")

# ego-browser 的候选路径（PATH 里没有时用全路径）
# ★2026-11-02 修（主人报「同步出毛病」的根因之一）：
#   旧路径 F:\...\.local\share\ego\active_version_dir\ 已于 10-29 失效，
#   程序装在 C:\Program Files\Citro Labs\ego lite\Application\<版本号>\，
#   而版本号目录会随升级变化 —— 写死必断。改成「先按版本号降序扫目录」，
#   扫不到再退回旧的写死路径（老机器还有效时不至于一起坏）。
_EGO_GLOBS = [
    r"C:\Program Files\Citro Labs\ego lite\Application\*\ego-browser.exe",
    r"C:\Program Files (x86)\Citro Labs\ego lite\Application\*\ego-browser.exe",
]
_EGO_CANDIDATES = [
    r"F:\Users\Administrator\.local\share\ego\active_version_dir\ego-browser.exe",
]


def _scan_ego() -> str:
    """按版本号降序找最新的 ego-browser.exe（升级后自动跟上，不用改代码）。"""
    import glob
    hits = []
    for g in _EGO_GLOBS:
        hits.extend(glob.glob(g))
    if not hits:
        return ""

    def _ver(p):
        try:
            v = os.path.basename(os.path.dirname(p))
            return tuple(int(x) for x in v.split(".") if x.isdigit())
        except Exception:
            return (0,)
    hits.sort(key=_ver, reverse=True)
    return hits[0]

BEGIN = "RESULT_JSON_BEGIN"
END = "RESULT_JSON_END"


def find_ego() -> str:
    p = shutil.which("ego-browser")
    if p:
        return p
    p = _scan_ego()
    if p:
        return p
    for c in _EGO_CANDIDATES:
        if os.path.exists(c):
            return c
    raise RuntimeError(
        "找不到 ego-browser。PATH 里没有，"
        r"C:\Program Files\Citro Labs\ego lite\Application\*\ego-browser.exe 也没扫到，"
        r"旧路径 F:\Users\Administrator\.local\share\ego\active_version_dir\ 也不存在"
    )


def _run(mode: str, folder: str = "", folder_id: str = "",
         timeout: int = 180, progress=None, space: str = "") -> dict:
    """跑一次 ego 脚本，解析 stdout 里的 JSON。

    ★2026-11-09：改流式读 stdout。原来 subprocess.run 把输出全憋到进程结束，
      面板上只能看到「已滚动 0s」然后 600 秒后一句 failed；现在 ego 每 3 轮
      打一条 EGO_PROGRESS，这里实时转成心跳。同时给 ego 传 soft_ms =
      min(240s, timeout-60s)，保证它一定在被 Python 杀掉之前就正常 emit。
    """
    if not os.path.exists(MJS):
        raise RuntimeError("缺 ego_收藏夹.mjs：%s" % MJS)

    exe = find_ego()
    import threading
    import time
    import urllib.parse

    # ★参数传递（2026-10-26 修）：不能靠环境变量。
    #   实测 ego-browser 的 nodejs 运行时读不到父进程设的 env ——
    #   process.env 有 74 个键、PATH 也在，但 DOUYIN_MODE 仍是 undefined。
    #   所以改成在 -e 里先写 globalThis.__EGO_ARGS 再 import（纯 ASCII 安全）。
    _soft = max(20000, min(240000, (int(timeout) - 60) * 1000))
    args_json = json.dumps(
        {"mode": mode, "space": space, "folder": folder,
         "folder_id": str(folder_id or ""),
         "max_rounds": int(os.environ.get("DOUYIN_SYNC_MAX_ROUNDS") or "80"),
         "soft_ms": _soft,
         "max_items": int(os.environ.get("DOUYIN_SYNC_MAX_ITEMS") or "4000")},
        ensure_ascii=False)
    args_enc = urllib.parse.quote(args_json, safe="")

    # 路径要转成正斜杠 + file:/// ，且 -e 里只放一条纯 ASCII 语句
    mjs_url = "file:///" + MJS.replace("\\", "/")
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('%s')" % (args_enc, mjs_url))

    p = subprocess.Popen(
        [exe, "nodejs", "-e", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ),
        # ★2026-11-09：同步要在后台跑，spawn 那一刻就带无窗标志，
        #   否则 pythonw 宿主会新建可见 conhost，等于又抢了一次前台。
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    lines = []
    last_prog = [None]

    def _reader():
        try:
            for ln in p.stdout:
                lines.append(ln)
                if ln.startswith("EGO_PROGRESS "):
                    try:
                        last_prog[0] = json.loads(ln[13:].strip())
                    except Exception:
                        pass
        except Exception:
            pass

    th = threading.Thread(target=_reader, daemon=True)
    th.start()

    t0 = time.monotonic()
    last_beat = -1
    while p.poll() is None:
        waited = time.monotonic() - t0
        if waited > timeout:
            p.kill()
            try:
                p.wait(timeout=10)
            except Exception:
                pass
            th.join(timeout=3)
            raise subprocess.TimeoutExpired([exe, "nodejs", "-e", code], timeout)
        if progress and (int(waited) - last_beat >= 10):
            last_beat = int(waited)
            pr = last_prog[0] or {}
            try:
                progress(int(waited), int(pr.get("got") or 0),
                         int(pr.get("want") or 0))
            except Exception:
                pass
        time.sleep(0.25)

    th.join(timeout=5)
    out = "".join(lines)

    b = out.find(BEGIN)
    e = out.find(END)
    if b < 0 or e < 0 or e <= b:
        raise RuntimeError(
            "ego 没有返回结果标记。exit=%s\n原始输出前 800 字：\n%s"
            % (p.returncode, out[:800])
        )

    payload = out[b + len(BEGIN): e].strip()
    try:
        return json.loads(payload)
    except Exception as ex:
        raise RuntimeError("JSON 解析失败：%s\n前 500 字：%s" % (ex, payload[:500]))


# ── 对外 API ────────────────────────────────────────────────────────────
def list_folders(timeout: int = 180) -> dict:
    """列出全部收藏夹。

    返回 {"folder_count": n, "folders": [{"name":..., "count":..., "x":..., "y":...}], ...}

    ★2026-11-09：抖音收藏夹页偶发首屏没渲染出卡片（14:01 那轮同步读到
      「共 0 个收藏夹」，18 秒就整轮 failed）。0 夹时重跑最多 3 次，
      每次重新开页等待，不让一次页面抖动废掉整轮同步。
    """
    import time
    best = {}
    last_err = None
    for _i in range(3):
        try:
            d = _run("list", timeout=timeout)
        except Exception as ex:
            # ★2026-11-09：以前 _run 一抛异常（页面导航超时 / RESULT 标记缺失）
            #   就直接冲出循环，3 次重试形同虚设，一次页面抖动废掉整轮同步。
            #   这里把异常记为一次失败继续重试，三次都失败才把最后一次抛出去。
            last_err = ex
            time.sleep(2)
            continue
        n = int(d.get("folder_count") or 0)
        if n > int(best.get("folder_count") or 0):
            best = d
        # 页面偶发只渲染部分夹（实测 27 / 36）—— 读满一轮常见上限就收，
        # 否则继续重试取夹数最多的一次，绝不用残缺列表去同步。
        if n >= 30:
            return d
        time.sleep(2)
    if best:
        return best
    if last_err:
        raise last_err
    return best


def collect_folder(folder: str, folder_id: str = "", timeout: int = 240,
                   progress=None) -> dict:
    """进指定收藏夹，拿作品列表。

    ★2026-11-09：ego CDP 会瞬时抖动（「Failed to send CDP message」，第一轮
      就 exit=1、RESULT 标记从未输出）。人工跑一次失败会自然再点一次就通，
      脚本原来不会 —— 20:53 连跑两次都倒在这一句。这里补最多 3 次重试，
      间隔 3 秒；只重跑「拿不到 RESULT 标记」这一类，业务错误不重试。
    """
    import time
    last_err = None
    for _i in range(3):
        try:
            # ★2026-11-09：每次重试换独立 TaskSpace 名。同名空间在上一个
            #   ego 进程 CDP 崩掉后可能留半死会话，复用必再崩。
            _sp = "dyc-%d-%d" % (int(time.time() * 1000), _i)
            return _run("collect", folder=folder, folder_id=folder_id,
                        timeout=timeout, progress=progress, space=_sp)
        except Exception as ex:
            msg = str(ex)
            last_err = ex
            # 只有「进程崩了没吐结果」才值得重跑；folder_not_found 等
            # 业务错误重跑一万次也一样，直接抛。
            if "没有返回结果标记" not in msg and "timed out" not in msg:
                raise
            time.sleep(3)
    raise last_err


def _safe_text(s) -> str:
    """清掉孤立代理项 —— 标题 emoji 被切断时 Python 侧的最后一道兜底。

    18:01 那轮「网络运营技术」整轮 failed 就是高代理项（U+D83D 一类）写不进
    utf-8 清单。上游 mjs 已按码点切分，这里再兜一层：脏字符串都拦得住。
    """
    out = []
    for ch in str(s or ""):
        v = ord(ch)
        if 0xD800 <= v <= 0xDFFF:
            continue
        out.append(ch)
    return "".join(out)


def folders_simple() -> list:
    """只返回 [{name, count}]，给对账用。"""
    d = list_folders()
    return [{"name": f["name"], "count": f["count"]} for f in d.get("folders", [])]


# ── CLI ─────────────────────────────────────────────────────────────────
def main() -> int:
    arg = (sys.argv[1] if len(sys.argv) > 1 else "list").lower()

    if arg == "list":
        d = list_folders()
        print("夹数 %d  合计 %d" % (
            d.get("folder_count", 0),
            sum(f["count"] for f in d.get("folders", [])),
        ))
        for f in sorted(d.get("folders", []), key=lambda x: -x["count"]):
            print("  %-20s %6d" % (f["name"], f["count"]))
        return 0

    if arg == "collect":
        if len(sys.argv) < 3:
            print("用法: python ego_收藏夹.py collect <夹名>")
            return 2
        folder = sys.argv[2]
        d = collect_folder(folder)
        if d.get("error"):
            print("失败：%s" % d["error"])
            if d.get("available"):
                print("可选：%s" % ", ".join(d["available"]))
            return 1
        print("夹=%s  期望=%s  拿到=%s  覆盖=%s"
              % (d.get("folder"), d.get("expect_count"), d.get("got"), d.get("coverage")))
        for it in d.get("items", [])[:20]:
            print("  %s  %s  %s" % (it["kind"], it["id"], it.get("title", "")[:50]))
        return 0

    print("用法: python ego_收藏夹.py [list|collect <夹名>]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
