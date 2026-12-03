# -*- coding: utf-8 -*-
"""诊断剩下 13 条「下载完但 ffprobe 无 video 流」的真因。

现象：文件只有 0.4–1.0 MB，下载成功（HTTP 200），但 ffprobe 找不到视频流。
可能：
  A) 拿到的 URL 其实是分片/init 段（fMP4 的 init，只有 moov 没有帧）
  B) URL 过期，CDN 返回 XML/JSON 报错体
  C) 拿到的确实是音轨（mjs 又漏了 media-audio 变体名）

做法：重新探一次拿 URL，然后对每条 URL 发 Range: bytes=0-1023，
打印 HTTP 状态 / content-type / content-range / 前 64 字节（判 ftyp / moov / XML）
"""
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

STATE = os.path.join(HERE, "数据", "_修全音频_状态.json")


def head(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0.0.0 Safari/537.36"),
        "Referer": "https://www.douyin.com/",
        "Range": "bytes=0-1023",
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read(1024)
            return {
                "status": r.status,
                "ctype": r.headers.get("Content-Type"),
                "crange": r.headers.get("Content-Range"),
                "clen": r.headers.get("Content-Length"),
                "head": body[:64].decode("latin-1"),
                "hex": body[:24].hex(),
            }
    except Exception as ex:                      # noqa: BLE001
        return {"err": "%s: %s" % (type(ex).__name__, str(ex)[:200])}


def main():
    with open(STATE, "r", encoding="utf-8") as f:
        st = json.load(f)
    fails = [a for a, v in (st.get("done") or {}).items()
             if v.get("status") == "failed"]
    print("失败 %d 条：%s" % (len(fails), fails))

    import ego_取播放 as E
    got = E.get_play_urls(fails, wait_ms=1000, tries=20)
    for aid in fails:
        info = got.get(aid) or {}
        print("\n=== %s ===" % aid)
        print("  ok=%s via=%s dur=%s audioOnly=%s err=%s"
              % (info.get("ok"), info.get("srcVia"), info.get("dur"),
                 info.get("audioOnly"), (info.get("err") or "")[:80]))
        src = info.get("src") or ""
        if not src:
            continue
        # 打印 URL 里能判身份的参数
        q = src.split("?", 1)[1] if "?" in src else ""
        marks = [p for p in q.split("&")
                 if p.split("=")[0] in ("mime_type", "br", "bt", "cs", "ds",
                                        "q", "codec", "dp", "vl", "md", "l")]
        print("  轨: %s" % (src.split("?")[0].split("/media-")[-1][:60]))
        print("  参数: %s" % " ".join(marks)[:200])
        h = head(src)
        print("  探测: %s" % json.dumps(h, ensure_ascii=False)[:400])


if __name__ == "__main__":
    main()
