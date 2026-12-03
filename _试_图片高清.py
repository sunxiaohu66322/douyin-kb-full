# -*- coding: utf-8 -*-
"""试：抖音图集 URL 能否去掉 ~tplv- 缩略模板拿到原图（签名是否覆盖路径）。

判定：对同一张图三种形态各发一次 Range 请求
  A 原样              —— 基线
  B 去掉 ~tplv- 段    —— 若 200 且更大，说明签名不覆盖 tplv，可拿原图
  C 换成 ~noop        —— 常见原图形态
"""
import io
import os
import re
import sys
import urllib.request
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, HERE)
import importlib                                    # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def get(url):
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Referer": "https://www.douyin.com/"})
        with urllib.request.urlopen(req, timeout=40) as r:
            b = r.read()
        im = Image.open(io.BytesIO(b))
        return {"st": 200, "bytes": len(b), "size": im.size}
    except Exception as ex:                          # noqa: BLE001
        return {"st": str(ex)[:60], "bytes": 0, "size": None}


def main():
    aid = sys.argv[1] if len(sys.argv) > 1 else "7697831058788621489"
    mod = importlib.import_module("_重取图文_真集")
    got = mod.ego_images([aid])
    urls = (got.get("results") or [{}])[0].get("imgs") or []
    print("图集 %d 张" % len(urls))
    if not urls:
        return 1
    # 挑一张带 tplv 的
    u = next((x for x in urls if "~tplv-" in x), urls[0])
    print("\n原 URL:\n ", u[:200])
    variants = {"A 原样": u}
    variants["B 去 tplv"] = re.sub(r"~tplv-[^/?~]+", "", u)
    variants["C noop"] = re.sub(r"~tplv-[^/?~]+", "~noop", u)
    for k, v in variants.items():
        r = get(v)
        print("  %-10s %s %s bytes=%s" % (k, r["st"], r["size"], r["bytes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
