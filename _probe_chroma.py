# -*- coding: utf-8 -*-
"""探针：J:\knowledge\chroma_data 里到底有什么 collection、多少条，是谁的。"""
import os, sys, json
os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'

try:
    import chromadb
except ImportError as ex:
    print("chromadb 未装:", ex); sys.exit(1)

p = r"J:\knowledge\chroma_data"
c = chromadb.PersistentClient(path=p)
colls = c.list_collections()
print("collection 数:", len(colls))
for col in colls:
    try:
        n = col.count()
    except Exception as ex:
        print("  %s 读取失败: %s" % (col.name, ex)); continue
    print("\n== %s (%d 条)" % (col.name, n))
    try:
        r = col.get(limit=2, include=["documents", "metadatas"])
        for d, m in zip(r.get("documents") or [], r.get("metadatas") or []):
            print("   来源:", json.dumps(m, ensure_ascii=False)[:200])
            print("   内容:", (d or "")[:200].replace("\n", " "))
    except Exception as ex:
        print("   取样失败:", ex)

# 另一个库
p2 = r"J:\yunying\zhishiku\chroma_db"
if os.path.isdir(p2):
    print("\n\n### %s" % p2)
    c2 = chromadb.PersistentClient(path=p2)
    for col in c2.list_collections():
        print("  == %s (%d 条)" % (col.name, col.count()))
        try:
            r = col.get(limit=2, include=["documents", "metadatas"])
            for d, m in zip(r.get("documents") or [], r.get("metadatas") or []):
                print("     来源:", json.dumps(m, ensure_ascii=False)[:160])
                print("     内容:", (d or "")[:160].replace("\n", " "))
        except Exception as ex:
            print("     取样失败:", ex)
