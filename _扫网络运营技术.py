# -*- coding: utf-8 -*-
"""扫「网络运营技术」整夹，把「真纯音频」和「取错轨」分开列清单。

背景（2026-10-26 第 172 轮）：
  抖音把视频轨和音频轨拆成 media-video / media-audio 两条 URL，
  mime_type 与 CDN 前缀都相同，旧代码 any 一命中就返回 → 恒拿音轨
  → 下成「有进度条能播但永远没画面」的 mp4。
  实测「网络运营技术」抽查 80 个里 33 个只有音频（41%）。

这轮要做的分类判据（两条缺一不可）：
  ① ffprobe 看文件里有没有 video 流
  ② 用 ego 去抖音重新取一次地址，看有没有 src（视频轨）
     - 有 src           → ★取错轨，这个作品抖音是提供视频的 → 可重下
     - 只有 audSrc      → 抖音本来就只有音轨（图文/播客类）→ 真纯音频
     - 两者都没有       → 取地址失败，先不算，单独标「取地址失败」

用法：
  python _扫网络运营技术.py          # 全量
  python _扫网络运营技术.py --limit 30
"""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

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


def probe(mp4):
    """返回 ('video'|'audio'|'empty', nb_streams)"""
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries", "stream=codec_type",
             "-of", "csv=p=0", mp4],
            capture_output=True, timeout=25)
        t = r.stdout.decode("utf-8", "replace").lower()
        if "video" in t:
            return "video", t.count("video") + t.count("audio")
        if "audio" in t:
            return "audio", t.count("audio")
        return "empty", 0
    except Exception as ex:                    # noqa: BLE001
        return "err:%s" % ex, 0


def query_folder(name):
    """从 videos 表取某个收藏夹的 (aweme_id, video_path)。

    ★数据源是「流水线台账.py」里的 connect()，库是 knowledge_pipeline.db，
      表是 videos —— 不是「任务台账.py」（那是下载任务的台账，没有 videos 表）。"""
    import importlib.util as ilu
    sp = ilu.spec_from_file_location(
        "pipeline_ledger", os.path.join(HERE, "流水线台账.py"))
    m = ilu.module_from_spec(sp)
    sp.loader.exec_module(m)
    c = m.connect()
    try:
        rows = c.execute(
            "SELECT aweme_id, video_path, folder_name, download_status "
            "FROM videos "
            "WHERE COALESCE(NULLIF(folder_name,''),'(未分类)') = ? "
            "ORDER BY aweme_id", (name,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        c.close()


def ego_probe(aweme_id):
    """用 ego 重新取一次地址，判断抖音到底有没有视频轨。

    返回 {ok, has_video, has_audio, via, msg}
    """
    try:
        import ego_取播放 as E
        rs = E.get_play_url(str(aweme_id))
        if isinstance(rs, dict):
            rs = [rs]
        if not rs:
            return {"ok": False, "msg": "ego 无返回"}
        r0 = rs[0] or {}
        has_v = bool(r0.get("src"))
        has_a = bool(r0.get("audSrc") or r0.get("audioOnly"))
        return {"ok": bool(r0.get("ok")), "has_video": has_v,
                "has_audio": has_a, "via": r0.get("srcVia") or "",
                "msg": (r0.get("msg") or "")[:180]}
    except Exception as ex:                    # noqa: BLE001
        return {"ok": False, "msg": str(ex)[:180]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default="网络运营技术")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-ego", action="store_true",
                    help="只跑 ffprobe 分类，跳过 ego 验证（更快）")
    ap.add_argument("--ego-only", action="store_true",
                    help="跳过 ffprobe，直接读已有清单，只对无画面的跑 ego 验证")
    ap.add_argument("--ego-n", type=int, default=30,
                    help="ego 验证最多跑几条（默认 30，串行约 4 分钟）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    out_path = args.out or os.path.join(HERE, "数据", "_网络运营技术分类.json")

    if args.ego_only:
        """读已有清单，只补 ego 判定（省掉重复 ffprobe）。"""
        with open(out_path, "r", encoding="utf-8") as f:
            res = json.load(f)
        no_v = res.get("no_video_stream_list") or []
        with_v = res.get("with_video_stream_list") or []
        # ★清掉上一次（可能因参数错误）留下的判定，重跑
        res["verdicts"] = []
        print("[ego-only] 有画面 %d ｜ 无画面 %d" % (len(with_v), len(no_v)),
              flush=True)
        if not no_v:
            print("[ego-only] 没有需要验证的", flush=True)
            return
        # ★限量：191 条全跑要 25 分钟。先抽前 N 条验比例，
        #   其余按「疑似取错轨」直接处理（见 --ego-n）。
        n = args.ego_n if args.ego_n > 0 else len(no_v)
        if len(no_v) > n:
            print("[ego-only] 无画面共 %d 条，★只验前 %d 条（其余按疑似处理）"
                  % (len(no_v), n), flush=True)
        todo_ego = no_v[:n]
        print("[ego-only] 跑 ego 验证（串行，每条约 8 秒，共约 %d 秒）"
              % (n * 8), flush=True)
        # ★并发=1：ego 每次起一个 TaskSpace，并发会把浏览器打崩
        #   （实测 191 条并发 2 → newTaskSpace 失败）。串行虽慢但稳。
        with ThreadPoolExecutor(max_workers=1) as ex:
            futs = {ex.submit(ego_probe, r["aweme_id"]): r for r in todo_ego}
            for f in as_completed(futs):
                r = futs[f]
                v = f.result()
                if v.get("has_video"):
                    r["verdict"] = "取错轨_可重下"
                elif v.get("has_audio"):
                    r["verdict"] = "真纯音频"
                else:
                    r["verdict"] = "取地址失败"
                res["verdicts"].append(r)
                print("     %s  %s  %s" % (
                    r["verdict"], r["aweme_id"], (v.get("msg") or "")[:60]),
                    flush=True)
        # ★其余未验证的，标为「未验证_疑似取错轨」
        for r in no_v[n:]:
            r["verdict"] = "未验证_疑似取错轨"
            res["verdicts"].append(r)
        res["counts"] = {
            "取错轨_可重下": sum(1 for r in res["verdicts"]
                                 if r.get("verdict") == "取错轨_可重下"),
            "真纯音频": sum(1 for r in res["verdicts"]
                            if r.get("verdict") == "真纯音频"),
            "取地址失败": sum(1 for r in res["verdicts"]
                              if r.get("verdict") == "取地址失败"),
            "未验证_疑似取错轨": sum(1 for r in res["verdicts"]
                                     if r.get("verdict") == "未验证_疑似取错轨"),
        }
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print("[done] 清单已更新 %s" % out_path, flush=True)
        print("       取错轨=%d  真纯音频=%d  取地址失败=%d"
              % (res["counts"]["取错轨_可重下"], res["counts"]["真纯音频"],
                 res["counts"]["取地址失败"]), flush=True)
        return

    print("[1/3] 查库取「%s」的条目" % args.folder, flush=True)
    rows = query_folder(args.folder)
    print("     共 %d 条" % len(rows), flush=True)

    # 只扫真有本地文件的
    todo = []
    for r in rows:
        p = r.get("video_path") or ""
        if p and os.path.exists(p):
            todo.append((r["aweme_id"], p, r.get("download_status")))
    print("[2/3] 本地有文件的 %d 条，跑 ffprobe（4 并发）" % len(todo), flush=True)

    with_v, no_v = [], []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(probe, p): (a, p, st) for a, p, st in todo}
        for i, f in enumerate(as_completed(futs)):
            (a, p, st) = futs[f]
            kind, nb = f.result()
            if i % 20 == 0 or kind != "video":
                print("     [%d] %s  %s  nb=%s" % (
                    i + 1, kind, os.path.basename(p), nb), flush=True)
            if kind == "video":
                with_v.append({"aweme_id": str(a), "path": p,
                               "status": st, "kind": kind})
            else:
                no_v.append({"aweme_id": str(a), "path": p,
                             "status": st, "kind": kind, "nb": nb})

    print("     有画面 %d ｜ 无画面 %d" % (len(with_v), len(no_v)), flush=True)

    # 对无画面的做 ego 验证
    verdicts = []
    if not args.no_ego and no_v:
        print("[3/3] 对无画面的 %d 条跑 ego 验证（慢，约 %d 秒）"
              % (len(no_v), len(no_v) * 5), flush=True)
        with ThreadPoolExecutor(max_workers=2) as ex:
            futs = {ex.submit(ego_probe, r["aweme_id"]): r for r in no_v}
            for f in as_completed(futs):
                r = futs[f]
                v = f.result()
                # ★判据：抖音那边有没有视频轨
                if v.get("has_video"):
                    r["verdict"] = "取错轨_可重下"
                elif v.get("has_audio"):
                    r["verdict"] = "真纯音频"
                else:
                    r["verdict"] = "取地址失败"
                verdicts.append(r)
                print("     %s  %s  %s" % (
                    r["verdict"], r["aweme_id"], (v.get("msg") or "")[:60]),
                    flush=True)

    result = {
        "folder": args.folder,
        "scanned_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_rows": len(rows),
        "with_local_file": len(todo),
        "with_video_stream": len(with_v),
        "no_video_stream": len(no_v),
        "with_video_stream_list": with_v,
        "no_video_stream_list": no_v,
        "verdicts": verdicts,
        "counts": {
            "取错轨_可重下": sum(1 for r in verdicts
                                 if r.get("verdict") == "取错轨_可重下"),
            "真纯音频": sum(1 for r in verdicts
                            if r.get("verdict") == "真纯音频"),
            "取地址失败": sum(1 for r in verdicts
                              if r.get("verdict") == "取地址失败"),
        },
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("[done] 清单写入 %s" % out_path, flush=True)
    print("       取错轨=%d  真纯音频=%d  取地址失败=%d"
          % (result["counts"]["取错轨_可重下"],
             result["counts"]["真纯音频"],
             result["counts"]["取地址失败"]), flush=True)


if __name__ == "__main__":
    main()
