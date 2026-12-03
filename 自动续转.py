# -*- coding: utf-8 -*-
"""自动续转守护（2026-11-11 主人硬指令）。

主人原话：「那些转化失败的视频要怎么样才能让它继续下一步？不能每次都你在
操作啊，你要把你操作的经验归到脚本里，让它可以继续转化呀。现在状态一堆
失败的，那些失败的你要想办法处理，并且让它可以自动化处理」。

本模块把前几轮**人工做过的事**固化成规则，自动跑，不再需要人点：

  ① 僵尸态收敛   —— 心跳停 / worker 不在 → 这些「没跑完」的直接重新排队
                     （原：人手动逐条点「重试」）
  ② 对账         —— 盘上其实已有 mp4 + srt，只是状态没更新 → 直接标 done
                     （原：人去文件夹核对再改状态）
  ③ 补字幕       —— 有 mp4、缺 srt（partial）→ 排进单视频 STT 本地 CPU 队列
                     （原：人去 /douyin/stt 填任务号点「转这一条」）
  ④ 风控退避     —— 「详情失败/需重新登录」→ 自动重试，指数退避、有上限，
                     平台放松后自己接着跑，不刷请求、不死循环
                     （原：人等一会儿再点重试）
  ⑤ 无效链接放弃 —— 假测试链接 / 解析不出 ID → 标「已放弃」，不再占用队列
  ⑥ 重复任务去重 —— 同一 raw 只留 id 最大的那条，老账标「被新任务取代」
                     （实测 q83/q84/q86 与 q104/q105/q101 是同一批视频重跑留下的）

运行形态（★ 关键经验，别改回独立进程）：
  守护线程跑在 **9123 常驻 pythonw 服务进程内**，单例挂 sys.modules，
  和「单视频 STT」的 inproc 线程同一套规矩。前几轮实测：从工具调用里
  spawn 的独立进程会在调用结束时被整棵回收，无声死在「识别中」。
  自启动用**路由惰性 ensure**（routes_get/routes_post 一进来就调），
  路由按 mtime 热重载 → 新代码下一次请求即生效，**不需要重启 9123**。

边界：串行（一次只起一个下载 worker）、让路一键流水、不删任何 mp4/srt、
不碰 stt.stop 总闸、不重启服务、不并发刷抖音。全部动作落状态 + 日志可查。
"""

import os
import re
import sys
import json
import time
import threading
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = os.path.join(_HERE, "数据")
_CONFIG = os.path.join(_DATA, "自动续转配置.json")
_STATE = os.path.join(_DATA, "自动续转状态.json")
_LOG = os.path.join(_DATA, "自动续转.log")
_TRIES = os.path.join(_DATA, "自动续转计数.json")   # 独立账本，不与 worker 抢写
_SINGLE = "_dy_autorun_v1"          # sys.modules 单例键（跨路由 mtime 重载复用）

_DEFAULT = {
    "enabled": True,
    "interval_sec": 20,             # 每轮扫描间隔
    "max_retry": 8,                 # 单条自动重试上限（到顶标「待人工」）
    "backoff_base_sec": 300,        # 首次失败后等 5 分钟
    "backoff_max_sec": 1800,        # 退避封顶 30 分钟
    "dedup": True,                  # 同 raw 只留最新一条
    "abandon_invalid": True,        # 无效链接标放弃
    "retry_download": True,         # 允许自动重新排队下载
    "auto_srt": True,               # 有 mp4 缺 srt 自动排 STT
    "revive_after_sec": 21600,      # 到顶「待人工」隔 6h 自动复活重跑（风控一阵一阵）
}

# 无效链接特征（实测这批 QKTEST-FAKE-NOPE 全是自测假链，重试一万次也没用）
_INVALID_MARK = ("提取视频id", "无法解析", "没解析出", "不是抖音", "invalid",
                 "qktest-fake", "fake-nope", "提取视频ID")
# 非视频页特征：搜索页/精选页/合集页不是单个作品，重试无意义（实测 q41）
_INVALID_RAW = ("qktest-fake", "fake-nope", "/jingxuan/search/",
                "/search/webnovel", "douyin.com/search/", "/jingxuan/")
# 风控/需重新登录特征（可恢复，走退避）
_RISK_MARK = ("详情失败", "需要重新登录", "api+浏览器", "风控", "获取视频详情失败",
              "fresh cookies", "403", "登录")
# 僵尸/中断特征（worker 没了，纯本地问题，最该立即续）
_STALE_MARK = ("心跳停", "worker 已不在", "服务重启中断", "下载器结束但没回报",
               "中断·可重试", "可重试")


# ── 小工具 ──────────────────────────────────────────────────────────────
def _load(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return dict(default) if isinstance(default, dict) else default


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.%s.tmp" % (path, os.getpid(), os.urandom(4).hex())
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def _log(msg):
    line = "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        os.makedirs(_DATA, exist_ok=True)
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass
    st = _load(_STATE, {})
    r = list(st.get("recent") or [])
    r.append(line.strip())
    st["recent"] = r[-40:]
    _save(_STATE, st)


def config():
    c = dict(_DEFAULT)
    c.update(_load(_CONFIG, {}) or {})
    return c


def save_config(patch):
    c = config()
    for k in _DEFAULT:
        if k in (patch or {}):
            c[k] = patch[k]
    _save(_CONFIG, c)
    _log("配置已改：%s" % json.dumps(c, ensure_ascii=False))
    return c


def _norm_raw(raw):
    s = str(raw or "").strip().lower()
    s = re.sub(r"\s+", "", s)
    return s


def _idnum(tid):
    m = re.search(r"(\d+)", str(tid or ""))
    return int(m.group(1)) if m else -1


def _has_srt(t):
    s = str(t.get("srt") or "").strip()
    return bool(s and os.path.isfile(s) and os.path.getsize(s) > 200)


def _has_video(t):
    v = str(t.get("video") or "").strip()
    return bool(v and os.path.isfile(v) and os.path.getsize(v) > 1000)


def _quick():
    """复用快速处理模块（它的 _load/_save 是加固过的原子写）。"""
    import importlib.util as iu
    p = os.path.join(_HERE, "快速处理.py")
    mt = os.path.getmtime(p) if os.path.exists(p) else 0
    key = "_autorun_quick_mod"
    m = sys.modules.get(key)
    if m is not None and getattr(m, "_mt", None) == mt:
        return m
    spec = iu.spec_from_file_location(key, p)
    m = iu.module_from_spec(spec)
    spec.loader.exec_module(m)
    m._mt = mt
    sys.modules[key] = m
    return m


def _one_stt():
    """单视频 STT 引擎；inproc 单例挂 sys.modules，与路由 kick 共用一把锁。"""
    import importlib.util as iu
    p = os.path.join(_HERE, "单视频STT.py")
    mt = os.path.getmtime(p) if os.path.exists(p) else 0
    key = "_autorun_one_stt_mod"
    m = sys.modules.get(key)
    if m is not None and getattr(m, "_mt", None) == mt:
        return m
    spec = iu.spec_from_file_location(key, p)
    m = iu.module_from_spec(spec)
    spec.loader.exec_module(m)
    m._mt = mt
    sys.modules[key] = m
    return m


def _backoff(n, c):
    """第 n 次失败后的等待秒数：base*2^(n-1)，封顶 max。"""
    try:
        v = float(c.get("backoff_base_sec") or 300) * (2 ** max(0, int(n) - 1))
    except Exception:
        v = 300.0
    return min(v, float(c.get("backoff_max_sec") or 1800))


# ── 单轮扫描（分类分治）─────────────────────────────────────────────────
def _apply_patches(Q, patches):
    """合并式写回：读盘上最新状态，只把本轮要改的字段贴到对应任务上。

    ★ 关键：绝不用 tick 开始时的整包快照 _save —— quick_retry 会先把任务
    改成 wait 并落盘，整包覆盖会把它冲回 failed（2026-10-20 同类事故）。
    只 patch 字段级增量，和 worker / 页面请求并发写也不互相抹。
    """
    if not patches:
        return
    st = Q._load()
    for t in st.get("tasks", []) or []:
        p = patches.get(str(t.get("id") or ""))
        if p:
            t.update(p)
    Q._save(st)


def tick(force=False):
    """跑一轮。返回本轮动作摘要。幂等：没活干就原样返回。"""
    c = config()
    res = {"at": time.strftime("%F %T"), "enabled": bool(c.get("enabled")),
           "reconciled": 0, "srt": 0, "retried": 0, "abandoned": 0,
           "dedup": 0, "paused": 0, "deferred": 0, "revived": 0,
           "actions": [], "note": ""}
    if not c.get("enabled") and not force:
        res["note"] = "自动续转已关闭"
        return res
    try:
        Q = _quick()
        st = Q._load()
    except Exception as ex:
        res["note"] = "读任务表失败：%s" % ex
        return res

    tasks = st.get("tasks", []) or []
    now = time.time()
    patches = {}

    def setf(t, **kw):
        """同时改内存对象（供本轮判断）与增量补丁（供合并落盘）。"""
        t.update(kw)
        patches.setdefault(str(t.get("id") or ""), {}).update(kw)

    # ⓪ 长周期自动复活（2026-11-12 主人：「隔夜风控放松了也要自己接着跑，
    #    不能每次都你在操作」）。到顶标「待人工」的任务，距上次尝试 ≥
    #    revive_after_sec（默认 6h）自动清计数、交回重试队列 —— 平台风控
    #    常是一阵一阵的，隔半天自己再试，不用人点「重置重试」。复活后仍走
    #    串行工位（一次只放一条 worker），正好「一个一个下载、一个一个转」。
    revive_after = float(c.get("revive_after_sec") or 21600)
    tr0 = _load(_TRIES, {}) or {}
    revived = []
    for t in tasks:
        tid0 = str(t.get("id") or "")
        step0 = str(t.get("step") or "")
        if t.get("state") != "failed" or ("达上限" not in step0 and "待人工" not in step0):
            continue
        rec0 = tr0.get(tid0) or {}
        last0 = float(rec0.get("last_at") or 0)
        if not last0 or (now - last0) < revive_after:
            continue
        tr0.pop(tid0, None)
        setf(t, step="已自动复活·交回重试队列",
             auto_note="%s 距上次尝试 %d 分钟，自动复活重跑（风控可能已放松）" % (
                 time.strftime("%F %T"), int((now - last0) / 60)))
        revived.append(tid0)
    if revived:
        _save(_TRIES, tr0)
        res["revived"] = len(revived)
        res["actions"].append("自动复活 %d 条：%s" % (len(revived), ",".join(revived)))
        _log("自动复活 %d 条到顶任务：%s" % (len(revived), ",".join(revived)))

    # 让路：worker 正在真跑 / 一键流水在位 —— 只做无副作用的收敛，不抢下载
    hb = float(st.get("heartbeat") or 0)
    busy_worker = bool(st.get("running")) and (now - hb) < 120
    try:
        busy_flow = bool(Q._flow_busy())
    except Exception:
        busy_flow = False

    # ⑥ 去重：同 raw 只保留 id 最大的代表；老账标「被新任务取代」
    rep = {}
    for t in tasks:
        k = _norm_raw(t.get("raw"))
        if not k:
            continue
        if k not in rep or _idnum(t.get("id")) > _idnum(rep[k].get("id")):
            rep[k] = t
    for t in tasks:
        if t.get("state") not in ("failed", "partial"):
            continue
        k = _norm_raw(t.get("raw"))
        r = rep.get(k)
        if c.get("dedup") and r is not None and r is not t:
            setf(t, state="abandoned",
                 step="已放弃·被新任务取代（自动）",
                 error="同一链接已有更新任务 %s，本条旧账不重复重试" % (r.get("id") or "?"),
                 auto_note=time.strftime("%F %T"))
            res["dedup"] += 1
            res["actions"].append("去重 %s → 代表 %s" % (t.get("id"), r.get("id")))

    cand = [t for t in tasks
            if t.get("state") in ("failed", "partial") and rep.get(_norm_raw(t.get("raw"))) is t]

    # ② 对账 + ③ 补字幕 + ⑤ 放弃 + 风控/僵尸分类（这些不占下载工位，可批量）
    retry_pool = []
    for t in cand:
        err = str(t.get("error") or "")
        low = err.lower()
        raw = str(t.get("raw") or "")
        # 对账：产物其实齐了 —— 直接标完成，绝不重下
        if _has_video(t) and _has_srt(t):
            setf(t, state="done", step="完成（自动对账：mp4+srt 都在盘上）",
                 error="", auto_note=time.strftime("%F %T"))
            res["reconciled"] += 1
            res["actions"].append("对账 %s → done" % t.get("id"))
            continue
        # 补字幕：有片子没字幕 —— 排进本地 CPU STT（不重新下载）
        if t.get("state") == "partial" and _has_video(t) and c.get("auto_srt"):
            if not t.get("auto_srt_at"):
                try:
                    _one_stt().enqueue_inproc([{
                        "video": str(t.get("video") or "").strip(),
                        "srt": str(t.get("srt") or "").strip(),
                        "task_id": str(t.get("id") or "")}])
                    setf(t, auto_srt_at=now,
                         auto_note="已自动排入单视频 STT 补字幕")
                    res["srt"] += 1
                    res["actions"].append("补字幕 %s" % t.get("id"))
                except Exception as ex:
                    setf(t, auto_note="排 STT 失败：%s" % str(ex)[:80])
            continue
        # 无效链接：假测试链 / 解析不出 ID —— 标放弃，不再刷
        if c.get("abandon_invalid") and (
                any(m.lower() in low for m in _INVALID_MARK)
                or any(m in raw.lower() for m in _INVALID_RAW)):
            setf(t, state="abandoned", step="已放弃·无效链接（自动）",
                 error="链接解析不出视频 ID（测试数据/失效口令），重试无意义",
                 auto_note=time.strftime("%F %T"))
            res["abandoned"] += 1
            res["actions"].append("放弃 %s（无效链接）" % t.get("id"))
            continue
        # 其余（风控 / 僵尸 / 未知）→ 进重试池，交给下面的串行工位
        retry_pool.append(t)

    # 先把无副作用的分类落盘（对账/放弃/去重/补字幕标记）
    _apply_patches(Q, patches)
    patches = {}

    # 风控/僵尸：到上限标「待人工」；退避未到就等；一次只起一个 worker
    for t in retry_pool:
        tid = str(t.get("id") or "")
        tr = _load(_TRIES, {}) or {}
        rec = tr.get(tid) or {}
        n = int(rec.get("n") or 0)
        nxt = float(rec.get("next_at") or 0)
        if n >= int(c.get("max_retry") or 8):
            if t.get("step") != "待人工·自动重试已达上限":
                setf(t, step="待人工·自动重试已达上限",
                     auto_note=("自动重试 %d 次仍失败（%s）；平台风控放松后"
                                "可点「重置重试」再自动续" % (n, (t.get("error") or "")[:40])))
                res["paused"] += 1
                res["actions"].append("暂停 %s（达上限）" % tid)
            continue
        if now < nxt:
            res["deferred"] += 1
            continue
        if busy_worker or busy_flow:
            res["note"] = ("让路：%s 正在跑，本轮不抢下载工位"
                           % ("快速通道" if busy_worker else "一键流水"))
            break
        if not c.get("retry_download"):
            res["note"] = "配置里关闭了自动重新下载"
            break
        # ★ 就是这一步把「人点重试」变成脚本自动做
        try:
            r = Q.quick_retry(tid)
        except Exception as ex:
            r = {"ok": False, "error": str(ex)}
        if r.get("ok"):
            wait = _backoff(n + 1, c)
            # 计数写守护自己的独立账本；quick 任务文件由 worker 独占写，
            # 两边不互相覆盖（2026-10-20 整包覆盖事故的教训）
            tr[tid] = {"n": n + 1, "last_at": now, "next_at": now + wait,
                       "at": time.strftime("%F %T")}
            _save(_TRIES, tr)
            setf(t, auto_note="第 %d 次自动重试已排队（下次 %s）" % (
                n + 1, time.strftime("%H:%M:%S", time.localtime(now + wait))))
            res["retried"] += 1
            res["actions"].append("重试 %s（第%d次）" % (tid, n + 1))
            _log("自动重试 %s（第 %d 次，退避 %d 秒）：%s" % (
                tid, n + 1, int(wait),
                (t.get("title") or t.get("raw") or "")[:36]))
            busy_worker = True   # 本轮只放一个 worker 出去
        else:
            # 「正在跑/流水占用」不算一次重试，下一轮自然再来
            res["note"] = "重试未提交：%s" % (r.get("error") or "未知")
            break

    # ★ 只 patch auto_* 增量，绝不整包覆盖 —— quick_retry 刚写的 wait 要保住
    _apply_patches(Q, patches)

    # 状态落盘（页面 /api/douyin/auto/state 读它）
    try:
        cur = _load(_STATE, {})
        cur.update({
            "ok": True, "at": res["at"], "enabled": bool(c.get("enabled")),
            "interval_sec": c.get("interval_sec"),
            "last": res, "thread_alive": thread_alive(),
            "counts": _counts(),
        })
        _save(_STATE, cur)
    except Exception:
        pass
    return res


def _counts():
    try:
        st = _quick()._load()
    except Exception:
        return {}
    c = {}
    for t in st.get("tasks", []) or []:
        k = t.get("state") or "?"
        c[k] = c.get(k, 0) + 1
    return c


def reset_one(tid):
    """把某条达上限的任务重试计数清零，交回自动队列。"""
    tr = _load(_TRIES, {}) or {}
    tr.pop(str(tid), None)
    _save(_TRIES, tr)
    Q = _quick()
    st = Q._load()
    hit = None
    for t in st.get("tasks", []):
        if str(t.get("id") or "") == str(tid):
            hit = t
            break
    if not hit:
        return {"ok": False, "error": "没有这条任务"}
    hit["step"] = "已重置·等待自动续转"
    hit["auto_srt_at"] = 0
    hit["auto_note"] = time.strftime("%F %T 人工重置")
    Q._save(st)
    _log("人工重置重试计数：%s" % tid)
    return {"ok": True, "id": tid}


# ── 常驻守护线程（单例，跨路由热重载）────────────────────────────────────
def _slot():
    if _SINGLE not in sys.modules:
        sys.modules[_SINGLE] = {"lock": threading.Lock(), "thread": None,
                                "stop": None, "started_at": 0, "mtime": 0}
    return sys.modules[_SINGLE]


def thread_alive():
    s = _slot()
    t = s.get("thread")
    return bool(t is not None and t.is_alive())


def _loop(stop):
    _log("自动续转守护已启动（9123 常驻进程内，单例）")
    while not stop.wait(max(5, int(config().get("interval_sec") or 20))):
        try:
            tick()
        except Exception:
            _log("tick 异常：\n%s" % traceback.format_exc()[-800:])
    _log("自动续转守护已停止")


def ensure_start():
    """路由惰性自启动：任何一次 GET/POST 进来都会确认守护在线，无需重启 9123。

    ★ 代码热更新自检（2026-11-12）：守护线程的 target 绑定的是「启动时那个
      模块」的 _loop/tick 全局；改了本文件后，旧线程仍在跑旧逻辑，改了等于白改。
      这里比对本文件 mtime，一变就停旧线程、用当前新模块重建 —— 下一次任意
      HTTP 请求即让新逻辑生效，不必重启 9123（重启会杀掉 inproc STT 线程）。
    """
    s = _slot()
    try:
        mt = os.path.getmtime(os.path.abspath(__file__))
    except OSError:
        mt = 0
    with s["lock"]:
        t = s.get("thread")
        alive = bool(t is not None and t.is_alive())
        stale = alive and s.get("mtime") not in (None, 0, mt)
        if alive and not stale:
            return {"ok": True, "already": True, "pid": os.getpid()}
        if alive and stale:
            if s.get("stop"):
                s["stop"].set()
            try:
                t.join(timeout=3)
            except Exception:
                pass
            _log("检测到守护代码已更新，重建线程以加载新逻辑")
        stop = threading.Event()
        t = threading.Thread(target=_loop, args=(stop,),
                             name="dy-autorun", daemon=True)
        s["thread"] = t
        s["stop"] = stop
        s["mtime"] = mt
        s["started_at"] = time.time()
        t.start()
        return {"ok": True, "already": False, "reloaded": bool(stale),
                "pid": os.getpid()}


def stop_thread():
    s = _slot()
    with s["lock"]:
        if s.get("stop"):
            s["stop"].set()
        return {"ok": True, "stopped": True}


def state():
    c = config()
    cur = _load(_STATE, {})
    return {
        "ok": True, "enabled": bool(c.get("enabled")),
        "thread_alive": thread_alive(), "pid": os.getpid(),
        "config": c, "at": time.strftime("%F %T"),
        "last": cur.get("last") or {}, "recent": (cur.get("recent") or [])[-12:],
        "counts": _counts(),
        "log": _LOG,
    }


# ── CLI：可脱离页面单独跑一轮（验收/排障用）────────────────────────────
def main():
    a = sys.argv[1:]
    if "--state" in a:
        print(json.dumps(state(), ensure_ascii=False, indent=1))
    elif "--config" in a:
        print(json.dumps(config(), ensure_ascii=False, indent=1))
    elif "--reset" in a:
        i = a.index("--reset")
        print(json.dumps(reset_one(a[i + 1] if len(a) > i + 1 else ""),
                         ensure_ascii=False))
    else:
        print(json.dumps(tick(force=True), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
