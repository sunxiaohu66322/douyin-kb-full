# -*- coding: utf-8 -*-
"""按 video_path 回填：凡「库里有路径 + 文件真在 + 状态不是2」的一律改回 2。

与 _回填_按清单.py 的区别：
  _回填_按清单.py  依赖批下载清单（aid → path），只对「最近批下载」有效
  本脚本           直接扫库看 video_path，能修【历史数据】

依据：
  「库里有路径 且 文件真在磁盘」是比「按标题能匹配上」硬得多的证据
  （见 流水线台账.py:376 第 155 轮补的保护，本脚本是把它应用回历史数据）

用法：
  python _回填_按路径.py --dry      # 只看
  python _回填_按路径.py            # 真写（自动备份）
  python _回填_按路径.py --folder ai --dry   # 只处理某个收藏夹
"""
import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")
MIN_BYTES = 100 * 1024   # 低于此值视为下载碎片，不认（依据见下方注释）


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--folder", default="")
    ap.add_argument("--limit", type=int, default=12)
    a = ap.parse_args()

    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row

    sql = ("SELECT aweme_id,title,folder_name,download_status,video_path "
           "FROM videos WHERE download_status != 2")
    args = ()
    if a.folder:
        sql += " AND folder_name = ?"
        args = (a.folder,)
    rows = c.execute(sql, args).fetchall()
    print("待查 %d 条（download_status != 2%s）"
          % (len(rows), "，夹=" + a.folder if a.folder else "，全库"))

    todo, nofile = [], []
    for r in rows:
        p = (r["video_path"] or "").strip()
        if not p:
            nofile.append((r["aweme_id"], "", "无路径"))
            continue
        if not os.path.exists(p):
            nofile.append((r["aweme_id"], p, "文件不存在"))
            continue
        sz = os.path.getsize(p)
        # ★门槛 100KB：实测 85 个候选里 14 个是 19~70 KB 的碎片
        #   （全是 搜索_<aid>.mp4，下载中断留下的），文件头虽对但不完整。
        #   正常视频最小 147 KB，所以 100 KB 是安全的保守线。
        if sz < MIN_BYTES:
            nofile.append((r["aweme_id"], p, "文件过小 %dB" % sz))
            continue
        todo.append((r["aweme_id"], p, sz, r["folder_name"] or ""))

    print()
    print("★ 可回填 %d 条" % len(todo))
    print("  跳过   %d 条（无路径 / 文件不存在 / 过小）" % len(nofile))

    if nofile:
        from collections import Counter
        cc = Counter(x[2].split(" ")[0] for x in nofile)
        print("  跳过原因: %s" % dict(cc))
        for aid, p, why in nofile[:6]:
            print("     %s  %s  （%s）" % (aid, (p or "")[:56], why))

    if not todo:
        print("\n没有需要回填的。")
        return 0

    print()
    print("前 %d 条示例：" % a.limit)
    for aid, p, sz, fd in todo[:a.limit]:
        print("  %s  %7.2f MB  [%s]  %s"
              % (aid, sz / 1048576.0, fd[:10], os.path.basename(p)[:52]))

    # 按收藏夹分组
    from collections import defaultdict
    g = defaultdict(int)
    for _, _, _, fd in todo:
        g[fd or "(空)"] += 1
    print()
    print("按收藏夹分组：")
    for k, n in sorted(g.items(), key=lambda x: -x[1]):
        print("  %-22s %d" % (k, n))

    if a.dry:
        print()
        print("[dry] 未写入。去掉 --dry 真写。")
        return 0

    bak = DB + ".bak-回填路径-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(DB, bak)
    print()
    print("备份 → %s" % bak)

    n = 0
    with c:
        for aid, p, sz, fd in todo:
            c.execute(
                "UPDATE videos SET download_status=2, updated_at=?, "
                "note=COALESCE(note,'')||? WHERE aweme_id=?",
                (now(), " [按路径回填%s %.2fMB]" % (now(), sz / 1048576.0), aid))
            n += 1
    print("已回填 %d 条" % n)

    tot = c.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    dl = c.execute("SELECT COUNT(*) FROM videos WHERE download_status=2").fetchone()[0]
    print("现在全库已下载 %d / %d" % (dl, tot))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
