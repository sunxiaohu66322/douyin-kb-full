# -*- coding: utf-8 -*-
"""阶段五执行器：认领任务 → 分派到 STT / VLM / 知识入库 → 按结果写状态。

安全默认：不加 --real 时只做 dry（只读 next_queued，不改变任何任务状态）。
加 --real 才真跑模型。

用法：
  python 阶段五_执行器.py                 # dry：看下一个该跑什么
  python 阶段五_执行器.py --real --max 1  # 真跑 1 条
  python 阶段五_执行器.py --real --max 3 --only stt

状态约定（与 阶段五_衔接.py 一致）：
  0 待办 / 1 处理中 / 2 完成 / 3 不适用（无语音/图文，不再重试）/ 4 失败
"""
import os
import sys
import json
import time
import sqlite3
import argparse
import importlib
import importlib.util
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "数据", "knowledge_pipeline.db")
STAGE_COL = {"stt": "subtitle_status",
             "vlm": "vlm_status",
             "knowledge": "knowledge_status"}
STAGE_PATH_COL = {"stt": "subtitle_path",
                  "vlm": "vlm_path",
                  "knowledge": "knowledge_path"}


def _load(name, fname):
    try:
        sp = importlib.util.spec_from_file_location(name, os.path.join(HERE, fname))
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        return m
    except Exception:
        return None


def _db(ro=True):
    if ro:
        return sqlite3.connect("file:" + DB_PATH.replace("\\", "/") + "?mode=ro", uri=True)
    return sqlite3.connect(DB_PATH, timeout=20)


def _set_status(aweme_id, stage, value, path=None, err=None):
    """更新作品在某阶段的状态（只认 0/1/2/3/4）。"""
    col = STAGE_COL[stage]
    pcol = STAGE_PATH_COL[stage]
    sets, vals = ["%s=?" % col], [int(value)]
    if path:
        sets.append("%s=?" % pcol)
        vals.append(path)
    if err is not None:
        sets.append("note=?")
        vals.append(str(err)[:200])
    sets.append("updated_at=?")
    vals.append(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    vals.append(aweme_id)
    c = _db(False)
    try:
        n = c.execute("UPDATE videos SET %s WHERE aweme_id=?" % ",".join(sets),
                      vals).rowcount
        c.commit()
        return n
    finally:
        c.close()


def _classify_error(msg):
    """把异常分成 无语音 / 环境阻塞 / 普通失败。

    ★无语音（3）不重试；环境阻塞（blocked）不改作品状态，只让任务标 blocked；
      普通失败（4）可重试但有次数上限。
    """
    s = str(msg or "")
    low = s.lower()
    no_speech_keys = ("无语音", "没有语音", "语音不足", "silence",
                      "no speech", "empty audio", "音频过短", "时长为 0",
                      # ★源码级确认：单独处理.stt_srt 在音轨全静音时抛的原文
                      "静音", "纯静音", "max_volume", "没有能用的声音")
    infra_keys = ("9977", "stt 服务", "connection refused", "拒绝",
                  "timed out", "timeout", "cuda", "out of memory",
                  "8081", "视觉后端", "模型未就绪")
    for k in no_speech_keys:
        if k in low or k in s:
            return "no_speech"
    for k in infra_keys:
        if k in low or k in s:
            return "blocked"
    return "failed"


def _do_stt(aweme_id, detail):
    S = _load("dandu", "单独处理.py")
    if not S:
        return "failed", "单独处理.py 加载失败"
    src = detail.get("src") or ""
    if not src or not os.path.exists(src):
        return "failed", "源视频不存在：%s" % src
    try:
        # ★源码级确认（单独处理.py:361-440）：stt_srt 返回的是【SRT 文本】，
        #   不是文件路径 —— 服务结果在 /progressbar 的 result 字段里，磁盘上没文件。
        #   全静音时抛 RuntimeError（含"纯静音"/max_volume），由 _classify_error 归类。
        srt_text = S.stt_srt(src)
    except Exception as ex:
        return _classify_error(ex), str(ex)[:300]
    if not srt_text or "-->" not in str(srt_text):
        return "no_speech", "返回内容不是有效 SRT（可能无语音）"
    srt_path = os.path.splitext(src)[0] + ".srt"
    try:
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write(str(srt_text))
    except Exception as ex:
        return "failed", "字幕写盘失败：%s" % ex
    if not os.path.exists(srt_path) or os.path.getsize(srt_path) < 20:
        return "failed", "字幕文件写入后异常（不存在或过小）"

    # ── 阶段 1.5：写盘后交给「免做判据」单点判定（唯一真值来源）
    #    ★不能只凭"转写成功"就标 2 —— 转写出一堆空白/极少内容也是"成功"的，
    #      那种视频进 VLM 只会白跑一遍，而且会无限重试。
    #    判据：classify() 的 C 分支 —— 转写字数 < MIN_CHARS(20) 才算确实无语音。
    M = _load("mianzuo", "免做判据.py")
    if M:
        try:
            verdict = M.classify(mp4=src, srt=srt_path,
                                 title=detail.get("title") or "")
            kind_v = verdict.get("kind") or ""
            if kind_v in ("no_speech", "image_text"):
                M.save_mark(aweme_id, kind_v, verdict.get("why") or "")
                _set_status(aweme_id, "stt", 3, path=srt_path,
                            err=verdict.get("why"))
                return "no_speech", "%s｜%s" % (srt_path, verdict.get("why") or "")
        except Exception:
            pass                      # 判据失败不阻断，按正常成功处理

    _set_status(aweme_id, "stt", 2, path=srt_path)
    return "ok", srt_path


def _do_vlm(aweme_id, detail):
    S = _load("dandu", "单独处理.py")
    if not S:
        return "failed", "单独处理.py 加载失败"
    src = detail.get("src") or ""
    if not src or not os.path.exists(src):
        return "failed", "字幕文件不存在：%s" % src
    video = ""
    c = _db(True)
    try:
        r = c.execute("select video_path from videos where aweme_id=?",
                      (aweme_id,)).fetchone()
        video = (r[0] if r else "") or ""
    finally:
        c.close()
    if not video or not os.path.exists(video):
        return "failed", "视频不存在，无法抽帧"
    try:
        txt, nf = S.vlm_text(video)
    except Exception as ex:
        kind = _classify_error(ex)
        return kind, str(ex)[:300]
    if not txt:
        return "failed", "视觉模型返回空"
    _set_status(aweme_id, "vlm", 2)
    return "ok", "%d 帧" % (nf or 0)


def _do_knowledge(aweme_id, detail):
    """知识入库 = 调 sync_result_to_kb 生成 Obsidian 笔记 + 灌向量库。

    ★2026-10-25 修正：原来调 流水线台账.rescan()（全量重扫 5460 条），
      粒度完全不对 —— 16 条待入库会让全库被扫 16 次。
      真正的入库入口是 抖音面板路由.py:1363 的 sync_result_to_kb(r)，
      参数 {"video_path","srt_path","desc","url","folder"}，返回 {"note": 笔记路径}。
    """
    route = _load("dyroute", "抖音面板路由.py")
    if not route or not hasattr(route, "sync_result_to_kb"):
        return "failed", "抖音面板路由.py 里没有 sync_result_to_kb"

    c = _db(True)
    try:
        c.row_factory = sqlite3.Row
        r = c.execute("select video_path,subtitle_path,title,folder_name "
                      "from videos where aweme_id=?", (aweme_id,)).fetchone()
    finally:
        c.close()
    if not r:
        return "failed", "库里没有这条：%s" % aweme_id

    srt = r["subtitle_path"] or ""
    if not srt or not os.path.exists(srt):
        return "failed", "字幕不存在，无法入库：%s" % srt

    try:
        kb = route.sync_result_to_kb({
            "video_path": r["video_path"] or "",
            # ★2026-10-25 修正：sync_result_to_kb 读的是 subtitle_path（抖音面板路由.py:1388），
            #   我原来只传了 srt_path → 它拿到空 → 字幕正文丢失 → 内容指纹退化成
            #   md5(视频路径)，同内容副本就认不出来了。两个键都传，兼容两种读法。
            "subtitle_path": srt,
            "srt_path": srt,
            # ★原始作品 ID：函数里会写进 rec["src_aweme_id"]，入库后可反查
            "aweme_id": aweme_id,
            "desc": r["title"] or "",
            "url": "https://www.douyin.com/video/%s" % aweme_id,
            "folder": r["folder_name"] or "ai",
        })
    except Exception as ex:
        return _classify_error(ex), str(ex)[:300]

    note = ""
    if isinstance(kb, dict):
        note = kb.get("note") or ""
    if not note:
        return "failed", "sync_result_to_kb 没返回笔记路径：%s" % str(kb)[:200]
    _set_status(aweme_id, "knowledge", 2, path=note)
    return "ok", note


HANDLER = {"stt": _do_stt, "vlm": _do_vlm, "knowledge": _do_knowledge}

# 各阶段依赖的服务（不通就不认领，避免把任务无谓地打成 blocked/failed）
_STAGE_SVC = {
    "stt": [("STT", "http://127.0.0.1:9977/")],
    "vlm": [("VLM-llamacpp", "http://127.0.0.1:8081/v1/models"),
            ("VLM-ollama", "http://127.0.0.1:11434/api/tags")],   # 任一可用即可
    "knowledge": [],                                              # 无外部依赖
}

_SVC_CACHE = {}          # url -> (ok, ts)


def _probe(url, timeout=3, ttl=30):
    """轻量健康探测，结果缓存 ttl 秒（loop 模式下避免每轮都打）。"""
    import time as _t
    import urllib.request as _u
    now = _t.time()
    hp = _SVC_CACHE.get(url)
    if hp and now - hp[1] < ttl:
        return hp[0]
    ok = False
    try:
        with _u.urlopen(url, timeout=timeout) as r:
            ok = 200 <= getattr(r, "status", 200) < 500
    except Exception:
        ok = False
    _SVC_CACHE[url] = (ok, now)
    return ok


def _svc_ok(kind):
    """该阶段依赖的服务是否可用。无依赖的阶段恒 True。"""
    svcs = _STAGE_SVC.get(kind) or []
    if not svcs:
        return True
    return any(_probe(u) for _n, u in svcs)


def available_kinds(only=None):
    """当前环境真正可执行的 kind 列表。

    ★这是「环境故障不该污染数据」的进一步落实：
      9977 不通报不了 stt，就不该去 claim stt 任务 ——
      否则每条都会被标成 blocked，队列里堆一堆假阻塞。
    ★同时天然排除 classify / download 等不在 HANDLER 里的任务
      （那 75 条 classify 是"待人工确认归属"，不是自动能跑的东西）。
    """
    cand = [k for k in HANDLER if (not only or k in only)]
    return [k for k in cand if _svc_ok(k)]


def run_once(real=False, only=None):
    T = _load("task_ledger", "任务台账.py")
    if not T:
        return {"ok": False, "error": "任务台账.py 加载失败"}

    # ★先算「当前环境真正能跑哪几类」。依赖服务不通的 kind 不认领，
    #   避免把任务白白标成 blocked（环境故障不该污染任务队列）。
    _kinds = available_kinds(only)
    if not _kinds:
        _want = only or list(HANDLER)
        return {"ok": True, "claimed": None,
                "reason": "依赖服务全部不可用，暂不认领任务",
                "unavailable": {k: (not _svc_ok(k)) for k in _want},
                "available": []}

    # dry：只读下一个该跑的，不改任何状态
    if not real:
        t = T.next_queued(now_running=0, max_running=1, kinds=_kinds)
        if not t:
            return {"ok": True, "dry": True, "next": None, "available": _kinds}
        actionable = (t["kind"] in HANDLER) and (not only or t["kind"] in only)
        return {"ok": True, "dry": True, "available": _kinds,
                "next": {"task_id": t["task_id"], "kind": t["kind"],
                         "target": t["target"], "priority": t["priority"],
                         "actionable_by_stage5": actionable}}

    t = T.claim_next(now_running=0, max_running=1, kinds=_kinds)
    if not t:
        return {"ok": True, "claimed": None, "available": _kinds}

    tid, kind, target = t["task_id"], t["kind"], t["target"] or ""
    try:
        detail = json.loads(t["detail"] or "{}")
    except Exception:
        detail = {}

    if kind not in HANDLER:
        # 不是阶段五的任务 —— 放回队列，别占着
        T.update_task(tid, status="queued", stage="",
                      error="阶段五不处理 kind=%s" % kind)
        return {"ok": True, "claimed": tid, "kind": kind, "skipped": True}

    if only and kind not in only:
        T.update_task(tid, status="queued", stage="")
        return {"ok": True, "claimed": tid, "kind": kind,
                "skipped": True, "reason": "不在 --only 范围"}

    T.update_task(tid, status="running", stage="执行 %s" % kind)
    t0 = time.time()
    try:
        result, note = HANDLER[kind](target, detail)
    except Exception as ex:
        result, note = _classify_error(ex), str(ex)[:300]

    dt = round(time.time() - t0, 1)

    if result == "ok":
        T.update_task(tid, status="succeeded", stage="完成", progress=1, total=1,
                      detail={"src": detail.get("src"), "note": note, "sec": dt})
    elif result == "no_speech":
        # 不适用，不再重试
        _set_status(target, kind, 3, err=note)
        T.update_task(tid, status="succeeded", stage="不适用（无语音）",
                      progress=1, total=1,
                      detail={"src": detail.get("src"), "note": note,
                              "sec": dt, "outcome": "no_speech"})
    elif result == "blocked":
        # 环境阻塞：不改作品状态，任务标 blocked 等环境恢复
        T.update_task(tid, status="blocked", stage="环境阻塞", error=note,
                      detail={"src": detail.get("src"), "sec": dt})
    else:
        _set_status(target, kind, 4, err=note)
        T.update_task(tid, status="failed", stage="失败", error=note,
                      detail={"src": detail.get("src"), "sec": dt})

    return {"ok": True, "claimed": tid, "kind": kind, "target": target,
            "result": result, "note": note, "sec": dt}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true", help="真跑模型（默认只 dry）")
    ap.add_argument("--max", type=int, default=1, help="最多跑几条（--loop 时指成功执行数）")
    ap.add_argument("--only", default="", help="只做这些 kind")
    ap.add_argument("--loop", action="store_true",
                    help="持续消费直到队列空 / 无可用服务 / 达到 --max")
    ap.add_argument("--sleep", type=float, default=1.0, help="loop 每轮间隔秒")
    a = ap.parse_args()
    only = [x.strip() for x in a.only.split(",") if x.strip()] or None

    if a.loop:
        import time as _t
        done = rounds = 0
        while True:
            if a.max and done >= a.max:
                break
            r = run_once(real=a.real, only=only)
            rounds += 1
            print(json.dumps(r, ensure_ascii=False), flush=True)
            if not r.get("claimed"):
                # 队列空 / 服务不可用 —— 两种都该停
                break
            if r.get("skipped"):
                _t.sleep(a.sleep)
                continue
            done += 1
            if not a.real:
                break
            _t.sleep(a.sleep)
        print(json.dumps({"ok": True, "loop_done": done, "rounds": rounds},
                         ensure_ascii=False), flush=True)
        return

    for i in range(a.max):
        r = run_once(real=a.real, only=only)
        print(json.dumps(r, ensure_ascii=False))
        if not a.real:
            break
        if not r.get("claimed"):
            break


if __name__ == "__main__":
    main()
