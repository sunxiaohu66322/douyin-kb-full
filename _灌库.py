# -*- coding: utf-8 -*-
"""灌入全部已有字幕，并按真实查询验证检索质量。"""
import sys, os, re, json, time, importlib.util, sqlite3

HERE = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间"


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


KB = load("dykb", "抖音知识库向量.py")
W = load("dyw", "抖音知识库写盘.py")

OUT = r"J:\抖音视频"
srts = [f for f in os.listdir(OUT) if f.lower().endswith(".srt")]
print("字幕文件 %d 个" % len(srts))

# 内容指纹：同一字幕内容只灌一次（不同 mp4 副本共享同一 srt 名，先按内容去重）
import hashlib


def rd(p):
    out = []
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or "-->" in line or line.isdigit():
                continue
            out.append(line)
    return "".join(out)


seen = {}
added = 0
t0 = time.time()
for s in sorted(srts):
    sp = os.path.join(OUT, s)
    try:
        text = rd(sp)
    except Exception:
        continue
    if len(text) < 30:
        continue
    h = hashlib.md5(text.encode("utf-8")).hexdigest()
    if h in seen:
        continue
    seen[h] = s

    nm = os.path.splitext(s)[0]
    mt = re.match(r"^(\d{4}-\d{2}-\d{2})_(.+)$", nm)
    collected = mt.group(1) if mt else ""
    title = mt.group(2) if mt else nm
    # 去掉文件名尾部的重复下载后缀 _20261004220602_xxxx
    title = re.sub(r"_20\d{12}_[0-9a-f]{6,}$", "", title)
    aid = "srt_" + h[:16]

    rel, _ = W.write_note({
        "aweme_id": aid, "title": title, "folder": "ai",
        "collected": collected, "transcript": text,
        "srt_path": sp, "video_path": os.path.join(OUT, nm + ".mp4"),
    })
    KB.upsert_doc({
        "aweme_id": aid, "title": title, "folder": "ai",
        "collected": collected, "transcript": text,
        "srt_path": sp, "video_path": os.path.join(OUT, nm + ".mp4"),
        "note_path": rel, "fp": h,
    })
    added += 1
    if added % 10 == 0:
        print("  ...已灌 %d 条 (%.0fs)" % (added, time.time() - t0))

print("\n灌入 %d 条唯一字幕，耗时 %.1fs" % (added, time.time() - t0))
W.update_index()
print("索引已刷新，笔记数:", W.count_notes())
print("库统计:", json.dumps(KB.stats(), ensure_ascii=False))

print("\n=== 真实查询验证 ===")
for q in ["AI 编程", "怎么用 codex", "开源项目推荐", "自动化 脚本"]:
    r = KB.search(q, limit=3, mode="fuse")
    print("\n「%s」→ %d 条" % (q, r.get("count", 0)))
    for it in r.get("items", [])[:3]:
        print("   sim=%.3f kw=%.3f | %s" % (it["sim"], it["kw"], it["title"][:55]))

print("\n=== 纯关键词模式 ===")
r = KB.search("codex", limit=3, mode="kw")
print("「codex」kw 模式 → %d 条" % r.get("count", 0))
for it in r.get("items", [])[:3]:
    print("   kw=%.3f | %s" % (it["kw"], it["title"][:55]))
