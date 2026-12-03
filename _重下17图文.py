# -*- coding: utf-8 -*-
"""重下 17 条污染图文的图片 —— 只动这 17 条，不动其他。

为什么需要重下：封面错配的根因不是渲染，是磁盘上 `图文\搜索_<aid>\` 目录里的图
被更早的下载器写混了（4 个不同作品的首图是字节级同一文件，637 张图只有 499 唯一）。
图片在抖音服务器，本地变不出来，只能重抓。

安全做法：
  ① 下载到**新目录**（<日期>_<标题>_<aid>），绝不覆盖旧目录
  ② 旧目录改名 `<old>.bad-<ts>` 保留（不删，可回滚）
  ③ 新目录改名成旧目录名 → 前端 image_dir 不用改
  ④ 重算 cover_trust，输出逐条结果

用法：python _重下17图文.py [--dry]
"""
import os
import sys
import json
import time
import shutil
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, r"D:\SimonApp\douyin-downloader")

OUT = r"J:\抖音视频\9123"
IMG_BASE = os.path.join(OUT, "图文")
BAD = os.path.join(r"D:\DSH_Cache\cache\tmp", "_bad18.json")
TS = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
LOG = os.path.join(HERE, "_重下17图文-%s.log" % TS)

def log(msg):
    line = "[%s] %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_bad():
    with open(BAD, encoding="utf-8") as f:
        return json.load(f)


def dirs_for(aid):
    """该作品在 图文\ 下的所有目录（旧 搜索_ 和其他命名）"""
    out = []
    try:
        for d in os.listdir(IMG_BASE):
            p = os.path.join(IMG_BASE, d)
            if not os.path.isdir(p):
                continue
            if d.endswith(aid) or ("搜索_" + aid) == d:
                out.append(p)
    except OSError:
        pass
    return out


def main():
    dry = "--dry" in sys.argv
    bad = load_bad()
    log("待重下 %d 条%s" % (len(bad), "（DRY RUN）" if dry else ""))
    if dry:
        for x in bad:
            ds = dirs_for(x["aweme_id"])
            log("  %s  trust=%-8s 现有目录 %d 个: %s" % (
                x["aweme_id"], x["trust"], len(ds),
                [os.path.basename(p) for p in ds]))
        return

    import douyin_cli_pipeline as D
    log("管线已加载：%s" % getattr(D, "__file__", "?"))

    ok_n = fail_n = 0
    results = []
    for i, x in enumerate(bad, 1):
        aid = x["aweme_id"]
        url = "https://www.douyin.com/video/" + aid
        log("── [%d/%d] %s  %s" % (i, len(bad), aid, (x.get("title") or "")[:40]))
        before = set(dirs_for(aid))
        try:
            r = D.pipeline(url)
        except Exception as ex:
            log("   异常: %s" % ex)
            results.append({"aid": aid, "ok": False, "err": str(ex)})
            fail_n += 1
            continue
        found = r.get("image_dir") or ""
        new_dirs = set(dirs_for(aid)) - before
        log("   success=%s  image_dir=%s  新目录=%s  错误=%s" % (
            r.get("success"), (found or "")[-50:],
            [os.path.basename(p) for p in new_dirs], (r.get("error") or "")[:80]))

        if not (found and os.path.isdir(found)):
            log("   ★ 没拿到图片目录，跳过替换")
            results.append({"aid": aid, "ok": False, "err": r.get("error") or "无 image_dir"})
            fail_n += 1
            continue
        if len(new_dirs) != 1:
            log("   ★ 新目录数不是 1，跳过替换（保守）")
            results.append({"aid": aid, "ok": False, "err": "新目录数 %d" % len(new_dirs)})
            fail_n += 1
            continue

        new_dir = list(new_dirs)[0]
        old_dirs = [p for p in before]
        try:
            if os.path.normpath(new_dir) == os.path.normpath(
                    os.path.join(IMG_BASE, "搜索_" + aid)):
                log("   ★ 新目录已直接叫 搜索_%s（无需替换）" % aid)
            else:
                # 先把旧目录挪开（保留，不删）
                parked = []
                for p in old_dirs:
                    dst = p + ".bad-" + TS
                    shutil.move(p, dst)
                    parked.append(os.path.basename(dst))
                # 再把新目录改成旧名字
                tgt = os.path.join(IMG_BASE, "搜索_" + aid)
                if os.path.exists(tgt):
                    log("   ★ 目标名已被占，保留新目录原名")
                else:
                    shutil.move(new_dir, tgt)
                    log("   已替换：%s → %s｜旧目录保留为 %s" % (
                        os.path.basename(new_dir), "搜索_" + aid, parked))
            ok_n += 1
            results.append({"aid": aid, "ok": True, "n": r.get("image_ok") or 0})
        except Exception as ex:
            log("   ★ 目录替换失败: %s" % ex)
            results.append({"aid": aid, "ok": False, "err": "替换失败 %s" % ex})
            fail_n += 1

    log("===== 完成：成功 %d / 失败 %d =====" % (ok_n, fail_n))
    with open(os.path.join(HERE, "_重下17结果-%s.json" % TS), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)

    # 重算 cover_trust
    try:
        import 媒体资产 as A
        A._TRUST_CACHE_CLEAR = True
        p = os.path.join(HERE, "数据", "图文封面体检.json")
        if os.path.exists(p):
            os.remove(p)
            log("已清封面体检缓存，下次请求重算")
    except Exception as ex:
        log("清缓存失败（不影响）: %s" % ex)


if __name__ == "__main__":
    main()
