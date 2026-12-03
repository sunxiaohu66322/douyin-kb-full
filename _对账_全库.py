# -*- coding: utf-8 -*-
"""全库只读对账：查「文件真在硬盘上、但数据库说没下」的有多少。

背景（2026-10-26）：
  rescan 按【标题 norm】匹配磁盘（流水线台账.py:328），而 _scan_disk 从磁盘
  文件名反解析标题。三类对不上：
    ① .mp3（_scan_disk 可能只收 mp4）
    ② 标题含 # @ 落盘被清成 _
    ③ 长标题落盘被截断，截断点两边不同
  ⇒ 文件下了但状态还是 0。

  第 155 轮已加保护（L376）：有 video_path 且文件真在 → 不许降级成 0。
  但【历史数据】还没对账。

本脚本只读，不写任何东西。

用法：
  python _对账_全库.py            # 汇总
  python _对账_全库.py --detail   # 加明细（按收藏夹分组 + 前 N 条样例）
"""
import argparse
import os
import sqlite3
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")

VIDEO_EXT = (".mp4", ".mp3", ".m4a", ".webm", ".flv")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--limit", type=int, default=15)
    a = ap.parse_args()

    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row

    total = c.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    print("videos 总数: %d" % total)

    rows = c.execute(
        "SELECT aweme_id, title, folder_name, download_status, video_path "
        "FROM videos").fetchall()
    print("读出行数  : %d" % len(rows))

    # ① 状态=2 的
    done = [r for r in rows if int(r["download_status"] or 0) == 2]
    # ② 状态 != 2 但 video_path 有值
    has_path = [r for r in rows if int(r["download_status"] or 0) != 2
                and (r["video_path"] or "").strip()]
    # ③ 其中文件真在
    real = [r for r in has_path if os.path.exists(r["video_path"].strip())]
    # ④ 状态=2 但文件不在（反向问题）
    ghost = [r for r in done if (r["video_path"] or "").strip()
             and not os.path.exists(r["video_path"].strip())]

    print()
    print("════ 对账结果 ════")
    print("① download_status=2（已下）        : %d" % len(done))
    print("② 状态!=2 但 video_path 有值       : %d" % len(has_path))
    print("③ ★其中文件真在磁盘（记错账）      : %d   ← 应该改回 2" % len(real))
    print("④ 状态=2 但文件不在（幽灵记录）    : %d   ← 反向问题" % len(ghost))
    print()
    print("按 ③ 修正后，全库已下载将变为: %d" % (len(done) + len(real)))

    if not real and not ghost:
        print("\n两头都是 0，全库账目已经一致。")
        return 0

    if a.detail:
        print()
        print("════ ③ 按收藏夹分组 ════")
        g = defaultdict(int)
        for r in real:
            g[r["folder_name"] or "(空)"] += 1
        for k, n in sorted(g.items(), key=lambda x: -x[1]):
            print("  %-24s %d" % (k, n))

        print()
        print("════ ③ 前 %d 条样例 ════" % a.limit)
        for r in real[:a.limit]:
            ext = os.path.splitext(r["video_path"])[1]
            print("  %s  [%s]  %s" % (r["aweme_id"], ext,
                                      os.path.basename(r["video_path"])[:56]))

        if ghost:
            print()
            print("════ ④ 幽灵记录前 %d 条 ════" % a.limit)
            for r in ghost[:a.limit]:
                print("  %s  %s" % (r["aweme_id"], r["video_path"][:64]))

    print()
    print("[只读] 未写入任何东西。要修账请用 _回填_按清单.py（按 aid 精确映射）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
