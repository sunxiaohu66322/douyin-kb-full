# -*- coding: utf-8 -*-
"""给「合成 mp4 无音轨」的图文作品补配乐，并重新合成。

为什么需要：13 条里 3 条库里 video_path 原本是 .mp4（不是 .mp3），所以
find_audio 找不到音频 → 合成出来是默片。抖音这类作品的配乐地址在
/video/<aid>（会 302 到 /note/<aid>）的 performance 里，就是 media-audio 那条，
ego_取播放 已经能把它取出来。取到后落到 图文\\<aid>\\音频.m4a 再重合成。

用法：python _补图文配乐.py            # 只补报告里 audio=False 的
      python _补图文配乐.py --all      # 全部重合成（配乐都在时用）
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

import _重取图文_真集 as R                          # noqa: E402
import ego_取播放 as E                              # noqa: E402


def say(m):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), m), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    rep = json.load(open(R.REPORT, encoding="utf-8")) if os.path.exists(R.REPORT) else {}
    targets = [a for a, v in rep.items()
               if v.get("ok") and (args.all or not v.get("audio"))]
    if not targets:
        say("没有需要补配乐的（报告里 audio 全为 True）")
        return 0
    say("待补 %d 条：%s" % (len(targets), targets))

    for aid in targets:
        d = os.path.join(R.IMG_ROOT, aid)
        imgs = sorted(os.path.join(d, f) for f in os.listdir(d)
                      if f.lower().endswith(".jpg") and f[0].isdigit())
        if len(imgs) < 2:
            say("✗ %s 图片不足，跳过" % aid)
            continue
        music_path = R.find_audio(d)
        if not music_path:
            try:
                info = E.get_play_url(aid, timeout=200, tries=20)
            except Exception as ex:                  # noqa: BLE001
                say("✗ %s 取配乐失败：%s" % (aid, str(ex)[:120]))
                continue
            src = info.get("src") or ""
            if not src:
                say("✗ %s 没拿到配乐地址：%s" % (aid, (info.get("err") or "")[:100]))
                continue
            ext = ".m4a" if "/media-audio" in src or "mime_type=video" in src else ".mp3"
            music_path = os.path.join(d, "音频" + ext)
            try:
                n = R.fetch(src, music_path)
                say("   配乐已下载 %d KB → %s" % (n // 1024, os.path.basename(music_path)))
            except Exception as ex:                  # noqa: BLE001
                say("✗ %s 配乐下载失败：%s" % (aid, str(ex)[:120]))
                continue
        audio_probe = R.probe(music_path)
        if not audio_probe.get("a"):
            say("✗ %s 配乐文件没有音频流：%s" % (aid, audio_probe))
            continue

        dst = os.path.join(R.VID_ROOT, aid + ".mp4")
        ok, msg = R.compose(aid, imgs, music_path, dst)
        if ok:
            R.set_db_video_path(aid, dst, "图文合成轮播（%d 图 + 配乐）" % len(imgs))
            rep[aid] = {"ok": True, "imgs": len(imgs), "mp4": dst,
                        "audio": True, "probe": msg}
            say("   ✓ %s 重合成 %s" % (aid, msg))
        else:
            say("   ✗ %s 重合成失败：%s" % (aid, msg[:150]))
            rep[aid] = {"ok": False, "err": "compose: " + msg[:180], "imgs": len(imgs)}

    json.dump(rep, open(R.REPORT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    withaudio = sum(1 for v in rep.values() if v.get("ok") and v.get("audio"))
    say("======== 报告：成功 %d 条，其中有配乐 %d 条"
        % (sum(1 for v in rep.values() if v.get("ok")), withaudio))
    return 0


if __name__ == "__main__":
    sys.exit(main())
