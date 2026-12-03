# -*- coding: utf-8 -*-
"""把 J:\抖音视频 下（9123 自身除外）已下载的 mp4 与同名 srt 搬进 9123 专属目录。

主人口径（2026-10-22 选项 C）：老的那些也搬进 9123 文件夹，目录统一。

为什么用 move 而不是硬链接：
  · 硬链接省时，但会让「删视频只留字幕」失效 —— 删掉 9123 里的名字，老目录那份还在，
    空间没释放，清理功能等于白做。所以必须真移。
  · 同卷 move 是 rename，不复制字节，秒级。

配套：改台账 video_path / subtitle_path（另一支脚本，本脚本只出映射）。
默认 dry-run，只出计划；--apply 才真动文件。映射写 数据\搬进9123-映射.json（回滚依据）。
"""
import argparse
import json
import os
import sys

ROOT = r"J:\抖音视频"
DEST = os.path.join(ROOT, "9123")
HERE = os.path.dirname(os.path.abspath(__file__))
MAP_PATH = os.path.join(HERE, "数据", "搬进9123-映射.json")

VID_EXT = (".mp4", ".flv", ".mkv", ".webm", ".mov", ".m4v")
SUB_EXT = (".srt",)


def collect():
    """返回 [(video_path, srt_path_or_None)]，排除 DEST 自身与 _理解 产物目录。"""
    pairs = []
    dest_low = os.path.normpath(DEST).lower() + os.sep
    for dirpath, dirnames, filenames in os.walk(ROOT):
        low = os.path.normpath(dirpath).lower()
        if low + os.sep == dest_low or low.startswith(dest_low):
            dirnames[:] = []
            continue
        # _理解 是 vlm 旧产物目录，不搬视频（里面一般只有 json）
        if os.path.basename(dirpath).lower() == "_理解":
            dirnames[:] = []
            continue
        lowers = {f.lower(): f for f in filenames}
        for f in filenames:
            if not f.lower().endswith(VID_EXT):
                continue
            stem = os.path.splitext(f)[0]
            srt = None
            for ext in SUB_EXT:
                cand = stem + ext
                if cand.lower() in lowers:
                    srt = os.path.join(dirpath, lowers[cand.lower()])
                    break
            pairs.append((os.path.join(dirpath, f), srt))
    pairs.sort(key=lambda p: p[0].lower())
    return pairs


def unique_target(name, used):
    """目标名冲突时加 __dupN，保证 srt 与 mp4 用同一 stem。"""
    if name.lower() not in used:
        used.add(name.lower())
        return name
    stem, ext = os.path.splitext(name)
    i = 2
    while True:
        cand = "%s__dup%d%s" % (stem, i, ext)
        if cand.lower() not in used:
            used.add(cand.lower())
            return cand
        i += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真移动文件（默认只出计划）")
    args = ap.parse_args()

    if not os.path.isdir(ROOT):
        print("目录不存在: %s" % ROOT)
        return 2
    os.makedirs(DEST, exist_ok=True)

    pairs = collect()
    used = {f.lower() for f in os.listdir(DEST)}          # 9123 里已存在的名字
    plan = []
    rename_n = 0
    for vp, srt in pairs:
        base = os.path.basename(vp)
        tgt_name = unique_target(base, used)
        if tgt_name != base:
            rename_n += 1
        tgt = os.path.join(DEST, tgt_name)
        srt_tgt = None
        if srt:
            srt_name = os.path.splitext(tgt_name)[0] + os.path.splitext(srt)[1]
            srt_tgt = os.path.join(DEST, unique_target(srt_name, used))
        plan.append({"src": vp, "dst": tgt, "srt_src": srt, "srt_dst": srt_tgt})

    total_mb = sum(os.path.getsize(p["src"]) for p in plan if os.path.exists(p["src"])) / 1048576.0
    with_srt = sum(1 for p in plan if p["srt_src"])
    print("待搬 %d 个视频（%.1f MB）｜ 带字幕 %d 个 ｜ 需改名避冲突 %d 个"
          % (len(plan), total_mb, with_srt, rename_n))
    if plan:
        print("样例（前 3）:")
        for p in plan[:3]:
            print("  %s\n    -> %s" % (p["src"], os.path.basename(p["dst"])))
    subdirs = {}
    for p in plan:
        rel = os.path.relpath(os.path.dirname(p["src"]), ROOT)
        subdirs[rel] = subdirs.get(rel, 0) + 1
    print("来源子目录分布:")
    for k, v in sorted(subdirs.items(), key=lambda kv: -kv[1]):
        print("  %-14s %d" % (k, v))

    if not args.apply:
        print("\n[DRY-RUN] 未移动任何文件。加 --apply 执行。")
        return 0

    # 真搬：先视频后字幕；任何一步失败都记下来，不中断整批
    ok = 0
    errs = []
    done = []
    for p in plan:
        try:
            os.replace(p["src"], p["dst"]) if os.path.exists(p["dst"]) is False else os.rename(p["src"], p["dst"])
            if p["srt_src"] and not os.path.exists(p["srt_dst"]):
                os.rename(p["srt_src"], p["srt_dst"])
            ok += 1
            done.append(p)
        except Exception as ex:                            # noqa: BLE001
            errs.append({"src": p["src"], "err": str(ex)})
    os.makedirs(os.path.dirname(MAP_PATH), exist_ok=True)
    with open(MAP_PATH, "w", encoding="utf-8") as f:
        json.dump({"at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                   "root": ROOT, "dest": DEST, "moved": done, "errors": errs},
                  f, ensure_ascii=False, indent=1)
    print("\n搬完：成功 %d 个，失败 %d 个" % (ok, len(errs)))
    print("映射已写：%s" % MAP_PATH)
    for e in errs[:5]:
        print("  失败 %s -> %s" % (e["src"], e["err"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
