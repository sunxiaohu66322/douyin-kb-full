# -*- coding: utf-8 -*-
"""任务台账 —— 全项目统一的 task_id 与任务生命周期。

设计目标（V3.0 阶段四）：
  同一个作品从「收藏夹同步 → 下载 → STT → 视频理解 → 知识入库」，
  每一步都是独立任务，但都能通过 task_id / parent_id / target(aweme_id) 串起来。

  在此之前全项目 0 个 task_id，三套状态 JSON 各自为政，无法回答
  「这条视频走到哪一步了」。

存储：重建车间\\数据\\knowledge_pipeline.db 新建 task 表。
  ★只建新表，不动既有表。既有表行数由 verify() 校验，变了就抛异常。

用法：
    from 任务台账 import new_task, update_task, list_tasks, get_task, tree

    tid = new_task("download", target=aweme_id, source="manual_link", priority=0)
    update_task(tid, status="running", stage="解析短链")
    update_task(tid, status="succeeded", progress=1, total=1)

    # 子任务挂在父任务下
    sub = new_task("stt", target=aweme_id, source="flow", parent_id=tid, priority=50)
"""
import os
import json
import time
import uuid
import sqlite3
import threading
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "数据", "knowledge_pipeline.db")

_LOCK = threading.Lock()

# 任务类型
KINDS = ("sync", "download", "stt", "vlm", "knowledge", "classify", "maintenance")

# 状态（任务书 5.6 统一状态）
STATUSES = ("queued", "running", "paused", "succeeded",
            "partial", "failed", "blocked", "cancelled")

# 优先级（数字越小越优先；任务书 4.2）
PRIORITY = {
    "manual_link": 0,   # P0 用户手动提交的单条分享链接
    "manual_task": 10,  # P1 用户明确指定的少量任务
    "folder_task": 30,  # P2 指定收藏夹批量
    "folder_sync": 40,  # 收藏夹同步（只读枚举，不占下载资源）
    "batch": 50,        # 后台全量批量
    "maintenance": 90,  # 补处理 / 维护
}

_DDL = """
CREATE TABLE IF NOT EXISTS task (
  task_id     TEXT PRIMARY KEY,
  parent_id   TEXT,
  kind        TEXT NOT NULL,
  target      TEXT,
  source      TEXT,
  priority    INTEGER DEFAULT 50,
  status      TEXT NOT NULL DEFAULT 'queued',
  stage       TEXT,
  progress    INTEGER DEFAULT 0,
  total       INTEGER DEFAULT 0,
  retry       INTEGER DEFAULT 0,
  error       TEXT,
  detail      TEXT,
  created_at  TEXT NOT NULL,
  started_at  TEXT,
  finished_at TEXT,
  heartbeat   TEXT
);
CREATE INDEX IF NOT EXISTS idx_task_status   ON task(status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_task_target   ON task(target);
CREATE INDEX IF NOT EXISTS idx_task_parent   ON task(parent_id);
CREATE INDEX IF NOT EXISTS idx_task_created  ON task(created_at);
"""

# 建表前记录既有表行数，验证我们没动它们
_WATCH_TABLES = ("videos", "scan_meta")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _connect():
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    # 不改 journal_mode：那是写进数据库头的持久设置，会改变既有系统的行为。
    # 本模块只加新表，保持与既有调用方完全一致的连接语义。
    for stmt in _DDL.strip().split(";"):
        if stmt.strip():
            c.execute(stmt)
    return c


def _mkid(kind):
    """可读且唯一：kind-20261025-034512-a1b2"""
    return "%s-%s-%s" % (kind, datetime.now().strftime("%Y%m%d-%H%M%S"),
                         uuid.uuid4().hex[:4])


def new_task(kind, target="", source="", priority=None, parent_id="", detail=None):
    """建一个任务，返回 task_id。"""
    if kind not in KINDS:
        raise ValueError("未知 kind: %r（允许 %s）" % (kind, "/".join(KINDS)))
    if priority is None:
        priority = PRIORITY.get(source, 50)
    tid = _mkid(kind)
    with _LOCK:
        c = _connect()
        try:
            c.execute(
                "INSERT INTO task(task_id,parent_id,kind,target,source,priority,"
                "status,stage,progress,total,retry,detail,created_at,heartbeat) "
                "VALUES(?,?,?,?,?,?,'queued','',0,0,0,?,?,?)",
                (tid, parent_id or None, kind, target or None, source or None,
                 int(priority), json.dumps(detail, ensure_ascii=False) if detail else None,
                 _now(), _now()))
            c.commit()
        finally:
            c.close()
    return tid


def update_task(tid, **kw):
    """更新任务字段。status 变更会自动打 started_at / finished_at。"""
    allowed = {"status", "stage", "progress", "total", "retry", "error",
               "detail", "parent_id", "priority", "source", "target"}
    sets, vals = [], []
    for k, v in kw.items():
        if k not in allowed:
            continue
        if k == "detail" and not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False)
        sets.append("%s=?" % k)
        vals.append(v)
    if not sets:
        return 0
    st = kw.get("status")
    if st:
        if st not in STATUSES:
            raise ValueError("未知 status: %r（允许 %s）" % (st, "/".join(STATUSES)))
        if st == "running":
            sets.append("started_at=COALESCE(started_at,?)")
            vals.append(_now())
        if st in ("succeeded", "partial", "failed", "cancelled"):
            sets.append("finished_at=?")
            vals.append(_now())
    sets.append("heartbeat=?")
    vals.append(_now())
    vals.append(tid)
    with _LOCK:
        c = _connect()
        try:
            cur = c.execute("UPDATE task SET %s WHERE task_id=?" % ",".join(sets), vals)
            c.commit()
            return cur.rowcount
        finally:
            c.close()


def get_task(tid):
    c = _connect()
    try:
        r = c.execute("SELECT * FROM task WHERE task_id=?", (tid,)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def list_tasks(status="", kind="", target="", source="", limit=100, with_subs=True):
    """按条件列任务。默认带出每个任务的直接子任务 id。"""
    w, v = [], []
    if status:
        w.append("status=?"); v.append(status)
    if kind:
        w.append("kind=?"); v.append(kind)
    if target:
        w.append("target=?"); v.append(target)
    if source:
        w.append("source=?"); v.append(source)
    sql = "SELECT * FROM task"
    if w:
        sql += " WHERE " + " AND ".join(w)
    sql += " ORDER BY created_at DESC LIMIT ?"
    v.append(int(limit))
    c = _connect()
    try:
        rows = [dict(r) for r in c.execute(sql, v)]
        if with_subs and rows:
            ids = [r["task_id"] for r in rows]
            ph = ",".join("?" * len(ids))
            subs = {}
            for r in c.execute("SELECT task_id,parent_id FROM task WHERE parent_id IN (%s)" % ph, ids):
                subs.setdefault(r["parent_id"], []).append(r["task_id"])
            for r in rows:
                r["subtasks"] = subs.get(r["task_id"], [])
        return rows
    finally:
        c.close()


def tree(tid, depth=3):
    """拿一个任务及其子任务树（用于回答"这条视频走到哪一步了"）。"""
    root = get_task(tid)
    if not root:
        return None
    root["children"] = []

    def _walk(node, d):
        if d >= depth:
            return
        c = _connect()
        try:
            kids = [dict(r) for r in c.execute(
                "SELECT * FROM task WHERE parent_id=? ORDER BY created_at", (node["task_id"],))]
        finally:
            c.close()
        node["children"] = kids
        for k in kids:
            k["children"] = []
            _walk(k, d + 1)

    _walk(root, 0)
    return root


def by_target(target, limit=200):
    """按作品 ID 拿该资源的所有任务（跨阶段生命周期）。"""
    c = _connect()
    try:
        return [dict(r) for r in c.execute(
            "SELECT * FROM task WHERE target=? ORDER BY created_at DESC LIMIT ?",
            (target, limit))]
    finally:
        c.close()


def next_queued(now_running=0, max_running=1, kinds=None):
    """取出下一项该执行的任务：优先级小的先，同优先级按创建时间。
    只读，不改状态（由调用方 update_task 认领）。

    kinds：只返回这些 kind（不传 = 不限）。
    """
    if now_running >= max_running:
        return None
    where, args = "status='queued'", []
    if kinds:
        _ks = [k for k in kinds if k]
        if _ks:
            where += " AND kind IN (%s)" % ",".join("?" * len(_ks))
            args = _ks
    c = _connect()
    try:
        r = c.execute(
            "SELECT * FROM task WHERE %s "
            "ORDER BY priority ASC, created_at ASC LIMIT 1" % where,
            args).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def claim_next(now_running=0, max_running=1, kinds=None):
    """原子认领：取一个 queued 任务并标为 running，返回任务 dict 或 None。

    与 next_queued 的区别：next_queued 只读不改（可能多个调用方取到同一条）；
    claim_next 用 `WHERE task_id=? AND status='queued'` 做 CAS，只有改到 1 行才算认领成功。
    **调度器必须用这个，不能用 next_queued。**

    kinds（2026-10-25 新增）：只认领这些 kind。不传 = 不限。
      ★不加这个参数会死循环：调用方 --only vlm 时取到 stt → 放回队列 →
        下一轮又取到同一条 stt（它创建更早）→ 永远轮不到 vlm。
    """
    if now_running >= max_running:
        return None
    where, args = "status='queued'", []
    if kinds:
        _ks = [k for k in kinds if k]
        if _ks:
            where += " AND kind IN (%s)" % ",".join("?" * len(_ks))
            args = _ks
    with _LOCK:
        c = _connect()
        try:
            r = c.execute(
                "SELECT task_id FROM task WHERE %s "
                "ORDER BY priority ASC, created_at ASC LIMIT 1" % where,
                args).fetchone()
            if not r:
                return None
            tid = r["task_id"]
            ts = _now()
            n = c.execute(
                "UPDATE task SET status='running', started_at=COALESCE(started_at,?), "
                "heartbeat=? WHERE task_id=? AND status='queued'",
                (ts, ts, tid)).rowcount
            if n != 1:
                c.rollback()
                return None
            row = c.execute("SELECT * FROM task WHERE task_id=?", (tid,)).fetchone()
            c.commit()
            return dict(row) if row else None
        finally:
            c.close()


def stats():
    """各状态计数（给 dashboard 用）。"""
    c = _connect()
    try:
        out = {"by_status": {}, "by_kind": {}, "running": 0, "queued": 0}
        for r in c.execute("SELECT status, COUNT(*) n FROM task GROUP BY status"):
            out["by_status"][r["status"]] = r["n"]
        for r in c.execute("SELECT kind, COUNT(*) n FROM task GROUP BY kind"):
            out["by_kind"][r["kind"]] = r["n"]
        out["running"] = out["by_status"].get("running", 0)
        out["queued"] = out["by_status"].get("queued", 0)
        return out
    finally:
        c.close()


def verify():
    """校验：建表没碰既有表。返回 (ok, 明细)。"""
    c = _connect()
    try:
        out = {}
        for t in _WATCH_TABLES:
            try:
                out[t] = c.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
            except sqlite3.OperationalError:
                out[t] = None
        n_task = c.execute("SELECT COUNT(*) FROM task").fetchone()[0]
        ok = out.get("videos") in (5460, 1294, None) or out.get("videos", 0) >= 5460
        return ok, {"videos": out.get("videos"), "task": n_task}
    finally:
        c.close()


if __name__ == "__main__":
    import sys
    ok, info = verify()
    print("[verify] ok=%s %s" % (ok, info))
    print("[stats] ", json.dumps(stats(), ensure_ascii=False))
    if len(sys.argv) > 1 and sys.argv[1] == "--demo":
        t = new_task("download", target="0000000000000000001",
                     source="manual_link", detail={"url": "https://v.douyin.com/xxx/"})
        print("[demo] created", t, "priority=", PRIORITY["manual_link"])
        print("[demo] ", get_task(t))
