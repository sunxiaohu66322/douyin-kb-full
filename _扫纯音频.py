# -*- coding: utf-8 -*-
"""扫一遍磁盘，生成「纯音频 mp4」离线清单。

为什么要有这个清单（2026-10-26 实测教训）：
  outlist 每条视频都调 _is_audio_only → 起一次 ffprobe 子进程
  1526 条 = 几分钟，接口直接 60 秒超时（favlist limit=8 都超时）
⇒ 改成一次扫出清单，之后只读 JSON，毫秒级

判据：ffprobe -show_entries stream=codec_type
      → 输出里没有 video、有 audio ⇒ 纯音频（抖音有些作品是纯音频配音，存成 .mp4）

用法：
  python _扫纯音频.py            # 全量扫（约 8~10 分钟，4 并发）
  python _扫纯音频.py --limit 30 # 先试 30 条
  python _扫纯音频.py --dry      # 只报数
"""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

VID = r"J:\抖音视频\9123"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "数据", "_纯音频清单.json")
FFPROBE = [
    r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffprobe.exe",
    r"C:\ffmpeg\bin\ffprobe.exe",
]


def find_ffprobe():
    for p in FFPROBE:
        if os.path.exists(p):
            return p
    import shutil
    return shutil.which("ffprobe") or ""


def probe(ff, mp4):
    try:
        r = subprocess.run(
            [ff, "-v", "error", "-show_entries", "stream=codec_type",
             "-of", "csv=p=0", mp4],
            capture_output=True, timeout=25)
        t = r.stdout.decode("utf-8", "replace").lower()
        if "video" in t:
            return ("has_video", mp4)
        if "audio" in t:
            return ("audio_only", mp4)
        return ("empty", mp4)
    except Exception as ex:
        return ("error:" + str(ex)[:60], mp4)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dir", default=VID)
    a = ap.parse_args()

    ff = find_ffprobe()
    if not ff:
        print("FAIL 找不到 ffprobe")
        return 1
    print("ffprobe : %s" % ff)

    mp4s = []
    for root, dirs, files in os.walk(a.dir):
        if os.path.basename(root) == "_封面":
            continue
        for f in files:
            if f.lower().endswith(".mp4"):
                mp4s.append(os.path.join(root, f))
    mp4s.sort()
    print("mp4 总数: %d" % len(mp4s))

    if a.dry:
        print("待扫: %d ｜ 预估 %.1f 分钟（4 并发）"
              % (len(mp4s), len(mp4s) * 1.2 / 60.0 / max(1, a.workers)))
        return 0

    if a.limit:
        mp4s = mp4s[:a.limit]
        print("★只扫前 %d 条" % len(mp4s))

    t0 = time.time()
    audio = []
    hasv = 0
    err = 0
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        futs = {ex.submit(probe, ff, p): p for p in mp4s}
        for i, fu in enumerate(as_completed(futs), 1):
            st, path = fu.result()
            if st == "audio_only":
                audio.append(path)
                print("[%d/%d] ♪纯音频 %s" % (i, len(mp4s), os.path.basename(path)[:44]))
            elif st == "has_video":
                hasv += 1
            else:
                err += 1
                if err <= 5:
                    print("[%d/%d] ? %s → %s" % (i, len(mp4s), os.path.basename(path)[:34], st[:60]))

    dt = time.time() - t0
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"scanned_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "total": len(mp4s), "audio_only": len(audio),
                   "has_video": hasv, "error": err,
                   "paths": sorted(audio)}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print()
    print("=" * 50)
    print("有视频 %d ｜ ★纯音频 %d ｜ 异常 %d" % (hasv, len(audio), err))
    print("耗时 %.1f 分钟" % (dt / 60.0))
    print("清单 → %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
