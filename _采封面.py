# -*- coding: utf-8 -*-
"""_采封面.py —— 采抖音「官方封面」替换 ffmpeg 抽首帧版

为什么要有（2026-11-02 实测）：
  · 本机 4042 个 mp4，_封面 目录只有 1543 张，且**全是 ffmpeg 抽首帧**生成的
  · 抖音详情接口里本来就给了真封面：video.origin_cover
      实测 7699877527614999849 → 1080x1440 / image/jpeg / 202,222 B
  · 抽首帧的三个毛病：
      ① 首帧常是黑场 / 过渡帧，和"作品封面"完全不是一张图
      ② **纯音频作品（media_type=43 那类）根本没有视频轨 → 抽帧必失败 → 永远没封面**
      ③ 抖音官方封面上带标题字，才是人认得出的那张

判据（不猜）：
  抖音详情接口 fetch /aweme/v1/web/aweme/detail/ → video.origin_cover.url_list[0]
  示意：cover_original_scale → cover → dynamic_cover → images[0] 四路兜底

落盘约定（与 抖音面板路由.py::_auto_cover 完全一致，所以前端零改动即生效）：
  J:\\抖音视频\\9123\\_封面\\<mp4 去扩展名>.jpg

安全与可回滚：
  · 覆盖前若已有封面且台账里没有该 aweme_id 的官方封面记录，
    先把旧文件移到 _封面\\_首帧版\\<同名>.jpg（只移一次，幂等）
  · 台账 数据\\_官方封面台账.json 记录 aweme_id → stem / bytes / at / via

用法：
  python _采封面.py --aids 7699877527614999849        # 指定（验证用）
  python _采封面.py --limit 5                         # 试 5 条
  python _采封面.py --limit 0 --workers 4             # 全量（缺封面的）
  python _采封面.py --dry                             # 只报数
  python _采封面.py --overwrite                       # 已有官方封面也重采（签名会过期）
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
MJS = os.path.join(HERE, "ego_取封面.mjs")
DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")
COV_DIR = r"J:\抖音视频\9123\_封面"
BACKUP_DIR = os.path.join(COV_DIR, "_首帧版")
LEDGER = os.path.join(HERE, "数据", "_官方封面台账.json")
BEGIN = "RESULT_JSON_BEGIN"
END = "RESULT_JSON_END"

_EGO_GLOBS = r"C:\Program Files\Citro Labs\ego lite\Application"


def find_ego() -> str:
    p = shutil.which("ego-browser")
    if p:
        return p
    try:
        import glob
        c = sorted(glob.glob(os.path.join(_EGO_GLOBS, "*", "ego-browser.exe")))
        if c:
            return c[-1]
    except Exception:
        pass
    raise RuntimeError("找不到 ego-browser")


def load_ledger() -> dict:
    try:
        return json.load(open(LEDGER, encoding="utf-8"))
    except Exception:
        return {}


def save_ledger(d: dict) -> None:
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    tmp = LEDGER + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, LEDGER)


def ask_ego(aids: list, gap_ms: int = 1500, timeout: int = 420) -> dict:
    """跑一次 ego，返回 {aid: {...}}"""
    exe = find_ego()
    args = json.dumps({"aids": [str(a) for a in aids], "gapMs": gap_ms}, ensure_ascii=False)
    enc = urllib.parse.quote(args, safe="")
    url = "file:///" + MJS.replace("\\", "/")
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('%s')" % (enc, url))
    r = subprocess.run([exe, "nodejs", "-e", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    b, e = out.find(BEGIN), out.find(END)
    if b < 0 or e <= b:
        raise RuntimeError("ego 无结果标记 exit=%s\n%s" % (r.returncode, out[:600]))
    j = json.loads(out[b + len(BEGIN):e])
    return {str(x.get("aid")): x for x in (j.get("results") or [])}


def download(url: str, dest: str, timeout: int = 60) -> int:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
        "Accept": "image/jpeg,image/*,*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if len(data) < 1024:
        raise RuntimeError("太小 %d B" % len(data))
    if data[:2] != b"\xff\xd8" and not data[:4] == b"\x89PNG":
        raise RuntimeError("不是图片（头 %s）" % data[:8].hex())
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return len(data)


def rows_for(aids: list) -> list:
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    if aids:
        q = "select aweme_id, title, video_path from videos where aweme_id in (%s)" % (
            ",".join("?" * len(aids)))
        rs = list(c.execute(q, [str(a) for a in aids]))
    else:
        rs = list(c.execute(
            "select aweme_id, title, video_path from videos "
            "where video_path is not null and video_path != ''"))
    c.close()
    return rs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--aids", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--batch", type=int, default=5, help="每批多少个（防限流）")
    ap.add_argument("--gap", type=int, default=1500, help="条间隔毫秒")
    a = ap.parse_args()

    aids = [x.strip() for x in a.aids.split(",") if x.strip()]
    ledger = load_ledger()
    rows = rows_for(aids)

    todo = []
    for r in rows:
        vp = r["video_path"]
        if not vp or not os.path.exists(vp):
            continue
        stem = os.path.splitext(os.path.basename(vp))[0]
        dest = os.path.join(os.path.dirname(vp), "_封面", stem + ".jpg")
        has = os.path.exists(dest) and os.path.getsize(dest) > 512
        official = str(r["aweme_id"]) in ledger
        if official and not a.overwrite:
            continue
        todo.append({"aid": str(r["aweme_id"]), "stem": stem, "dest": dest,
                     "had": has, "title": (r["title"] or "")[:50]})

    print("mp4 有路径的记录 = %d" % len(rows))
    print("待采（无官方封面） = %d ｜ 其中已有首帧封面 = %d"
          % (len(todo), sum(1 for t in todo if t["had"])))
    if a.dry:
        for t in todo[:10]:
            print("   ", t["aid"], ("[有首帧]" if t["had"] else "[无封面]"), t["title"])
        return 0
    if a.limit:
        todo = todo[:a.limit]

    ok = fail = skip = 0
    t0 = time.time()
    for i in range(0, len(todo), max(1, a.batch)):
        chunk = todo[i:i + max(1, a.batch)]
        try:
            res = ask_ego([c["aid"] for c in chunk], gap_ms=a.gap)
        except Exception as ex:
            print("FAIL 批次 %d: %s" % (i // a.batch + 1, str(ex)[:160]))
            fail += len(chunk)
            continue
        for c in chunk:
            r = res.get(c["aid"]) or {}
            cover = r.get("cover") or ""
            if not cover:
                fail += 1
                print("  ✗ %s 无封面字段 (%s)" % (c["aid"], (r.get("err") or "")[:60]))
                continue
            try:
                n = download(cover, c["dest"])
            except Exception as ex:
                fail += 1
                print("  ✗ %s 下载失败 %s" % (c["aid"], str(ex)[:80]))
                continue
            # 旧的首帧版备份（只备份一次）
            if c["had"]:
                bk = os.path.join(BACKUP_DIR, c["stem"] + ".jpg")
                if not os.path.exists(bk):
                    os.makedirs(BACKUP_DIR, exist_ok=True)
                    try:
                        shutil.copy2(c["dest"], bk)
                    except Exception:
                        pass
            ledger[c["aid"]] = {"stem": c["stem"], "bytes": n, "via": r.get("via", ""),
                                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                                "media_type": r.get("media_type")}
            ok += 1
            print("  ✓ %s %7d B via=%s  %s" % (c["aid"], n, r.get("via", ""), c["title"]))
        save_ledger(ledger)
        print("  ── 进度 %d/%d  ok=%d fail=%d  %.1fs"
              % (min(i + len(chunk), len(todo)), len(todo), ok, fail, time.time() - t0))

    print()
    print("完成 ok=%d fail=%d ｜ 耗时 %.1fs" % (ok, fail, time.time() - t0))
    print("台账 %s（%d 条）" % (LEDGER, len(ledger)))
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
