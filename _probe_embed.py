# -*- coding: utf-8 -*-
"""探针：Ollama 的嵌入接口能不能用、维度多少、中文效果如何。"""
import json, urllib.request, time

BASE = "http://127.0.0.1:11434"
MODEL = "shaw/dmeta-embedding-zh:latest"


def post(path, obj, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(obj).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


print("=== 1. 新接口 /api/embed ===")
try:
    t0 = time.time()
    r = post("/api/embed", {"model": MODEL, "input": ["抖音知识库测试", "完全无关的一句话"]})
    print("  ok, 耗时 %.2fs" % (time.time() - t0))
    embs = r.get("embeddings") or []
    print("  条数:", len(embs), "维度:", len(embs[0]) if embs else None)
except Exception as ex:
    print("  失败:", ex)

print("\n=== 2. 老接口 /api/embeddings ===")
try:
    r = post("/api/embeddings", {"model": MODEL, "prompt": "抖音知识库测试"})
    v = r.get("embedding") or []
    print("  ok, 维度:", len(v))
except Exception as ex:
    print("  失败:", ex)

print("\n=== 3. 中文语义相似度实测 ===")
try:
    docs = [
        "如何用 AI 写小说，拆书和文风提取的方法",
        "抖音视频下载后转字幕的流水线",
        "电商家具类目的运营技巧",
    ]
    q = "我想找讲 AI 写作的内容"
    r = post("/api/embed", {"model": MODEL, "input": [q] + docs})
    e = r["embeddings"]
    import math

    def cos(a, b):
        d = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return d / (na * nb)

    qv = e[0]
    for i, d in enumerate(docs, 1):
        print("  %.4f  %s" % (cos(qv, e[i]), d))
except Exception as ex:
    print("  失败:", ex)
