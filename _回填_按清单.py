# -*- coding: utf-8 -*-
"""用批下载清单回填 videos 表 —— 修「文件下了但 rescan 没认」。

背景（2026-10-26 实测）：
  流水线台账.py:328  rescan 是【按标题 norm 匹配】
      k = norm(r.get("title") or "")
      d = disk.get(k, {})
  而 _scan_disk 从【磁盘文件名】反解析标题。
  两边 norm 后不一致 → 认不出。表现：
     · .mp3 文件（_scan_disk 可能只收 mp4）
     · 标题含 # @ 等符号，落盘时被清成 _
     · 标题被截断

  但批下载清单里存着【aid → 绝对路径】的精确映射，比标题可靠。

用法：
  python _回填_按清单.py 网络运营技术 --dry     # 只看
  python _回填_按清单.py 网络运营技术           # 真写
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--mix", default="")
    a = ap.parse_args()

    mix = a.mix or os.path.join(HERE, "数据", "批下_%s.json" % a.folder)
    if not os.path.exists(mix):
        print("FAIL 清单不存在：%s" % mix)
        return 1
    d = json.load(open(mix, encoding="utf-8"))
    ok = d.get("ok") or {}
    print("清单 ok=%d  fail=%d" % (len(ok), len(d.get("fail") or {})))

    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    rows = {r["aweme_id"]: dict(r) for r in
            c.execute("SELECT aweme_id,download_status,video_path,folder_name,title "
                      "FROM videos WHERE folder_name=?", (a.folder,))}
    print("库内该夹 %d 条" % len(rows))

    todo = []
    missing = []
    for aid, v in ok.items():
        p = v.get("path") or ""
        if not p:
            continue
        r = rows.get(aid)
        if r is None:
            missing.append((aid, p, "库内无此 aid"))
            continue
        if int(r["download_status"] or 0) == 2:
            continue
        if not os.path.exists(p):
            missing.append((aid, p, "磁盘不存在"))
            continue
        todo.append((aid, p, float(v.get("mb") or 0)))

    print()
    print("可回填 %d 条" % len(todo))
    print("跳过   %d 条（库内无此 aid 或磁盘不存在）" % len(missing))
    for aid, p, why in missing[:10]:
        print("   跳过 %s  %s  （%s）" % (aid, p[:64], why))

    if not todo:
        print("\n没有需要回填的。")
        return 0

    print("\n前 10 条示例：")
    for aid, p, mb in todo[:10]:
        print("  %s  %6.2f MB  %s" % (aid, mb, os.path.basename(p)[:60]))

    if a.dry:
        print("\n[dry] 未写入。去掉 --dry 真写。")
        return 0

    # 备份
    bak = os.path.join(HERE, "数据",
                       "knowledge_pipeline.db.bak-回填-%s" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    import shutil
    shutil.copy2(DB, bak)
    print("\n备份 → %s" % bak)

    n = 0
    with c:
        for aid, p, mb in todo:
            c.execute(
                "UPDATE videos SET download_status=2, video_path=?, updated_at=?, "
                "note=COALESCE(note,'')||? WHERE aweme_id=?",
                (p, now(), " [回填%s %.2fMB]" % (now(), mb), aid))
            n += 1
    print("已回填 %d 条" % n)

    dl = c.execute("SELECT COUNT(*) FROM videos WHERE folder_name=? AND download_status=2",
                   (a.folder,)).fetchone()[0]
    tot = c.execute("SELECT COUNT(*) FROM videos WHERE folder_name=?", (a.folder,)).fetchone()[0]
    print("现在该夹已下载 %d / %d" % (dl, tot))
    return 0


if __name__ == "__main__":
    sys.exit(main())
