# -*- coding: utf-8 -*-
"""抖音挂机下载 —— 收藏夹按时间倒序 → 逐条下载 → 有字幕就进知识库（不重复转写）

为什么单独写这一个（而不是复用面板的「挂机采集」）：
  面板那条链吃的是 `raw_favorites.raw_share_text`（分享口令），而 6 月那批口令
  只覆盖 ai 的 751 条；新采到的 `favorite_page_items` 只有 video_id、没有口令。
  实测（2026-10-09 01:00）：`https://www.douyin.com/video/<aweme_id>` 直接喂
  douyin_cli_pipeline 一样能下（1.4 秒一条，字幕走「已有就沿用」）——
  因此**不需要先跑口令采集**。

判据（不许谎报军情）：
  成功   = mp4 在 + srt 在（新下，或沿用磁盘上已有的字幕）
  半成品 = mp4 在、srt 缺（STT 挂了）—— 计入失败，不算成功
  失败   = 没有 mp4
  已有   = 台账里记过、且文件还在磁盘（不重下）
  图集   = 该作品没有视频轨（非故障）

用法：
  python 抖音挂机下载.py --folder ai --limit 300            # 最新 300 条（倒序）
  python 抖音挂机下载.py --folder ai --limit 300 --dry-run  # 只列清单，不下载
  python 抖音挂机下载.py --folder ai --limit 50 --no-kb     # 下完不进知识库
  python 抖音挂机下载.py --folder ai --limit 99999 --kb-only # 只把已有字幕补进知识库
"""
import os
import re
import sys
import json
import time
import hashlib
import argparse
import importlib.util
import sqlite3
import builtins
import threading
from datetime import datetime

# ─────────────────────────────────────────────────────────────────────────────
# 2026-10-23 主人指令：「在日志系统中加入时间戳，这样我起码知道什么时间卡在哪了」
#
# 为什么要 monkey-patch builtins.print：
#   本文件自己约 20 处 print，被 import 的 douyin_cli_pipeline 也用 print，
#   全部写成 [下载]/[完成]/[提示] 这类无时间戳的短标签。
#   实测当天日志 1888 行里 1722 行没有时间，卡在哪全靠猜。
#   在 builtins 层拦一次，等于给所有输出（含被 import 的模块）统一盖时间戳，
#   不用去改散落各处的 print 调用点。
#
# 兼容性（两条，缺一都会坏）：
#   1) 已有 [YYYY-MM-DD 时间] 前缀的行不重复盖（douyin_pw_api / login_guard 已自带）。
#   2) 面板路由 L387/L637 用 re.match(r"^\[下载\] ...") 做进度行节流，
#      行首多了时间戳就会失配 → 已同步改成 r"\[下载\]"（去 ^）。
# ─────────────────────────────────────────────────────────────────────────────
_ORIG_PRINT = builtins.print
_TS_RE = re.compile(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]")


def _ts_print(*args, **kwargs):
    if args and isinstance(args[0], str) and not _TS_RE.match(args[0]):
        stamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
        args = (stamp + " " + args[0],) + args[1:]
    _ORIG_PRINT(*args, **kwargs)


builtins.print = _ts_print

HERE = os.path.dirname(os.path.abspath(__file__))
FAV_DB = (r"G:\Users\Administrator\Documents\抖音收藏转知识库"
          r"\db\douyin_kb.sqlite")
def _excluded_ids():
    """★2026-11-04 主人指令：「删掉的不要再下回来」。

    media_excluded 是「主人主动删除 / 彻底清理」的唯一真源，写在旁挂表
    数据\\媒体资产.db（媒体资产.py :: excluded_ids()）。同步收藏夹会把这些
    作品重新枚举进 favorite_page_items，所以**下载端必须自己减掉它** ——
    光靠面板待下载列表过滤不够：勾选模式、一键流水、直接跑脚本都会绕过那一层。
    读失败一律返回空集，绝不因为旁挂表异常就把整批下载挡住。
    """
    try:
        import importlib.util as _iu
        _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "媒体资产.py")
        _s = _iu.spec_from_file_location("_dsh_media_asset", _p)
        _m = _iu.module_from_spec(_s)
        _s.loader.exec_module(_m)
        return {str(x) for x in (_m.excluded_ids() or set())}
    except Exception as ex:
        print("[警告] 读排除表失败（不挡下载）：%s" % ex, flush=True)
        return set()


LEDGER = os.path.join(HERE, "数据", "挂机下载台账.json")
RESULT = os.path.join(HERE, "数据", "挂机下载结果.json")
FLOW_CTL = os.path.join(HERE, "数据", "流水控制.json")


def _ctl():
    """读面板写的任务控制指令：''（无）/ 'pause' / 'cancel'。

    为什么走文件而不是信号：面板在另一个进程里，而且它**每个请求都会
    exec_module 一次**，进程内变量传不过来。文件是三方（面板线程 /
    本进程 / 人工手改）都看得见的唯一真值。
    """
    try:
        with open(FLOW_CTL, encoding="utf-8") as f:
            d = json.load(f) or {}
        c = str(d.get("cmd") or "")
        return c if c in ("pause", "cancel") else ""
    except Exception:
        return ""
DL_DIR = r"D:\SimonApp\douyin-downloader"
PYENV = r"F:\pyenvs\douyin\Scripts\python.exe"

# 2026-10-09 主人指令：抖音一律走 Tabbit，复用它的登录态，不另开浏览器。
# 2026-10-22 实测修正：9222 现在就是主人的 Tabbit（Chrome/148 内核，且已开着抖音收藏夹）。
#    9333 从没被 Tabbit 打开过，所以之前一直在报「接管 9333 失败」。
#    真正的判据不写死端口 —— douyin_pw_api 会依次探 9222/9333/9223…，
#    挑「/json/list 里有 douyin.com 页面」的那个接管（Trae 抢端口也不影响）。
os.environ.setdefault("DOUYIN_CDP_PORT", "9222")

sys.path.insert(0, DL_DIR)
import douyin_cli_pipeline as D  # noqa: E402


def _panel():
    """面板路由模块（借它的 sync_result_to_kb → Obsidian 笔记 + 向量库）。"""
    spec = importlib.util.spec_from_file_location(
        "_dyroute", os.path.join(HERE, "抖音面板路由.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def out_dir():
    """产物目录 = config.ini 的 path（下载器自己也读这个）。"""
    return D.load_config().get("path", r"J:\抖音视频")


def load_json(p, dflt):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return dflt


def _save_result(a, rows, i, stat, results):
    """进度落盘 → 数据\\挂机下载结果.json（面板的 done / counts 只认这个文件）。

    2026-10-22 实测漏写：复用分支（磁盘上已有 mp4+srt）只写了台账、没写结果，
    于是一批里只要多数条目是「磁盘已有」，面板的 done 就停在上一条真下载上，
    看起来像「它卡住了」——其实进程一条条在跑。
    判据一致性：任何一条走完都要留痕，不分成哪种状态。
    """
    save_json(RESULT, {"started": (results[0]["at"] if results else ""),
                       "folder": a.folder, "target": len(rows), "done": i,
                       "stat": stat, "items": results})
    # 逐条收尾事件：与开头的 download.item 配对（同 vid），
    # 日志里「只有开始没有结束」= 那一条卡住了 —— 卡死从此可被查出来，不用猜。
    it = results[-1] if results else {}
    st = it.get("state") or "?"
    _lb("download.item.done", "%d/%d %s" % (i, len(rows), st),
        level=("warn" if st in ("fail", "partial") else "info"),
        n=i, total=len(rows), vid=it.get("video_id"), state=st,
        srt=bool(it.get("srt")), err=(it.get("err") or "")[:200],
        attempts=it.get("attempts") or 1)


class _PipeSafe:
    """stdout 保险：父进程断开管道后，print 不再抛 BrokenPipe 把整个进程带走。

    2026-10-22 事故：面板一断，子进程下一次 print 就吃 WinError 10053/EPIPE，
    下载进程当场消失，台账只留下 .tmp —— 磁盘有 mp4+srt，账上说没下过。
    """

    def __init__(self, raw):
        self._raw = raw

    def write(self, s):
        try:
            return self._raw.write(s)
        except (BrokenPipeError, OSError, ValueError):
            return len(s)

    def flush(self):
        try:
            return self._raw.flush()
        except (BrokenPipeError, OSError, ValueError):
            return None

    def __getattr__(self, n):
        return getattr(self._raw, n)


def _guard_stdio():
    if not isinstance(sys.stdout, _PipeSafe):
        sys.stdout = _PipeSafe(sys.stdout)
    if not isinstance(sys.stderr, _PipeSafe):
        sys.stderr = _PipeSafe(sys.stderr)


def save_json(p, obj):
    """原子写 —— tmp 名唯一 + 失败退避重试。

    2026-10-22：写死 `p + ".tmp"` 时，面板那条管道一断就留下
    `挂机下载台账.json.tmp`，且 `os.replace` 撞上 Windows 杀软对新文件
    的瞬时扫描会抛 WinError 32（另一个程序正在使用此文件）。
    唯一 tmp 名让并发调用永不撞车，重试让瞬时占用自愈。
    """
    import time as _t
    os.makedirs(os.path.dirname(p), exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, indent=1)
    last = None
    for _a in range(6):
        tmp = "%s.%d.%s.tmp" % (p, os.getpid(), os.urandom(4).hex())
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write(data)
                f.flush()
            for _k in range(8):
                try:
                    os.replace(tmp, p)
                    return True
                except (PermissionError, OSError) as ex:
                    last = ex
                    _t.sleep(0.02 * (_k + 1))
        except (PermissionError, OSError) as ex:
            last = ex
            _t.sleep(0.05 * (_a + 1))
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
    print("[挂机下载] WARN 写 %s 失败：%s" % (os.path.basename(p), last), flush=True)
    return False


# ── 事件日志：写进 taobao-picker 的 events jsonl ────────────────────────
# 9277 那个日志页面（logbook）读的就是这份文件。2026-10-22 之前抖音这条线
# 一个事件都没埋，所以「流水跑了但没有下载记录」在日志里完全查不到。
LOG_DIR = os.path.join(os.path.dirname(HERE), "taobao-picker", "日志")
_SECRET_KEYS = ("pass", "pwd", "secret", "token", "cookie", "unb", "key")


def _mask(v):
    if isinstance(v, dict):
        return {k: ("<%d字符>" % len(str(x))
                    if any(s in str(k).lower() for s in _SECRET_KEYS) else _mask(x))
                for k, x in v.items()}
    if isinstance(v, list):
        return [_mask(x) for x in v]
    return v


def _lb(kind, msg, level="info", **f):
    try:
        d = datetime.now()
        rec = {"ts": d.strftime("%Y-%m-%dT%H:%M:%S.")
               + "%03d" % (d.microsecond // 1000),
               "kind": kind, "level": level, "msg": msg, "f": _mask(f)}
        os.makedirs(LOG_DIR, exist_ok=True)
        p = os.path.join(LOG_DIR, "events-%s.jsonl" % d.strftime("%Y%m%d"))
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# 像「下一批还会成功」的瞬时故障：浏览器/STT 刚起、管道被掐、连接被拒。
# 只有这类补一次；文件坏了、链接失效重试也是白跑，还白等 3 秒。
_TRANSIENT = ("积极拒绝", "10061", "10053", "refused", "connection", "timeout",
              "超时", "重置", "reset", "epipe", "不可用", "已断开")


def _transient(msg):
    s = str(msg or "").lower()
    return any(k in s for k in _TRANSIENT)


# 基础设施类错误（2026-10-24 阶段 A 熔断用）。
# 判据：**这条失败说明整批都没戏**，不是这一条视频的毛病。
# 2026-10-23 实测：CDP 握手 Timeout 8000ms，345 条逐条等满 8 秒，
# 59.2 分钟、成功新下 0 —— 那时若连续 5 条就停，能救回 46 分钟。
_INFRA = _TRANSIENT + ("cdp", "9222", "9333", "接管", "devtools",
                       "9977", "stt", "浏览器", "browser")

# ★2026-10-26 止损白名单：这些**不是环境坏了**，是「这条路本来就走不通」。
# 为什么必须排掉（实测 2026-10-26 05:02 那批被它熔断）：
#   日志原文：
#     探到 CDP 端口 9222（Chrome/142.0.7444.235，抖音页=False）
#     接管 http://127.0.0.1:9222 失败:
#       BrowserContext.new_page: Protocol error (Target.createTarget): Not supported
#   ★9222 上坐的是 **Trae CN IDE**，不是浏览器 —— 它永远不支持 createTarget。
#   ⇒ 这是「确定无解」的固定结论，★每条都会一样地失败，与"环境临时抖动"无关。
#   ⇒ 把它计入熔断，等于★用一个永不改变的事实把整批搞停。
#   ⇒ 正确处置：算这一条失败，继续下一条（还能靠 ego 通道救回来一部分）。
#
# 判据严格：只排这两种**确定性无解**，其余照旧计入熔断。
_DEAD_END = (
    "target.createtarget", "not supported",   # 9222 = Trae，永远不支持
    "接管 tabbit(9222) 失败",                  # 同一件事的中文表述
)


def _is_dead_end(msg):
    """这条失败是「固定走不通的路」，不该计入熔断（不是环境抖动）。"""
    s = str(msg or "").lower()
    return any(k in s for k in _DEAD_END)


# ★2026-11-04 主人原话：「下载体系和视频转语音体系完全是两套东西。转语音的功能出问题，
#   跟下载怎么会有影响？下载怎么会停？」—— 完全成立，这是设计错误，不是环境问题。
#
#   STT 只是**下载完成之后**的一道可选工序：它挂了，这批视频最多是「有画面、没字幕」，
#   一个字节的下载都不受影响。把它算进「整批都没戏」的熔断条件，等于让字幕服务的抖动
#   把本来能跑通的下载一起停掉。实测代价：2026-11-04 一整天熔断 8 次，其中 4 次
#   （10:38 / 12:22 / 13:40 / 14:10）全是 `STT服务不可用 (http://127.0.0.1:9977)`，
#   每次都是 5 条全挂在同一个 STT 上 —— 下载侧其实一点问题都没有。
#
#   所以 STT 类错误单独摘出来：**不计熔断**，照常继续下下一条，只在条目里记「字幕待补」。
#
# ★2026-11-04 16:14 第二次实测（主人：选了 60 条只下 8 条就停）：熔断的触发源是
#   「单条超时 90 秒未完成（已跳过进下一条）」—— 它是**这一条视频自己的耗时**，
#   不含任何环境信息，却因为命中 _TRANSIENT 里的 "超时" 被当成基础设施错误。
#   5 条慢视频 = 5 次"环境坏了" = 整批中止。这是当年为「CDP 8 秒握手」写的规则，
#   被 STT 拖慢的下载误命中。
#   ⇒ 判据收紧：**错误文本只描述「本条超时/本条跳过」的，一律不算环境坏了**。
#   真环境错的文本是 `connect_over_cdp: Timeout 8000ms exceeded` / `积极拒绝 10061`
#   这类，不含「单条超时」，两者不会混。
_NOT_INFRA = ("9977", "stt", "字幕", "转写", "srt",
              "单条超时", "已跳过进下一条")


def _is_infra(msg):
    """这条失败是环境问题（CDP/STT/网络），不是单条资源问题。"""
    if _is_dead_end(msg):
        return False                    # ★确定性无解 → 不算环境坏了
    s = str(msg or "").lower()
    if not s:
        return False
    if any(k in s for k in _NOT_INFRA):
        return False                    # ★STT/字幕问题不影响下载 → 绝不停批
    return any(k in s for k in _INFRA)


def _tl_mod():
    """懒加载任务台账（失败返回 None，绝不阻断下载）。"""
    try:
        import importlib.util as _ilu
        _sp = _ilu.spec_from_file_location(
            "task_ledger", os.path.join(HERE, "任务台账.py"))
        _m = _ilu.module_from_spec(_sp)
        _sp.loader.exec_module(_m)
        return _m
    except Exception:
        return None


# ── A 方案（2026-10-26 主人点 A：下载改走 ego）────────────────────────────
# 为什么需要：
#   `D.pipeline()` 的 Step2「取详情」有两条路，**现在两条都断了**：
#       ① API  fetch_single_aweme()                 → 风控常态返回空
#       ② PW   douyin_pw_api.fetch_aweme_detail()   → connect_over_cdp(9222)
#              9222 实测是 **Trae CN IDE**，不支持 Target.createTarget：
#              Protocol error (Target.createTarget): Not supported
#   ⇒ 每条都是「接口空 → 想开标签页 → 开不了 → fail」，一条都下不了。
#
# 关键洞察：**下载这一步根本不需要详情包**。
#   `D.download_video(url, desc, date_str, ...)` 只要一个播放直链；
#   `D.pipeline(url, stt_only_path=<文件>)` 只跑字幕。
#   而直链可以由 ego 从作品页的 <video>.currentSrc 读到（实测 583 字节真地址）。
#   ⇒ 三个都是 douyin_cli_pipeline 的**现成公开函数**，那个文件一个字不用改。
#
# 开关：环境变量 DOUYIN_EGO_FIRST=0 可关闭，恢复原通道（排查用）。
# ★2026-11-04：跑在 9123 面板服务（SYSTEM 令牌）下时，环境里带着 HTTP(S)_PROXY=127.0.0.1:7897，
#   而那个代理只在桌面会话里活着 —— 结果每条下载都 ProxyError，重试 3 次全废
#   （04:44 实测：直链已取到 578 字节，最后全挂在 ProxyError）。
#   下载走直连是安全的（抖音 CDN 不需要代理），所以进程内清掉这几个变量。
for _px in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
            "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_px, None)

_EGO_FIRST = (os.environ.get("DOUYIN_EGO_FIRST", "1").strip() != "0")

# ★2026-11-05 主人指令：11 条不同作品下成同一个「魔兽世界」广告
#   （MD5 全同、13878KB、len=478/479）。这批作品在抖音侧被风控成同一个
#   推广页，靠 href / 标题判据都拦不住。唯一确定性的判据 = 内容本身：
#   同一进程里出现第二个相同 src 或相同文件 MD5 → 判串台，不落盘、不回填。
#   进程级集合（下载器每轮是独立进程，天然按批重置）。
_SEEN_SRC = {}
_SEEN_MD5 = {}


def _save_images(imgs, desc, date_str, base_folder, cookie):
    """图文作品落盘（2026-11-04 新增）。返回与 pipeline 同形状的 dict。

    为什么必须单独一条：图文的取地址结果是 {src:'', imgs:[...]}，
    旧实现只认 src → 每条图文都被判「空 src 失败」。
    """
    import re as _re
    try:
        folder = os.path.join(base_folder, "图集")
        os.makedirs(folder, exist_ok=True)
        safe = _re.sub(r'[\\/:*?"<>|]+', "_", desc).strip()[:60] or "note"
        saved = []
        hdrs = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.douyin.com/"}
        if cookie:
            hdrs["Cookie"] = cookie
        for i, u in enumerate(imgs[:12], 1):
            ext = ".webp" if ".webp" in u else ".jpg"
            fp = os.path.join(folder, "%s_%s_%02d%s" % (date_str, safe, i, ext))
            try:
                rr = requests_get(u, hdrs, timeout=30)
                if rr is None or not rr.content:
                    continue
                with open(fp, "wb") as f:
                    f.write(rr.content)
                saved.append(fp)
            except Exception as ex:                       # noqa: BLE001
                print("   [ego] 图 %d 存失败：%s" % (i, str(ex)[:70]), flush=True)
        if not saved:
            return {"success": False, "partial": True, "no_speech": False,
                    "video_path": None, "subtitle_path": None, "desc": desc,
                    "aweme_id": None, "media_type": "image",
                    "error": "图文作品图片全部下载失败", "error_stage": "image_save",
                    "_via": "ego"}
        print("   [ego] 图文已存 %d 张 → %s" % (len(saved), saved[0]), flush=True)
        return {"success": True, "partial": False, "no_speech": True,
                "video_path": saved[0], "subtitle_path": None, "desc": desc,
                "aweme_id": None, "media_type": "image",
                "images": saved, "error": None, "error_stage": None, "_via": "ego"}
    except Exception as ex:                               # noqa: BLE001
        return {"success": False, "partial": True, "no_speech": False,
                "video_path": None, "subtitle_path": None, "desc": desc,
                "aweme_id": None, "media_type": "image",
                "error": "图文落盘异常：%s" % str(ex)[:80], "error_stage": "image_save",
                "_via": "ego"}


def requests_get(u, headers, timeout=30):
    """极简 GET（失败返回 None，不抛）"""
    try:
        import requests
        r = requests.get(u, headers=headers, timeout=timeout, stream=False)
        if r.status_code >= 400:
            return None
        return r
    except Exception:                                     # noqa: BLE001
        return None


def _try_ego_path(url, no_stt):
    """先用 ego 取直链并下载；任何环节不可用都返回 None（调用方退回原 pipeline）。

    返回的 dict 与 `D.pipeline()` 同形状（success / video_path / subtitle_path /
    desc / aweme_id / error / error_stage），另加 `_via='ego'` 便于日志区分。
    """
    try:
        import ego_取播放 as E
    except Exception as ex:                                   # noqa: BLE001
        print("   [ego] 桥不可用，本条判失败：%s" % ex, flush=True)
        return None

    try:
        aid = D.extract_aweme_id_from_url(url) or ""
    except Exception:
        aid = ""
    if not aid:
        print("   [ego] 提不出 aweme_id，本条判失败", flush=True)
        return None

    t0 = time.time()
    r = None
    _last = ""
    # ★2026-11-04：ego 被关掉/连接被关（"closed the connection"、exit=9）是一次性抖动，
    #   不等于"这条视频没戏"。原实现一问失败就退回原通道，而原通道要连 Tabbit 9222，
    #   那个浏览器早就不存在了 —— 于是 5 条全"基础设施错误"，整批立刻熔断
    #   （实测 03:47 那批：新下 0 · 失败 5 · 0.4 分钟收工）。
    #   处置：先等 3 秒重试一次，仍拿不到才退回，别让一次抖动画掉一整批。
    for _i in (1, 2):
        try:
            r = E.get_play_url(aid, timeout=150)
        except Exception as ex:                               # noqa: BLE001
            # 异常类名必须带上：有些异常 str() 是空串，只写 str(ex) 日志会变成「空 src」，
            # 查不出任何线索（2026-11-04 实测踩到）。
            _last = ("%s: %s" % (type(ex).__name__, str(ex)))[:120]
            r = None
        _k = (r or {}).get("kind") or ""
        if (r or {}).get("ok") and ((r or {}).get("src") or (_k == "image" and (r or {}).get("imgs"))):
            break
        if _i == 1:
            print("   [ego] 第 1 次没拿到（%s），3 秒后重试"
                  % ((_last or (r or {}).get("err") or "空 src")[:60]), flush=True)
            time.sleep(3)

    src = (r or {}).get("src") or ""
    kind = (r or {}).get("kind") or ""
    imgs = list((r or {}).get("imgs") or [])
    if not ((r or {}).get("ok") and (src or (kind == "image" and imgs))):
        print("   [ego] 取直链失败（%s），本条判失败"
              % ((r or {}).get("err") or _last or "空 src"), flush=True)
        return None
    print("   [ego] 直链已取 %.1fs len=%d" % (time.time() - t0, len(src)), flush=True)

    # 硬闸 1：同一 src 在本批已用过 → 必是串台（不同作品不会共用同一 CDN 直链）
    if src:
        _sk = hashlib.md5(src.encode("utf-8")).hexdigest()
        if _sk in _SEEN_SRC:
            print("   [ego] ⛔ 直链与第 %d 条完全相同（串台），本条判失败、不落盘"
                  % _SEEN_SRC[_sk], flush=True)
            return {"success": False, "partial": False, "no_speech": False,
                    "video_path": None, "subtitle_path": None, "desc": "",
                    "aweme_id": aid, "media_type": "video",
                    "error": "取链串台：与本批第 %d 条相同" % _SEEN_SRC[_sk],
                    "error_stage": "ego_dup_src", "_via": "ego"}
        _SEEN_SRC[_sk] = len(_SEEN_SRC) + 1

    try:
        cfg = D.load_config()
        cookie = cfg.get("cookie", "")
        base_folder = cfg.get("path", D.FIXED_DOWNLOAD_PATH)
        include_date = cfg.get("include_date_in_filename", True)
    except Exception as ex:                                   # noqa: BLE001
        print("   [ego] 读配置失败（%s），本条判失败" % str(ex)[:80], flush=True)
        return None

    # 文件名用真实标题（主人要「起码知道在下载什么」），不拿 id 顶替
    desc = (r.get("title") or "").strip()
    desc = re.sub(r"\s*[-–—|]\s*抖音.*$", "", desc).strip()[:80]
    if not desc:
        desc = "douyin_" + aid
    date_str = time.strftime("%Y-%m-%d")

    if kind == "image" and imgs:
        # ★2026-11-04 修的正是这里：图文的 src 恒为空，原来只认 src →
        #   每条图文都记「空 src」失败，连撞 5 条就熔断整批。实测队列里大半是图文。
        return _save_images(imgs, desc, date_str, base_folder, cookie)

    try:
        vp = D.download_video(src, desc, date_str, base_folder, cookie, include_date)
    except Exception as ex:                                   # noqa: BLE001
        print("   [ego] 直链下载异常（%s），本条判失败" % str(ex)[:80], flush=True)
        return None
    if not vp:
        print("   [ego] 直链下载失败，本条判失败", flush=True)
        return None
    print("   [ego] 已下载 %s" % vp, flush=True)

    # 硬闸 2：落盘内容 MD5 与本批已收过的相同 → 串台，删垃圾不入库
    try:
        with open(vp, "rb") as _fh:
            _h = hashlib.md5(_fh.read()).hexdigest()
        if _h in _SEEN_MD5:
            print("   [ego] ⛔ 下到的文件与第 %d 条内容完全相同（串台），删除并判失败"
                  % _SEEN_MD5[_h], flush=True)
            try:
                os.remove(vp)
            except OSError:
                pass
            return {"success": False, "partial": False, "no_speech": False,
                    "video_path": None, "subtitle_path": None, "desc": desc,
                    "aweme_id": aid, "media_type": "video",
                    "error": "内容串台：与第 %d 条同一文件" % _SEEN_MD5[_h],
                    "error_stage": "ego_dup_content", "_via": "ego"}
        _SEEN_MD5[_h] = len(_SEEN_MD5) + 1
    except Exception:
        pass

    # ★★2026-10-26 第二道保险：下完必须验「里面到底有没有画面」。
    # 为什么必须加（主人报「网络运营技术整夹黑屏、点开只有进度没画面」）：
    #   抖音把视频轨和音轨拆成两条 media-video / media-audio URL，
    #   而两者的 mime_type 都写 video_mp4、都带 tos-cn-vd 前缀 —— 光看 URL 分不出。
    #   一旦取到音轨，下载下来就是一个「有进度条、能播、但永远黑屏」的 mp4，
    #   而 success=True 会让它一路被当成完成 → 媒体库黑格 + 播放无画面。
    # 判据（两者必须都成立才判失败）：
    #   ① ffprobe 里确实没有 video 流
    #   ② ego 也没说"这条作品本身就是纯音频"（audioOnly=True 是诚实标记，接受）
    #   ⇒ 只满足① = 取错轨，判失败并写清原因，绝不伪装成功。
    _has_video = None
    try:
        _r2 = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0", vp],
            capture_output=True, timeout=60)
        _has_video = bool((_r2.stdout or b"").decode("utf-8", "replace").strip())
    except Exception:                                     # noqa: BLE001
        _has_video = None                        # 探不了就别误判，往下走

    _audio_by_design = bool((r or {}).get("audioOnly"))
    if _has_video is False and not _audio_by_design:
        print("   [ego] ⚠ 下到的是纯音频轨（源有画面但取成了音轨），判失败：%s"
              % os.path.basename(vp), flush=True)
        try:
            os.remove(vp)                # 别留一个黑屏文件污染媒体库
        except Exception:                                # noqa: BLE001
            pass
        return {"success": False, "partial": False, "no_speech": False,
                "video_path": None, "subtitle_path": None, "desc": desc,
                "aweme_id": aid, "media_type": "video",
                "error": "取到音频轨（mp4 里没有 video 流），不是可播放视频",
                "error_stage": "ego_pick_audio", "_via": "ego"}

    out = {"success": True, "partial": False, "no_speech": False,
           "video_path": vp, "subtitle_path": None, "desc": desc,
           "aweme_id": aid, "media_type": "video",
           "error": None, "error_stage": None, "_via": "ego"}
    if no_stt:
        return out

    # 字幕：复用 pipeline 的 STT-only 分支（它自己会先找同名字幕，缺才转写）
    try:
        r2 = D.pipeline(url, stt_only_path=vp) or {}
        out["subtitle_path"] = r2.get("subtitle_path")
        if not r2.get("success"):
            out["partial"] = True
            out["error"] = r2.get("error") or "字幕阶段未成功"
            out["error_stage"] = "stt_failed"
    except Exception as ex:                                   # noqa: BLE001
        out["partial"] = True
        out["error"] = "STT 阶段异常: %s" % ex
        out["error_stage"] = "stt_failed"
    return out


def _pipeline_to(url, no_stt, timeout):
    """带超时地跑一条 pipeline，返回 (res_or_None, timeout_flag)。

    为什么需要它（2026-10-24 真批次实测）：
      单条的全部工作在 `D.pipeline(url, ...)` 这个黑盒里（详情→下载→STT→入库）。
      检查点只能放在「条与条之间」，所以**一条卡住 = 永远走不到下一个检查点**
      → 用户点暂停/取消，等 12 分钟都没反应（实测 PID 65584，12 分钟只用了
        2.8 秒 CPU，在空等网络）。

    为什么不用 ThreadPoolExecutor：
      它的工作线程非 daemon，进程退出时会被 join —— 卡住的线程会让整个下载器
      退不掉。这里用 `threading.Thread(daemon=True)` + `join(timeout)`：
        · 超时后主线程立刻返回，回到循环顶部 → 下一轮就能响应暂停/取消
        · 卡住的线程留作 daemon 自然烂尾（它自己的网络请求会超时结束）
        · **不杀线程、不断管道** —— 与 EPIPE 那条铁律一致（杀进程断 Playwright
          管道会让 node driver 崩），线程还在跑，管道就完好

    返回：
      (res, "")        正常完成
      (None, "timeout") 超时（调用方按单条失败处理，继续下一条）
    异常照常抛出，由调用方的 try/except 兜住。

    V3 任务台账（2026-10-25）：
      `D.pipeline` 是外部包 douyin_cli_pipeline 的黑盒（详情→下载→STT 一体化），
      中途插不进检查点，所以在**这一层**给它包一个粗粒度 download 任务。
      拿不到 task_id 时照常执行，不影响下载。
    """
    _TL = _tl_mod()
    _tid = ""
    if _TL:
        try:
            _tid = _TL.new_task("download", target=str(url)[:120],
                                source="batch", detail={"url": url,
                                                        "no_stt": bool(no_stt)})
            _TL.update_task(_tid, status="running", stage="下载中")
        except Exception:
            _TL, _tid = None, ""

    def _fin(ok, why="", res=None):
        if not (_TL and _tid):
            return
        try:
            _aid = ""
            if isinstance(res, dict):
                _aid = str(res.get("aweme_id") or res.get("vid") or "")
            _kw = {"status": ("succeeded" if ok else "failed"),
                   "stage": ("完成" if ok else "失败"),
                   "detail": {"url": url, "no_stt": bool(no_stt)}}
            if _aid:
                _kw["target"] = _aid
            if not ok:
                _kw["error"] = str(why)[:300]
            _TL.update_task(_tid, **_kw)
        except Exception:
            pass

    box = {}

    def _run():
        try:
            # ★2026-11-04 主人指令：**只走 ego**，取消 Tabbit(9222) 回退。
            #   那个浏览器早就不在了（9222 连不上；历史上还坐过 Trae CN IDE），
            #   退回它等于把每条都变成"基础设施错误"，5 条就熔断 —— 04:12 那批
            #   新下 0 / 失败 5 就是这么来的。ego 拿不到就**判这一条失败**，
            #   原因照抄 ego 的原话，让日志说人话，不再假装换条路能救回来。
            _r = _try_ego_path(url, no_stt) if _EGO_FIRST else None
            if _r is None:
                _r = {"success": False, "partial": False, "no_speech": False,
                      "video_path": None, "subtitle_path": None, "desc": "",
                      "aweme_id": "", "media_type": "video",
                      "error": "ego 通道没拿到（已按主人指令取消 Tabbit/9222 回退）",
                      "error_stage": "ego_unavailable", "_via": "ego"}
            box["r"] = _r
        except Exception as ex:      # noqa: BLE001 —— 原样带回主线程
            box["e"] = ex

    t = threading.Thread(target=_run, daemon=True, name="dl-item")
    t.start()
    t.join(max(1.0, float(timeout)))
    if t.is_alive():
        _fin(False, "单条超时（%ss）" % timeout)
        return None, "timeout"
    if "e" in box:
        _fin(False, box["e"])
        raise box["e"]
    _fin(True, "", box.get("r"))
    return box.get("r"), ""


def _queue_prepend(skip_vids):
    """读「链接队列」的 wait 项，转成 rows 结构（按 priority 升序）。

    V3（2026-10-25）：这是优先级的**真实作用点** —— 队列里展示顺序只是表象，
    只有主循环真的先取队列条目，"手动提交的链接插队"才成立。

    队列文件在 DL_DIR（D:\\SimonApp\\douyin-downloader），不在重建车间。

    video_id 解析三道：
      ① D.extract_aweme_id_from_url(url)  —— 认 /video/<id> 与 /note/<id>
      ② 正则从 url 里提 19 位数字        —— 兜纯数字/带参形式
      ③ 都不行就跳过（短链要真请求重定向，失败就留给下一轮）
    """
    q = os.path.join(DL_DIR, "收藏链接.json")
    if not os.path.isfile(q):
        return []
    try:
        with open(q, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        return []
    items = d.get("items") or []

    def _prio(x):
        v = x.get("priority")
        if v is None or v == "":
            return 50
        try:
            return int(v)
        except (TypeError, ValueError):
            return 50

    cand = [x for x in items if (x.get("state") or "wait") == "wait"]
    cand.sort(key=lambda x: (_prio(x), x.get("added_at") or ""))

    out_rows, seen, failed_urls, cache_pairs = [], set(), [], []
    for it in cand:
        url = (it.get("url") or "").strip()
        if not url:
            continue
        # ★先看队列里有没有缓存过的 video_id（短链→ID 的映射是永久的）
        #   有就直接用，不再发一次 2.5 秒的重定向请求。
        vid = str(it.get("video_id") or "").strip()
        if not vid:
            try:
                vid = str(D.extract_aweme_id_from_url(url, timeout=8) or "")
            except Exception:
                vid = ""
            if not vid:
                m = re.search(r"(\d{19})", url)
                if m:
                    vid = m.group(1)
            if vid:
                cache_pairs.append((url, vid))   # 待写回，下一轮不再请求
            else:
                failed_urls.append(url)          # 解析失败（已跳过的不算）
                continue
        if vid in seen or vid in skip_vids:
            continue
        seen.add(vid)
        out_rows.append({
            "video_id": vid,
            "title": (str(it.get("title") or "").strip()[:80] or vid),
            "page_index": -1,          # -1 = 来自队列，排在收藏夹候选之前
            "found_at": it.get("added_at") or "",
        })
    return out_rows, failed_urls, cache_pairs


def _cache_queue_vid(pairs):
    """把解析出的 video_id 写回队列条目，供下一轮直接复用。"""
    pairs = [(u, v) for (u, v) in (pairs or []) if u and v]
    if not pairs:
        return 0
    q = os.path.join(DL_DIR, "收藏链接.json")
    if not os.path.isfile(q):
        return 0
    try:
        with open(q, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        return 0
    want = dict(pairs)
    hit = 0
    for it in (d.get("items") or []):
        u = (it.get("url") or "").strip()
        if u in want and not (it.get("video_id") or ""):
            it["video_id"] = want[u]
            hit += 1
    if hit:
        try:
            tmp = q + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
            os.replace(tmp, q)
        except Exception:
            return 0
    return hit


def _mark_queue_fail(urls, limit=3):
    """给解析失败的队列条目记一次失败；连着 limit 次就标 failed 不再重试。

    为什么需要：短链解析要真请求一次重定向。网络抖动/链接失效会让它永久失败，
    没有上限的话每一轮都要为同一条白等一次网络超时。
    """
    urls = set(u for u in (urls or []) if u)
    if not urls:
        return 0
    q = os.path.join(DL_DIR, "收藏链接.json")
    if not os.path.isfile(q):
        return 0
    try:
        with open(q, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:
        return 0
    hit = 0
    for it in (d.get("items") or []):
        u = (it.get("url") or "").strip()
        if u not in urls:
            continue
        if (it.get("state") or "wait") != "wait":
            continue
        try:
            n = int(it.get("resolve_fail") or 0) + 1
        except (TypeError, ValueError):
            n = 1
        it["resolve_fail"] = n
        if n >= limit:
            it["state"] = "failed"
            it["error"] = "短链解析失败 %d 次，已停止重试" % n
        hit += 1
    if hit:
        try:
            tmp = q + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
            os.replace(tmp, q)
        except Exception:
            return 0
    return hit


def pick_rows(folder, limit, order, since, skip_vids, want=None):
    """收藏夹里按时间倒序取前 N 条（page_index 越小 = 在收藏夹里越靠前 = 越新）。

    ⚠️ 抖音不给视频发布日期，`found_at` 是「我们采到它的时间」。收藏夹页本身
    按收藏时间倒序，page_index 就是页序 —— 所以 **page_index ASC = 最新在前**。

    want：显式点名的 video_id 集合（面板「按勾选下载」）。给了它就直接按 id
    查全库，**不受收藏夹名与 limit 限制** —— 否则 `--folder all` 这种写法会
    因为 `folder_name='all'` 精确匹配不到任何收藏夹而返回 0 条，下载器静默
    以退出码 0 结束，流水却记成「下载完成」（2026-10-22 实测踩过）。
    folder 传 all / 全部 / * 表示不按收藏夹过滤。
    """
    c = sqlite3.connect(FAV_DB, timeout=15)
    c.row_factory = sqlite3.Row
    where, args = [], []
    if want:
        where.append("video_id IN (%s)" % ",".join("?" * len(want)))
        args.extend(sorted(want))
    elif folder and str(folder) not in ("all", "全部", "*"):
        where.append("folder_name=?")
        args.append(folder)
    if since:
        where.append("found_at >= ?")
        args.append(since)
    if order == "page":
        # ★2026-11-09：page_index 现在是「夹内收藏顺序（0=最新）」，
        #   ASC = 最新收藏先下（主人口径：同步后先下最近几天的）。
        #   COALESCE 让历史 NULL 排最后，不抢占队首。
        ob = "COALESCE(page_index,999999) ASC, found_at DESC"
    else:
        ob = "found_at DESC, COALESCE(page_index,999999) ASC"
    sql = ("SELECT video_id,title,page_index,found_at FROM favorite_page_items"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY " + ob)
    rows = c.execute(sql, args).fetchall()
    total = len(rows)
    picked, dup = [], 0
    seen = set()
    for r in rows:
        v = str(r["video_id"])
        if v in seen or v in skip_vids:
            dup += 1
            continue
        seen.add(v)
        picked.append({"video_id": v,
                       "title": (r["title"] or "").strip(),
                       "page_index": r["page_index"],
                       "found_at": r["found_at"] or ""})
        if len(picked) >= limit:
            break
    return picked, total, dup


def disk_index(folder):
    """磁盘上已有文件的「标题指纹」——用来判「这条是不是早就下过了」。

    文件名形如 `2026-09-16_标题..._20261009xxxxxx_ab12cd34.mp4`：
    去掉日期前缀与重复下载后缀后取前 24 字，当作标题指纹。
    """
    idx = {}
    try:
        # 2026-10-23 修：os.listdir 只扫顶层。产物目录现在是 J:\抖音视频\9123，
        # 而历史台账里有 249 条落在上一级，递归扫才认全（同 资源对账.py 那次的同族 bug）。
        for root, _dirs, files in os.walk(folder):
            for f in files:
                if not f.lower().endswith((".mp4", ".srt")):
                    continue
                nm = os.path.splitext(f)[0]
                nm = re.sub(r"_20\d{12}_[0-9a-f]{6,}$", "", nm)
                nm = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", nm)
                key = re.sub(r"\s+", "", nm)[:24]
                if key:
                    rel = os.path.relpath(os.path.join(root, f), folder)
                    idx.setdefault(key, []).append(rel)
    except Exception:
        pass
    return idx


def title_key(title):
    return re.sub(r"\s+", "", D.sanitize_filename(title or "", 150))[:24]


def main():
    _guard_stdio()          # 管道断了也不许把下载进程带走（见 _PipeSafe）
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default="ai")
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--order", default="page", choices=["page", "found"])
    ap.add_argument("--since", default="", help="只取 found_at >= 这个日期")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-kb", action="store_true")
    ap.add_argument("--kb-only", action="store_true", help="只入库，不下载")
    ap.add_argument("--force", action="store_true", help="台账里有也重下")
    # ★2026-11-04 主人指令：「把视频下载和字幕理解分开来，不要做在一起。
    #   下载就专门下载，字幕理解我自己电脑空闲的时候来做。」
    #   ⇒ `--no-stt` 从「可选开关」升为**默认行为**；要顺带转写必须显式 `--with-stt`。
    #   保留 `--no-stt` 名字只为兼容既有调用（面板 / 计划任务 / 旧脚本都还传它）。
    ap.add_argument("--no-stt", action="store_true", default=True,
                    help="（默认，保留兼容）只下载不转写 —— 字幕理解走独立流程")
    ap.add_argument("--with-stt", action="store_true",
                    help="下载时顺带转写（默认不转写。绑定在一起的代价见 _run_batch 注释）")
    ap.add_argument("--ids-file", default="",
                    help="只下这个 json 里列出的 video_id（面板「按勾选下载」用）")
    ap.add_argument("--fail-abort", type=int, default=12,
                    help="连续 N 条基础设施错误（CDP/浏览器/网络）即熔断中止整批；"
                         "单条超时不算基础设施错误；0 = 不熔断（2026-10-24 阶段 A，"
                         "2026-11-04 由 5 提到 12：5 条太容易被慢视频凑满）")
    ap.add_argument("--item-timeout", type=int, default=600,
                    help="单条超过 N 秒未完成即判失败、跳下一条；"
                         "0 = 不限。★默认 600 不是 90：STT 开着时一条实测 7.5 分钟"
                         "（下载 47 秒 + 转写 6 分 40 秒），90 秒必然把每条都判超时，"
                         "2026-11-04 实测因此连撞 5 条触发熔断、整批只剩 8 条")
    a = ap.parse_args()

    # ── 下载 / 转写解耦（2026-11-04）───────────────────────────────────
    # 为什么必须解耦（本机实测的完整因果链，日志逐条可查）：
    #   16:08:33 [7/60] 开始下「少妇杀手」
    #   16:08:37 [ego] 已下载 xxx.mp4        ← 视频只用了 4 秒，已经下完了
    #   16:08:37 [STT] 转写已有视频: xxx.mp4 ← 从这里开始卡在转写上
    #   16:10:04 ⏱ 单条超过 90 秒未完成     ← 下载早就成功了，被 STT 拖到判超时
    #   16:10:04 ↻ 疑似瞬时故障，重试一次
    #   16:10:11 [ego] 已下载 xxx_20261104161009_07ec0e7a.mp4  ← 同一视频第二份
    # ⇒ 一个视频落两个文件，不是谁手滑，是「下载 + 转写绑成一条」的结构后果。
    #   解耦后下载侧永不因 STT 慢而重试，双份从源头消失。
    a.no_stt = not bool(a.with_stt)

    out = out_dir()
    # 上次被杀留下的半截台账：`.tmp` 只是写入中间态，正式文件才是账本。
    # 2026-10-22 实测：面板那条管道一断，下载进程就在 os.replace 之前死掉，
    # 留下 挂机下载台账.json.tmp + 一条结果，页面从此停在第 1 条。
    _tmp = LEDGER + ".tmp"
    if os.path.exists(_tmp):
        try:
            os.remove(_tmp)
            print("[挂机下载] 清掉上次中断留下的 挂机下载台账.json.tmp", flush=True)
        except Exception:
            pass
    led = load_json(LEDGER, {})
    print("[挂机下载] 收藏夹=%s 目标=%d 条 ｜ 产物目录=%s" % (a.folder, a.limit, out))
    print("[挂机下载] 台账已有 %d 条记录" % len(led))

    want = set()
    if a.ids_file:
        # 面板「按勾选开始下载」：清单即索引 —— 只下主人勾了的那几条
        try:
            with open(a.ids_file, "r", encoding="utf-8") as f:
                for v in json.load(f):
                    want.add(str(v))
        except Exception as ex:
            print("[警告] 读 --ids-file 失败：%s" % ex, flush=True)

    # 显式点名的条目一律视为「就是要下」：既不受台账跳过影响，也不受收藏夹名
    # 限制（见 pick_rows 的 want 说明）。
    # 2026-10-23 修：want（勾选下载）原先会把台账整个清空当跳过集，
    # 于是「按勾选下载」= 对每条都重下一遍。台账是「下过没」的唯一账本，
    # 勾选只该缩小候选范围；要强制重下用 --force。
    #
    # ★2026-11-04 修（这就是「勾了 107 条，一条都没下」的直接原因）：
    #   上面 913 行的注释写着「显式点名的条目一律视为『就是要下』：既不受台账跳过影响」，
    #   但代码只写了 `set() if a.force else ...` —— want 根本没被排除。
    #   于是 pick_rows 里 `if v in skip_vids: dup += 1; continue` 把 4 条全跳过，
    #   日志变成「候选 4 → 本次 0 条」，最后报「一条都没成」。
    #
    #   为什么台账会有却下不下来：台账是「曾经下过」的流水，不是「文件还在」的证明。
    #   文件被删 / 改名 / 换了盘，台账照样留着那条记录。
    #   ⇒ 主人手动勾选的，就是要重下；台账只用来缩小「没勾时」的候选范围。
    # ★2026-11-04 主人指令：删掉的不要再下回来。
    #   排除表（media_excluded）是「主人主动删除 / 彻底清理」的唯一真源。
    #   同步收藏夹会把这些作品重新枚举进 favorite_page_items，面板待下载列表
    #   已经减过一次，但勾选模式 / 一键流水 / 直接跑脚本都会绕过那一层 ——
    #   所以下载端在这里再减一次，且**勾选（want）也必须减**：
    #   否则「同步 → 全选」会把刚删的又勾回来重下。
    excl = _excluded_ids()
    if excl:
        print("[挂机下载] 排除记录 %d 条（主人已删除，本次不再下载）" % len(excl),
              flush=True)
    if want:
        _n0 = len(want)
        want = want - excl
        if _n0 != len(want):
            print("[队列] 勾选清单里 %d 条是已删除作品，已剔除" % (_n0 - len(want)),
                  flush=True)
    skip_vids = (set() if (a.force or want) else set(led.keys())) | excl
    lim = len(want) if want else a.limit
    if not a.ids_file and excl:
        # 非勾选模式：把排除集也计进「已记跳过」的展示，日志口径一致
        pass
    rows, total, dup = pick_rows(a.folder, lim, a.order, a.since, skip_vids,
                                 want or None)
    if want:
        before = len(rows)
        rows = [r for r in rows if str(r["video_id"]) in want]
        print("[队列] 按勾选过滤：候选 %d → 本次 %d 条" % (before, len(rows)),
              flush=True)
        _lb("download.queue", "按勾选过滤：候选 %d → 本次 %d 条" % (before, len(rows)),
            before=before, after=len(rows), want=len(want))
        miss = want - {str(r["video_id"]) for r in rows}
        if miss:
            print("[队列] 清单里 %d 条在收藏夹库里找不到，已略过" % len(miss),
                  flush=True)
    print("[挂机下载] 收藏夹共 %d 条 ｜ 台账已记跳过 %d ｜ 本次候选 %d 条"
          % (total, dup, len(rows)))
    # ── V3 插队（2026-10-25）：链接队列的 wait 项优先于收藏夹候选。
    #    这是优先级的真实作用点 —— 队列里显示顺序只是表象。
    #    「按勾选下载」模式（want 非空）时不插队：那是用户明确指定了范围。
    if not want:
        try:
            _qp, _qfail, _qcache = _queue_prepend(skip_vids)
            if _qcache:
                _cn = _cache_queue_vid(_qcache)
                if _cn:
                    print("[插队] %d 条短链解析结果已缓存（下轮不再请求）"
                          % _cn, flush=True)
            if _qfail:
                _hit = _mark_queue_fail(_qfail)
                if _hit:
                    print("[插队] %d 条链接解析失败（已记次数，连续 3 次标 failed）"
                          % _hit, flush=True)
            if _qp:
                _have = {r["video_id"] for r in rows}
                _add = [r for r in _qp if r["video_id"] not in _have]
                if _add:
                    rows = _add + rows
                    print("[插队] 链接队列 %d 条优先于收藏夹候选：%s"
                          % (len(_add), _add[0]["title"][:30]), flush=True)
                    _lb("download.prepend", "链接队列插队 %d 条" % len(_add),
                        n=len(_add), first=_add[0]["title"][:40])
        except Exception as _qex:
            print("[插队] 读队列失败，跳过：%s" % _qex, flush=True)

    if not rows:
        print("[挂机下载] 没有要处理的条目")
        # 这一条是给「流水报完成但零产出」留的证据：以后再出现，日志里直接能看到
        _lb("download.empty", "没有要处理的条目 —— 一条都不会下", level="warn",
            folder=a.folder, want=len(want), 台账=len(led), limit=a.limit)
        return 0
    print("[挂机下载] 最新一条: %s ｜ 最老一条: %s"
          % (rows[0]["title"][:30], rows[-1]["title"][:30]))
    if a.dry_run:
        for r in rows[:10]:
            print("   · %s  %s" % (r["video_id"], r["title"][:50]))
        print("   …（--dry-run，未下载）")
        return 0

    # ★2026-11-04：默认不转写，所以「STT 没起来」不再是本批的风险提示，
    #   只交代模式。字幕/画面理解分别走「补字幕」「视频理解」两条独立链路。
    if a.no_stt:
        print("[挂机下载] 模式：只下载（不转写）｜字幕→补字幕，画面理解→视频理解，各自独立跑")
    else:
        if not D.check_stt_available():
            print("[警告] --with-stt 已开，但 STT(9977) 没在跑 —— 视频会照下，字幕不会出")
        else:
            print("[挂机下载] 模式：下载 + 顺带转写（--with-stt）")

    route = None
    if not a.no_kb:
        try:
            route = _panel()
        except Exception as ex:
            print("[警告] 面板模块没加载上，本次不进知识库: %s" % ex)

    didx = disk_index(out)
    stat = {"new": 0, "reuse": 0, "album": 0, "partial": 0, "fail": 0,
            "kb": 0, "ready": 0}
    results = []
    # 熔断状态（2026-10-24 阶段 A）：连续基础设施错误计数 + 中止原因
    consec_infra = 0
    aborted = ""
    ctl = ""
    fail_abort = max(0, int(getattr(a, "fail_abort", 5) or 0))
    item_to = max(0, int(getattr(a, "item_timeout", 600) or 0))
    t0 = time.time()
    for i, r in enumerate(rows, 1):
        # ── 条目级任务控制（2026-10-24 收尾）────────────────────────────
        # 位置就是全部意义：在【领取这一条之前】判断，所以**绝不会在文件
        # 写到一半时切走**。已落盘的 mp4 / srt / 图集全部保留，不回滚。
        # 与「熔断」严格区分：熔断=环境坏了被迫停；这里是用户主动要求停。
        _c = _ctl()
        if _c:
            ctl = _c
            _word = "暂停" if _c == "pause" else "取消"
            print("[挂机下载] 收到%s指令：处理完已领的 %d/%d 条后停下"
                  % (_word, len(results), len(rows)), flush=True)
            _lb("download." + _c, "收到%s指令，已处理 %d/%d 条"
                % (_word, len(results), len(rows)),
                level="warn", n=len(results), total=len(rows))
            break
        vid, title = r["video_id"], r["title"]
        _lb("download.item", "%d/%d %s" % (i, len(rows), title[:40]),
            n=i, total=len(rows), vid=vid)
        url = "https://www.douyin.com/video/%s" % vid
        item = {"video_id": vid, "title": title[:80], "url": url,
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        hits = didx.get(title_key(title)) or []

        # ① 磁盘上已经有这一条的 mp4 + srt → 不重下，只补知识库
        if hits and not a.force:
            mp4 = next((f for f in hits if f.lower().endswith(".mp4")), "")
            srt = next((f for f in hits if f.lower().endswith(".srt")), "")
            # 2026-10-23 修：判据原为「mp4 且 srt 都在」，缺字幕就把整条视频重下。
            # 缺 srt 只说明字幕没补，与「视频下没下过」是两件事 —— 拆开判。
            if mp4:
                item.update(state=("reuse" if srt else "partial"),
                            video=os.path.join(out, mp4),
                            srt=(os.path.join(out, srt) if srt else ""))
                stat["reuse"] += 1
                if not srt:
                    stat["partial"] += 1
                if srt and route is not None:
                    try:
                        kb = route.sync_result_to_kb(
                            {"video_path": item["video"], "srt_path": item["srt"],
                             "desc": title, "url": url, "folder": a.folder})
                        item["kb_note"] = kb.get("note") or ""
                        if kb.get("note"):
                            stat["kb"] += 1
                    except Exception as ex:
                        item["kb_err"] = str(ex)
                led[vid] = {"video": item["video"], "srt": item["srt"],
                            "at": item["at"], "folder": a.folder, "how": "reuse"}
                print("[%d/%d] 已有（磁盘） %s" % (i, len(rows), title[:40]), flush=True)
                results.append(item)
                save_json(LEDGER, led)
                _save_result(a, rows, i, stat, results)
                continue

        if a.kb_only:
            item["state"] = "skip"
            results.append(item)
            _save_result(a, rows, i, stat, results)
            continue

        # ② 真下载（pipeline 内部：已有 srt 就沿用，缺才跑 STT）
        print("[%d/%d] 下载中 %s" % (i, len(rows), title[:40]), flush=True)
        tries = 0
        while True:
            tries += 1
            try:
                if item_to > 0:
                    res, _to = _pipeline_to(url, a.no_stt, item_to)
                    if _to:
                        # 单条超时：判失败、跳下一条。**不杀线程、不断管道** ——
                        # 那个后台线程留作 daemon 自然烂尾，主线程立即回到循环
                        # 顶部，下一轮就能响应暂停/取消（这正是本轮要修的）。
                        print("   ⏱ 单条超过 %d 秒未完成，跳过：%s"
                              % (item_to, title[:40]), flush=True)
                        _lb("download.item.timeout",
                            "单条超时 %d 秒未完成，已跳过" % item_to,
                            level="warn", n=i, total=len(rows), vid=vid)
                        res = {"success": False,
                               "error": "单条超时 %d 秒未完成（已跳过进下一条）" % item_to,
                               "error_stage": "timeout"}
                    else:
                        res = res or {}
                else:
                    res = D.pipeline(url, no_stt=a.no_stt) or {}
            except Exception as ex:
                res = {"success": False, "error": "异常: %s" % ex}
            # 有限次重试（最多 2 次总尝试）：只在「一个文件都没落盘」且错误像
            # 瞬时故障时补一次。已经下出 mp4 的半成品不重试 —— 重下整条视频
            # 的代价远大于回头补字幕，那属于面板的「阶段重试」。
            #   ★超时的那一条不许重试（2026-11-04）：timeout 命中 _TRANSIENT 里的
            #     "超时"，会在这里被当成瞬时故障再整条重跑一次 —— 600s 的单条
            #     直接变成 20 分钟，而且后台那个烂尾线程还在继续下，两条同时抢带宽。
            if (not res.get("video_path") and tries < 2
                    and res.get("error_stage") != "timeout"
                    and _transient(res.get("error"))):
                print("   ↻ 疑似瞬时故障，3 秒后重试一次：%s"
                      % (res.get("error") or "")[:60], flush=True)
                _lb("download.retry", "疑似瞬时故障，重试一次", level="warn",
                    n=i, vid=vid, err=(res.get("error") or "")[:200])
                time.sleep(3)
                continue
            break
        if tries > 1:
            item["attempts"] = tries
        item["video"] = res.get("video_path") or ""
        item["srt"] = res.get("subtitle_path") or ""
        item["err"] = res.get("error") or ""
        item["stage"] = res.get("error_stage") or ""
        # 2026-10-20 图文联调 fields：收藏入口同款识别（media_type/图片统计/zip/音频）
        item["media_type"] = res.get("media_type") or ""
        item["image_dir"] = res.get("image_dir") or ""
        item["image_zip"] = res.get("image_zip") or ""
        item["image_total"] = res.get("image_total") or 0
        item["image_ok"] = res.get("image_ok") or 0
        item["audio"] = res.get("audio_path") or ""
        item["aid"] = res.get("aweme_id") or ""
        # 画质回报（2026-10-23）：把「请求的档 / 平台给的实际分辨率」逐条落到结果里，
        # 面板据此显示真值。三者分开记，绝不把 576p 写成 1080p：
        #   quality_target  = 请求档（'max' / '1080' …）
        #   quality_actual  = 平台声明的实际分辨率（'1024x576'），拿不到就是 ''
        #   quality_meets   = 是否达到请求档（只有请求具体档时才有意义）
        item["quality_target"] = res.get("quality_target") or ""
        item["quality_actual"] = res.get("quality_actual") or ""
        item["quality_meets"] = res.get("quality_meets")
        if item["media_type"] == "image" or item["image_zip"]:
            item["state"] = "new" if res.get("success") else (
                "partial" if res.get("partial") else "fail")
            if res.get("success"):
                stat["new"] += 1
            elif res.get("partial"):
                stat["partial"] += 1
                stat["fail"] += 1
            else:
                stat["fail"] += 1
            if res.get("success") or res.get("partial"):
                # 图文也进挂机台账（video 字段留空表示无轮播视频可用）
                led[vid] = {"video": item["video"], "srt": item["srt"],
                            "image_dir": item["image_dir"], "image_zip": item["image_zip"],
                            "audio": item["audio"], "media_type": "image",
                            "image_total": item["image_total"], "image_ok": item["image_ok"],
                            "at": item["at"], "folder": a.folder, "how": "图文"}
            # 图文不走知识库（无 srt 无意义），KBROUTE 只在 有 srt 时才可能被调用
            if item["srt"] and route is not None:
                try:
                    kb = route.sync_result_to_kb(
                        {"video_path": item["video"], "srt_path": item["srt"],
                         "desc": res.get("desc") or title, "url": url, "folder": a.folder})
                    item["kb_note"] = kb.get("note") or ""
                except Exception as ex:
                    item["kb_err"] = str(ex)
            stat["ready"] = stat["new"] + stat["reuse"]
            print("   → %s ｜ 已就绪 %d ｜ 视频 %d ｜ 新下 %d ｜ 复用 %d ｜ 图集 %d ｜ 失败 %d"
                  % (item["state"], stat["ready"], len(didx), stat["new"],
                     stat["reuse"], stat["album"], stat["fail"]), flush=True)
            results.append(item)
            save_json(LEDGER, led)
            _save_result(a, rows, i, stat, results)
            time.sleep(1)
            continue
        if not item["video"]:
            if "图集" in (item["err"] or ""):
                item["state"] = "album"
                stat["album"] += 1
            else:
                item["state"] = "fail"
                stat["fail"] += 1
        elif item["srt"]:
            item["state"] = "new"
            stat["new"] += 1
            # 先落账再干别的：2026-10-22 实测，字幕出完后 Playwright 驱动
            # EPIPE 崩过一次，台账没写 → 磁盘明明有 mp4+srt，账上说没下过。
            # 磁盘是事实，账要跟着磁盘走。
            led[vid] = {"video": item["video"], "srt": item["srt"],
                        "at": item["at"], "folder": a.folder, "how": "new"}
            save_json(LEDGER, led)
            if route is not None:
                try:
                    kb = route.sync_result_to_kb(
                        {"video_path": item["video"], "srt_path": item["srt"],
                         "desc": res.get("desc") or title, "url": url,
                         "folder": a.folder})
                    item["kb_note"] = kb.get("note") or ""
                    if item["kb_note"]:
                        stat["kb"] += 1
                except Exception as ex:
                    item["kb_err"] = str(ex)
            save_json(LEDGER, led)   # 知识库同步完再存一次（冗余但便宜）
        else:
            item["state"] = "partial"
            stat["partial"] += 1
            # ★2026-11-03 修「真下到了却报失败」：--no-stt 时每条都不可能有 srt，
            #   旧逻辑一律 stat["fail"] += 1，于是日志写「成功新下 0 ｜ 失败 15」，
            #   而磁盘上 15 个 mp4 全在（实测 33MB / 30MB 都是真视频）。
            #   判据：mp4 真在 + 本次明确要求不下字幕 ⇒ 这是「已下载、字幕待补」，
            #   算已下载（state 仍如实写 partial），不计失败。
            # ★2026-11-04：判据改成「mp4 到底在不在」。视频下到了，就是这次的一条成果；
            #   字幕属于另一套系统（STT），它挂了不能让下载记成失败 —— 主人原话：
            #   「下载体系和视频转语音体系完全是两套东西」。
            if item["video"]:
                stat["new"] += 1
            else:
                stat["fail"] += 1
            # 2026-10-23 修：partial（有 mp4 无 srt）原先**不落账** —— 于是下次跑
            # skip_vids 里没有它、hits 里又因缺 srt 不复用，被当新条目重下，
            # 同一视频堆出 N 份「标题相同、时间戳后缀不同」的副本。
            # --no-stt 下每条都无 srt，这个洞必然触发，是重复下载的主因。
            if item["video"]:
                led[vid] = {"video": item["video"], "srt": "",
                            "at": item["at"], "folder": a.folder,
                            "how": "partial"}
                save_json(LEDGER, led)
        stat["ready"] = stat["new"] + stat["reuse"]
        print("   → %s ｜ 已就绪 %d ｜ 视频 %d ｜ 新下 %d ｜ 复用 %d ｜ 图集 %d ｜ 失败 %d"
              % (item["state"], stat["ready"], len(didx), stat["new"],
                 stat["reuse"], stat["album"], stat["fail"]), flush=True)
        results.append(item)
        save_json(LEDGER, led)
        _save_result(a, rows, i, stat, results)

        # ── 连续失败熔断（2026-10-24 阶段 A）──────────────────────────
        #  只有「基础设施错误」才计数：单条视频 404 / 私密 / 无权限是这一条
        #  的毛病，连败五条也说明不了整批没戏，不该因此停手。
        #  CDP 超时 / STT 连不上 / 连接被拒 —— 这类连败说明环境坏了，
        #  再跑下去只是拿时间换 0 产出（2026-10-23：345 条 × 8 秒 = 46 分钟）。
        if item.get("state") in ("fail", "partial") and _is_infra(item.get("err")):
            consec_infra += 1
        else:
            consec_infra = 0
        if fail_abort and consec_infra >= fail_abort:
            aborted = ("连续 %d 条基础设施错误（CDP/STT/网络），已熔断中止整批；"
                       "最后一条错误：%s" % (consec_infra,
                                          (item.get("err") or "")[:160]))
            print("[挂机下载] ⛔ " + aborted, flush=True)
            _lb("download.abort", aborted, level="error",
                n=i, total=len(rows), consec=consec_infra)
            item["abort_trigger"] = True
            break

        time.sleep(1)

    mins = (time.time() - t0) / 60.0
    print("[挂机下载] 结束：成功新下 %d ｜ 复用磁盘 %d ｜ 进知识库 %d ｜ "
          "图集 %d ｜ 半成品+失败 %d ｜ 耗时 %.1f 分钟"
          % (stat["new"], stat["reuse"], stat["kb"], stat["album"],
             stat["fail"], mins), flush=True)
    if aborted:
        print("[挂机下载] ⛔ 本批被熔断中止：%s" % aborted, flush=True)
    if ctl:
        print("[挂机下载] %s 用户指令：已处理 %d/%d 条，其余保留待续跑"
              % ("⏸" if ctl == "pause" else "⛔",
                 len(results), len(rows)), flush=True)
    save_json(RESULT, {"started": (results[0]["at"] if results else ""),
                       "finished": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                       "folder": a.folder, "target": len(rows), "done": len(results),
                       "aborted": aborted, "ctl": ctl, "consec_infra": consec_infra,
                       "stat": stat, "items": results})
    _ok = stat["new"] + stat["reuse"]
    _lb("download.end",
        ("⛔ 熔断中止 ｜ " if aborted else
         ("⏸ 用户暂停 ｜ " if ctl == "pause" else
          ("⛔ 用户取消 ｜ " if ctl == "cancel" else ""))) +
        "结束：新下 %d ｜ 复用 %d ｜ 失败 %d ｜ 耗时 %.1f 分钟"
        % (stat["new"], stat["reuse"], stat["fail"], mins),
        level=("error" if aborted else
               ("warn" if (ctl or not _ok) else "info")),
        new=stat["new"], reuse=stat["reuse"], fail=stat["fail"],
        kb=stat["kb"], album=stat["album"], total=len(rows),
        mins=round(mins, 1), 零产出=(_ok == 0), aborted=bool(aborted),
        ctl=ctl)
    return 1 if (stat["fail"] or aborted) else 0


if __name__ == "__main__":
    sys.exit(main())
