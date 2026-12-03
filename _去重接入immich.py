# -*- coding: utf-8 -*-
"""
把感知去重的结果接进 immich：按「重复组」打标签，人在 immich 界面里按标签筛。

输入：去重脚本产出的 重复报告.json
输出：immich 里出现「重复/G01」这样的标签，保留项带 /保留，多余项带 /多余
      同时在 immich 里建一个同名相册（可选 --album）

用法：
  python _去重接入immich.py --report "...\\重复报告.json" [--album] [--dry]
"""
import json, sys, os, time, argparse, urllib.request, urllib.error

BASE = "http://127.0.0.1:2283"


def req(method, path, body=None, token=None, timeout=60):
    r = urllib.request.Request(BASE + path,
                               data=json.dumps(body).encode() if body is not None else None,
                               method=method)
    r.add_header("Content-Type", "application/json")
    r.add_header("Accept", "application/json")
    if token:
        r.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw.decode("utf-8", "ignore")[:300]
    except Exception as e:
        return 0, str(e)


def login():
    tok = ""
    try:
        tok = open(r"H:\immich\.token", encoding="ascii").read().strip()
    except Exception:
        pass
    if tok:
        s, _ = req("GET", "/api/users/me", token=tok)
        if s == 200:
            return tok
    pw = open(r"H:\immich\.adminpw", encoding="ascii").read().split("\n")
    s, b = req("POST", "/api/auth/login", {"email": pw[1].strip(), "password": pw[0].strip()})
    if s not in (200, 201):
        print("登录失败", s, b)
        sys.exit(3)
    tok = b["accessToken"]
    open(r"H:\immich\.token", "w", encoding="ascii").write(tok)
    return tok


def all_assets(token):
    """分页拉全部资产，返回 {originalPath: id}"""
    m = {}
    page = 1
    while True:
        s, b = req("POST", "/api/search/metadata",
                   {"page": page, "size": 1000, "withExif": False}, token=token)
        if s != 200 or not b:
            break
        items = b.get("assets", {}).get("items", [])
        if not items:
            break
        for a in items:
            p = a.get("originalPath")
            if p:
                m[p.replace("\\", "/")] = a.get("id")
        if len(items) < 1000:
            break
        page += 1
    return m


def ensure_tag(token, name):
    s, b = req("GET", "/api/tags", token=token)
    for t in (b or []):
        if t.get("name") == name:
            return t["id"]
    s, b = req("POST", "/api/tags", {"name": name}, token=token)
    if s in (200, 201):
        return b.get("id")
    print("建标签失败", name, s, b)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True)
    ap.add_argument("--album", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--prefix", default="重复")
    args = ap.parse_args()

    rep = json.load(open(args.report, encoding="utf-8"))
    exact = rep.get("exact_groups", [])
    perc = rep.get("groups", [])
    sizes = {}
    print("报告: %s" % args.report)
    print("字节级组 %d · 画面组 %d" % (len(exact), len(perc)))

    # 收集每个路径的体积（报告里有 meta 的话就更好，这里用文件系统）
    def sz(p):
        if p not in sizes:
            try:
                sizes[p] = os.path.getsize(p)
            except Exception:
                sizes[p] = 0
        return sizes[p]

    groups = []
    for i, g in enumerate(exact, 1):
        groups.append(("E%02d" % i, g))
    for i, g in enumerate(perc, 1):
        groups.append(("G%02d" % i, g))

    if args.dry:
        for gid, g in groups:
            keep = max(g, key=sz)
            print("\n[%s] 保留 %s" % (gid, os.path.basename(keep)))
            for p in g:
                if p != keep:
                    print("      多余 %s (%s)" % (os.path.basename(p), gid))
        print("\n--dry 模式，未写 immich")
        return 0

    token = login()
    amap = all_assets(token)
    print("immich 资产 %d 条" % len(amap))

    done, miss, tagged = 0, 0, 0
    for gid, g in groups:
        keep = max(g, key=sz)
        tag_keep = ensure_tag(token, "%s/%s/保留" % (args.prefix, gid))
        tag_dup = ensure_tag(token, "%s/%s/多余" % (args.prefix, gid))
        if not tag_keep or not tag_dup:
            continue
        ids_keep, ids_dup = [], []
        for p in g:
            key = p.replace("\\", "/")
            aid = amap.get(key)
            if not aid:
                # 尝试不同前缀（容器内路径 /mnt/media/...）
                for k, v in amap.items():
                    if k.endswith(os.path.basename(p)):
                        aid = v
                        break
            if not aid:
                miss += 1
                continue
            (ids_keep if p == keep else ids_dup).append(aid)
        if ids_keep:
            s, _ = req("PUT", "/api/tags/%s/assets" % tag_keep, {"ids": ids_keep}, token=token)
            tagged += len(ids_keep) if s in (200, 201) else 0
        if ids_dup:
            s, _ = req("PUT", "/api/tags/%s/assets" % tag_dup, {"ids": ids_dup}, token=token)
            tagged += len(ids_dup) if s in (200, 201) else 0
        done += 1

    print("完成：处理 %d 组 · 打标 %d 个资产 · 未在 immich 找到 %d 个" % (done, tagged, miss))
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
