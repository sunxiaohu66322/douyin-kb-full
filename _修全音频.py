# -*- coding: utf-8 -*-
"""把「只有音轨」的抖音 mp4 修成真视频 —— 探测 + 重下，一遍过。

背景（2026-10-26）：
  「网络运营技术」整夹 379 条里 191 条 mp4 没画面。真因不是下载失败，是
  旧代码在抖音页面里 any 一命中就返回，而音轨（media-audio）往往比视频轨
  （media-video）先加载 ⇒ 恒拿下音轨 ⇒ 本地是 4MB 的音频 mp4。
  ego_取播放.mjs 已修（media-audio 只记 audSrc，不进 src；优先 avc1）。

本脚本做四件事（每条）：
  ① ego 取该作品的真实视轨地址（批量走一个 TaskSpace，省冷启）
  ② 有视轨 → 下载到原路径（原文件先改名 .old-audio-only 留证）
  ③ ffprobe 验「确实有 video 流」才落地；否则删临时文件并还原旧文件
  ④ 每条结果写 JSONL 日志，可断点续跑（状态文件里 ok/audio_only 的不再处理）

为什么「拿不到视轨」不等于失败：
  抖音有真·纯音频作品（播客/图文配乐）。ego 等满时间仍只有音轨时返回
  audioOnly=true ⇒ 本地那份音频 mp4 就是正确内容，标「真纯音频」不动它。

用法：
  python _修全音频.py --limit 2        # 先试 2 条（探测+下载+验流）
  python _修全音频.py                  # 全跑（默认后台）
  python _修全音频.py --probe-only     # 只探测不改文件
  python _修全音频.py --redo-failed    # 把上次 failed 的再试一遍
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

DATA = os.path.join(HERE, "数据")
CLS = os.path.join(DATA, "_网络运营技术分类.json")
STATE = os.path.join(DATA, "_修全音频_状态.json")
LOG = os.path.join(DATA, "_修全音频.log")
JSONL = os.path.join(DATA, "_修全音频_明细.jsonl")

FFPROBE_CANDS = [
    r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffprobe.exe",
    r"C:\ffmpeg\bin\ffprobe.exe",
]


def find_ffprobe():
    for p in FFPROBE_CANDS:
        if os.path.exists(p):
            return p
    import shutil
    return shutil.which("ffprobe") or ""


FFPROBE = find_ffprobe()


def say(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def probe_file(mp4):
    """返回 (has_video, width, height, codec, dur)"""
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_name,width,height:format=duration",
             "-of", "json", mp4],
            capture_output=True, timeout=30)
        d = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
        st = (d.get("streams") or [{}])[0]
        dur = float((d.get("format") or {}).get("duration") or 0)
        return (bool(st.get("codec_name")), st.get("width") or 0,
                st.get("height") or 0, st.get("codec_name") or "", dur)
    except Exception:                            # noqa: BLE001
        return (False, 0, 0, "", 0.0)


def download(url, dst, referer="https://www.douyin.com/"):
    """下载到 dst.part，验过 video 流才替换 dst。成功返回 (ok, msg, 详情)"""
    tmp = dst + ".part"
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/131.0.0.0 Safari/537.36"),
            "Referer": referer,
            "Accept": "*/*",
            "Range": "bytes=0-",
        })
        got = 0
        with urllib.request.urlopen(req, timeout=180) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 18)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
        has_v, w, h, codec, dur = probe_file(tmp)
        if not has_v:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return (False, "下载完但 ffprobe 无 video 流（%d 字节）" % got,
                    {"bytes": got})
        os.replace(tmp, dst)
        return (True, "OK", {"bytes": got, "w": w, "h": h,
                             "codec": codec, "dur": round(dur, 2)})
    except Exception as ex:                      # noqa: BLE001
        try:
            os.remove(tmp)
        except OSError:
            pass
        return (False, "%s: %s" % (type(ex).__name__, str(ex)[:160]), {})


def load_state():
    if os.path.exists(STATE):
        try:
            with open(STATE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:                        # noqa: BLE001
            pass
    return {"done": {}, "updated_at": ""}


def save_state(st):
    st["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def log_jsonl(obj):
    try:
        with open(JSONL, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--chunk", type=int, default=6, help="每批探测条数")
    ap.add_argument("--probe-only", action="store_true")
    ap.add_argument("--redo-failed", action="store_true")
    ap.add_argument("--tries", type=int, default=24)
    args = ap.parse_args()

    if not FFPROBE:
        say("✗ 找不到 ffprobe，无法验流，终止")
        return 2
    if not os.path.exists(CLS):
        say("✗ 缺分类清单，先跑 _扫网络运营技术.py")
        return 2

    with open(CLS, "r", encoding="utf-8") as f:
        cls = json.load(f)
    rows = cls.get("no_video_stream_list") or []
    say("清单 %s 扫描于 %s：无画面 %d 条 / 总 %d / 有画面 %d"
        % (cls.get("folder"), cls.get("scanned_at"), len(rows),
           cls.get("total_rows", 0), cls.get("with_video_stream", 0)))

    st = load_state()
    done = st.setdefault("done", {})

    todo = []
    for r in rows:
        aid = str(r.get("aweme_id"))
        prev = done.get(aid) or {}
        status = prev.get("status")
        # ★ 2026-10-26 修 bug：原写法 `if status in ("ok","audio_only") and not redo_failed`
        #   把「跳过已完成」和 redo_failed 绑在一起 ⇒ 加 --redo-failed 时连 178 条
        #   已修好的也重下一遍（实测白跑 1093 秒，且部分文件被换成另一个清晰度版本）。
        #   正确语义：redo_failed 只解封 failed，永不动 ok/audio_only。
        if status in ("ok", "audio_only"):
            continue
        if status == "failed" and not args.redo_failed:
            continue
        p = r.get("path") or ""
        if not p or not os.path.exists(p):
            done[aid] = {"status": "skip_no_file", "path": p,
                         "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            continue
        todo.append((aid, p))

    if args.limit:
        todo = todo[:args.limit]
    say("待处理 %d 条（跳过已完成 %d 条）" % (len(todo), len(done)))
    if not todo:
        say("✓ 没有待处理的")
        return 0

    import ego_取播放 as E

    n_ok = n_aud = n_bad = 0
    t_all = time.time()
    for base in range(0, len(todo), args.chunk):
        batch = todo[base:base + args.chunk]
        ids = [a for a, _ in batch]
        try:
            got = E.get_play_urls(ids, wait_ms=1000, tries=args.tries)
        except Exception as ex:                  # noqa: BLE001
            say("✗ 探测批次失败（%d 条）：%s" % (len(ids), str(ex)[:200]))
            for a, p in batch:
                done[a] = {"status": "failed", "err": "probe_batch: " + str(ex)[:120],
                           "path": p, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            n_bad += len(batch)
            save_state(st)
            continue

        for a, p in batch:
            info = got.get(a) or {}
            if not info.get("ok"):
                err = info.get("err") or "ego 无结果"
                done[a] = {"status": "failed", "err": err[:200], "path": p,
                           "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                log_jsonl({"aid": a, "stage": "probe", "ok": False, "err": err[:200]})
                n_bad += 1
                say("  ✗ %s 探测失败：%s" % (a, err[:80]))
                continue

            src = info.get("src") or ""
            audio_only = bool(info.get("audioOnly"))
            if audio_only:
                done[a] = {"status": "audio_only", "path": p,
                           "dur": info.get("dur"), "srcVia": info.get("srcVia"),
                           "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                log_jsonl({"aid": a, "stage": "probe", "ok": True, "audio_only": True})
                n_aud += 1
                say("  · %s 真·纯音频（%.0fs），保留原文件" % (a, info.get("dur") or 0))
                continue

            if args.probe_only:
                done[a] = {"status": "probe_has_video", "path": p,
                           "srcVia": info.get("srcVia"), "dur": info.get("dur"),
                           "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                log_jsonl({"aid": a, "stage": "probe", "ok": True,
                           "srcVia": info.get("srcVia")})
                n_ok += 1
                say("  ✓ %s 有视轨 via=%s dur=%.0fs（未下载）"
                    % (a, info.get("srcVia"), info.get("dur") or 0))
                continue

            if not src:
                done[a] = {"status": "failed", "err": "有 ok 但 src 空", "path": p,
                           "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                n_bad += 1
                say("  ✗ %s ok 但 src 空" % a)
                continue

            bak = p + ".old-audio-only"
            moved = False
            if os.path.exists(p):
                if not os.path.exists(bak):
                    try:
                        os.replace(p, bak)
                        moved = True
                    except OSError as ex:
                        say("  ✗ %s 改名备份失败：%s" % (a, ex))
                        n_bad += 1
                        continue
                else:
                    try:
                        os.remove(p)
                        moved = True
                    except OSError:
                        pass

            ok, msg, det = download(src, p)
            if ok:
                done[a] = {"status": "ok", "path": p, "srcVia": info.get("srcVia"),
                           "old_bytes": os.path.getsize(bak) if os.path.exists(bak) else 0,
                           "new": det, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                log_jsonl({"aid": a, "stage": "download", "ok": True, **det})
                n_ok += 1
                say("  ✓ %s 修好 %s %dx%d %s %.0fs（%0.1f MB，via %s）"
                    % (a, det.get("codec"), det.get("w"), det.get("h"), "",
                       det.get("dur") or 0, det.get("bytes", 0) / 1048576.0,
                       info.get("srcVia")))
            else:
                if moved and os.path.exists(bak) and not os.path.exists(p):
                    try:
                        os.replace(bak, p)
                    except OSError:
                        pass
                done[a] = {"status": "failed", "err": msg, "path": p,
                           "srcVia": info.get("srcVia"),
                           "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                log_jsonl({"aid": a, "stage": "download", "ok": False, "err": msg})
                n_bad += 1
                say("  ✗ %s 下载失败：%s" % (a, msg[:90]))

        save_state(st)
        done_n = len([1 for v in done.values() if v.get("status") == "ok"])
        say("-- 进度 %d/%d ｜ 修好 %d ｜ 纯音频 %d ｜ 失败 %d ｜ 累计修好 %d ｜ 用时 %.0fs"
            % (min(base + len(batch), len(todo)), len(todo), n_ok, n_aud, n_bad,
               done_n, time.time() - t_all))

    say("======== 本轮结束：修好 %d ／ 纯音频 %d ／ 失败 %d ／ 用时 %.0f 秒"
        % (n_ok, n_aud, n_bad, time.time() - t_all))
    return 0


if __name__ == "__main__":
    sys.exit(main())
