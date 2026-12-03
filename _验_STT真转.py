# -*- coding: utf-8 -*-
"""真实验证 STT 9977 能否转写：拿一条确实缺字幕的视频，真转一次，看有没有真中文。"""
import sys, os, json, time, glob, urllib.request

sys.path.insert(0, r"D:\SimonApp\douyin-downloader")
import douyin_cli_pipeline as D  # noqa

FOLDER = r"J:\抖音视频\9123"


def find_target():
    """找一条有 mp4 但没有同名 srt 的，优先用户日志里那条。"""
    mp4s = glob.glob(os.path.join(FOLDER, "*.mp4"))
    prefer = [f for f in mp4s if "这个skill真的夯爆了" in os.path.basename(f)]
    cand = prefer or [f for f in mp4s
                      if not os.path.exists(os.path.splitext(f)[0] + ".srt")]
    if not cand:
        return None
    # 挑最小的，quick
    return min(cand, key=lambda p: os.path.getsize(p))


def probe():
    """先证明 HTTP 服务活着（不是只占端口）。"""
    try:
        r = urllib.request.urlopen("http://127.0.0.1:9977/", timeout=5)
        return f"HTTP {r.status} len={len(r.read())}"
    except Exception as e:
        return f"探活失败: {e}"


if __name__ == "__main__":
    print("=" * 60)
    print("STT 探活:", probe())
    print("API 端点:", D.STT_API_URL)

    target = find_target()
    if not target:
        print("!! 找不到「有 mp4 无 srt」的样本")
        sys.exit(1)

    size_mb = os.path.getsize(target) / 1024 / 1024
    print(f"\n样本: {os.path.basename(target)}")
    print(f"大小: {size_mb:.2f} MB")
    print(f"同名 srt 已存在? {os.path.exists(os.path.splitext(target)[0] + '.srt')}")
    print("\n开始真转写（CPU，约 0.9 倍速）...")
    t0 = time.time()
    try:
        r = D.stt_transcribe_file(target) or {}
    except Exception as e:
        print(f"!! 抛异常: {type(e).__name__}: {e}")
        sys.exit(1)
    dt = time.time() - t0

    print(f"耗时: {dt:.1f} 秒")
    print("返回键:", sorted(r.keys()))
    srt = r.get("srt") or r.get("srt_text") or ""
    segs = r.get("segments") or []
    print(f"srt 文本长度: {len(srt)}")
    print(f"segments 段数: {len(segs)}")
    if srt:
        lines = [x for x in srt.strip().splitlines() if x.strip()]
        print("\n--- srt 前 12 行 ---")
        for x in lines[:12]:
            print(x)
        print("--- 末尾 6 行 ---")
        for x in lines[-6:]:
            print(x)
    else:
        print("!! srt 为空 —— 转写没出内容")
        print("完整返回:", json.dumps(r, ensure_ascii=False)[:1200])

    srt_path = os.path.splitext(target)[0] + ".srt"
    print(f"\n同名 srt 现在存在? {os.path.exists(srt_path)}")
