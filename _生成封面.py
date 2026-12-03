# -*- coding: utf-8 -*-
"""批量给视频抽第一帧当封面。

背景（2026-10-26 实测）：
  · media 库 cover 空 95.3%（1430/1500）
  · videos 表没有 cover 列
  · 磁盘 1642 个 mp4，封面 0 张
  ⇒ 不是生成失败，是从没生成过

修法：ffmpeg 抽第 0.5 秒那一帧，缩到 360 宽，存 <同目录>\_封面\<同名>.jpg
     实测 1.59 秒/条 / 17 KB；1642 条约 44 分钟
     ★视频首帧天然不会张冠李戴（比图文那边的封面可信度高）

配套：抖音面板路由.py 的 _auto_cover(vp) 会自动读这个目录，
     所以生成完无需改库、无需重启即生效。

用法：
  python _生成封面.py --limit 20        # 先试 20 条
  python _生成封面.py                  # 全量
  python _生成封面.py --dry            # 只看要生成多少
  python _生成封面.py --overwrite      # 已存在的也重做
"""
import argparse
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

VID = r"J:\抖音视频\9123"
COV_SUB = "_封面"
FFMPEG_CANDIDATES = [
    r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffmpeg.exe",
    r"C:\ffmpeg\bin\ffmpeg.exe",
    r"J:\AI\llama.cpp\ffmpeg.exe",
]


def find_ffmpeg():
    for p in FFMPEG_CANDIDATES:
        if os.path.exists(p):
            return p
    import shutil
    return shutil.which("ffmpeg") or ""


def one(ff, mp4, cov_dir, overwrite=False, width=360):
    """抽一帧存 jpg。

    ★2026-10-26 实测补丁：-ss 0.5 对某些视频会失败
      （ffmpeg 报 "Output file does not contain any stream" —— 0.5 秒处还没到第一帧，
        常见于开头有黑屏/静音段，或首帧时间戳 > 0.5s 的片子）。
      修法：先试 0.5s；失败就退到 0s（纯取第一帧）。两条都失败才记 fail。
    """
    stem = os.path.splitext(os.path.basename(mp4))[0]
    out = os.path.join(cov_dir, stem + ".jpg")
    if not overwrite and os.path.exists(out) and os.path.getsize(out) > 512:
        return ("skip", stem, 0, os.path.getsize(out), 0.0)
    t0 = time.time()
    last_err = ""
    for ss in ("0.5", "0"):
        cmd = [ff, "-y", "-v", "error"]
        if ss != "0":
            cmd += ["-ss", ss]
        cmd += ["-i", mp4, "-frames:v", "1",
                "-vf", "scale=%d:-2" % width, "-q:v", "5", out]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=60)
            if os.path.exists(out) and os.path.getsize(out) > 512:
                return ("ok", stem, 0, os.path.getsize(out), time.time() - t0)
            last_err = (r.stderr or b"")[:120].decode("utf-8", "replace").strip()
            # 清掉可能的 0 字节残file，免得被下游当成"已有封面"
            if os.path.exists(out) and os.path.getsize(out) <= 512:
                try:
                    os.remove(out)
                except Exception:
                    pass
        except Exception as ex:
            last_err = str(ex)[:100]
    return ("fail:" + (last_err or "unknown"), stem, 0, 0, time.time() - t0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--dir", default=VID)
    a = ap.parse_args()

    ff = find_ffmpeg()
    if not ff:
        print("FAIL 找不到 ffmpeg")
        return 1
    print("ffmpeg : %s" % ff)
    print("源目录 : %s" % a.dir)

    if not os.path.isdir(a.dir):
        print("FAIL 目录不存在")
        return 1

    cov_dir = os.path.join(a.dir, COV_SUB)
    mp4s = []
    for root, dirs, files in os.walk(a.dir):
        if os.path.basename(root) == COV_SUB:
            continue
        for f in files:
            if f.lower().endswith(".mp4"):
                mp4s.append(os.path.join(root, f))
    mp4s.sort()
    print("mp4 总数: %d" % len(mp4s))

    if a.dry:
        todo = [p for p in mp4s
                if a.overwrite or not (
                    os.path.exists(os.path.join(cov_dir,
                                                os.path.splitext(os.path.basename(p))[0] + ".jpg")))]
        print("待生成: %d ｜ 已有: %d" % (len(todo), len(mp4s) - len(todo)))
        print("预估耗时: 约 %.1f 分钟（1.6 秒/条 / %d 并发）"
              % (len(todo) * 1.6 / 60.0 / max(1, a.workers), a.workers))
        return 0

    os.makedirs(cov_dir, exist_ok=True)
    if a.limit:
        mp4s = mp4s[:a.limit]
        print("★只处理前 %d 条" % len(mp4s))

    t0 = time.time()
    ok = skip = fail = 0
    fails = []
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        futs = {ex.submit(one, ff, p, cov_dir, a.overwrite): p for p in mp4s}
        for i, fu in enumerate(as_completed(futs), 1):
            st, stem, _, size, dt = fu.result()
            if st == "ok":
                ok += 1
                print("[%d/%d] OK   %5.1fKB %.1fs  %s" % (i, len(mp4s), size / 1024.0, dt, stem[:44]))
            elif st == "skip":
                skip += 1
            else:
                fail += 1
                fails.append((stem, st))
                if len(fails) <= 8:
                    print("[%d/%d] FAIL %s  %s" % (i, len(mp4s), stem[:36], st[:90]))

    dt = time.time() - t0
    total = len(os.listdir(cov_dir)) if os.path.isdir(cov_dir) else 0
    print()
    print("=" * 50)
    print("新生成 %d ｜ 已存在跳过 %d ｜ 失败 %d" % (ok, skip, fail))
    print("耗时 %.1f 分钟" % (dt / 60.0))
    print("_封面 目录现有 %d 个 jpg" % total)
    if fails:
        print("失败样例（前 8）:")
        for s, r in fails[:8]:
            print("  %s  %s" % (s[:50], r[:80]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
