# -*- coding: utf-8 -*-
"""重取 13 条图文作品的【真图集】，并合成带配乐的轮播 mp4。

背景（2026-10-27 主人验收反馈）：
  媒体库里这几条显示为「一个软件图标」，点开只有声音、内容对不上。
  实测根因两条：
    ① 目录里的图是页面装饰图 —— 13 条笔记里 01.jpeg 全是 1.8KB、02.jpeg 2.5KB、
       03/04.jpeg 74.6KB，三条完全不同的笔记字节数一模一样 ⇒ 抓的是头像/图标/推荐位。
    ② 库里 video_path 指向 .mp3，面板把它当视频卡 → 打开只有音频，图集卡被去重掉。
  做法：
    a) 从 /note/<aid> 页取 RENDER_DATA 或轮播容器里的图集（_取图文集.mjs）
    b) 过滤掉头像/配乐封面，下载到 图文\\<aid>\\NN.jpg（旧装饰图移入 _旧装饰图\\）
    c) 用已有 mp3 作配乐，合成轮播 mp4 → 图文视频\\<aid>.mp4（面板按 aid 自动关联）
    d) ffprobe 验「有视频流 + 有音轨」，并把 video_path 指向新 mp4

用法：
  python _重取图文_真集.py --only 7697831058788621489   # 单条试
  python _重取图文_真集.py                            # 全部 13 条
  python _重取图文_真集.py --no-compose                # 只下图，不合成
"""
import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")
ASSET = os.path.join(HERE, "数据", "抖音资产.db")
SRC = r"J:\抖音视频\9123"
IMG_ROOT = os.path.join(SRC, "图文")
VID_ROOT = os.path.join(SRC, "图文视频")
LOG = os.path.join(HERE, "数据", "_重取图文.log")
REPORT = os.path.join(HERE, "数据", "_重取图文_报告.json")

AIDS = [
    "7482027664488860985", "7554081340221082919", "7584513425133653267",
    "7586622811951942964", "7608840902313174011", "7616343855684150713",
    "7615910256761910778", "7650844704058115561", "7668297064912986788",
    "7669086409391760497", "7696918976182053361", "7697831058788621489",
    "7698049723341877995",
]

FFPROBE = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffprobe.exe"
FFMPEG = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffmpeg.exe"
if not os.path.exists(FFMPEG):
    FFMPEG = shutil.which("ffmpeg") or ""
    FFPROBE = shutil.which("ffprobe") or ""

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 装饰图特征：头像、配乐封面、推荐位、图标
JUNK = re.compile(r"aweme-avatar|/aweme/100x100|biz_tag=.*music|music_cover|"
                  r"emoji|sprite|\.gif(\?|$)|/img/icon", re.I)


def say(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def probe(mp4):
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                            "stream=codec_type,codec_name,width,height:format=duration",
                            "-of", "json", mp4], capture_output=True, timeout=40)
        d = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
        sts = d.get("streams") or []
        v = next((s for s in sts if s.get("codec_type") == "video"), None)
        a = next((s for s in sts if s.get("codec_type") == "audio"), None)
        dur = float((d.get("format") or {}).get("duration") or 0)
        return {"v": bool(v), "a": bool(a),
                "w": (v or {}).get("width", 0), "h": (v or {}).get("height", 0),
                "vc": (v or {}).get("codec_name", ""), "dur": round(dur, 1)}
    except Exception:                            # noqa: BLE001
        return {"v": False, "a": False, "w": 0, "h": 0, "vc": "", "dur": 0}


def db_video_path(aid):
    try:
        con = sqlite3.connect("file:%s?mode=ro" % DB.replace("\\", "/"), uri=True)
        row = con.execute("select video_path,title from videos where aweme_id=?",
                          (aid,)).fetchone()
        con.close()
        return (row[0] if row else "", (row[1] if row else "") or "")
    except Exception:                            # noqa: BLE001
        return "", ""


def set_db_video_path(aid, path, note):
    con = sqlite3.connect(DB, timeout=20)
    try:
        con.execute("update videos set video_path=?, note=?, updated_at=datetime('now','localtime') "
                    "where aweme_id=?", (path, note, aid))
        con.commit()
    finally:
        con.close()


def fetch(url, dst, referer="https://www.douyin.com/"):
    tmp = dst + ".part"
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Referer": referer, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=90) as r, open(tmp, "wb") as f:
        got = 0
        while True:
            b = r.read(1 << 16)
            if not b:
                break
            f.write(b)
            got += len(b)
    if got < 2048:
        os.remove(tmp)
        raise RuntimeError("只下到 %d 字节，判为失败" % got)
    os.replace(tmp, dst)
    return got


def ego_images(aids):
    """批量取图集地址（一个 TaskSpace 连续 goto，省冷启）"""
    mjs = os.path.join(HERE, "_取图文集5.mjs")
    exe = None
    for c in (r"F:\Users\Administrator\.local\share\ego\active_version_dir\ego-browser.exe",
              "ego-browser"):
        if c == "ego-browser" or os.path.exists(c):
            exe = c
            break
    args = json.dumps({"aids": aids}, ensure_ascii=False)
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('file:///%s')" % (
                urllib.parse.quote(args, safe=""),
                mjs.replace("\\", "/")))
    r = subprocess.run([exe, "nodejs", "-e", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120 + 45 * len(aids),
                       env=dict(os.environ))
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    b, e = out.find("RESULT_JSON_BEGIN"), out.find("RESULT_JSON_END")
    if b < 0 or e <= b:
        raise RuntimeError("ego 没返回标记：%s" % out[:600])
    return json.loads(out[b + len("RESULT_JSON_BEGIN"):e].strip())


def pick_images(items):
    """从 ego 给的图集条目里挑出「作品图集」。

    ★ 2026-10-28 定案（实测判据，不要再改回去）：
      真图集 = 在 [class*="dySwiperSlide"] 内，竖屏大图（1242x1660 / 1206x1843 …）
      假图   = 右侧推荐列表 li.related-list-item 的封面，440x330 横图，
               且 URL 常含 image-cut-tos-priv
      **旧版「优先 image-cut」等于主动挑错图** —— 这就是 9~10 张别人的封面
      混进图集、主人看到「声音和图片不是一个作品」的直接原因。
      现在只看尺寸：短边 ≤340 的一律丢（封面/缩略图），横版小图也丢。
      ⚠️ 仍不许改写 URL：x-signature 覆盖整条路径，改一个字符就 403。
    """
    out = []
    for it in items:
        if isinstance(it, str):
            u, w, h = it, 0, 0
        else:
            u = it.get("u") or ""
            w = int(it.get("w") or 0)
            h = int(it.get("h") or 0)
        if not u or JUNK.search(u):
            continue
        if w and h and min(w, h) <= 340:
            continue
        if w and h and w > h and max(w, h) < 900:
            continue
        if u not in out:
            out.append(u)
    return out


def compose(aid, imgs, audio, dst, per_img=None):
    """图片轮播 → mp4；有音频就带上，无音频则静音"""
    adur = probe(audio)["dur"] if audio else 0
    n = len(imgs)
    if n == 0:
        return False, "无图"
    quick = 60.0
    if not adur or adur <= 1:
        adur = quick
    step = per_img or max(1.2, adur / n)
    lst = os.path.join(os.path.dirname(dst), "_concat_%s.txt" % aid)
    with open(lst, "w", encoding="utf-8") as f:
        for p in imgs:
            f.write("file '%s'\n" % p.replace("\\", "/").replace("'", "'\\''"))
            f.write("duration %.2f\n" % step)
        f.write("file '%s'\n" % imgs[-1].replace("\\", "/"))   # concat 要求末帧重复
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "concat", "-safe", "0", "-i", lst]
    if audio:
        cmd += ["-i", audio]
    cmd += ["-vf",
            # ★ 2026-10-28：图集现在是各条真实尺寸（1242x1660 / 1080x1440 / 1206x1843 …），
            #   concat 要求所有帧同尺寸，否则合成失败或画面错乱。
            #   统一用 720x1280 竖屏画布 + 等比缩放 + 黑边补齐。
            "scale=720:1280:force_original_aspect_ratio=decrease,"
            "pad=720:1280:(ow-iw)/2:(oh-ih)/2:black,"
            "format=yuv420p,setsar=1",
            "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24"]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-shortest"]
    cmd += ["-movflags", "+faststart", dst]
    r = subprocess.run(cmd, capture_output=True, timeout=1800)
    try:
        os.remove(lst)
    except OSError:
        pass
    if r.returncode != 0:
        return False, (r.stderr.decode("utf-8", "replace")[-300:] or "ffmpeg 失败")
    info = probe(dst)
    if not info["v"]:
        return False, "合成后无视频流"
    return True, "OK %dx%d %s %.1fs 音轨=%s" % (info["w"], info["h"], info["vc"],
                                                info["dur"], info["a"])


def find_audio(d):
    """该作品的配乐：目录内 mp3/m4a，或库里 video_path 指向的音频"""
    for f in sorted(os.listdir(d)):
        if f.lower().endswith((".mp3", ".m4a", ".aac", ".wav")):
            return os.path.join(d, f)
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--no-compose", action="store_true")
    ap.add_argument("--chunk", type=int, default=3)
    args = ap.parse_args()

    targets = [args.only] if args.only else AIDS
    if not FFMPEG:
        say("✗ 找不到 ffmpeg")
        return 2
    os.makedirs(VID_ROOT, exist_ok=True)

    rep = {}
    if os.path.exists(REPORT):
        try:
            rep = json.load(open(REPORT, encoding="utf-8"))
        except Exception:                        # noqa: BLE001
            rep = {}

    for base in range(0, len(targets), args.chunk):
        batch = targets[base:base + args.chunk]
        try:
            got = ego_images(batch)
        except Exception as ex:                  # noqa: BLE001
            say("✗ 取图集失败 %s：%s" % (batch, str(ex)[:200]))
            for a in batch:
                rep[a] = {"ok": False, "err": "ego: " + str(ex)[:150]}
            continue

        byaid = {str(r.get("aid")): r for r in (got.get("results") or [])}
        for aid in batch:
            info = byaid.get(aid) or {}
            imgs = pick_images(info.get("imgs") or [])
            d = os.path.join(IMG_ROOT, aid)
            vp, dbtitle = db_video_path(aid)
            say("── %s 取到 %d 张（via %s）库标题：%s"
                % (aid, len(imgs), info.get("via") or "-", (dbtitle or "")[:28]))
            if len(imgs) < 1:
                # ★ 2026-10-28：门槛从 2 降到 1。页面 JSON 证明有 2 张、但第 2 张
                #   懒加载不渲染（DOM 拿不到，JSON 的 URL 直连 403），于是这些条目
                #   原本被整条跳过 —— 结果是它们的 mp4 保持旧的「10 张别人封面」版本，
                #   那比只有 1 张真图糟糕得多。宁可少图，不能错图。
                rep[aid] = {"ok": False, "err": "一张真图都没取到：%s" % (info.get("err") or ""),
                            "imgs": len(imgs)}
                continue

            os.makedirs(d, exist_ok=True)
            # 旧装饰图先挪走（留证，不直接删）
            junkd = os.path.join(d, "_旧装饰图")
            old = [f for f in os.listdir(d) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
            if old:
                os.makedirs(junkd, exist_ok=True)
                for f in old:
                    try:
                        shutil.move(os.path.join(d, f), os.path.join(junkd, f))
                    except OSError:
                        pass

            saved, fail = [], 0
            for i, u in enumerate(imgs, 1):
                dst = os.path.join(d, "%02d.jpg" % i)
                try:
                    n = fetch(u, dst)
                    saved.append(dst)
                except Exception as ex:          # noqa: BLE001
                    fail += 1
                    say("   ✗ 第 %d 张失败：%s" % (i, str(ex)[:80]))
            say("   下载 %d/%d（失败 %d）" % (len(saved), len(imgs), fail))
            if len(saved) < 1:
                rep[aid] = {"ok": False, "err": "图片下载不足", "saved": len(saved)}
                continue

            if args.no_compose:
                rep[aid] = {"ok": True, "imgs": len(saved), "compose": "skipped"}
                continue

            # 配乐：优先库里那条 mp3，其次目录里的音频
            audio = vp if (vp.lower().endswith((".mp3", ".m4a", ".aac")) and os.path.exists(vp)) else ""
            if not audio:
                audio = find_audio(d)
            if audio and os.path.dirname(audio) != d:
                local = os.path.join(d, "音频" + os.path.splitext(audio)[1])
                if not os.path.exists(local):
                    try:
                        shutil.copy2(audio, local)
                    except OSError:
                        local = audio
                audio = local

            dst = os.path.join(VID_ROOT, aid + ".mp4")
            ok, msg = compose(aid, saved, audio, dst)
            if ok:
                set_db_video_path(aid, dst, "图文合成轮播（%d 图 + 配乐）" % len(saved))
                say("   ✓ 合成 %s  %s" % (aid + ".mp4", msg))
                rep[aid] = {"ok": True, "imgs": len(saved), "mp4": dst,
                            "audio": bool(audio), "probe": msg}
            else:
                say("   ✗ 合成失败：%s" % msg[:160])
                rep[aid] = {"ok": False, "err": "compose: " + msg[:200],
                            "imgs": len(saved)}

    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    okn = sum(1 for v in rep.values() if v.get("ok"))
    say("======== 完成：成功 %d / %d，报告 %s" % (okn, len(rep), REPORT))
    return 0


if __name__ == "__main__":
    import urllib.parse                                # noqa: E402
    sys.exit(main())
