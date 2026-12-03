# -*- coding: utf-8 -*-
"""把「图文作品」当视频下坏的那 13 条补成图文（取图 + 落盘 + 台账）。

为什么单独一个脚本：
  这 13 条 /video/<id> 会 302 到 /note/<id>，页面 <video> 只是配乐，
  根本没有 video 轨 —— 所以「下载完但 ffprobe 无 video 流」是正确结论，
  不是网络失败。正确产物是图集，不是 mp4。

做的事：
  ① ego 打开 /note/<id>，从 RENDER_DATA + CSS 背景图里取出全部图片地址
  ② 归一化成原图（去掉 ~tplv-... 缩放段）
  ③ 落到 J:\\抖音视频\\9123\\图文\\<aid>\\01.jpeg ...（已存在则跳过）
  ④ 把那条音频 mp4 改名为 *.audio-only-mv（留证，不删）
  ⑤ 结果写 数据/_图文13结果.json，可复查

用法：
  python _下_图文13.py --limit 2      # 先试 2 条
  python _下_图文13.py                # 全部 13 条
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

DATA = os.path.join(HERE, "数据")
STATE = os.path.join(DATA, "_修全音频_状态.json")
OUT = os.path.join(DATA, "_图文13结果.json")
NOTE_ROOT = r"J:\抖音视频\9123\图文"
EGO_CANDS = [
    r"F:\Users\Administrator\.local\share\ego\active_version_dir\ego-browser.exe",
]
MJS = os.path.join(HERE, "_取图文.mjs")
BEGIN, END = "RESULT_JSON_BEGIN", "RESULT_JSON_END"


def say(m):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), m), flush=True)


def find_ego():
    for p in EGO_CANDS:
        if os.path.exists(p):
            return p
    raise RuntimeError("找不到 ego-browser.exe")


def run_ego(aids, timeout=600):
    exe = find_ego()
    args = json.dumps({"aids": [str(a) for a in aids]}, ensure_ascii=False)
    code = ("globalThis.__EGO_ARGS=JSON.parse(decodeURIComponent('%s'));"
            "await import('file:///%s')"
            % (urllib.parse.quote(args, safe=""), MJS.replace("\\", "/")))
    r = subprocess.run([exe, "nodejs", "-e", code], capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, env=dict(os.environ))
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    b, e = out.find(BEGIN), out.find(END)
    if b < 0 or e <= b:
        raise RuntimeError("ego 没返回标记：%s" % out[:500])
    return json.loads(out[b + len(BEGIN):e].strip())


def variants(url):
    """返回候选 URL 列表，按「画质优 → 可用」排序。

    ★ 2026-10-26 踩坑：第一版把 ? 后面整段签名参数截掉了（以为够干净），
      结果 16 张图 1 秒内全部失败 —— 抖音图床的 x-signature/x-expires 是必需的，
      去掉就 403。所以这里**必须保留 query**。
    · 首选 ~noop（原图模板，很多图直接可用）
    · 次选原样（缩略模板 ~tplv-...:330，画质低但签名一定有效）
    """
    p, _, q = url.partition("?")
    out = []
    noop = re.sub(r"~tplv[^/]*?\.(jpe?g|png|webp)$", r"~noop.\1", p)
    if noop != p:
        out.append(noop + ("?" + q if q else ""))
    out.append(url)
    return out


def key_of(url):
    m = re.search(r"/(?:image-cut-tos|aweme)/([0-9a-zA-Z_.-]+)", url)
    return m.group(1) if m else url[-40:]


def download(url, dst):
    """下载一张；失败返回 (False, 0, 原因)。"""
    tmp = dst + ".part"
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0.0.0 Safari/537.36"),
        "Referer": "https://www.douyin.com/",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=90) as r, open(tmp, "wb") as f:
            n = 0
            while True:
                c = r.read(1 << 16)
                if not c:
                    break
                f.write(c)
                n += len(c)
        with open(tmp, "rb") as f:
            head = f.read(4)
        ok = n > 1024 and (head[:2] == b"\xff\xd8" or head[:4] == b"\x89PNG"
                           or head[:4] == b"RIFF")
        if ok:
            os.replace(tmp, dst)
            return True, n, ""
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False, n, "内容不是图片（%d 字节，头 %s）" % (n, head.hex())
    except Exception as ex:                      # noqa: BLE001
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False, 0, "%s: %s" % (type(ex).__name__, str(ex)[:100])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    with open(STATE, "r", encoding="utf-8") as f:
        st = json.load(f)
    done = st.get("done") or {}
    fails = [(a, v.get("path") or "") for a, v in done.items()
             if v.get("status") == "failed"]
    if args.limit:
        fails = fails[:args.limit]
    say("待补图文 %d 条" % len(fails))
    if not fails:
        return 0

    got = run_ego([a for a, _ in fails], timeout=300 + 40 * len(fails))
    by_aid = {str(r.get("aid")): r for r in (got.get("results") or [])}

    result = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "items": []}
    for aid, mp4 in fails:
        info = by_aid.get(aid) or {}
        raw = info.get("urls") or []
        # 每张图留一组候选（原图模板 → 原样），用 key 去重
        uniq, seen = [], {}
        for u in raw:
            for v in variants(u):
                k = key_of(v)
                if k in seen:
                    continue
                seen[k] = 1
                uniq.append(v)
                break
        say("%s 取到 %d 条地址 → 去重后 %d 张" % (aid, len(raw), len(uniq)))
        if not uniq:
            result["items"].append({"aid": aid, "ok": False, "msg": "没取到图片地址"})
            continue

        outdir = os.path.join(NOTE_ROOT, aid)
        os.makedirs(outdir, exist_ok=True)
        okn, badn, first_err = 0, 0, ""
        for i, u in enumerate(uniq, 1):
            dst = os.path.join(outdir, "%02d.jpeg" % i)
            if os.path.exists(dst) and os.path.getsize(dst) > 3072:
                okn += 1
                continue
            ok, n, err = False, 0, ""
            for cand in variants(u):          # 原图模板失败就退回原样
                ok, n, err = download(cand, dst)
                if ok:
                    break
            if ok:
                okn += 1
            else:
                badn += 1
                if not first_err:
                    first_err = err
        # ★ 2026-10-26：不再把那条音频 mp4 改名。
        #   理由：videos.video_path 指的就是它，改名会让面板读不到这条记录。
        #   这条 mp4 留着无害（面板本来就有「纯音频」徽标），图集另存目录即可。
        if mp4 and os.path.exists(mp4):
            say("  · 原 mp4 保留（面板仍能读到）：%s" % os.path.basename(mp4)[:40])
        say("  → 图片 %d 张成功 / %d 张失败，目录 %s%s"
            % (okn, badn, outdir, ("｜首个错误：" + first_err) if first_err else ""))
        result["items"].append({"aid": aid, "ok": okn > 0, "img_ok": okn,
                                "img_bad": badn, "dir": outdir,
                                "first_err": first_err,
                                "title": (info.get("title") or "")[:60]})

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    say("完成，结果 %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
