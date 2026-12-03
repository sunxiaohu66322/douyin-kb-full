# -*- coding: utf-8 -*-
"""一次性探针：收藏夹表结构 + 采集器接口（用完即删）"""
import os, sqlite3, re, io, sys

DB = r"G:\Users\Administrator\Documents\抖音收藏转知识库\db\douyin_kb.sqlite"
SC = r"G:\Users\Administrator\Documents\抖音收藏转知识库\scripts\collect_v8_batch.py"

out = []
cx = sqlite3.connect(DB)
cols = [r[1] for r in cx.execute("PRAGMA table_info(favorite_page_items)")]
out.append("列: %s" % cols)
out.append("总行: %s" % cx.execute("select count(*) from favorite_page_items").fetchone()[0])
out.append("收藏夹: %s" % cx.execute(
    "select folder_name,count(*),max(found_at) from favorite_page_items "
    "group by 1 order by 2 desc limit 10").fetchall())
out.append("样本: %s" % (cx.execute("select * from favorite_page_items limit 2").fetchall(),))
out.append("表: %s" % [r[0] for r in cx.execute(
    "select name from sqlite_master where type='table'")])
cx.close()

out.append("---- collect_v8_batch.py 头部 ----")
try:
    src = open(SC, "r", encoding="utf-8", errors="replace").read()
    out.append("字节 %d" % len(src))
    # 抽 argparse 与 DB 写入点
    for m in re.finditer(r'add_argument\((.*?)\)', src, re.S):
        out.append("arg: " + " ".join(m.group(1).split())[:160])
    for kw in ["INSERT INTO favorite_page_items", "REPLACE INTO favorite_page_items",
               "video_id", "folder_name", "DB =", "def main"]:
        for m in re.finditer(re.escape(kw), src):
            ln = src[:m.start()].count("\n") + 1
            out.append("  %s @L%d" % (kw, ln))
            break
except Exception as ex:
    out.append("读取失败: %s" % ex)

print("\n".join(out))
