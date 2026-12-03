# -*- coding: utf-8 -*-
"""抖音图文作品 → 视频

把「多张图片 + 可选音频」的图文作品合成一个 mp4，让它能像视频一样被浏览、播放。
产物默认落在源目录同级的 图文视频/ 下，文件名沿用作品目录名。

用法：
  python 图文转视频.py --root "J:\\抖音视频\\9123\\图文" --test 1
  python 图文转视频.py --root "J:\\抖音视频\\9123\\图文" --all
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageOps

FFMPEG = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffmpeg.exe"
FFPROBE = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffprobe.exe"
NOWIN = 0x08000000


def _rmtree(p):
    try:
        shutil.rmtree(p, ignore_errors=True)
    except Exception:
        pass

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
AUD_EXT = {".mp3", ".m4a", ".aac", ".wav", ".ogg"}
SEC_PER_IMAGE = 3.0          # 无音频时每张图停留
MAX_SECONDS = 90.0           # 有音频时上限


def natural_key(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def ffprobe_dur(path):
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, timeout=30, creationflags=NOWIN)
        return float((r.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def probe_size(path):
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", path],
            capture_output=True, text=True, timeout=30, creationflags=NOWIN)
        w, h = (r.stdout.strip().split("x") + ["0", "0"])[:2]
        return int(w), int(h)
    except Exception:
        return 0, 0


def safe_name(name, limit=120):
    s = re.sub(r'[\\/:*?"<>|]', "_", name).strip()
    s = s.rstrip(". ")
    return (s[:limit] or "untitled")


def collect(workdir):
    """返回 (图片列表, 音频路径或 None)"""
    imgs, aud = [], None
    for f in sorted(os.listdir(workdir), key=natural_key):
        p = os.path.join(workdir, f)
        if not os.path.isfile(p):
            continue
        e = os.path.splitext(f)[1].lower()
        if e in IMG_EXT:
            imgs.append(p)
        elif e in AUD_EXT and aud is None:
            aud = p
    return imgs, aud


def build(workdir, outdir, overwrite=False):
    name = os.path.basename(workdir.rstrip("\\/"))
    out = os.path.join(outdir, safe_name(name) + ".mp4")
    if os.path.exists(out) and not overwrite:
        return {"dir": name, "ok": True, "skip": True, "out": out}

    imgs, aud = collect(workdir)
    if not imgs:
        return {"dir": name, "ok": False, "err": "没有图片"}

    # 统一转 PNG 再合成。
    # 原因：抖音图文里大量 .webp / .jpeg，ffmpeg 自带解码器对这些文件错误率
    # 高达 0.7~0.9，超过默认 0.667 上限就直接判失败（实测 85 个里 20+ 个栽在这）。
    # PIL 解码稳定，顺便做 EXIF 旋转校正，免得竖图进视频躺平。
    tmpdir = tempfile.mkdtemp(prefix="t2v_")
    pngs, sizes = [], []
    try:
        for i, p in enumerate(imgs):
            try:
                im = Image.open(p)
                im = ImageOps.exif_transpose(im)
                im = im.convert("RGB")
                q = os.path.join(tmpdir, "%03d.png" % i)
                im.save(q, "PNG")
                pngs.append(q)
                sizes.append(im.size)
            except Exception:
                continue
    finally:
        pass

    if not pngs:
        _rmtree(tmpdir)
        return {"dir": name, "ok": False, "err": "图片全部解码失败"}

    ws, hs = zip(*sizes)
    W = max(max(ws), 720) // 2 * 2
    H = max(max(hs), 720) // 2 * 2

    audio_dur = ffprobe_dur(aud) if aud else 0.0
    if audio_dur > 0:
        per = min(MAX_SECONDS, audio_dur) / len(imgs)
        per = max(1.0, per)
    else:
        per = SEC_PER_IMAGE

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                     encoding="utf-8", newline="\n") as fh:
        for p in pngs:
            fh.write("file '%s'\n" % p.replace("\\", "/").replace("'", r"'\''"))
            fh.write("duration %.3f\n" % per)
        fh.write("file '%s'\n" % pngs[-1].replace("\\", "/").replace("'", r"'\''"))
        listfile = fh.name

    vf = ("scale=%d:%d:force_original_aspect_ratio=decrease,"
          "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,"
          "fps=30,format=yuv420p" % (W, H, W, H))
    cmd = [FFMPEG, "-hide_banner", "-v", "error", "-y",
           "-f", "concat", "-safe", "0", "-i", listfile]
    if aud:
        cmd += ["-i", aud, "-shortest", "-c:a", "aac", "-b:a", "128k"]
    cmd += ["-max_error_rate", "1.0",
            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-movflags", "+faststart", out]

    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900,
                           creationflags=NOWIN)
    finally:
        _rmtree(tmpdir)
        try:
            os.unlink(listfile)
        except OSError:
            pass

    if r.returncode != 0 or not os.path.exists(out):
        return {"dir": name, "ok": False, "err": (r.stderr or "")[-400:]}

    return {"dir": name, "ok": True, "out": out,
            "images": len(imgs), "audio": bool(aud),
            "dur": round(ffprobe_dur(out), 1),
            "mb": round(os.path.getsize(out) / 1024 / 1024, 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--test", type=int, default=0)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    a = ap.parse_args()

    root = os.path.abspath(a.root)
    outdir = a.out or os.path.join(os.path.dirname(root), "图文视频")
    os.makedirs(outdir, exist_ok=True)

    dirs = [os.path.join(root, d) for d in sorted(os.listdir(root), key=natural_key)
            if os.path.isdir(os.path.join(root, d))]
    dirs = [d for d in dirs if not os.path.basename(d).endswith((".old", ".bad"))]
    if a.test:
        dirs = dirs[:a.test]

    print("待处理 %d 个图文作品 → %s" % (len(dirs), outdir), flush=True)
    ok = fail = skip = 0
    results = []
    for i, d in enumerate(dirs, 1):
        r = build(d, outdir, a.overwrite)
        results.append(r)
        mark = "跳过" if r.get("skip") else ("OK" if r["ok"] else "失败")
        if r.get("skip"):
            skip += 1
        elif r["ok"]:
            ok += 1
            print("[%d/%d] %s  %d 图 %s %.1fs %.2fMB" % (
                i, len(dirs), mark, r["images"],
                "带音频" if r["audio"] else "无音频", r["dur"], r["mb"]), flush=True)
        else:
            fail += 1
            print("[%d/%d] %s  %s\n     %s" % (
                i, len(dirs), mark, r["dir"][:60], r.get("err", "")[:200]), flush=True)

    meta = os.path.join(outdir, "_清单.json")
    json.dump(results, open(meta, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n完成：成功 %d / 跳过 %d / 失败 %d" % (ok, skip, fail))
    print("清单：%s" % meta)


if __name__ == "__main__":
    main()
