# -*- coding: utf-8 -*-
"""日志读取器 —— 主人和 AI 共用同一个查询入口

主人 2026-10-23 原话：
  「在日志系统中加入时间戳，这样我起码知道什么时间卡在哪了。
    然后这套日志系统最好你也能读取的到，方便后续修复」

它回答三类问题：
  1. 现在卡在哪、多久没动了        → stuck
  2. 某个时间点之后发生了什么      → since 17:00
  3. 搜关键词 / 只看错误           → grep 风控 / errors

用法：
  python 日志.py                       # = stuck（默认最关心的事）
  python 日志.py tail 60               # 最近 60 行
  python 日志.py since 17:20           # 今天 17:20 之后
  python 日志.py grep 风控 登录        # 多词 AND
  python 日志.py errors                # 失败/错误/警告/超时
  python 日志.py files                 # 列出全部日志及大小
  python 日志.py --file 流水-下载-20261023.log tail 50   # 指定文件

设计约束：
  · 只读，从不写/改日志文件
  · 大文件只从尾部读（默认 400KB 窗口），不会一次吃进几百 MB
  · 输出里保留原始时间戳，AI 才能算「卡了多久」
"""
import os
import re
import sys
import argparse
from datetime import datetime, date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")

# 日志优先级：正在写的流水日志最有用
PREFERRED = ("流水-下载-", "流水-转写-", "挂机下载-", "_all_", "抖音工位")

TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})\]")
BATCH_RE = re.compile(r"^=+\s*(\d{2}:\d{2}:\d{2})\s+开始")
ERR_WORDS = ("失败", "错误", "警告", "超时", "异常", "Traceback", "ERROR", "WARN",
             "FAIL", "拒绝", "风控", "不可用", "跳过")


def _candidates():
    if not os.path.isdir(LOG_DIR):
        return []
    out = []
    for n in os.listdir(LOG_DIR):
        if not n.endswith(".log"):
            continue
        p = os.path.join(LOG_DIR, n)
        try:
            out.append((os.path.getmtime(p), n, os.path.getsize(p)))
        except OSError:
            continue
    return sorted(out, reverse=True)


def pick_latest():
    """优先挑「流水-下载」，其次按修改时间最新。返回 (path, name, size, mtime)。"""
    cands = _candidates()
    if not cands:
        return None
    for pref in PREFERRED:
        for mt, n, sz in cands:
            if n.startswith(pref):
                p = os.path.join(LOG_DIR, n)
                return p, n, sz, mt
    mt, n, sz = cands[0]
    return os.path.join(LOG_DIR, n), n, sz, mt


def read_lines(path, max_bytes=400_000):
    """从尾部读，避免把几百 MB 一次吃进内存。"""
    size = os.path.getsize(path)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        if size > max_bytes:
            f.seek(size - max_bytes)
            f.readline()                      # 丢弃被截断的半行
        return [x.rstrip() for x in f if x.strip()]


def line_ts(line):
    """返回这一行的时间；没有时间戳就返回 None（不猜）。"""
    m = TS_RE.match(line)
    if m:
        try:
            return datetime.strptime(m.group(1) + " " + m.group(2),
                                     "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    m = BATCH_RE.match(line)
    if m:                                      # 批次头只有 HH:MM:SS，补今天日期
        try:
            return datetime.combine(date.today(),
                                    datetime.strptime(m.group(1), "%H:%M:%S").time())
        except ValueError:
            return None
    return None


def last_ts(lines):
    """往回找最近一个带时间戳的行 —— 尾部可能是一串没时间的老输出。"""
    for ln in reversed(lines):
        t = line_ts(ln)
        if t:
            return t, ln
    return None, None


def human_gap(sec):
    if sec < 90:
        return "%.0f 秒" % sec
    if sec < 5400:
        return "%.1f 分钟" % (sec / 60)
    return "%.1f 小时" % (sec / 3600)


def cmd_stuck(path, name, size, mtime):
    lines = read_lines(path)
    if not lines:
        print("%s：空文件" % name)
        return 0
    t, tline = last_ts(lines)
    now = datetime.now()
    age_file = now.timestamp() - mtime
    print("日志：%s（%.0f KB，最后写入 %s）"
          % (name, size / 1024, datetime.fromtimestamp(mtime).strftime("%m-%d %H:%M:%S")))
    print("总行数（尾部窗口）：%d" % len(lines))
    if t:
        print("最后一条带时间的记录：%s" % t.strftime("%m-%d %H:%M:%S"))
        print("距现在：%s" % human_gap((now - t).total_seconds()))
        print("那条内容是：%s" % tline[:160])
    else:
        print("最后一条带时间的记录：未找到（这文件里没有可识别的时间戳）")
    print("文件最后被写：%s 前" % human_gap(age_file))
    running = age_file < 120
    print("判定：%s" % ("还在写（2 分钟内有新行）" if running
                       else "已停止写入（超过 2 分钟没有新行）"))
    print("─" * 60)
    for ln in lines[-12:]:
        print("  " + ln[:150])
    return 0


def cmd_tail(path, n):
    for ln in read_lines(path)[-n:]:
        print(ln)
    return 0


def cmd_since(path, hhmm):
    hh, _, mm = hhmm.partition(":")
    try:
        cutoff = datetime.combine(date.today(),
                                  datetime.strptime("%s:%s" % (hh, mm or "00"),
                                                    "%H:%M").time())
    except ValueError:
        print("时间格式要写成 17:20")
        return 1
    shown = 0
    for ln in read_lines(path):
        t = line_ts(ln)
        if t and t >= cutoff:
            print(ln)
            shown += 1
    print("── %s 之后共 %d 行 ──" % (cutoff.strftime("%H:%M"), shown), file=sys.stderr)
    return 0


def cmd_grep(path, words, ignore_case=True):
    if ignore_case:
        words = [w.lower() for w in words]
    shown = 0
    for ln in read_lines(path):
        hay = ln.lower() if ignore_case else ln
        if all(w in hay for w in words):
            print(ln)
            shown += 1
    print("── 命中 %d 行（条件：%s 同时出现）──" % (shown, " + ".join(words)),
          file=sys.stderr)
    return 0


def cmd_errors(path, n=120):
    hits = [ln for ln in read_lines(path) if any(w in ln for w in ERR_WORDS)]
    for ln in hits[-n:]:
        print(ln)
    print("── 疑似问题行 %d 条（显示最后 %d 条）──" % (len(hits), min(n, len(hits))),
          file=sys.stderr)
    return 0


def cmd_files():
    cands = _candidates()
    if not cands:
        print("没有日志文件：%s" % LOG_DIR)
        return 1
    print("%-42s %10s  %s" % ("文件", "大小", "最后写入"))
    for mt, n, sz in cands:
        print("%-42s %10s  %s" % (n, "%.0f KB" % (sz / 1024),
                                  datetime.fromtimestamp(mt).strftime("%m-%d %H:%M:%S")))
    return 0


def main():
    ap = argparse.ArgumentParser(add_help=True, description="日志读取器（只读）")
    ap.add_argument("--file", default=None, help="指定日志文件名（默认自动挑最新的流水日志）")
    ap.add_argument("cmd", nargs="?", default="stuck",
                    choices=["stuck", "tail", "since", "grep", "errors", "files"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("-n", type=int, default=None, help="tail/errors 的行数")
    a = ap.parse_args()

    if a.cmd == "files":
        return cmd_files()

    if a.file:
        path = os.path.join(LOG_DIR, a.file) if not os.path.isabs(a.file) else a.file
        if not os.path.exists(path):
            print("找不到日志：%s" % path)
            return 1
        name, size, mtime = a.file, os.path.getsize(path), os.path.getmtime(path)
    else:
        got = pick_latest()
        if not got:
            print("没有日志文件：%s" % LOG_DIR)
            return 1
        path, name, size, mtime = got

    if a.cmd == "stuck":
        return cmd_stuck(path, name, size, mtime)
    if a.cmd == "tail":
        return cmd_tail(path, a.n or (int(a.args[0]) if a.args else 40))
    if a.cmd == "since":
        if not a.args:
            print("用法：python 日志.py since 17:20")
            return 1
        return cmd_since(path, a.args[0])
    if a.cmd == "grep":
        if not a.args:
            print("用法：python 日志.py grep 风控 登录")
            return 1
        return cmd_grep(path, a.args)
    if a.cmd == "errors":
        return cmd_errors(path, a.n or 120)
    return 0


if __name__ == "__main__":
    sys.exit(main())
