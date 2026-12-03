# -*- coding: utf-8 -*-
"""阶段五：下载 → STT → 视频理解 → 知识入库 的自动衔接（任务生成 + 状态分类）。

设计依据（V3.0 任务书 5.3）：
  下载成功后进入 STT 队列；STT 成功后再进入视频理解队列。
  明确区分：等待处理 / 正在处理 / 处理成功 / 无语音或语音不足 /
           处理失败 / 被环境阻塞 / 不适用该阶段的资源
  图文作品不应被错误标记为视频转写失败。无语音作品也不应无限重试。

状态取值约定（2026-10-25 扩展，向后兼容）：
  0 = 待办      1 = 处理中    2 = 完成
  3 = 不适用（无语音 / 图文 / 跳过）—— ★不再重试
  4 = 失败（可重试，但要有次数上限）
  ★既有代码全部只判 ==2 或 =2（已 grep 确认），加 3/4 不破坏任何现有统计。

用法：
  python 阶段五_衔接.py                 # 只读统计
  python 阶段五_衔接.py --enqueue       # 建任务（幂等）
  python 阶段五_衔接.py --enqueue --limit 50
"""
import os
import sys
import json
import sqlite3
import argparse
import importlib
import importlib.util
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "数据", "knowledge_pipeline.db")

# 各阶段的状态列
STAGE_COL = {"stt": "subtitle_status",
             "vlm": "vlm_status",
             "knowledge": "knowledge_status"}
STAGE_PATH_COL = {"stt": "subtitle_path",
                  "vlm": "vlm_path",
                  "knowledge": "knowledge_path"}
STAGE_SOURCE_PATH = {"stt": "video_path",
                     "vlm": "subtitle_path",
                     "knowledge": "vlm_path"}

# 完成 / 不适用（都算"不用再做"）
DONE_VALUES = (2, 3)


def _tl():
    try:
        sp = importlib.util.spec_from_file_location(
            "task_ledger", os.path.join(HERE, "任务台账.py"))
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        return m
    except Exception:
        return None


def _connect(ro=True):
    if ro:
        return sqlite3.connect("file:" + DB_PATH.replace("\\", "/") + "?mode=ro", uri=True)
    return sqlite3.connect(DB_PATH, timeout=20)


def scan():
    """只读统计：每阶段的待办/处理中/完成/不适用/失败，以及"前置文件存在"筛后数。"""
    c = _connect(True)
    c.row_factory = sqlite3.Row
    out = {}
    try:
        for stage, col in STAGE_COL.items():
            src = STAGE_SOURCE_PATH[stage]
            # 前置条件
            if stage == "stt":
                pre = "download_status=2"
            elif stage == "vlm":
                pre = "subtitle_status=2"
            else:
                pre = "vlm_status=2"

            def _cnt(extra):
                sql = "select count(*) from videos where %s and (%s)" % (pre, extra)
                return c.execute(sql).fetchone()[0]

            # 按状态值分布
            dist = {}
            for r in c.execute(
                    "select %s v, count(*) n from videos where %s group by %s"
                    % (col, pre, col)):
                dist[r["v"]] = r["n"]
            todo = dist.get(0, 0) + dist.get(None, 0)
            doing = dist.get(1, 0)
            done = dist.get(2, 0)
            skip = dist.get(3, 0)
            fail = dist.get(4, 0)

            # 待办里前置文件真实存在的（没文件不能做）
            rows = c.execute(
                "select aweme_id,%s as src from videos where %s and (%s is null or %s not in (2,3))"
                % (src, pre, col, col)).fetchall()
            ready = sum(1 for r in rows if r["src"] and os.path.exists(r["src"]))

            out[stage] = {"pre": pre, "todo": todo, "doing": doing, "done": done,
                          "skip": skip, "fail": fail, "ready": ready,
                          "dist": dist}
    finally:
        c.close()
    return out


def pending_rows(stage, limit=None, only_ready=True):
    """取某阶段待办的作品（前置文件存在才返回）。"""
    col = STAGE_COL[stage]
    src = STAGE_SOURCE_PATH[stage]
    pre = {"stt": "download_status=2",
           "vlm": "subtitle_status=2",
           "knowledge": "vlm_status=2"}[stage]
    sql = ("select aweme_id,title,%s as src from videos "
           "where %s and (%s is null or %s not in (2,3)) "
           "order by publish_time desc, aweme_id desc" % (src, pre, col, col))
    c = _connect(True)
    c.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in c.execute(sql)]
    finally:
        c.close()
    if only_ready:
        rows = [r for r in rows if r["src"] and os.path.exists(r["src"])]
    if limit:
        rows = rows[:limit]
    return rows


def enqueue(kinds=("stt", "vlm", "knowledge"), limit=None, priority=50):
    """为各阶段待办建 task（幂等：已有未完成的同 kind+target 就跳过）。"""
    T = _tl()
    if not T:
        return {"ok": False, "error": "任务台账.py 加载失败"}
    # 已有未完成任务
    existing = set()
    for t in T.list_tasks(limit=5000, with_subs=False):
        if t["status"] in ("queued", "running", "paused"):
            existing.add((t["kind"], t["target"] or ""))
    res = {}
    for kind in kinds:
        rows = pending_rows(kind, limit=limit)
        made, skip = 0, 0
        for r in rows:
            key = (kind, r["aweme_id"])
            if key in existing:
                skip += 1
                continue
            T.new_task(kind, target=r["aweme_id"], source="batch", priority=priority,
                       detail={"src": r["src"], "title": (r["title"] or "")[:60]})
            existing.add(key)
            made += 1
        res[kind] = {"ready": len(rows), "created": made, "skipped": skip}
    return {"ok": True, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "result": res, "stats": T.stats()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--enqueue", action="store_true", help="建任务（默认只统计）")
    ap.add_argument("--limit", type=int, default=0, help="每阶段最多建多少条")
    ap.add_argument("--priority", type=int, default=50)
    ap.add_argument("--only", default="", help="只做这些阶段，逗号分隔")
    a = ap.parse_args()

    if not a.enqueue:
        s = scan()
        print("=== 阶段五各段状态（只读）===")
        for k in ("stt", "vlm", "knowledge"):
            v = s[k]
            print("  %-10s 前置=%-22s 待办=%-5d(可做 %d) 处理中=%-3d 完成=%-4d 不适用=%-3d 失败=%d"
                  % (k, v["pre"], v["todo"], v["ready"], v["doing"],
                     v["done"], v["skip"], v["fail"]))
            print("             状态分布: %s" % v["dist"])
        return

    kinds = [x.strip() for x in a.only.split(",") if x.strip()] or \
            ["stt", "vlm", "knowledge"]
    r = enqueue(kinds, limit=(a.limit or None), priority=a.priority)
    print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
