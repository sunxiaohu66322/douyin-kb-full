# -*- coding: utf-8 -*-
"""第三阶段 · 三级分层校验 —— 50 条真实验证。

主人 2026-10-12 指令：
  - 不扩大到 246
  - 先做 50 条真实验证
  - 建立 A 正式 / B 待验证 / C 丢弃 三级
  - **不删除推测内容**（B 类另存，不销毁）
  - 统计：原始知识点数量 / 正式保留数量 / B 类数量 / 删除数量 / 不同类型损失比例
  - 重点观察：教程类视频是否因过滤损失过大

做法：**不重跑 VLM**（复用第 2 轮已有的 10 条 + 池里已有的理解产物），
     直接对「知识稿」做三档切分 → 输出 2A-正式稿 / 2B-待验证 / 2C-丢弃。

用法：
  python _三级校验.py --limit 50            # 真跑
  python _三级校验.py --limit 50 --dry      # 只统计不写文件
"""
import os
import re
import sys
import json
import time
import argparse
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _事实校验 as V                                     # noqa: E402
import 流水线台账 as L                                    # noqa: E402

OUT = os.path.join(HERE, "_第三阶段")
OLLAMA = "http://127.0.0.1:11434"
FFMPEG = "ffmpeg"

# 与第 1 阶段同一条提示词链路 —— VLM 只描述画面 + 照抄可见文字
VLM_PROMPT = (
    "你在看一条抖音短视频的若干关键帧。请用中文输出**结构化观察**：\n"
    "1. 画面在讲什么（一句话）；\n"
    "2. 出现的文字/字幕（逐条抄下来，不要概括）；\n"
    "3. 画面里的关键物件、界面、图表；\n"
    "4. 这条视频的可复用点。\n"
    "**只描述你真正看见的。看不见就说看不见。**\n"
    "**禁止**补充画面里没出现的命令、参数、API 名称、工具选项 —— 不要推测。"
)

DRAFT_PROMPT = (
    "你是知识编辑。下面是一条短视频的【画面理解】与【字幕逐字稿】。\n"
    "请把两者**合并**成一份可复用的知识稿。要求：\n"
    "1. 标题：一句话概括这条视频在教我什么；\n"
    "2. 核心要点：3-6 条；\n"
    "3. 可照做的步骤：如果有，写成 1.2.3.；没有就写「本条无可照做步骤」；\n"
    "4. 适用场景。\n"
    "**硬约束**：凡是你写的命令、参数、文件名、配置项、产品功能名，"
    "**必须能在上面的画面理解或字幕里原样找到**。\n"
    "找不到出处的，**不要写**；确实需要提及就写明「（此处原文未提及具体名称）」。\n"
    "只输出正文，不要任何客套与免责声明。"
)
VLM_DIR = r"J:\抖音视频\_理解"
# 已有知识库参照文本：把第 1/2 轮已归档的成品全算进去（第三来源）
KB_DIRS = [os.path.join(HERE, "_闭环测试", "6-分类归档"),
           os.path.join(HERE, "_闭环测试", "4-Wiki词条"),
           os.path.join(HERE, "_闭环测试", "3-知识卡")]


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(*a):
    print("[%s]" % now(), *a, flush=True)


def safe(name, n=60):
    return re.sub(r'[\\/:*?"<>|\n\r\t]', "_", name).strip()[:n] or "untitled"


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


def load_vision(stem, rec):
    """取该条的 VLM 画面理解（第 2 轮产物 / 池里已有产物）。"""
    for p in (os.path.join(VLM_DIR, stem + ".json"),):
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f).get("vision") or ""
            except Exception:
                pass
    return ""


def load_draft(stem):
    """优先用第 2 轮已产出的知识稿。"""
    p = os.path.join(HERE, "_闭环测试", "2-知识稿", stem + ".md")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            t = f.read()
        t = re.sub(r"^---.*?---\s*", "", t, flags=re.S)
        t = t.split("## 附：字幕逐字稿")[0]
        return t.strip()
    return ""


def grab_frames(video, n=4, width=640):
    import base64
    import subprocess
    if not os.path.exists(video):
        return []
    out = subprocess.run(
        [FFMPEG, "-v", "error", "-i", video,
         "-vf", "fps=1/6,scale=%d:-1" % width,
         "-frames:v", str(n), "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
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


def _post(path, payload, timeout=900):
    import urllib.request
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


def ocr_only(vision):
    """从 VLM 输出里**只取"画面文字"那一类**，丢掉模型的解说与推测。

    为什么要拆：VLM 输出里混着两种东西 ——
      ① 真的看见的字（可当来源）
      ② 它自己的总结/发挥（不能当来源，否则就是自己给自己作证）
    判据：只保留被引号/反引号包起来的、或明确列在"出现的文字"小节下的行。
    """
    if not vision:
        return ""
    out = []
    # 引号/反引号里的字，是最可信的画面文字
    for m in re.finditer(r"[`“\"'「]([^`”\"'」\n]{2,60})[`”\"'」]", vision):
        out.append(m.group(1))
    # "出现的文字/字幕" 小节下的条目
    in_sec = False
    for ln in vision.splitlines():
        s = ln.strip()
        if re.search(r"(出现的文字|画面.{0,4}文字|字幕抄)", s):
            in_sec = True
            continue
        if in_sec:
            if re.match(r"^\s*\d+[.、)]\s*(画面|关键物件|可复用|适用)", s) or \
               re.match(r"^\s*[0-9]+[.、)]\s*画面", s):
                in_sec = False
                continue
            t = re.sub(r"^\s*[-*•\d.、)]+\s*", "", s)
            t = t.strip("`“”\"' ")
            if 2 <= len(t) <= 60:
                out.append(t)
    seen, uniq = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return "\n".join(uniq)


def make_draft(rec, stem, model):
    """真跑：抽帧 → VLM 画面理解 → 合并字幕 → 知识稿。
    返回 (draft, vision)。这与第 1 阶段同一条链路，**保证 draft 与 srt 不同源**。"""
    cache = os.path.join(VLM_DIR, stem + ".json")
    vision = ""
    if os.path.exists(cache):
        try:
            with open(cache, "r", encoding="utf-8") as f:
                vision = json.load(f).get("vision") or ""
        except Exception:
            vision = ""
    if not vision:
        frames = grab_frames(rec["video_path"])
        if frames:
            vision = ask(VLM_PROMPT, model, images=frames)
            if vision:
                try:
                    os.makedirs(VLM_DIR, exist_ok=True)
                    with open(cache, "w", encoding="utf-8") as f:
                        json.dump({"aweme_id": rec["aweme_id"], "vision": vision,
                                   "frames": len(frames), "at": now(),
                                   "model": model}, f, ensure_ascii=False, indent=1)
                except Exception:
                    pass
    srt = read_srt(rec.get("srt_path"))
    draft = ask(DRAFT_PROMPT + "\n\n【画面理解】\n" + (vision[:3000] or "（无）") +
                "\n\n【字幕逐字稿】\n" + (srt[:3000] or "（无字幕）"), model)
    # ★ 返回：draft 全文、原 vision、以及**只含画面文字的 OCR 子集**
    #   验证时用 ocr 子集当来源 —— 不用整段 vision（否则模型自己写的总结
    #   会给自己作证，等于没校验）
    return draft, vision, ocr_only(vision)


def load_kb():
    """已有知识库文本（第三来源）—— 扫已归档的成品目录。"""
    buf = []
    for kbdir in KB_DIRS:
        if not os.path.isdir(kbdir):
            continue
        for root, _dirs, files in os.walk(kbdir):
            for fn in files[:400]:
                if fn.endswith((".md", ".txt", ".json")):
                    p = os.path.join(root, fn)
                    try:
                        with open(p, "r", encoding="utf-8", errors="replace") as f:
                            buf.append(f.read()[:4000])
                    except Exception:
                        pass
    return "\n".join(buf)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--queue", default=os.path.join(HERE, "数据", "_闭环测试队列50.json"))
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--model", default=None, help="默认 None = 用视觉后端当前默认（llamacpp 8B）")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    with open(args.queue, "r", encoding="utf-8") as f:
        queue = json.load(f)[:args.limit]

    for sub in ("2A-正式稿", "2B-待验证", "2C-丢弃"):
        os.makedirs(os.path.join(OUT, sub), exist_ok=True)

    log("三级校验开始 · %d 条" % len(queue))
    kb = load_kb()
    log("已有知识库参照文本 %d 字" % len(kb))

    rows = []
    t0 = time.time()
    agg = {"orig_sections": 0, "A": 0, "B": 0, "C": 0,
           "A_chars": 0, "B_chars": 0, "C_chars": 0, "orig_chars": 0}

    for i, rec in enumerate(queue, 1):
        vid = rec["aweme_id"]
        title = (rec.get("title") or vid).strip()
        stem = safe(L.norm(title) or vid)
        kind = rec.get("_kind", "一般")

        srt = read_srt(rec.get("srt_path"))
        vis = ""
        draft = load_draft(stem)

        if not draft:
            # 这一条第 1 阶段没跑过 → 真跑 VLM + 知识稿（保证 draft 与 srt 不同源）
            draft, vis, vis_ocr = make_draft(rec, stem, args.model)
            if draft:
                dp = os.path.join(OUT, "_知识稿缓存", stem + ".md")
                os.makedirs(os.path.dirname(dp), exist_ok=True)
                with open(dp, "w", encoding="utf-8") as f:
                    f.write(draft)
        else:
            vis = load_vision(stem, rec)
            vis_ocr = ocr_only(vis)

        if not draft:
            rows.append({"aweme_id": vid, "title": title, "kind": kind,
                         "status": "skip:无素材"})
            log("[%d/%d] %s → 跳过（无素材）" % (i, len(queue), title[:40]))
            continue

        # 来源：字幕（主）+ 画面OCR子集（次）+ 已有知识库（三）
        r = V.grade_sections(draft, srt, vis_ocr, kb)
        a_txt = V.render_a(r["A"])
        b_txt = V.render_b(r["B"])
        c_txt = "\n\n".join(x["text"] for x in r["C"]) if r["C"] else ""

        n_orig = r["sections"]
        n_a, n_b, n_c = len(r["A"]), len(r["B"]), len(r["C"])
        c_orig, c_a, c_b, c_c = len(draft), len(a_txt), len(b_txt), len(c_txt)

        agg["orig_sections"] += n_orig
        agg["A"] += n_a
        agg["B"] += n_b
        agg["C"] += n_c
        agg["orig_chars"] += c_orig
        agg["A_chars"] += c_a
        agg["B_chars"] += c_b
        agg["C_chars"] += c_c

        if not args.dry:
            hdr = ("---\naweme_id: %s\ntitle: %s\nkind: %s\nverify_at: %s\n---\n\n"
                   % (vid, title.replace("\n", " "), kind, now()))
            with open(os.path.join(OUT, "2A-正式稿", stem + ".md"), "w",
                      encoding="utf-8") as f:
                f.write(hdr + "# %s\n\n%s\n" % (title, a_txt or "（无正式内容）"))
            with open(os.path.join(OUT, "2B-待验证", stem + ".md"), "w",
                      encoding="utf-8") as f:
                f.write(hdr + "# %s · 待验证区\n\n> 以下内容**没有来源**，未进正式知识库，"
                        "**未删除**。\n\n%s\n" % (title, b_txt))
            if c_txt:
                with open(os.path.join(OUT, "2C-丢弃", stem + ".md"), "w",
                          encoding="utf-8") as f:
                    f.write(hdr + c_txt + "\n")

        rows.append({
            "aweme_id": vid, "title": title, "kind": kind,
            "orig_sections": n_orig, "A": n_a, "B": n_b, "C": n_c,
            "orig_chars": c_orig, "A_chars": c_a, "B_chars": c_b, "C_chars": c_c,
            "loss_pct": round(100.0 * n_b / n_orig, 1) if n_orig else 0.0,
            "B_tokens": sorted({t for x in r["B"] for t in x.get("suspect", [])})[:12],
        })
        log("[%d/%d] %s | %s | 节%d→A%d/B%d/C%d | 损失%.0f%%"
            % (i, len(queue), title[:34], kind, n_orig, n_a, n_b, n_c,
               rows[-1]["loss_pct"]))

    # ── 汇总 ──────────────────────────────────────────────────────────
    by_kind = {}
    for r in rows:
        if "orig_sections" not in r:
            continue
        k = r["kind"]
        d = by_kind.setdefault(k, {"n": 0, "orig": 0, "A": 0, "B": 0, "C": 0,
                                   "orig_chars": 0, "A_chars": 0})
        d["n"] += 1
        d["orig"] += r["orig_sections"]
        d["A"] += r["A"]
        d["B"] += r["B"]
        d["C"] += r["C"]
        d["orig_chars"] += r["orig_chars"]
        d["A_chars"] += r["A_chars"]
    for k, d in by_kind.items():
        d["loss_pct"] = round(100.0 * d["B"] / d["orig"], 1) if d["orig"] else 0.0
        d["char_keep_pct"] = round(100.0 * d["A_chars"] / d["orig_chars"], 1) if d["orig_chars"] else 0.0

    summary = {
        "at": now(),
        "total": len(rows),
        "graded": sum(1 for r in rows if "orig_sections" in r),
        "原始知识点": agg["orig_sections"],
        "正式保留A": agg["A"],
        "待验证B": agg["B"],
        "丢弃C": agg["C"],
        "原始字符": agg["orig_chars"],
        "正式字符": agg["A_chars"],
        "待验证字符": agg["B_chars"],
        "丢弃字符": agg["C_chars"],
        "整体保留率%": round(100.0 * agg["A"] / agg["orig_sections"], 1) if agg["orig_sections"] else 0,
        "整体过滤率%": round(100.0 * agg["B"] / agg["orig_sections"], 1) if agg["orig_sections"] else 0,
        "分类型": by_kind,
        "elapsed": round(time.time() - t0, 1),
    }
    with open(os.path.join(OUT, "_汇总.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "rows": rows}, f, ensure_ascii=False, indent=1)

    log("=" * 60)
    log("原始知识点 %d → A正式 %d / B待验证 %d / C丢弃 %d"
        % (agg["orig_sections"], agg["A"], agg["B"], agg["C"]))
    for k, d in sorted(by_kind.items(), key=lambda x: -x[1]["n"]):
        log("  %s: %d条 · 节%d → A%d/B%d · 过滤率 %.1f%% · 字符保留 %.1f%%"
            % (k, d["n"], d["orig"], d["A"], d["B"], d["loss_pct"], d["char_keep_pct"]))
    log("用时 %.1fs · 明细 %s" % (summary["elapsed"],
                                  os.path.join(OUT, "_汇总.json")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
