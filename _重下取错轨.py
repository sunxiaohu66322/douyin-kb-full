# -*- coding: utf-8 -*-
"""按分类清单批量重下「取错轨」的 mp4（第 172 轮修复的收尾）。

背景：
  抖音把视频轨/音频轨拆成 media-video / media-audio 两条 URL，
  旧代码 any 一命中就返回 → 恒拿音轨 → 下成只有音频、没有画面的 mp4。
  已修 ego_取播放.mjs（media-audio 跳过）+ 下载后 ffprobe 兜底。
  这一轮把已经下错的那批重新下一遍。

判据（为什么可以直接重下所有无画面的）：
  · 取错轨的作品 → 重下拿到 media-video → ffprobe 有 video 流 → 成功
  · 真纯音频作品 → 重下拿不到 video 轨 → ffprobe 无 video 流
                  → 但 ego 返回 audSrc + audioOnly=true → 接受，标记「纯音频」
  · 所以：重下所有无画面的是安全的 —— 拿不到画面的会被兜底判失败并删文件，
    不会留下一个黑屏文件当成功

用法：
  python _重下取错轨.py              # 重下清单里「取错轨_可重下」的
  python _重下取错轨.py --all-no-v   # 重下所有无画面的（含未验证的）
  python _重下取错轨.py --limit 5    # 先试 5 条
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

CLS = os.path.join(HERE, "数据", "_网络运营技术分类.json")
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


def has_video(mp4):
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-select_streams", "v",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", mp4],
            capture_output=True, timeout=25)
        return "video" in r.stdout.decode("utf-8", "replace").lower()
    except Exception:                            # noqa: BLE001
        return False


def download(url, dst):
    """下载到 dst。成功返回 True。"""
    import urllib.request
    tmp = dst + ".part"
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://www.douyin.com/",
        })
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
        # ffprobe 验过再落地
        if has_video(tmp):
            os.replace(tmp, dst)
            return True
        else:
            # ★没画面 → 删临时文件，不落地（绝不留黑屏文件当成功）
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False
    except Exception as ex:                      # noqa: BLE001
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def redownload_one(aweme_id, dst):
    """对一条重下。返回 (ok, msg)"""
    try:
        import ego_取播放 as E
        r = E.get_play_url(str(aweme_id))
        if not r or not r.get("ok") or not r.get("src"):
            return False, "ego 取不到视频轨: %s" % ((r or {}).get("msg") or "")
        if download(r["src"], dst):
            return True, "已重下（video 流已验证）"
        return False, "下载后 ffprobe 无 video 流"
    except Exception as ex:                      # noqa: BLE001
        return False, str(ex)[:120]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all-no-v", action="store_true",
                    help="重下所有无画面的（含未验证的）")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    out_path = args.out or os.path.join(HERE, "数据", "_重下结果.json")

    if not os.path.exists(CLS):
        print("[x] 分类清单不存在，先跑 _扫网络运营技术.py", flush=True)
        return
    with open(CLS, "r", encoding="utf-8") as f:
        cls = json.load(f)

    # 选哪些
    if args.all_no_v:
        todo = [r for r in cls.get("no_video_stream_list", [])]
    else:
        todo = [r for r in cls.get("no_video_stream_list", [])
                if r.get("verdict") == "取错轨_可重下"]
    if not todo:
        print("[x] 没有可重下的（清单里没有「取错轨_可重下」的条目）", flush=True)
        return
    if args.limit:
        todo = todo[:args.limit]

    print("[1/2] 待重下 %d 条" % len(todo), flush=True)

    ok_n, fail_n = 0, 0
    results = []
    for i, r in enumerate(todo):
        aid = r["aweme_id"]
        dst = r.get("path") or ""
        if not dst or not os.path.exists(os.path.dirname(dst)):
            results.append({"aweme_id": aid, "ok": False,
                            "msg": "目标目录不存在"})
            fail_n += 1
            continue
        # 备份原文件（不覆盖，改名留证）
        bak = dst + ".old-audio-only"
        if os.path.exists(dst) and not os.path.exists(bak):
            try:
                os.replace(dst, bak)
            except OSError:
                pass
        ok, msg = redownload_one(aid, dst)
        if ok:
            ok_n += 1
        else:
            fail_n += 1
            # 失败的话把备份还原回去（不让用户什么都没有）
            if os.path.exists(bak) and not os.path.exists(dst):
                try:
                    os.replace(bak, dst)
                except OSError:
                    pass
            results.append({"aweme_id": aid, "ok": False, "msg": msg,
                            "backup": bak})
        if (i + 1) % 5 == 0 or (i + 1) == len(todo):
            print("     [%d/%d] 成功 %d ｜ 失败 %d"
                  % (i + 1, len(todo), ok_n, fail_n), flush=True)

    result = {
        "redownload_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(todo),
        "ok": ok_n,
        "fail": fail_n,
        "results": results,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("[done] 成功 %d ｜ 失败 %d ｜ 清单 %s"
          % (ok_n, fail_n, out_path), flush=True)


if __name__ == "__main__":
    main()
