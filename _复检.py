# -*- coding: utf-8 -*-
"""独立复检器 —— 不依赖三级校验层的自报，直接对产出文件重新验一遍。

用途：验收「正式稿里到底还有没有无来源实体」。
做法：读 2A-正式稿/*.md，把里面的实体重新抽出来，回字幕/画面/知识库找出处。
     找不到 = 漏网之鱼（校验层失职）。

用法：
  python _复检.py                 # 复检 2A 与 2B
  python _复检.py --dir 2A-正式稿
"""
import os
import re
import sys
import json
import argparse
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _事实校验 as V                                     # noqa: E402
import 流水线台账 as L                                    # noqa: E402

OUT = os.path.join(HERE, "_第三阶段")
VLM_DIR = r"J:\抖音视频\_理解"
QUEUE = os.path.join(HERE, "数据", "_闭环测试队列50.json")


def read_srt(path):
    if not path or not os.path.exists(path):
        return ""
    rows = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.isdigit() and "-->" not in ln:
                rows.append(ln)
    return "\n".join(rows)


def safe(name, n=60):
    return re.sub(r'[\\/:*?"<>|\n\r\t]', "_", name).strip()[:n] or "untitled"


def load_kb():
    buf = []
    for kbdir in [os.path.join(HERE, "_闭环测试", "6-分类归档"),
                  os.path.join(HERE, "_闭环测试", "4-Wiki词条"),
                  os.path.join(HERE, "_闭环测试", "3-知识卡")]:
        if not os.path.isdir(kbdir):
            continue
        for root, _d, files in os.walk(kbdir):
            for fn in files:
                if fn.endswith((".md", ".txt", ".json")):
                    try:
                        with open(os.path.join(root, fn), "r",
                                  encoding="utf-8", errors="replace") as f:
                            buf.append(f.read()[:4000])
                    except Exception:
                        pass
    return "\n".join(buf)


def strip_front(t):
    return re.sub(r"^---.*?---\s*", "", t, flags=re.S).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=None)
    args = ap.parse_args()

    q = {r["aweme_id"]: r for r in json.load(open(QUEUE, encoding="utf-8"))}
    kb = load_kb()
    targets = [args.dir] if args.dir else ["2A-正式稿", "2B-待验证"]

    result = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              "kb_chars": len(kb), "dirs": {}}

    for d in targets:
        root = os.path.join(OUT, d)
        if not os.path.isdir(root):
            continue
        files = [f for f in os.listdir(root) if f.endswith(".md")]
        tot_ent = 0
        leak = []
        for fn in sorted(files):
            stem = fn[:-3]
            txt = strip_front(open(os.path.join(root, fn),
                                   encoding="utf-8").read())
            # 找回该条的原始素材
            rec = None
            for r in q.values():
                if safe(L.norm(r["title"]) or r["aweme_id"]) == stem:
                    rec = r
                    break
            srt = read_srt(rec["srt_path"]) if rec else ""
            vis = ""
            p = os.path.join(VLM_DIR, stem + ".json")
            if os.path.exists(p):
                try:
                    vis = json.load(open(p, encoding="utf-8")).get("vision") or ""
                except Exception:
                    vis = ""
            ents = V.extract_entities(txt)
            tot_ent += len(ents)
            bad = []
            for kind, tok in ents:
                if not (V._hit(tok, V._norm(srt)) or V._hit(tok, V._norm(vis))
                        or V._hit(tok, V._norm(kb))):
                    bad.append(tok)
            if bad:
                leak.append({"file": fn, "leaked": bad[:20], "n": len(bad)})
        result["dirs"][d] = {"files": len(files), "entities": tot_ent,
                             "leaked_files": len(leak), "leaks": leak}

    p = os.path.join(OUT, "_复检.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    for d, v in result["dirs"].items():
        print("[%s] 文件 %d · 实体 %d · 有漏网的文件 %d"
              % (d, v["files"], v["entities"], v["leaked_files"]))
        for x in v["leaks"][:10]:
            print("   ✗ %s → %s" % (x["file"][:40], "、".join(x["leaked"][:8])))
    print("明细 → %s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
