# -*- coding: utf-8 -*-
"""重下 17 条图文作品的**图片** —— v2，修正上一版的三个判断错误。

★ 上一版错在哪（必须记下来，别再犯）：
  1) 我把「抖音返回 视频:1」当成「这作品是视频」→ **错**。图文作品的详情里
     本来就有 1 个轮播视频轨；真正的判据是 `图片: N (N>=2)`。
  2) 我用 `video_path` 是否为空来判类型 → **错**。图文的 video_path 天然为空。
  3) 我把前 3 条的图目录改名成 `.bad-` 并继续 → **错**，那是正确目录。
     已全部回滚（实测 17 个目录都在，文件数 3–39 不变）。

★ 这一版的做法（顺序很关键）：
  ① **先把旧目录改名 `.old-<ts>`**（挪开，不删）
  ② 再跑 pipeline —— 它见不到旧目录，才会真下新图（否则会「幂等复用」脏图）
  ③ 找到新目录，改名回 `搜索_<aid>`（保持前端 image_dir 不变）
  ④ 比对新旧首图 MD5，确认真的换了
  ⑤ 重算 cover_trust

用法：python _重下17图文_v2.py [--dry] [--limit N]
"""
import os
import sys
import json
import hashlib
import shutil
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, r"D:\SimonApp\douyin-downloader")

IMG_BASE = r"J:\抖音视频\9123\图文"
BAD = r"D:\DSH_Cache\cache\tmp\_bad18.json"
TS = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
LOG = os.path.join(HERE, "_重下17图文v2-%s.log" % TS)


def log(m):
    line = "[%s] %s" % (datetime.datetime.now().strftime("%H:%M:%S"), m)
    print(line, flush=True)
    try:
        open(LOG, "a", encoding="utf-8").write(line + "\n")
    except Exception:
        pass


def md5(p):
    try:
        h = hashlib.md5()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        return h.hexdigest()
    except Exception:
        return ""


def first_img(d):
    """目录里序号最小的一张图"""
    if not d or not os.path.isdir(d):
        return ""
    fs = sorted(f for f in os.listdir(d)
                if f.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')))
    return os.path.join(d, fs[0]) if fs else ""


def find_new_dir(aid):
    """图文下所有以 aid 结尾的目录"""
    out = []
    try:
        for d in os.listdir(IMG_BASE):
            p = os.path.join(IMG_BASE, d)
            if os.path.isdir(p) and d.endswith(aid):
                out.append(p)
    except OSError:
        pass
    return out


def main():
    dry = "--dry" in sys.argv
    lim = 99
    if "--limit" in sys.argv:
        lim = int(sys.argv[sys.argv.index("--limit") + 1])
    bad = json.load(open(BAD, encoding="utf-8"))[:lim]
    log("处理 %d 条%s" % (len(bad), "（DRY）" if dry else ""))

    if dry:
        for x in bad:
            aid = x["aweme_id"]
            ds = find_new_dir(aid)
            log("  %s  目录 %d 个: %s" % (aid, len(ds), [os.path.basename(p) for p in ds]))
        return

    import douyin_cli_pipeline as D
    log("管线: %s" % getattr(D, "__file__", "?"))

    ok = fail = 0
    res = []
    for i, x in enumerate(bad, 1):
        aid = x["aweme_id"]
        url = "https://www.douyin.com/video/" + aid
        log("── [%d/%d] %s %s" % (i, len(bad), aid, (x.get("title") or "")[:34]))

        old_dirs = find_new_dir(aid)
        old_md5 = ""
        if old_dirs:
            old_md5 = md5(first_img(old_dirs[0]))
            # ① 先把旧目录挪开（不删）
            put_aside = []
            for p in old_dirs:
                dst = p + ".old-" + TS
                try:
                    shutil.move(p, dst)
                    put_aside.append(os.path.basename(dst))
                except Exception as ex:
                    log("   旧目录挪开失败: %s" % ex)
            log("   旧目录已挪开 %d 个（首图 md5=%s）" % (len(put_aside), (old_md5 or "")[:10]))

        # ② 真下
        try:
            r = D.pipeline(url)
        except Exception as ex:
            log("   管线异常: %s" % ex)
            res.append({"aid": aid, "ok": False, "err": str(ex)})
            fail += 1
            continue
        log("   pipeline: success=%s imgs=%s err=%s" % (
            r.get("success"), r.get("image_ok") or r.get("image_total"),
            (r.get("error") or "")[:70]))

        # ③ 找新目录（不带 .old- 的）
        cand = [p for p in find_new_dir(aid) if ".old-" not in p
                and ".bad-" not in p]
        if not cand:
            log("   ★ 没找到新目录")
            res.append({"aid": aid, "ok": False, "err": "无新目录"})
            fail += 1
            continue
        new_dir = cand[0]
        tgt = os.path.join(IMG_BASE, "搜索_" + aid)
        try:
            if os.path.normpath(new_dir) != os.path.normpath(tgt):
                if os.path.exists(tgt):
                    shutil.move(tgt, tgt + ".dup-" + TS)
                shutil.move(new_dir, tgt)
            # ④ 验证换了
            new_md5 = md5(first_img(tgt))
            changed = bool(new_md5) and new_md5 != old_md5
            n = len([f for f in os.listdir(tgt)
                     if f.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))])
            log("   新首图 md5=%s  %s  图片 %d 张" % (
                new_md5[:10], "已换（不同）" if changed else "★未变（仍是旧图）", n))
            if changed and n >= 2:
                ok += 1
                res.append({"aid": aid, "ok": True, "imgs": n,
                            "md5_old": old_md5, "md5_new": new_md5})
            else:
                fail += 1
                res.append({"aid": aid, "ok": False,
                            "err": "首图未变" if not changed else "图片数 %d" % n})
        except Exception as ex:
            log("   ★ 目录替换失败: %s" % ex)
            res.append({"aid": aid, "ok": False, "err": str(ex)})
            fail += 1

    log("===== 完成：成功 %d / 失败 %d =====" % (ok, fail))
    json.dump(res, open(os.path.join(HERE, "_重下17v2结果-%s.json" % TS), "w",
                        encoding="utf-8"), ensure_ascii=False, indent=1)

    p = os.path.join(HERE, "数据", "图文封面体检.json")
    if os.path.exists(p):
        try:
            os.remove(p)
            log("已清封面体检缓存")
        except Exception:
            pass


if __name__ == "__main__":
    main()
