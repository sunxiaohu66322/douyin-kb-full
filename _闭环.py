# -*- coding: utf-8 -*-
"""小规模真实闭环验证 —— 一条视频从「视频+字幕」走到「分类归档」。

主人 2026-10-11 指令：不要改大范围代码、不做架构重构、不接定时任务、
不处理 5059 全部数据。**先证明「一条视频完整走通」。**

链路（每步都落真实文件）：
    视频 → ①VLM理解 → ②知识稿(结合字幕) → ③结构化知识卡
         → ④Wiki化(本地模型) → ⑤标签(本地模型) → ⑥重新分类归档

用法：
  python _闭环.py --limit 10
  python _闭环.py --limit 10 --model qwen3-vl:2b --skip-vlm   # 复用已有理解产物
"""
import os
import re
import sys
import json
import time
import argparse
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 流水线台账 as L                                       # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
VLM_DIR = r"J:\抖音视频\_理解"
OUT_ROOT = os.path.join(HERE, "_闭环测试")
FFMPEG = "ffmpeg"

VLM_PROMPT = (
    "你在看一条抖音短视频的若干关键帧。请用中文输出**结构化观察**，不要客套：\n"
    "1. 画面在讲什么（一句话）；\n"
    "2. 出现的文字/字幕（逐条抄下来，不要概括）；\n"
    "3. 画面里的关键物件、界面、图表；\n"
    "4. 这条视频的可复用点（能当素材/能照做的方法）。\n"
    "看不清就说看不清，不要编。"
)

DRAFT_PROMPT = (
    "你是知识编辑。下面是一条短视频的【画面理解】与【字幕逐字稿】。\n"
    "请把两者**合并**成一份可复用的知识稿。要求：\n"
    "1. 标题：一句话概括这条视频在教我什么；\n"
    "2. 核心要点：3-6 条，必须具体（有工具名/参数/步骤/命令就写出来）；\n"
    "3. 可照做的步骤：如果有，写成 1.2.3.；没有就写「本条无可照做步骤」；\n"
    "4. 适用场景：这条知识什么情况下用得上。\n"
    "只输出正文，不要任何客套与免责声明。不确定的写「不确定」，不要编。"
)

WIKI_PROMPT = (
    "你是知识库整理员。把下面这份知识稿写成一条 **Wiki 词条**。严格按这个格式输出，"
    "不要加任何额外说明：\n\n"
    "TITLE: <词条名，名词短语，不超过 20 字>\n"
    "SUMMARY: <一句话摘要，不超过 60 字>\n"
    "TAGS: <3-6 个标签，中文，逗号分隔>\n"
    "CATEGORY: <从这八个里选一个：Agent与智能体 / 编码助手 / 知识库与检索 / 模型与推理 / "
    "本地部署与工具 / 采集与自动化 / 运营与商业 / 写作与创作>\n"
    "GRADE: <A 或 B 或 C。A=有具体做法能照做；B=有信息量但照做不了；C=没用>\n"
    "BODY:\n<词条正文，200-500 字，分点写，保留关键参数与工具名>\n"
)


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(*a):
    print("[%s]" % now(), *a, flush=True)


def _post(path, payload, timeout=900):
    req = urllib.request.Request(
        OLLAMA + path, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return json.load(r)


def ask(prompt, model, images=None, timeout=900):
    msg = {"role": "user", "content": prompt}
    if images:
        msg["images"] = images
    r = _post("/api/chat", {"model": model, "messages": [msg], "stream": False,
                            "think": False, "options": {"num_ctx": 8192}},
              timeout=timeout)
    return ((r.get("message") or {}).get("content") or "").strip()


def grab_frames(video, n=4, width=640):
    import base64
    import subprocess
    if not os.path.exists(video):
        return []
    out = subprocess.run(
        [FFMPEG, "-v", "error", "-i", video,
         "-vf", "fps=1/6,scale=%d:-1" % width,
         "-frames:v", str(n), "-f", "image2pipe",
         "-vcodec", "mjpeg", "-"],
        capture_output=True, timeout=180,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if out.returncode != 0 or not out.stdout:
        return []
    buf, frames, i = out.stdout, [], 0
    while i < len(buf) - 1:
        if buf[i] == 0xFF and buf[i + 1] == 0xD8:
            j = buf.find(b"\xFF\xD9", i)
            if j < 0:
                break
            frames.append(base64.b64encode(buf[i:j + 2]).decode())
            i = j + 2
        else:
            i += 1
    return frames[:n]


def read_srt(path):
    if not path or not os.path.exists(path):
        return ""
    rows = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.isdigit() and "-->" not in ln:
                rows.append(ln)
    return "\n".join(rows)


def safe(name, n=60):
    return re.sub(r'[\\/:*?"<>|\n\r\t]', "_", name).strip()[:n] or "untitled"


def parse_wiki(text):
    """从模型输出里抠出 TITLE/SUMMARY/TAGS/CATEGORY/GRADE/BODY。"""
    d = {"TITLE": "", "SUMMARY": "", "TAGS": "", "CATEGORY": "",
         "GRADE": "", "BODY": ""}
    body_at = None
    for ln in text.splitlines():
        s = ln.strip()
        for k in ("TITLE", "SUMMARY", "TAGS", "CATEGORY", "GRADE"):
            if s.upper().startswith(k + ":"):
                d[k] = s.split(":", 1)[1].strip()
        if s.upper().startswith("BODY:"):
            body_at = text.index(ln) + len(ln)
    if body_at is not None:
        d["BODY"] = text[body_at:].strip()
    if not d["BODY"]:
        # 模型没按格式 → 整段当正文，至少不丢内容
        d["BODY"] = text.strip()
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--queue", default=os.path.join(HERE, "数据", "_闭环测试队列.json"))
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--model", default=None, help="默认 None = 用视觉后端当前默认（llamacpp 8B）")
    ap.add_argument("--skip-vlm", action="store_true",
                    help="复用 J:\\抖音视频\\_理解 里已有的理解产物")
    args = ap.parse_args()

    with open(args.queue, "r", encoding="utf-8") as f:
        queue = json.load(f)[:args.limit]

    for sub in ("1-VLM理解", "2-知识稿", "3-知识卡", "4-Wiki词条",
                "5-标签", "6-分类归档"):
        os.makedirs(os.path.join(OUT_ROOT, sub), exist_ok=True)

    log("闭环开始 · %d 条 · 模型 %s" % (len(queue), args.model))
    report = {"at": now(), "model": args.model, "total": len(queue),
              "items": [], "steps": {"vlm": 0, "draft": 0, "card": 0,
                                     "wiki": 0, "tag": 0, "classify": 0}}
    t0 = time.time()

    for i, rec in enumerate(queue, 1):
        vid = rec["aweme_id"]
        title = (rec.get("title") or vid).strip()
        stem = safe(L.norm(title) or vid)
        log("── [%d/%d] %s" % (i, len(queue), title[:46]))
        item = {"aweme_id": vid, "title": title, "steps": {}, "files": {}}

        # ── ① VLM 理解 ────────────────────────────────────────────────
        vlm_md = os.path.join(VLM_DIR, stem + ".md")
        vlm_js = os.path.join(VLM_DIR, stem + ".json")
        if not (args.skip_vlm and os.path.exists(vlm_js)):
            frames = grab_frames(rec["video_path"])
            if not frames:
                item["steps"]["vlm"] = "fail:抽帧失败"
                report["items"].append(item)
                log("   ✗ 抽帧失败，跳过")
                continue
            vision = ask(VLM_PROMPT, args.model, images=frames)
            if not vision:
                item["steps"]["vlm"] = "fail:模型空返回"
                report["items"].append(item)
                log("   ✗ VLM 空返回，跳过")
                continue
            srt_txt = read_srt(rec["srt_path"])
            with open(vlm_js, "w", encoding="utf-8") as f:
                json.dump({"aweme_id": vid, "title": title, "model": args.model,
                           "at": now(), "video": rec["video_path"],
                           "srt": rec["srt_path"], "vision": vision,
                           "frames": len(frames)}, f, ensure_ascii=False, indent=1)
            with open(vlm_md, "w", encoding="utf-8") as f:
                f.write("# %s\n\n## 画面理解（%s）\n\n%s\n\n## 字幕对照\n\n%s\n"
                        % (title, args.model, vision, srt_txt[:6000] or "（无字幕）"))
            log("   ① VLM 理解 ✓ (%d 帧)" % len(frames))
        else:
            with open(vlm_js, "r", encoding="utf-8") as f:
                vision = json.load(f).get("vision") or ""
            log("   ① VLM 理解 ✓ (复用已有)")
        item["steps"]["vlm"] = "ok"
        report["steps"]["vlm"] += 1
        item["files"]["vlm_md"] = vlm_md
        item["files"]["vlm_json"] = vlm_js
        # 拷一份到测试目录留证
        import shutil
        shutil.copy2(vlm_md, os.path.join(OUT_ROOT, "1-VLM理解", stem + ".md"))

        srt_txt = read_srt(rec["srt_path"])

        # ── ② 知识稿（VLM + 字幕 合并）───────────────────────────────
        draft = ask(DRAFT_PROMPT + "\n\n【画面理解】\n" + vision[:3000] +
                    "\n\n【字幕逐字稿】\n" + (srt_txt[:3000] or "（无字幕）"),
                    args.model)
        if not draft:
            item["steps"]["draft"] = "fail:模型空返回"
            report["items"].append(item)
            log("   ✗ 知识稿空返回")
            continue
        dp = os.path.join(OUT_ROOT, "2-知识稿", stem + ".md")
        with open(dp, "w", encoding="utf-8") as f:
            f.write("---\naweme_id: %s\ntitle: %s\nvideo: %s\nmodel: %s\nat: %s\n---\n\n"
                    "# %s\n\n%s\n\n---\n\n## 附：字幕逐字稿\n\n%s\n"
                    % (vid, title, rec["video_path"], args.model, now(),
                       title, draft, srt_txt[:8000] or "（无字幕）"))
        item["steps"]["draft"] = "ok"
        report["steps"]["draft"] += 1
        item["files"]["draft"] = dp
        log("   ② 知识稿 ✓ (%d 字)" % len(draft))

        # ── ③ 结构化知识卡（同一份稿 + 元数据头）─────────────────────
        cp = os.path.join(OUT_ROOT, "3-知识卡", stem + ".md")
        with open(cp, "w", encoding="utf-8") as f:
            f.write("---\nname: %s\naweme_id: %s\npublish: %s\nframe: %s\n"
                    "source: %s\nsrt: %s\n---\n\n%s\n"
                    % (safe(title, 80), vid, rec.get("publish") or "",
                       rec.get("folder") or "", rec["video_path"],
                       rec["srt_path"], draft))
        item["steps"]["card"] = "ok"
        report["steps"]["card"] += 1
        item["files"]["card"] = cp
        log("   ③ 知识卡 ✓")

        # ── ④ Wiki 化（本地模型出结构化词条）────────────────────────
        wikitext = ask(WIKI_PROMPT + "\n\n【知识稿】\n" + draft[:3500], args.model)
        wd = parse_wiki(wikitext)
        wp = os.path.join(OUT_ROOT, "4-Wiki词条", stem + ".md")
        with open(wp, "w", encoding="utf-8") as f:
            f.write("---\nname: %s\ntitle: %s\nsummary: %s\ntags: [%s]\n"
                    "category: %s\ngrade: %s\naweme_id: %s\nsource: 抖音\nmodel: %s\n"
                    "created: %s\n---\n\n# %s\n\n> %s\n\n%s\n"
                    % (stem, wd["TITLE"] or title, wd["SUMMARY"], wd["TAGS"],
                       wd["CATEGORY"], wd["GRADE"], vid, args.model, now(),
                       wd["TITLE"] or title, wd["SUMMARY"], wd["BODY"]))
        item["steps"]["wiki"] = "ok"
        report["steps"]["wiki"] += 1
        item["files"]["wiki"] = wp
        item["wiki"] = {"TITLE": wd["TITLE"], "SUMMARY": wd["SUMMARY"],
                        "TAGS": wd["TAGS"], "CATEGORY": wd["CATEGORY"],
                        "GRADE": wd["GRADE"]}
        log("   ④ Wiki 词条 ✓ [%s|%s] %s" % (wd["GRADE"], wd["CATEGORY"],
                                              (wd["TITLE"] or "")[:24]))

        # ── ⑤ 标签结果（机器可读 json）───────────────────────────────
        tags = [t.strip() for t in re.split(r"[,，、]", wd["TAGS"]) if t.strip()]
        tp = os.path.join(OUT_ROOT, "5-标签", stem + ".json")
        with open(tp, "w", encoding="utf-8") as f:
            json.dump({"aweme_id": vid, "title": title,
                       "wiki_title": wd["TITLE"], "tags": tags,
                       "category": wd["CATEGORY"], "grade": wd["GRADE"],
                       "summary": wd["SUMMARY"], "tag_count": len(tags),
                       "at": now()}, f, ensure_ascii=False, indent=1)
        item["steps"]["tag"] = "ok"
        item["tags"] = tags
        report["steps"]["tag"] += 1
        item["files"]["tags"] = tp
        log("   ⑤ 标签 ✓ %s" % "、".join(tags[:6]))

        # ── ⑥ 重新分类归档（按 CATEGORY 落到目录树）────────────────
        cat = wd["CATEGORY"].strip() or "未分类"
        cat = re.sub(r'[\\/:*?"<>|]', "_", cat)
        cdir = os.path.join(OUT_ROOT, "6-分类归档", cat)
        os.makedirs(cdir, exist_ok=True)
        final = os.path.join(cdir, "%s-%s.md" % (
            (rec.get("publish") or "")[:10] or now()[:10], safe(title, 60)))
        with open(final, "w", encoding="utf-8") as f:
            f.write("---\nname: %s\ntitle: %s\ncategory: %s\ngrade: %s\n"
                    "tags: [%s]\naweme_id: %s\nsource: 抖音\nclassified: %s\n---\n\n"
                    "# %s\n\n> %s\n\n%s\n\n---\n\n## 原始素材\n\n- 视频：`%s`\n- 字幕：`%s`\n"
                    % (stem, wd["TITLE"] or title, cat, wd["GRADE"], wd["TAGS"],
                       vid, now(), wd["TITLE"] or title, wd["SUMMARY"], wd["BODY"],
                       rec["video_path"], rec["srt_path"]))
        item["steps"]["classify"] = "ok"
        item["category"] = cat
        report["steps"]["classify"] += 1
        item["files"]["final"] = final
        log("   ⑥ 分类归档 ✓ → %s" % cat)

        report["items"].append(item)

    report["elapsed"] = round(time.time() - t0, 1)
    with open(os.path.join(OUT_ROOT, "_报告.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    log("闭环结束 · 六步计数 %s · 用时 %.1fs"
        % (report["steps"], report["elapsed"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
