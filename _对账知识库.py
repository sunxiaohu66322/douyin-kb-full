# -*- coding: utf-8 -*-
"""对账：Obsidian 笔记 vs 向量库条目，找出只在一边的。"""
import sqlite3, os

KB = (r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian"
      r"\10-AI互动库\07-抖音知识库\01-原始采集\ai")
DB = r"I:\DSHHome\douyin_kb\kb_vec.sqlite"

files = set()
for root, _d, fs in os.walk(KB):
    for f in fs:
        if f.endswith(".md") and not f.startswith("_"):
            files.add(os.path.splitext(f)[0])

c = sqlite3.connect(DB)
notes = set()
for (np,) in c.execute("SELECT note_path FROM kb_docs WHERE note_path<>''"):
    notes.add(os.path.splitext(os.path.basename(np))[0])

print("Obsidian md 文件 :", len(files))
print("向量库有向量的   :", len(notes))
print()
only_file = files - notes
only_db = notes - files
print("只在 Obsidian、不在向量库:", len(only_file))
for x in sorted(only_file)[:6]:
    print("   ", x[:78])
print("只在向量库、不在 Obsidian:", len(only_db))
for x in sorted(only_db)[:6]:
    print("   ", x[:78])
c.close()
