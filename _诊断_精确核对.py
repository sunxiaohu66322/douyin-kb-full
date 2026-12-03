# -*- coding: utf-8 -*-
"""精确核对：那几个「只有音频」的文件到底是什么。"""
import json
import os
import subprocess

VID = r"J:\抖音视频\9123"

TARGETS = [
    "2026-10-26_20分钟，9860字",
    "2026-10-26_1688运营店铺透视同行数据",
    "2026-10-26_30岁以上不要做跨境电商",
    "2026-10-26_第 2 节课采集商品和店铺上新链接",
]

found = []
if os.path.isdir(VID):
    for nm in os.listdir(VID):
        if not nm.lower().endswith(".mp4"):
            continue
        for t in TARGETS:
            if t in nm:
                found.append(os.path.join(VID, nm))
                break

print("=" * 72)
print("精确核对 %d 个文件" % len(found))
print("=" * 72)

for p in found:
    sz = os.path.getsize(p) / 1048576.0
    print("\n■ %s" % os.path.basename(p)[:70])
    print("  大小 %.2f MB" % sz)
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=index,codec_type,codec_name,profile,width,height,r_frame_rate,duration,nb_frames,bit_rate",
         "-show_entries", "format=format_name,duration,size,bit_rate,nb_streams",
         "-of", "json", p],
        capture_output=True, timeout=60)
    try:
        j = json.loads((r.stdout or b"").decode("utf-8", "replace"))
    except Exception:
        print("  解析失败:", (r.stdout or b"")[:160], (r.stderr or b"")[:160])
        continue
    fm = j.get("format") or {}
    st = j.get("streams") or []
    print("  format  = %s  nb_streams=%s  dur=%s  bitrate=%s"
          % (fm.get("format_name"), fm.get("nb_streams"),
             fm.get("duration"), fm.get("bit_rate")))
    for s in st:
        print("  stream#%s %-6s codec=%-10s profile=%-8s %sx%s fps=%s dur=%s br=%s"
              % (s.get("index"), s.get("codec_type"), s.get("codec_name"),
                 s.get("profile") or "-", s.get("width") or "-", s.get("height") or "-",
                 s.get("r_frame_rate") or "-", s.get("duration") or "-",
                 s.get("bit_rate") or "-"))
    kinds = [s.get("codec_type") for s in st]
    if "video" not in kinds:
        # 再跑一次 packet 级统计：有些文件 moov 里没写 video，但数据里其实有
        r2 = subprocess.run(
            ["ffprobe", "-v", "error", "-show_packets",
             "-show_entries", "packet=codec_type", "-of", "csv=p=0", p],
            capture_output=True, timeout=90)
        txt = (r2.stdout or b"").decode("utf-8", "replace")
        from collections import Counter
        cnt = Counter(x.strip() for x in txt.splitlines() if x.strip())
        print("  ★无 video 流；packet 级统计 = %s" % dict(cnt))
    else:
        print("  ✓ 有 video 流")

print()
print("=" * 72)
print("对照：同一目录里一个确定正常的文件")
print("=" * 72)
ok = None
for nm in sorted(os.listdir(VID)) if os.path.isdir(VID) else []:
    if nm.lower().endswith(".mp4") and nm.startswith("2026-10-26_"):
        p = os.path.join(VID, nm)
        if os.path.getsize(p) > 3 * 1048576:
            ok = p
            break
if ok:
    print("  %s" % os.path.basename(ok)[:70])
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,width,height", "-of", "json", ok],
        capture_output=True, timeout=60)
    try:
        j = json.loads((r.stdout or b"").decode("utf-8", "replace"))
        for s in j.get("streams") or []:
            print("    %-6s %s %sx%s" % (s.get("codec_type"), s.get("codec_name"),
                                          s.get("width") or "-", s.get("height") or "-"))
    except Exception as e:
        print("    解析失败", e)
