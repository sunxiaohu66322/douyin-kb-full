# -*- coding: utf-8 -*-
"""统计：网络运营技术夹里有多少「只有音频、没有画面」的文件。"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIST = os.path.join(HERE, "数据", "_纯音频清单.json")
FOLDER = "网络运营技术"

print("=" * 68)
print("一、离线纯音频清单里有什么")
print("=" * 68)
if os.path.exists(LIST):
    with open(LIST, "r", encoding="utf-8") as f:
        d = json.load(f)
    print("  文件: %s  %.1f KB" % (LIST, os.path.getsize(LIST) / 1024))
    print("  顶层类型:", type(d).__name__)
    if isinstance(d, dict):
        print("  顶层键:", list(d.keys())[:8])
        for k in list(d.keys())[:3]:
            v = d[k]
            print("    %s -> %s" % (k, (str(v)[:120])))
        # 常见形状：{"items": {...}} 或 {"纯音频": [...]}
        raw = d.get("items") or d.get("纯音频") or d.get("audio_only") or d
    else:
        raw = d
    if isinstance(raw, dict):
        n = len(raw)
        print("  条目数: %d" % n)
        sample = list(raw.items())[:3]
        for k, v in sample:
            print("    例: %s = %s" % (os.path.basename(k)[:56], v))
        inside = [k for k in raw if (FOLDER in k) or (os.sep + FOLDER in k)]
        print("  路径含「%s」的条目: %d" % (FOLDER, len(inside)))
    elif isinstance(raw, list):
        print("  条目数: %d" % len(raw))
        for x in raw[:3]:
            print("    例:", str(x)[:120])
else:
    print("  ★清单不存在:", LIST)

print()
print("=" * 68)
print("二、直接扫描该夹的 mp4：真去问 ffprobe")
print("=" * 68)
import importlib.util as ilu
sp = ilu.spec_from_file_location("ledger", os.path.join(HERE, "流水线台账.py"))
M = ilu.module_from_spec(sp)
sp.loader.exec_module(M)
c = M.connect()
rows = c.execute(
    "SELECT rowid, aweme_id, title FROM videos "
    "WHERE folder_name = ? AND COALESCE(download_status,0)=2", (FOLDER,)
).fetchall()
print("  该夹 download_status=2 的记录: %d" % len(rows))

VID_DIR = r"J:\抖音视频\9123"
files = []
for r in rows:
    t = (r["title"] or "").strip()
    if not t:
        continue
    for pat in ("2026-*.mp4",):
        pass
    # 直接按标题前缀匹配磁盘
    for nm in os.listdir(VID_DIR) if os.path.isdir(VID_DIR) else []:
        pass
# 更稳：直接扫目录，按文件名里的标题片段匹配（标题可能被截断）
disk = []
if os.path.isdir(VID_DIR):
    for nm in os.listdir(VID_DIR):
        if nm.lower().endswith(".mp4"):
            disk.append(os.path.join(VID_DIR, nm))
print("  磁盘 mp4 总数: %d" % len(disk))

head = set()
for r in rows:
    t = (r["title"] or "").strip()[:18]
    if t:
        head.add(t)
matched = [p for p in disk if any(("2026-" in os.path.basename(p)) and (os.path.basename(p)[11:11 + 18] in t or t in os.path.basename(p)) for t in head)]
print("  按标题匹配到的该夹文件: %d" % len(matched))

audio_only = []
video_ok = []
broken = []
for p in matched[:80]:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0", p],
            capture_output=True, timeout=20)
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        if out:
            video_ok.append(p)
        else:
            audio_only.append(p)
    except Exception:
        broken.append(p)

print()
print("  检查了 %d 个：有画面 %d ｜ ★只有音频 %d ｜ 探测失败 %d"
      % (min(80, len(matched)), len(video_ok), len(audio_only), len(broken)))
print()
if audio_only:
    print("  ★只有音频的那些（前 10 个，含大小/时长）：")
    for p in audio_only[:10]:
        mb = os.path.getsize(p) / 1048576.0 if os.path.exists(p) else 0
        print("    %-58s %.2fMB" % (os.path.basename(p)[:58], mb))
