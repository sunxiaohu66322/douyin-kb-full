# -*- coding: utf-8 -*-
"""给「标题是裸 aweme_id」的条目补一个可读标题。

成因：这两条是用纯 URL 下载的（没有分享文案），下载器拿不到 desc，
就把文件名定成了 aweme_id，一路带进 Obsidian 与向量库。
逐字稿是好的 → 从正文里截一句当标题，并重命名笔记文件。

用法：先 --dry 看，再实跑。
"""
import os
import re
import sqlite3
import sys

DRY = "--dry" in sys.argv
DB = r"I:\DSHHome\douyin_kb\kb_vec.sqlite"
KB = (r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian"
      r"\10-AI互动库\07-抖音知识库\01-原始采集\ai")

_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')


def safe(name, n=50):
    s = _BAD.sub("_", (name or "").strip())
    s = re.sub(r"\s+", " ", s)
    return s[:n].strip(" .") or "未命名"


def title_from_text(t):
    """从逐字稿里取一句像标题的话：优先第一个带标点的完整句。"""
    t = re.sub(r"\s+", "", t or "")
    if not t:
        return ""
    # 抖音口播开头常是「大家好，今天…」——取第一段到第一个句末标点
    m = re.match(r"^(.{8,60}?)[。！？!?，,]", t)
    if m:
        return m.group(1)
    return t[:40]


c = sqlite3.connect(DB)
rows = list(c.execute(
    "SELECT id, title, note_path, transcript FROM kb_docs ORDER BY id"))
n = 0
for i, t, np, tr in rows:
    t = (t or "").strip()
    if not (not t or re.fullmatch(r"\d{10,}", t)):
        continue
    new = title_from_text(tr)
    if not new:
        print("id=%s 逐字稿为空，跳过" % i)
        continue
    n += 1
    print("id=%s" % i)
    print("   旧: %s" % t)
    print("   新: %s" % new)
    if DRY:
        continue
    # 1) 改向量库
    c.execute("UPDATE kb_docs SET title=? WHERE id=?", (new, i))
    # 2) 改笔记文件名 + 正文标题（保留 aweme_id 在 frontmatter 里，仍可幂等）
    old_rel = np
    old_abs = os.path.join(os.path.dirname(KB), "..", old_rel)  # 相对 obsidian 根
    old_abs = os.path.normpath(os.path.join(
        r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian", old_rel))
    if old_abs and os.path.exists(old_abs):
        with open(old_abs, "r", encoding="utf-8") as f:
            body = f.read()
        new_stem = "%s-%s" % (os.path.basename(old_abs)[:10], safe(new))
        new_abs = os.path.join(os.path.dirname(old_abs), new_stem + ".md")
        body = re.sub(r"^name: .*$", "name: %s" % new, body, count=1, flags=re.M)
        body = re.sub(r"^# .*$", "# %s" % new, body, count=1, flags=re.M)
        with open(new_abs, "w", encoding="utf-8") as f:
            f.write(body)
        if os.path.normcase(new_abs) != os.path.normcase(old_abs):
            os.remove(old_abs)
        new_rel = os.path.relpath(
            new_abs,
            r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian"
        ).replace("\\", "/")
        c.execute("UPDATE kb_docs SET note_path=? WHERE id=?", (new_rel, i))
        print("   笔记: %s" % new_stem)
c.commit()
print()
print("处理 %d 条（dry=%s）" % (n, DRY))
c.close()
