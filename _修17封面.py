# -*- coding: utf-8 -*-
"""修 17 条污染作品的封面 —— 走「下视频 + 抽帧」，不是重下图。

★ 为什么改方案（重要，前一版方案是错的）：
  我最初以为是「图文作品的图片下混了」，打算重下图片。实测否掉了：
  用真浏览器逐条打开这 17 条作品页，**图片容器数 = 0、video 元素 = 2** ——
  它们本来就是**视频**，不是图文。
  磁盘上 `图文\搜索_<aid>\` 里的 22/14/30 张图，跟这 17 条作品**毫无关系**
  （这也正好解释了「4 个内容完全不同的作品首图是字节级同一文件」—— 那些图
  是更早的下载器按错误的 aid 建目录时写进去的）。
  所以：**重下图片是徒劳的**，只会把不存在的东西再抓一遍。
  正确修法 = 按视频处理：下 mp4 → ffmpeg 抽一帧 → 作为封面（cover_source=video_frame）。

★ 安全边界：
  · 只处理这 17 条，不碰其他作品
  · 误建的图目录改名 `.bad-<ts>` 保留，**不删**
  · 不覆盖已有 mp4（存在就复用）
  · STT 不可用不影响本任务（只下视频、只抽帧）

用法：python _修17封面.py [--dry]
"""
import os
import sys
import json
import time
import shutil
import sqlite3
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, r"D:\SimonApp\douyin-downloader")

DB = os.path.join(HERE, "数据", "knowledge_pipeline.db")
IMG_BASE = r"J:\抖音视频\9123\图文"
BAD = r"D:\DSH_Cache\cache\tmp\_bad18.json"
TS = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
LOG = os.path.join(HERE, "_修17封面-%s.log" % TS)


def log(msg):
    line = "[%s] %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def get_video_path(aid):
    try:
        c = sqlite3.connect(DB, timeout=10)
        r = c.execute("select video_path from videos where aweme_id=?", (aid,)).fetchone()
        c.close()
        return (r[0] or "") if r else ""
    except Exception:
        return ""


def set_video_path(aid, vp):
    try:
        c = sqlite3.connect(DB, timeout=10)
        c.execute("update videos set video_path=?, download_status=2, "
                  "updated_at=? where aweme_id=?",
                  (vp, datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), aid))
        c.commit()
        c.close()
        return True
    except Exception as ex:
        log("   写 video_path 失败: %s" % ex)
        return False


def park_img_dir(aid):
    """把误建的图文目录改名保留（不删）。"""
    p = os.path.join(IMG_BASE, "搜索_" + aid)
    if not os.path.isdir(p):
        return ""
    dst = p + ".bad-" + TS
    try:
        shutil.move(p, dst)
        return os.path.basename(dst)
    except Exception as ex:
        log("   图目录改名失败: %s" % ex)
        return ""


def main():
    dry = "--dry" in sys.argv
    bad = json.load(open(BAD, encoding="utf-8"))
    log("处理 %d 条%s" % (len(bad), "（DRY）" if dry else ""))

    # 路由模块里的 _cover_fetch 已支持 video_frame，直接复用，不另写抽帧
    import importlib.util as ilu
    spec = ilu.spec_from_file_location("dy_router", os.path.join(HERE, "抖音面板路由.py"))
    R = ilu.module_from_spec(spec)
    spec.loader.exec_module(R)
    log("路由已加载，_cover_fetch 可用=%s" % hasattr(R, "_cover_fetch"))

    if dry:
        for x in bad:
            aid = x["aweme_id"]
            vp = get_video_path(aid)
            log("  %s  video_path=%s  图文目录=%s" % (
                aid, "有" if (vp and os.path.exists(vp)) else "无",
                "在" if os.path.isdir(os.path.join(IMG_BASE, "搜索_" + aid)) else "无"))
        return

    import douyin_cli_pipeline as D

    ok = fail = 0
    out = []
    for i, x in enumerate(bad, 1):
        aid = x["aweme_id"]
        log("── [%d/%d] %s  %s" % (i, len(bad), aid, (x.get("title") or "")[:36]))

        vp = get_video_path(aid)
        has_mp4 = bool(vp) and os.path.exists(vp)

        if has_mp4:
            log("   已有 mp4，跳过下载：%s" % os.path.basename(vp))
        else:
            url = "https://www.douyin.com/video/" + aid
            try:
                r = D.pipeline(url)
            except Exception as ex:
                log("   管线异常: %s" % ex)
                out.append({"aid": aid, "ok": False, "err": str(ex)})
                fail += 1
                continue
            nvp = r.get("video_path") or ""
            log("   success=%s（STT 可能不可用，不算失败）video=%s err=%s" % (
                r.get("success"), (nvp or "")[-52:], (r.get("error") or "")[:70]))
            if nvp and os.path.exists(nvp):
                set_video_path(aid, nvp)
                vp = nvp
                has_mp4 = True
            else:
                log("   ★ 没拿到 mp4，本条无法修封面")
                out.append({"aid": aid, "ok": False, "err": r.get("error") or "无 mp4"})
                fail += 1
                continue

        # 废弃误建的图目录（保留改名）
        parked = park_img_dir(aid)
        if parked:
            log("   误建图目录已改名保留：%s" % parked)

        # 抽帧做封面（复用路由的 _cover_fetch）
        try:
            cv = R._cover_fetch(aid, force=True)
            log("   封面：ok=%s source=%s path=%s" % (
                cv.get("ok"), cv.get("cover_source"),
                (cv.get("cover_path") or "")[-46:]))
            if cv.get("ok"):
                ok += 1
            else:
                fail += 1
            out.append({"aid": aid, "ok": bool(cv.get("ok")),
                        "cover": cv.get("cover_path"), "src": cv.get("cover_source"),
                        "parked": parked})
        except Exception as ex:
            log("   ★ 抽帧失败: %s" % ex)
            out.append({"aid": aid, "ok": False, "err": str(ex), "parked": parked})
            fail += 1

    log("===== 完成：成功 %d / 失败 %d =====" % (ok, fail))
    json.dump(out, open(os.path.join(HERE, "_修17封面结果-%s.json" % TS), "w",
                        encoding="utf-8"), ensure_ascii=False, indent=1)

    # 清封面体检缓存（图文目录变了，trust 要重算）
    p = os.path.join(HERE, "数据", "图文封面体检.json")
    if os.path.exists(p):
        try:
            os.remove(p)
            log("已清 图文封面体检.json")
        except Exception:
            pass


if __name__ == "__main__":
    main()
