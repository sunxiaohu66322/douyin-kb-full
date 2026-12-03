# -*- coding: utf-8 -*-
"""_批量下_收藏夹.py —— 用 ego 通道把一个抖音收藏夹里**没下载的**视频全下下来并入库。

为什么要有它（2026-10-26 主人指令）：
    「把网络运营技术收藏夹里的视频全都下载下来，你自己边做边调试，
      直到同步抖音收藏夹……全都下载，录入到我的媒体库里，才算任务完成。」

    原来的「一键流水」走的是 `D.pipeline()`，它的取详情有两路：
        ① API   → 风控常态返回空
        ② PW    → connect_over_cdp(9222)，而 9222 是 Trae CN，
                  不支持 Target.createTarget ⇒ 每条必败 ⇒ 连续 5 条熔断整批
    所以那条路 **结构性地** 下不了，不是配错参数。

    本脚本走的是唯一验证通过的路：
        ego 读作品页 <video> → 得真播放直链 → D.download_video 落盘
        → L.rescan() 用磁盘校正数据库（download_status=2, video_path=...）

实测（2026-10-26）：
    直链 5 条 4 成（2.4~3.9 秒/条，perf 备用通道救回 2 条）
    下载 1.3 秒 / 2.12 MB
    rescan 13.3 秒 / 5460 条

用法：
    python _批量下_收藏夹.py 网络运营技术                 # 全下
    python _批量下_收藏夹.py 网络运营技术 --limit 20      # 先试 20 条
    python _批量下_收藏夹.py 网络运营技术 --batch 15      # 每批取 15 条直链
    python _批量下_收藏夹.py 网络运营技术 --retry-only    # 只重试上轮失败的

设计（都是踩过才写的）：
    · **断点续跑**：状态落 `数据\\批下_<folder>.json`，重跑自动跳过已 OK 的。
    · **批量取直链**：一个 TaskSpace 连续 goto，省掉每条的 20~30 秒冷启。
    · **失败重试一轮**：直链获取有抖动（同一 aid 两次结果可能不同）。
    · **不碰 douyin_cli_pipeline.py**：只调它的公开函数。
    · **最后统一 rescan**：一次扫全库 13 秒，比每条都扫便宜得多。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
# douyin_cli_pipeline 不在 重建车间 下 —— 它在下载器目录里
# （与 抖音挂机下载.py 的 DL_DIR 一致：L86）
DL_DIR = r"D:\SimonApp\douyin-downloader"
sys.path.insert(0, DL_DIR)

import ego_取播放 as E                       # noqa: E402
import 流水线台账 as L                        # noqa: E402

try:
    import douyin_cli_pipeline as P           # noqa: E402
except Exception as ex:                       # noqa: BLE001
    raise SystemExit("无法 import douyin_cli_pipeline：%s\n（已尝试 %s）" % (ex, DL_DIR))


def _state_path(folder: str) -> str:
    d = os.path.join(HERE, "数据")
    os.makedirs(d, exist_ok=True)
    safe = re.sub(r"[^\w\u4e00-\u9fff.-]", "_", folder)[:60]
    return os.path.join(d, "批下_%s.json" % safe)


def _load_state(p: str) -> dict:
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {"ok": {}, "fail": {}, "at": ""}


def _save_state(p: str, st: dict) -> None:
    st["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _clean_title(t: str, aid: str) -> str:
    """文件名用的标题：去掉尾巴上的「- 抖音」，限长 80。"""
    s = re.sub(r"\s*[-–—|]\s*抖音.*$", "", (t or "")).strip()
    s = re.sub(r"[\\/:*?\"<>|]", "_", s)
    return (s[:80] or ("douyin_" + aid))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", help="收藏夹名，如 网络运营技术")
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少条（0=全部）")
    ap.add_argument("--batch", type=int, default=15, help="每批取多少条直链")
    ap.add_argument("--retry-only", action="store_true", help="只重试上轮失败的")
    ap.add_argument("--no-stt", action="store_true", default=True,
                    help="只下载不做字幕（默认开；字幕另行批量转）")
    args = ap.parse_args()

    stp = _state_path(args.folder)
    st = _load_state(stp)
    done = set(k for k, v in (st.get("ok") or {}).items() if v)
    failed_prev = list((st.get("fail") or {}).keys())

    # ① 拿清单：从台账查这个收藏夹的全部条目
    q = L.query(args.folder, "", 8000)
    rows = q.get("rows") or []
    if not rows:
        print("[清单] 台账里查不到收藏夹「%s」（rows=0）" % args.folder)
        return 2

    def _is_dl(x) -> bool:
        return int(x.get("download_status") or 0) == 2

    if args.retry_only:
        ids = [r for r in rows if str(r.get("aweme_id")) in set(failed_prev)]
        print("[清单] 只重试上轮失败：%d 条" % len(ids))
    else:
        ids = [r for r in rows
               if not _is_dl(r) and str(r.get("aweme_id")) not in done]
        print("[清单] 收藏夹「%s」共 %d 条，已下载 %d，本轮待下 %d"
              % (args.folder, len(rows),
                 sum(1 for r in rows if _is_dl(r)), len(ids)))

    if args.limit:
        ids = ids[:args.limit]
        print("[清单] 按 --limit 限制为 %d 条" % len(ids))
    if not ids:
        print("[清单] 没有需要下载的条目")
        return 0

    cfg = P.load_config()
    base = cfg.get("path") or getattr(P, "FIXED_DOWNLOAD_PATH", "")
    cookie = cfg.get("cookie", "")
    inc = cfg.get("include_date_in_filename", True)
    print("[配置] 落盘=%s  cookie=%d 字" % (base, len(cookie)))

    ok_n = fail_n = 0
    t_all = time.time()

    for b0 in range(0, len(ids), args.batch):
        batch = ids[b0:b0 + args.batch]
        aids = [str(x.get("aweme_id")) for x in batch]
        title_of = {str(x.get("aweme_id")): (x.get("title") or "") for x in batch}
        print("\n════ 批 %d/%d（%d 条）%s"
              % (b0 // args.batch + 1,
                 (len(ids) + args.batch - 1) // args.batch,
                 len(aids), time.strftime("%H:%M:%S")))

        t0 = time.time()
        try:
            m = E.get_play_urls(aids)
        except Exception as ex:                    # noqa: BLE001
            print("  [批失败] 取直链异常：%s" % str(ex)[:200])
            for a in aids:
                st.setdefault("fail", {})[a] = "batch-error: %s" % str(ex)[:80]
            _save_state(stp, st)
            fail_n += len(aids)
            continue
        got = sum(1 for a in aids if (m.get(a) or {}).get("src"))
        print("  直链 %d/%d  用时 %.1fs" % (got, len(aids), time.time() - t0))
        del t0

        for aid in aids:
            r = m.get(aid) or {}
            src = r.get("src") or ""
            if not src:
                # 直链没拿到：记失败，下一轮 --retry-only 再来
                st.setdefault("fail", {})[aid] = (r.get("err") or "无直链")[:160]
                st.get("ok", {}).pop(aid, None)
                _save_state(stp, st)
                fail_n += 1
                print("  ✗ %s  %s" % (aid, (r.get("err") or "")[:70]))
                continue

            desc = _clean_title(r.get("title") or title_of.get(aid) or "", aid)
            t1 = time.time()
            try:
                vp = P.download_video(src, desc, time.strftime("%Y-%m-%d"),
                                      base, cookie, inc)
            except Exception as ex:                # noqa: BLE001
                st.setdefault("fail", {})[aid] = "download: %s" % str(ex)[:140]
                _save_state(stp, st)
                fail_n += 1
                print("  ✗ %s  下载异常 %s" % (aid, str(ex)[:70]))
                continue

            if not vp:
                st.setdefault("fail", {})[aid] = "download: 返回空"
                _save_state(stp, st)
                fail_n += 1
                print("  ✗ %s  下载返回空" % aid)
                continue

            mb = os.path.getsize(vp) / 1048576.0 if os.path.exists(vp) else 0
            st.setdefault("ok", {})[aid] = {"path": vp, "mb": round(mb, 2),
                                            "at": time.strftime("%H:%M:%S")}
            st.get("fail", {}).pop(aid, None)
            _save_state(stp, st)
            ok_n += 1
            print("  ✓ %s  %.1fs  %.2f MB  %s"
                  % (aid, time.time() - t1, mb, os.path.basename(vp)[:56]))

    # ② 统一入库：一次 rescan 用磁盘校正数据库
    print("\n════ 入库 rescan …")
    try:
        rr = L.rescan(None)
        print("  rescan %.0f 行，修正 download=%s"
              % (rr.get("rows") or 0, (rr.get("fixed") or {}).get("download")))
    except Exception as ex:                        # noqa: BLE001
        print("  rescan 失败：%s" % ex)

    q2 = L.query(args.folder, "", 8000)
    rows2 = q2.get("rows") or []
    n2 = sum(1 for r in rows2 if int(r.get("download_status") or 0) == 2)
    print("\n════ 结果")
    print("  本轮成功 %d ｜ 失败 %d ｜ 总耗时 %.1f 分钟"
          % (ok_n, fail_n, (time.time() - t_all) / 60.0))
    print("  收藏夹「%s」已下载 %d / %d" % (args.folder, n2, len(rows2)))
    print("  状态文件 %s" % stp)
    if fail_n:
        print("  重试命令：python _批量下_收藏夹.py %s --retry-only" % args.folder)
    return 0 if fail_n == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
