# -*- coding: utf-8 -*-
"""
抖音下载驱动 —— 面板与 douyin_cli_pipeline 之间的薄壳。

为什么要有这一层：douyin_cli_pipeline.py 是一次一条的命令行工具，
而面板要的是「一批链接、逐条跑、逐条回报」。这个脚本只做循环与回报，
**不重写下载逻辑** —— 直接 import 它的 pipeline()。

用法:
  python 抖音下载驱动.py <清单.json>        # {"urls": ["<分享口令>", ...]}
  python 抖音下载驱动.py --srt-only <目录>  # 给该目录里没有 srt 的 mp4 补字幕
"""
import os
import sys
import json
import time

sys.path.insert(0, r"D:\SimonApp\douyin-downloader")

import douyin_cli_pipeline as D  # noqa: E402


def run_one(text, idx, n):
    print("[%d/%d] %s" % (idx, n, text[:70]), flush=True)
    t0 = time.time()
    # B 站/通用链接分流（2026-10-18 主人要求 B 站也进这条链）：
    # 不走抖音 pipeline，直接 yt-dlp。字幕交给同一条 STT（9977）转写。
    low = (text or "").lower()
    if "bilibili.com" in low or "b23.tv" in low:
        return run_bili(text, idx, n)
    try:
        # ★2026-11-13 主人指令「ego 浏览器抖音一直保持登录态，直接用它的 AI 空间」：
        #   老链 D.pipeline() 的详情走 douyin_pw_api，它**绑死 Tabbit 9222**，
        #   实测 9222 已不在（PID=0）→「API+浏览器均失败，可能需要重新登录」。
        #   而 ego AI 空间（TaskSpace）此刻正带着真登录态给收藏夹同步读 27 夹清单。
        #   所以抖音链接先走已验证的 ego 全链（取直链→下载→STT），失败才退回老 pipeline，
        #   不再让「浏览器」那半边去连一个早就关掉的端口。
        r = None
        _via = ""
        try:
            import importlib.util as _iu
            import builtins as _bi
            _orig_print = _bi.print          # ★挂机下载 import 时会 monkey-patch
                                            #   builtins.print（给每行加时间戳），
                                            #   会把本驱动的 "RESULT {...}" 行也改掉，
                                            #   面板按 startswith("  RESULT") 解析就收不到，
                                            #   于是报「下载器结束但没回报这条的结果」。
                                            #   这里立刻还原，保持回报行原样。
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "抖音挂机下载.py")
            _sp = _iu.spec_from_file_location("_ego_full_chain", _p)
            _G = _iu.module_from_spec(_sp)
            _sp.loader.exec_module(_G)
            _bi.print = _orig_print
            # ★2026-11-13：raw 常是整段分享口令（388 字，含乱码前缀 + 标题 +
            #   话题 + 一条短链）。_try_ego_path 内的 extract_aweme_id_from_url
            #   只认干净 URL，直接喂整段会「提不出 aweme_id」→ 放弃 ego →
            #   退回绑死 9222 的老 pipeline。这里先把链接抠出来。
            import re as _re
            _clean = text
            _m = _re.search(r"https?://v\.douyin\.com/[A-Za-z0-9_\-]+/?", text)
            if not _m:
                _m = _re.search(r"https?://www\.douyin\.com/(?:video|note)/\d+", text)
            if _m:
                _clean = _m.group(0)
            _eg = _G._try_ego_path(_clean, no_stt=True)
            if isinstance(_eg, dict) and _eg.get("success"):
                r = _eg
                _via = "ego AI 空间"
        except Exception as _e:
            print("  [ego] 前置通道不可用（%s），退回老管线" % str(_e)[:90], flush=True)
        if r is None:
            r = D.pipeline(text)
        if _via:
            print("  [通道] %s（复用 ego 登录态）" % _via, flush=True)
    except Exception as ex:
        print("  [异常] %s" % ex, flush=True)
        return False
    ok = bool(r.get("success"))
    el = round(time.time() - t0, 1)
    print("  success: %s  用时 %ss" % (str(ok).lower(), el), flush=True)
    if r.get("video_path"):
        print("  视频: %s" % r["video_path"], flush=True)
    if r.get("subtitle_path"):
        print("  字幕: %s" % r["subtitle_path"], flush=True)
    if r.get("error"):
        print("  错误: %s" % r["error"], flush=True)

    # 字幕一落地就同步进知识库（Obsidian 笔记 + 向量）。
    # 放在这里而不是面板里，是因为「下载 → 转字幕 → 进知识库」是一条链，
    # 中间断在哪一步都能靠重跑补齐。
    kb = {}
    try:
        if r.get("subtitle_path"):
            kb = sync_one_to_kb(r)
            if kb.get("note"):
                print("  知识库: %s" % kb["note"], flush=True)
    except Exception as ex:
        print("  [知识库] 同步失败（不影响下载）: %s" % ex, flush=True)

    # 回报给面板：面板按这一行把队列状态改成 done
    # key 一并回报 —— 面板按 link_key 去重，不按整行文本
    print("  RESULT " + json.dumps({
        "ok": ok,
        "url": text,
        "key": KBROUTE.link_key(text) if KBROUTE else "",
        "video": r.get("video_path"),
        "srt": r.get("subtitle_path"),
        "desc": r.get("desc") or "",
        "no_speech": bool(r.get("no_speech")),
        "sub_src": r.get("subtitle_source") or "",
        "error": r.get("error"),
        "kb_note": kb.get("note") or "",
        "kb_indexed": bool(kb.get("indexed")),
        # 2026-10-20 图文联调字段：媒体类型/图文产物/统计 -> 面板展示与归档用
        "media_type": r.get("media_type") or "video",
        "image_dir": r.get("image_dir") or "",
        "image_zip": r.get("image_zip") or "",
        "image_total": r.get("image_total") or 0,
        "image_ok": r.get("image_ok") or 0,
        "audio_path": r.get("audio_path") or "",
        "note": r.get("note") or "",
        "audio_srt_err": r.get("audio_srt_err") or "",
        "aweme_id": r.get("aweme_id") or "",
    }, ensure_ascii=False), flush=True)
    return ok


def run_bili(text, idx, n):
    """B 站/通用链接：yt-dlp 下载 → 交同一条 STT 转字幕 → 回 RESULT。"""
    t0 = time.time()
    print("  [B站] 走 yt-dlp 引擎", flush=True)
    try:
        # 标题从链接里抠不出来时，yt-dlp 用 --write-info-json 太重；
        # 直接让 yt-dlp 自己命名（取视频标题），日期前缀加当天。
        date_str = time.strftime("%Y-%m-%d")
        # 描述先占位，下载后从文件名反取
        # 2026-10-18 学 bili-creator-to-knowledge「字幕优先、音频兜底」：
        # 先让 yt-dlp 顺手抓平台 CC 字幕（B站 AI 字幕 lang=zh 系）。
        # ⚠️ 实测（10-18）：B站字幕接口要求登录 cookie，未登录只有 danmaku ——
        # 抓到了就用（零成本、带时间轴），抓不到照旧走 STT，绝不因为等字幕把链卡死。
        vp = D.ytdlp_download(text, "bilibili_" + str(idx), date_str,
                              r"F:\视频下载\B站", include_date=True,
                              extra_args=['-o',
                                          os.path.join(r"F:\视频下载\B站",
                                                       "%(title).80s [%(id)s].%(ext)s"),
                                          '--write-subs', '--write-auto-subs',
                                          '--sub-langs', 'zh.*,ai-zh,zh-Hans',
                                          '--convert-subs', 'srt'])
    except Exception as ex:
        print("  [异常] %s" % ex, flush=True)
        print("  RESULT " + json.dumps({"ok": False, "url": text, "error": str(ex)},
                                       ensure_ascii=False), flush=True)
        return False
    if not vp:
        el = round(time.time() - t0, 1)
        print("  失败: yt-dlp 下载未产出文件  用时 %ss" % el, flush=True)
        print("  RESULT " + json.dumps(
            {"ok": False, "url": text, "error": "yt-dlp 下载失败", "desc": ""},
            ensure_ascii=False), flush=True)
        return False
    print("  视频: %s" % vp, flush=True)
    desc = os.path.splitext(os.path.basename(vp))[0]
    # 字幕三级来源（2026-10-18）：① 平台 CC/AI 字幕（上面 --write-subs 的产物）
    #                      ② 磁盘已有的同名字幕  ③ 本地 STT 转写
    srt_path, no_speech, err, sub_src = None, False, None, ""
    _stem = os.path.splitext(vp)[0]
    # yt-dlp 的字幕带语言后缀（标题 [id].zh-Hans.srt），先精确同名、再扫同前缀
    _side = _stem + ".srt"
    if not (os.path.exists(_side) and os.path.getsize(_side) > 40):
        _side = ""
        try:
            _d = os.path.dirname(vp)
            for _f in os.listdir(_d):
                if (_f.startswith(os.path.basename(_stem)) and _f.endswith(".srt")
                        and os.path.getsize(os.path.join(_d, _f)) > 40):
                    _side = os.path.join(_d, _f)
                    break
        except Exception:
            pass
    if _side:
        srt_path, sub_src = _side, "platform"
        print("  字幕: %s（平台自带，跳过 STT）" % _side, flush=True)
    else:
        _existing = None
        try:
            _existing = D.find_existing_subtitle(vp)
        except Exception:
            pass
        if _existing:
            srt_path, sub_src = _existing, "reuse"
            print("  字幕: %s（磁盘已有，沿用）" % _existing, flush=True)
    if not srt_path:
        try:
            if D.check_stt_available():
                st = D.stt_transcribe_file(vp)
                if st.get("code") == 0 and st.get("data"):
                    srt_path = D.save_subtitle(str(st["data"]), vp, D.STT_DEFAULT_FORMAT)
                    sub_src = "stt"
                    print("  字幕: %s" % srt_path, flush=True)
                elif '空内容' in str(st.get('msg') or ''):
                    no_speech = True
                    print("  无语音视频（BGM类），无字幕产出", flush=True)
                else:
                    err = "STT失败: %s" % st.get('msg')
            else:
                err = "STT服务不可用，视频已下载但未转写"
        except Exception as ex:
            err = str(ex)

    kb = {}
    try:
        if srt_path:
            kb = sync_one_to_kb({"video_path": vp, "subtitle_path": srt_path,
                                 "desc": desc, "url": text})
            if kb.get("note"):
                print("  知识库: %s" % kb["note"], flush=True)
    except Exception as ex:
        print("  [知识库] 同步失败（不影响下载）: %s" % ex, flush=True)

    el = round(time.time() - t0, 1)
    print("  success: true  用时 %ss" % el, flush=True)
    print("  RESULT " + json.dumps({
        "ok": True, "url": text,
        "key": ("bili:" + text[-40:]) if not KBROUTE else KBROUTE.link_key(text),
        "video": vp, "srt": srt_path, "desc": desc,
        "subtitle_path": srt_path, "video_path": vp,
        "no_speech": no_speech, "error": err, "sub_src": sub_src,
        "kb_note": kb.get("note") or "", "kb_indexed": bool(kb.get("indexed")),
    }, ensure_ascii=False), flush=True)
    return True


# 知识库模块（按需加载，缺了也不让下载挂掉）
KBROUTE = None
try:
    import importlib.util as _iu
    _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "抖音面板路由.py")
    _spec = _iu.spec_from_file_location("_kbroute_drv", _p)
    KBROUTE = _iu.module_from_spec(_spec)
    _spec.loader.exec_module(KBROUTE)
except Exception as _e:
    print("[警告] 知识库路由模块没加载上: %s" % _e, flush=True)

# 分享链接快速通道（2026-10-20）：--no-kb = 只下视频+出字幕，绝不灌 Obsidian/向量库。
NO_KB = False


def sync_one_to_kb(r):
    """把一条下载结果同步进 Obsidian + 向量库。"""
    if NO_KB:
        return {}
    if KBROUTE is None:
        return {}
    return KBROUTE.sync_result_to_kb(r)


def rescan_ledger(why=""):
    """字幕写完就地校正台账（磁盘 → 数据库），别等别人来点。

    2026-10-22 实测：15:50 磁盘上已经有那条 srt，而台账 updated_at 停在
    15:22（subtitle_status=0）—— 面板/收藏列表里它一直挂「待转写」，
    差的是「谁把磁盘结果写回账本」这一步：补字幕这条链原本根本不写账。
    轻量、幂等、只按磁盘证据向上/向下校正，与面板的「同步电脑里的资源」同一实现。
    """
    try:
        import importlib.util as _iu
        _p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "流水线台账.py")
        _s = _iu.spec_from_file_location("_ledger_drv", _p)
        _m = _iu.module_from_spec(_s)
        _s.loader.exec_module(_m)
        r = _m.rescan()
        print("[台账] 已按磁盘校正%s：%s" % (
            ("（%s）" % why) if why else "",
            json.dumps(r.get("fixed") or {}, ensure_ascii=False)), flush=True)
        return r
    except Exception as ex:
        print("[警告] 台账校正失败（已出的字幕不受影响）: %s" % ex, flush=True)
        return None


# ── 统一事件日志 + 单条转写（2026-10-22）───────────────────────────────
# 实测缺口：events-20261022.jsonl 里 download.* 有 157 条，srt.* 一条都没有。
# 字幕这两条链一个事件都没埋 —— 「字幕为什么没出」只能翻子进程 stdout，
# 面板一关就没了。这里补齐，字段与 抖音挂机下载.py 的 _lb 完全一致（同一份文件）。
HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(os.path.dirname(HERE), "taobao-picker", "日志")

# 像瞬时故障的错误：STT 刚起/重启的几十秒空窗、管道被掐、连接被拒。
# 只有这类才值得补一次；文件坏了、格式不支持重试也是白跑。
_TRANSIENT = ("积极拒绝", "10061", "10053", "refused", "connection", "timeout",
              "超时", "重置", "reset", "epipe", "不可用")


def _ev(kind, msg, level="info", **f):
    try:
        import datetime as _dt
        d = _dt.datetime.now()
        rec = {"ts": d.strftime("%Y-%m-%dT%H:%M:%S.") + "%03d" % (d.microsecond // 1000),
               "kind": kind, "level": level, "msg": msg, "f": f}
        os.makedirs(LOG_DIR, exist_ok=True)
        p = os.path.join(LOG_DIR, "events-%s.jsonl" % d.strftime("%Y%m%d"))
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _is_transient(msg):
    s = str(msg or "").lower()
    return any(k in s for k in _TRANSIENT)


def _size(p):
    try:
        return os.path.getsize(p)
    except Exception:
        return 0


def transcribe(fp, tries=2):
    """单条转写，**永不抛异常**。返回 {ok, data, no_speech, err, attempts}。

    为什么自己包一层：这两条循环原来直接调 D.stt_transcribe_file，一次抛异常
    （2026-10-22 实测：第 2 条 STT 连接被重置）就带走整批 —— 第 3 条再没跑过，
    也没有 RESULT 行，面板里它们永远停在「进行中」。
    重试只给连接类错误一次；其他错误立刻返回，不把坏文件反复灌进 STT。
    """
    err, attempts = "", 0
    while attempts < tries:
        attempts += 1
        try:
            r = D.stt_transcribe_file(fp) or {}
            if r.get("code") == 0 and r.get("data"):
                return {"ok": True, "data": r["data"], "attempts": attempts}
            msg = str(r.get("msg") or "")
            if "空内容" in msg:
                return {"ok": False, "no_speech": True, "err": msg,
                        "attempts": attempts}
            err = msg or "STT 返回空"
        except Exception as ex:
            err = "%s: %s" % (type(ex).__name__, ex)
        if attempts < tries and _is_transient(err):
            _ev("srt.retry", "转写失败，3 秒后重试一次", level="warn",
                v=os.path.basename(fp), err=err, n=attempts)
            time.sleep(3)
            continue
        break
    return {"ok": False, "err": err, "attempts": attempts}


def _emit_srt(fp, tr, sp, dt, total, n):
    """把一条转写结果回报给面板 + 写事件。面板只认 RESULT 行。"""
    if tr.get("ok"):
        print("  RESULT " + json.dumps(
            {"ok": True, "video": fp, "srt": sp}, ensure_ascii=False), flush=True)
        _ev("srt.item.end", "出字幕", v=fp, state="ok", n=n, total=total,
            srt=sp, dur=dt, attempts=tr.get("attempts"))
        return "ok"
    if tr.get("no_speech"):
        print("  RESULT " + json.dumps(
            {"ok": True, "video": fp, "srt": None, "no_speech": True},
            ensure_ascii=False), flush=True)
        _ev("srt.item.end", "无语音，跳过", v=fp, state="silent", n=n, total=total,
            dur=dt, attempts=tr.get("attempts"))
        return "silent"
    print("  RESULT " + json.dumps(
        {"ok": False, "video": fp, "error": tr.get("err")},
        ensure_ascii=False), flush=True)
    _ev("srt.item.end", "失败", level="warn", v=fp, state="fail", n=n, total=total,
        err=tr.get("err"), dur=dt, attempts=tr.get("attempts"))
    return "fail"


def main():
    # ── 分享链接快速通道（2026-10-20）──
    # --no-kb：只下视频+出字幕，跳过 sync_one_to_kb（不进 Obsidian/向量库）；
    # 同时设 DOUYIN_LEDGER_DB，让 pipeline() 先查台账 —— 台账里已有这份 mp4
    # 就零下载零转写直接复用（不重复下载已有有效 MP4）。
    global NO_KB
    if "--no-kb" in sys.argv:
        sys.argv.remove("--no-kb")
        NO_KB = True
        os.environ["DOUYIN_LEDGER_DB"] = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "数据", "knowledge_pipeline.db")

    # ── 面板勾选后只补这几条（2026-10-19）──
    # 为什么要有这个分支：以前「补字幕」永远扫整个产物目录 ——
    # 主人勾了 4 条，实际跑的是 400 条，与「只作用于所选」冲突。
    # 清单由面板写（{"videos": [mp4 绝对路径, ...]}），逐条按阶段条件跳过。
    if len(sys.argv) >= 3 and sys.argv[1] == "--srt-list":
        try:
            with open(sys.argv[2], "r", encoding="utf-8") as f:
                spec = json.load(f)
        except Exception as ex:
            print("清单读取失败: %s" % ex, flush=True)
            return 2
        files = [str(p) for p in (spec.get("videos") or []) if p]
        todo, skip_have, skip_dup, gone = [], [], [], 0
        for fp in files:
            if not os.path.exists(fp):
                gone += 1
                continue
            if D.find_existing_subtitle(fp):
                skip_have.append(fp)
                continue
            if D.content_duplicate_video(fp):
                skip_dup.append(fp)
                continue
            todo.append(fp)
        print("选中 %d 个 ｜ 文件不在 %d ｜ 已有字幕跳过 %d ｜ 重复副本跳过 %d ｜ 待转 %d" % (
            len(files), gone, len(skip_have), len(skip_dup), len(todo)), flush=True)
        if not todo:
            print("无需补字幕", flush=True)
            rescan_ledger("无需补字幕")
            return 0
        if not D.check_stt_available():
            print("[错误] STT 服务(9977)没在跑，先启动它", flush=True)
            return 3
        done = 0
        for i, fp in enumerate(todo, 1):
            print("[%d/%d] %s" % (i, len(todo), os.path.basename(fp)[:70]), flush=True)
            _ev("srt.item", "%d/%d %s" % (i, len(todo), os.path.basename(fp)[:60]),
                n=i, total=len(todo), v=fp)
            t_item = time.time()
            tr = transcribe(fp)          # 自己兜住异常 + 连接类错误重试一次
            sp = None
            if tr.get("ok"):
                try:
                    sp = D.save_subtitle(tr["data"], fp)
                except Exception as ex:
                    tr = {"ok": False, "err": "写字幕失败: %s" % ex,
                          "attempts": tr.get("attempts")}
            # 无语音视频（BGM / 纯内嵌字幕）转写必然为空 —— 那不是失败；
            # 但文件小到不像有音轨的仍按失败记（沿用原判据，不放宽）。
            if tr.get("no_speech") and _size(fp) <= 100000:
                tr = {"ok": False, "err": tr.get("err") or "空内容",
                      "attempts": tr.get("attempts")}
            if tr.get("ok"):
                print("  字幕: %s" % sp, flush=True)
            elif tr.get("no_speech"):
                print("  无语音（BGM/纯字幕视频），没有字幕可生成", flush=True)
            else:
                # 单条失败绝不带走整批：2026-10-22 实测第 2 条抛异常后，
                # 第 3 条再没被尝试过，也没有 RESULT 行。
                print("  失败: %s" % tr.get("err"), flush=True)
            if _emit_srt(fp, tr, sp, round(time.time() - t_item, 1),
                         len(todo), i) in ("ok", "silent"):
                done += 1
        print("补字幕完成: 成功 %d / 共 %d（跳过 %d）" % (
            done, len(todo), gone + len(skip_have) + len(skip_dup)), flush=True)
        rescan_ledger("补字幕完成")
        return 0

    if len(sys.argv) >= 3 and sys.argv[1] == "--srt-only":
        folder = sys.argv[2]
        if not os.path.isdir(folder):
            print("目录不存在: %s" % folder, flush=True)
            return 2
        mp4s = [f for f in os.listdir(folder) if f.lower().endswith(".mp4")]
        allf = sorted(mp4s)
        todo, skip_dup, skip_have = [], [], []
        # 同一视频的两级跳过（2026-10-05 主人报「为什么还要再补一遍」）：
        #   ① 已经能找到字幕（同名，或同目录里内容相同的副本字幕）→ 跳过
        #   ② 这个文件是重复下载的副本，而干净版也在 → 交给干净版去转，本次跳过
        for f in allf:
            fp = os.path.join(folder, f)
            if D.find_existing_subtitle(fp):
                skip_have.append(f)
                continue
            if D.content_duplicate_video(fp):
                skip_dup.append(f)
                continue
            todo.append(f)
        print("视频 %d 个 ｜ 已有字幕跳过 %d ｜ 重复副本跳过 %d ｜ 待转 %d" % (
            len(mp4s), len(skip_have), len(skip_dup), len(todo)), flush=True)
        if skip_have:
            print("  [已有字幕] %s" % ("; ".join(x[:40] for x in skip_have[:6])), flush=True)
        if skip_dup:
            print("  [重复副本] %s" % ("; ".join(x[:40] for x in skip_dup[:6])), flush=True)
        if not todo:
            print("无需补字幕", flush=True)
            rescan_ledger("无需补字幕")
            return 0
        if not D.check_stt_available():
            print("[错误] STT 服务(9977)没在跑，先启动它", flush=True)
            return 3
        done, skip_silent = 0, 0
        for i, f in enumerate(todo, 1):
            fp = os.path.join(folder, f)
            print("[%d/%d] %s" % (i, len(todo), f[:70]), flush=True)
            _ev("srt.item", "%d/%d %s" % (i, len(todo), f[:60]),
                n=i, total=len(todo), v=fp)
            t_item = time.time()
            tr = transcribe(fp)          # 同 --srt-list：单条异常不带走整批
            sp = None
            if tr.get("ok"):
                try:
                    sp = D.save_subtitle(tr["data"], fp)
                except Exception as ex:
                    tr = {"ok": False, "err": "写字幕失败: %s" % ex,
                          "attempts": tr.get("attempts")}
                else:
                    print("  字幕: %s" % sp, flush=True)
            if tr.get("ok"):
                done += 1
            elif tr.get("no_speech"):
                # 无语音视频（BGM/纯字幕类）转出来本来就是空的 —— 不是失败（2026-10-18）
                skip_silent += 1
                print("  无语音（BGM类），跳过", flush=True)
            else:
                print("  失败: %s" % tr.get("err"), flush=True)
            _emit_srt(fp, tr, sp, round(time.time() - t_item, 1), len(todo), i)
        print("补字幕完成: 出字幕 %d / 无语音跳过 %d / 真失败 %d / 共 %d（已有字幕等跳过 %d）" % (
            done, skip_silent, len(todo) - done - skip_silent, len(todo),
            len(skip_have) + len(skip_dup)), flush=True)
        rescan_ledger("补字幕完成")
        return 0

    if len(sys.argv) < 2:
        print("用法: 抖音下载驱动.py <清单.json> | --srt-only <目录>", flush=True)
        return 2

    with open(sys.argv[1], "r", encoding="utf-8") as f:
        spec = json.load(f)
    urls = spec.get("urls", [])
    print("待下载 %d 条" % len(urls), flush=True)
    if not D.check_stt_available():
        print("[警告] STT 服务(9977)没在跑 —— 视频会照下，字幕不会出", flush=True)
    ok_n = 0
    for i, u in enumerate(urls, 1):
        t_item = time.time()
        try:
            ok1 = run_one(u, i, len(urls))
        except Exception as ex:
            # 单条异常不许打断整批（与补字幕链同一判据）
            ok1 = False
            err = "%s: %s" % (type(ex).__name__, ex)
            print("  [异常] 本条中断，继续下一条: %s" % err, flush=True)
            print("  RESULT " + json.dumps(
                {"ok": False, "url": u, "error": err}, ensure_ascii=False),
                flush=True)
            _ev("dl.item.end", "异常", level="warn", url=u, n=i,
                total=len(urls), err=err, dur=round(time.time() - t_item, 1))
        if ok1:
            ok_n += 1
        time.sleep(2)
    print("全部完成: 成功 %d / 共 %d" % (ok_n, len(urls)), flush=True)
    _ev("dl.end", "全部完成: 成功 %d / 共 %d" % (ok_n, len(urls)),
        level=("info" if ok_n else "warn"), ok=ok_n, total=len(urls))
    return 0


if __name__ == "__main__":
    sys.exit(main())
