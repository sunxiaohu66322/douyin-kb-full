# -*- coding: utf-8 -*-
"""抖音工位服务（9123）—— 从 9100 小说写作工厂里剥离出来的独立服务。

为什么拆：9100 本职是拆书/写作工厂，抖音这套（收藏夹采集、挂机下载、快速处理、
博主批量、知识库）已经长成一个独立系统了，还挤在同一个端口的二级路径里，
两边的重启、日志、故障都会互相牵连。2026-10-22 主人指令：剥离，重新做一个端口。

设计约束（有意为之）：
  · 只做转发，不复制业务 —— 全部路由仍在 重建车间\\抖音面板路由.py 里，
    这里只负责"端口 + 静态页 + 视频流"三件事，避免出现第二套实现。
  · 路由模块常驻加载（mtime 变了才重载），不像 9100 那样每个请求 importlib 重 exec。
  · 视频流自己发字节（支持 Range），否则 <video> 拖不动进度条。
  · 9100 那边只留 302 跳转；/api/douyin/* 在 9100 上返回 410，防止两个入口
    同时驱动同一个下载器。

启动：pythonw 重建车间\\抖音工位服务.py
"""
import os
import re
import sys
import json
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.dirname(HERE)
PORT = int(os.environ.get("DOUYIN_WORKBENCH_PORT") or 9123)
LOGDIR = os.path.join(HERE, "logs")
ROUTER_PY = os.path.join(HERE, "抖音面板路由.py")
_ROUTER = {"m": None, "mt": 0}


def log(msg):
    try:
        os.makedirs(LOGDIR, exist_ok=True)
        with open(os.path.join(LOGDIR, "抖音工位9123.log"), "a",
                  encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def router():
    """常驻加载路由模块；文件改了才重载（改前端/路由不用重启服务）。"""
    import importlib.util as iu
    mt = os.path.getmtime(ROUTER_PY) if os.path.exists(ROUTER_PY) else 0
    m = _ROUTER["m"]
    if m is not None and _ROUTER["mt"] == mt:
        return m
    spec = iu.spec_from_file_location("抖音面板路由", ROUTER_PY)
    m = iu.module_from_spec(spec)
    spec.loader.exec_module(m)
    _ROUTER["m"] = m
    _ROUTER["mt"] = mt
    log("路由模块已加载/重载（mtime=%s）" % mt)
    return m


class H(BaseHTTPRequestHandler):
    server_version = "DouyinWorkbench/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        pass

    # ── 发字节 ──
    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _send_file(self, path, ctype="video/mp4"):
        """按 Range 发文件 —— 浏览器才能拖进度条、边下边播。"""
        try:
            total = os.path.getsize(path)
        except OSError:
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        rng = self.headers.get("Range") or ""
        start, end, code = 0, total - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), total - 1)
            else:
                start = max(0, total - int(m.group(2)))
            if start > end or start >= total:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % total)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        length = end - start + 1
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    # ══════════════════════════════════════════════════════════════════
    # 公网只读闸门  _PUBLIC_GATE_V1   (2026-10-25)
    #
    # 背景：2026-10-25 给本服务挂上 douyin.1319766413.lifestyle 后，
    # 9123 上的 100+ 个 /api/douyin/* 立刻变成公网可打 —— 里面包含
    # quick/delete(删文件)、reveal(开资源管理器)、login/import(登录态)、
    # queue/clear、flow/start、dl/start 等**写操作与主机操作**。
    #
    # 判据：cloudflared 回源时 client_address 恒为 127.0.0.1，所以
    #       「来自 127.0.0.1」不能作为放行依据（导航系统此前已踩过同一坑）。
    #       唯一可靠依据是 Cloudflare 自己加的头：cf-ray / cf-connecting-ip。
    #
    # 规则：
    #   · 经边缘进来（有 cf-* 头）→ 只放行 _PUBLIC_GET_OK 里的 GET，其余 403
    #   · 本机直连（无 cf-* 头）  → 全放行，行为与本轮之前完全一致
    #   · 写操作（POST）经边缘进  → 一律 403（没有任何场景需要公网写）
    # ══════════════════════════════════════════════════════════════════
    _PUBLIC_GET_OK = {
        "/", "/index.html",
        "/douyin", "/douyin/",
        "/douyin/v2", "/douyin/v2/",
        "/douyin/vlm", "/douyin/vlm/",
        "/v2", "/v2/", "/v21", "/v21/",
        "/api/douyin/health",
        "/api/douyin/public/diag",   # 脱敏诊断（本文件内实现，不落磁盘路径）
        # ── 只读查询（公网可看统计与列表；items 里的路径字段会被 _public_gate_body 抹掉）──
        "/api/douyin/favlist",
        "/api/douyin/outlist",
        "/api/douyin/dashboard",
        "/api/douyin/overview",
        "/api/douyin/reconcile",
        "/api/douyin/logs",
        "/api/douyin/queue",
        "/api/douyin/progress",
        "/api/douyin/flow/state",
        "/api/douyin/favsync/state",
        "/api/douyin/favsync/folders",
        "/api/douyin/vlm/state",
        "/api/douyin/vlm/list",
        "/api/douyin/vlm/result",
        "/api/douyin/vlm/log",
        "/api/douyin/kb/stats",
        "/api/douyin/kb/search",
        "/api/douyin/board/state",
        "/api/douyin/ledger/stats",
        "/api/douyin/resources/last",
        "/api/douyin/wf/list",
        "/api/douyin/blog/state",
        "/api/douyin/quick/state",
        "/api/douyin/solo/state",
        "/api/douyin/mon/state",
        "/api/douyin/mon/list",
        "/api/douyin/mon/models",
        "/api/douyin/job",
        "/api/douyin/asset/all",
        "/api/douyin/asset/excluded",
        "/api/douyin/wiki/tasks",
        "/api/douyin/login/state",
        # ★ 明确【不放】：play / media / img / srt（吐文件或路径）、
        #   reveal（开资源管理器）、所有 POST、login/import、queue/clear、
        #   quick/delete、cleanup/keep、dl/start、flow/start、vlm/start 等写操作。
    }

    # 公网响应里必须抹掉的字段（绝对路径 / 本机目录 / 文件 URL）
    _HIDE_KEYS = {
        "video_path", "srt_path", "subtitle_path", "kb_path", "path", "dir",
        "play", "media", "understand_dir", "picks_file", "db",
        "root", "cover", "thumb", "poster", "out_dir", "work_dir", "raw",
    }
    _HIDE_VAL = "<已隐藏·公网只读>"

    def _scrub(self, o, depth=0):
        """递归剔除路径类字段（深度上限防循环）。"""
        if depth > 8:
            return o
        if isinstance(o, dict):
            return {k: (self._HIDE_VAL if k in self._HIDE_KEYS else self._scrub(v, depth + 1))
                    for k, v in o.items()}
        if isinstance(o, list):
            return [self._scrub(x, depth + 1) for x in o]
        return o

    def _public_gate_body(self, body, ctype):
        """公网只读：JSON 响应统一脱敏。本机请求原样返回。"""
        if not self._via_edge() or not body or "json" not in str(ctype):
            return body
        try:
            d = json.loads(body.decode("utf-8"))
            return json.dumps(self._scrub(d), ensure_ascii=False,
                              default=str).encode("utf-8")
        except Exception:
            return body

    def _via_edge(self):
        h = self.headers
        return bool(h.get("cf-ray") or h.get("cf-connecting-ip") or h.get("cf-visitor"))

    def _public_diag(self):
        """公网只读诊断：只给口径与数量，绝不含绝对路径 / cookie / token。

        主人要求「ChatGPT 能远程检查页面结构、API、版本、收藏夹统计、
        数据口径与差异摘要、媒体存在性元数据」。这里按最小必要集输出。
        """
        out = {"ok": True, "service": "抖音工位", "port": PORT,
               "at": time.strftime("%Y-%m-%d %H:%M:%S"), "gate": "public-readonly",
               "version": {}, "counts": {}, "folders": [], "gaps": {},
               "media_sample": [], "routes": None, "notes": []}
        # 版本：只看文件大小/时间，不给任何绝对路径。
        # ★2026-10-25 主人口径纠偏后：正式目标是 /douyin/v2（原型\原型.html）。
        #   panel_* 一律指向【新版 v2】，避免诊断页面把旧版当成"当前版本"继续误导。
        #   legacy_* 保留旧版的数字，供对照，但不再代表正式入口。
        _FILES = {
            "panel":  os.path.join(HERE, "原型", "原型.html"),   # 新版（正式目标 /douyin/v2）
            "legacy": os.path.join(HERE, "抖音面板.html"),        # 旧版（保留，已不再作入口）
            "router": ROUTER_PY,
        }
        for _k, _p in _FILES.items():
            try:
                _st = os.stat(_p)
                out["version"]["%s_bytes" % _k] = _st.st_size
                out["version"]["%s_mtime" % _k] = time.strftime(
                    "%Y-%m-%d %H:%M:%S", time.localtime(_st.st_mtime))
            except Exception as _ex:
                out["notes"].append("版本读取失败(%s): %s" % (_k, _ex))
        out["version"]["active_entry"] = "/douyin/v2"

        # 统计与收藏夹清单：走现成路由，但**只取数字与名字**
        try:
            r = router().routes_get("/api/douyin/favlist", "folder=all&limit=1")
            import json as _j
            d = _j.loads(r[1].decode("utf-8")) if r and r[0] == 200 else {}
            c = d.get("counts") or {}
            out["counts"] = {
                "videos_total": c.get("vid") or d.get("db_total") or 0,
                "downloaded": c.get("mp4") or 0,
                "has_subtitle": c.get("srt") or 0,
                "vlm_done": c.get("vd") or 0,
                "kb_done": c.get("kb") or 0,
            }
            v = out["counts"]["videos_total"]
            out["gaps"] = {
                "pending_subtitle": max(0, v - out["counts"]["has_subtitle"]),
                "pending_vlm": max(0, v - out["counts"]["vlm_done"]),
                "pending_kb": max(0, v - out["counts"]["kb_done"]),
                "not_downloaded": max(0, v - out["counts"]["downloaded"]),
            }
            for f in (d.get("folders") or []):
                out["folders"].append({"name": f.get("name"), "count": f.get("count")})
            out["notes"].append(
                "口径：videos_total/counts 来自台账表（数据库），磁盘是证据；"
                "pending_* = total − 已完成，不是「磁盘缺文件」")
            out["notes"].append(
                "页面里「本档 N 条」是请求带 hide_done=1 后的未完成档，"
                "与「库内共 M 条」是两个口径，不是计数错误")
        except Exception as ex:
            out["notes"].append("统计读取失败: %s" % ex)

        # 媒体存在性抽样：只报布尔与大小，绝不给路径
        try:
            r = router().routes_get("/api/douyin/outlist", "limit=8")
            import json as _j
            d = _j.loads(r[1].decode("utf-8")) if r and r[0] == 200 else {}
            for x in (d.get("items") or d.get("rows") or [])[:8]:
                vp = x.get("video_path") or x.get("mp4") or ""
                sz = 0
                try:
                    if vp and os.path.isfile(vp):
                        sz = os.path.getsize(vp)
                except Exception:
                    sz = -1
                out["media_sample"].append({
                    "video_id": x.get("video_id") or x.get("aweme_id"),
                    "has_mp4": bool(vp) and os.path.isfile(vp),
                    "mp4_bytes": sz,
                    "has_srt": bool(x.get("srt") or x.get("subtitle_path")),
                    "title": (x.get("title") or "")[:40],
                })
        except Exception as ex:
            out["notes"].append("媒体抽样失败: %s" % ex)

        # ── 任务队列 / 最近错误 / 新鲜度（2026-10-25 新增）──────────────
        # 任务只给「类型+状态」的计数与最近失败归类：不给 error 全文
        # （可能夹本机路径），也不给 task_id 之外的内部字段。
        try:
            import sqlite3 as _sq
            db = os.path.join(HERE, "数据", "knowledge_pipeline.db")
            con = _sq.connect("file:" + db + "?mode=ro", uri=True)
            con.row_factory = _sq.Row
            ks, bs, tot = {}, {}, 0
            for r in con.execute("SELECT kind, status, COUNT(*) n FROM task "
                                 "GROUP BY kind, status"):
                tot += r["n"]
                ks["%s/%s" % (r["kind"], r["status"])] = r["n"]
                bs[r["status"]] = bs.get(r["status"], 0) + r["n"]
            out["tasks"] = {"total": tot, "by_kind_status": ks, "by_status": bs}

            errs = []
            for r in con.execute(
                "SELECT kind, status, error, finished_at FROM task "
                "WHERE status IN ('failed','blocked') ORDER BY created_at DESC LIMIT 5"
            ):
                e = r["error"] or ""
                if any(k in e for k in ("拉不到", "连接", "超时", "不可达", "unreachable")):
                    cat = "环境不可用"
                elif any(k in e for k in ("不存在", "找不到", "missing", "no such")):
                    cat = "资源缺失"
                elif not e:
                    cat = "无错误信息"
                else:
                    cat = "处理失败"
                errs.append({"kind": r["kind"], "status": r["status"],
                             "at": r["finished_at"], "category": cat})
            out["recent_errors"] = errs
            con.close()
        except Exception as ex:
            out["notes"].append("任务读取失败: %s" % ex)

        # 新鲜度：读的人必须知道这份数字是什么时候的，以及什么时候该判它过期
        out["freshness"] = {
            "generated_at": out["at"],
            "panel_mtime": out["version"].get("panel_mtime"),
            "router_mtime": out["version"].get("router_mtime"),
            "stale_if_older_hours": 24,
        }
        out["notes"].append(
            "tasks/recent_errors 由 task 表实时读出；recent_errors 只给归类，"
            "不给 error 原文（原文常含本机绝对路径）")
        return out

    # ── GET ──
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.unquote(u.path or "/")

        if self._via_edge() and p not in self._PUBLIC_GET_OK:
            return self._send(403, json.dumps({
                "ok": False, "gate": "public-readonly",
                "error": "公网只读：该接口不对外。本机直连可正常使用。",
                "allowed_get": sorted(self._PUBLIC_GET_OK),
            }, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8")

        if p == "/api/douyin/public/diag":
            return self._send(200, json.dumps(self._public_diag(), ensure_ascii=False,
                                              default=str).encode("utf-8"),
                              "application/json; charset=utf-8")

        if p in ("/", "/index.html"):
            # 2026-10-25 主人紧急纠偏（口径第二次反转，以这次为准）：
            #   ★新版正式目标 = /douyin/v2（原型\原型.html）
            #   ★旧版       = /douyin  （抖音面板.html）
            # 此前把两者说反，导致多轮修改落在错误的页面上。
            # 现在：根地址、/douyin 一律跳 /douyin/v2；新版才是唯一正式入口。
            return self._send(302, b"", "text/plain; charset=utf-8",
                              {"Location": "/douyin/v2"})

        # /douyin 是旧版页面（抖音面板.html）。不删、不丢，但默认不作为入口：
        # 精确匹配 /douyin 才重定向，/douyin/v2 与 /douyin/vlm 等子路径不受影响。
        #
        # V3 修（2026-10-26）：**带 ?tab= 深链时必须放行给 V1，不许 302**。
        # V2 顶部那 9 个「采集工具」入口全是 /douyin?tab=xxx（原型.html:1312），
        # V1 面板自己也靠 location.search 里的 tab 切页签（抖音面板.html:2670）。
        # 原来无条件 302 到 /douyin/v2 ⇒ **tab 参数被丢掉**，主人点「快速处理」「博主主页批量」
        # 全都落到媒体库。实测：8 个 tab 全部返回同一页（title=抖音媒体库 · V2 原型）。
        # 现在：无参数才跳新版（"进端口直接看新版"的效果保留），带 tab 就交给 V1 自己路由。
        if p == "/douyin" and "tab=" not in (u.query or ""):
            return self._send(302, b"", "text/plain; charset=utf-8",
                              {"Location": "/douyin/v2"})

        if p == "/api/douyin/health":
            return self._send(200, json.dumps({
                "ok": True, "service": "抖音工位", "port": PORT,
                "router": os.path.basename(ROUTER_PY),
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8")

        # 2026-10-24 入口统一：/v2、/v21 是短别名，也必须转给路由，
        # 否则会掉到最后的 404（实测：只放行 /douyin* 时 /v2 就是 404）。
        if (p == "/douyin" or p.startswith("/douyin/") or p.startswith("/api/douyin")
                or p in ("/v2", "/v2/", "/v21", "/v21/")):
            try:
                r = router().routes_get(p, u.query)
                if r:
                    if r[0] == "__FILE__":
                        return self._send_file(r[1], r[2] if len(r) > 2 else "video/mp4")
                    # 2026-10-24：路由现在可以返 4 元组带 headers（用于 302 跳转），
                    # 老的三元组照旧。之前只认三元组 → 路由没法发 Location。
                    _hdrs = r[3] if len(r) > 3 else None
                    _ct = r[2] if len(r) > 2 else "application/octet-stream"
                    _body = self._public_gate_body(r[1], _ct)
                    return self._send(r[0], _body, _ct, _hdrs)
            except Exception:
                log("GET %s 出错：\n%s" % (p, traceback.format_exc()))
                return self._send(500, ("抖音工位出错：\n%s" % traceback.format_exc())
                                  .encode("utf-8"), "text/plain; charset=utf-8")
            return self._send(404, b"not found", "text/plain; charset=utf-8")

        return self._send(404, ("这里只有抖音工位：/douyin 与 /api/douyin/*\n"
                                "小说写作工厂在 9100。").encode("utf-8"),
                          "text/plain; charset=utf-8")

    # ── POST ──
    def do_POST(self):

        if self._via_edge():
            return self._send(403, json.dumps({
                "ok": False, "gate": "public-readonly",
                "error": "公网只读：写操作不对外。本机直连可正常使用。",
            }, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8")
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.unquote(u.path or "/")
        if not p.startswith("/api/douyin"):
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        try:
            r = router().routes_post(p, u.query, body,
                                     self.headers.get("Content-Type") or "")
            if r:
                return self._send(r[0], r[1], r[2] if len(r) > 2 else
                                  "application/octet-stream")
        except Exception:
            log("POST %s 出错：\n%s" % (p, traceback.format_exc()))
            return self._send(500, ("抖音工位写入出错：\n%s" % traceback.format_exc())
                              .encode("utf-8"), "text/plain; charset=utf-8")
        return self._send(404, b"not found", "text/plain; charset=utf-8")


def main():
    router()          # 启动即加载一次：路由报错要在启动时就暴露，而不是等第一个请求
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    srv.daemon_threads = True
    log("抖音工位服务已启动  http://127.0.0.1:%d/douyin" % PORT)
    print("抖音工位服务已启动  http://127.0.0.1:%d/douyin" % PORT, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        log("抖音工位服务已停止")


if __name__ == "__main__":
    sys.exit(main())
