# -*- coding: utf-8 -*-
"""
抖音视频 → Obsidian 笔记（字幕落盘）

落到主人 2026-06-30 定的三层结构里（`07-抖音知识库\\_README.md`）：
    01-原始采集\\<收藏夹>\\<日期>-<标题前20字>.md

**不碰** 02-精炼加工 / 03-成品库 —— 那两层是主人的精炼流程，本模块只做第一层。

每个 md 带 YAML frontmatter（dataview 可查）+ 逐字稿正文。
重复执行是幂等的：按 aweme_id 找到旧文件就原地更新，不新建。
"""

import os
import re
import json
from datetime import datetime

OBSIDIAN_KB = (r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian"
               r"\10-AI互动库\07-抖音知识库")
KB_RAW = os.path.join(OBSIDIAN_KB, "01-原始采集")

# 文件名里不能出现的字符
_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _safe(name, maxlen=60):
    s = _BAD.sub("_", (name or "").strip())
    s = re.sub(r"\s+", " ", s)
    return s[:maxlen].strip(" .") or "未命名"


def _folder_for(folder):
    """收藏夹名 → 目录名。空的话落 '未分类'。"""
    return _safe(folder or "未分类", 40)


def note_path(folder, title, aweme_id, collected=""):
    sub = os.path.join(KB_RAW, _folder_for(folder))
    date = (collected or "")[:10] or datetime.now().strftime("%Y-%m-%d")
    fn = "%s-%s.md" % (date, _safe(title, 50))
    return os.path.join(sub, fn)


def _find_existing(aweme_id, src_id=""):
    """按 aweme_id 找已存在的笔记（幂等更新，不造重复文件）。

    ★2026-10-25（V3 阶段1.2 补强）：aweme_id 是「内容指纹」v_<md5>。
      同一个抖音作品**重转写一次，字幕差几个字，指纹就变了** →
      按 aweme_id 找不到旧笔记 → 会新建一条重复笔记。
      所以再加一层：src_id（原始抖音作品 ID）兜底。
      ★一趟遍历同时判两个条件，不扫两遍（知识库有几千篇笔记，扫两遍太慢）。
      优先级：aweme_id 精确命中 > src_aweme_id 命中。
    """
    if not aweme_id and not src_id:
        return None
    if not os.path.isdir(KB_RAW):
        return None
    by_src = None
    for root, _dirs, files in os.walk(KB_RAW):
        for f in files:
            if not f.endswith(".md"):
                continue
            p = os.path.join(root, f)
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(1500)
            except Exception:
                continue
            if aweme_id and ("aweme_id: %s" % aweme_id) in head:
                return p                    # 内容一模一样：直接用
            if by_src is None and src_id and ("src_aweme_id: %s" % src_id) in head:
                by_src = p                  # 同作品不同指纹：先记下，继续找精确的
    return by_src


def write_note(rec):
    """把一条视频写成 Obsidian 笔记。返回 (相对路径, 绝对路径)。

    rec 需要的键：aweme_id / title / author / url / folder / collected /
                  transcript / summary / srt_path / video_path / category
    返回的路径是相对 Obsidian 库根的，前端/知识库统一用相对路径。
    """
    aweme_id = str(rec.get("aweme_id") or "").strip()
    title = rec.get("title") or "(无标题)"
    old = _find_existing(aweme_id, str(rec.get("src_aweme_id") or "").strip()) \
        if (aweme_id or rec.get("src_aweme_id")) else None
    dest = old or note_path(rec.get("folder"), title, aweme_id, rec.get("collected"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)

    transcript = (rec.get("transcript") or "").strip()
    summary = (rec.get("summary") or "").strip()
    tags = ["抖音", _folder_for(rec.get("folder"))]
    if rec.get("category"):
        tags.append(str(rec["category"]))

    L = []
    L.append("---")
    L.append("name: %s" % title.replace("\n", " ")[:120])
    L.append("aweme_id: %s" % (aweme_id or "—"))
    # ★2026-10-25（V3 阶段1.2）：保留原始抖音作品 ID。
    #   aweme_id 可能是内容指纹（v_<md5>），src_aweme_id 才是能反查作品的那个号。
    #   只有调用方传了才写，向后兼容。
    if rec.get("src_aweme_id"):
        L.append("src_aweme_id: %s" % rec["src_aweme_id"])
    L.append("author: %s" % (rec.get("author") or "—"))
    L.append("url: %s" % (rec.get("url") or "—"))
    L.append("folder: %s" % (rec.get("folder") or "未分类"))
    L.append("collected: %s" % (rec.get("collected") or "—"))
    if rec.get("published"):
        L.append("published: %s" % rec["published"])
    if rec.get("category"):
        L.append("category: %s" % rec["category"])
    L.append("video: %s" % (rec.get("video_path") or "—"))
    L.append("subtitle: %s" % (rec.get("srt_path") or "—"))
    # 2026-10-19 任务书第十节：可信度分级 —— 收藏≠认同，入库≠验证
    L.append("knowledge_domain: reference")
    L.append("verification_status: %s" % (rec.get("verification_status") or "unverified"))
    L.append("source_type: external_media")
    L.append("ai_generated: true")
    L.append("adoption_status: %s" % (rec.get("adoption_status") or "not_adopted"))
    L.append("tags: [%s]" % ", ".join(tags))
    L.append("updated: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    L.append("---")
    L.append("")
    L.append("# %s" % title)
    L.append("")
    L.append("> **作者** %s ｜ **收藏夹** %s ｜ **收藏于** %s" % (
        rec.get("author") or "—", rec.get("folder") or "未分类",
        rec.get("collected") or "—"))
    # 可信度醒目标识（任务书 10.3：默认模板的一部分，不是只写在系统提示词里）
    _vs = rec.get("verification_status") or "unverified"
    _vs_map = {
        "unverified": "🟡 参考资料 · 尚未验证 · 不可直接作为标准答案",
        "checking": "🔎 核验中",
        "partially_verified": "🟠 部分主张已验证（其余未确认）",
        "verified": "🟢 已验证（特定范围）",
        "rejected": "🔴 相关主张已被证据否定",
        "outdated": "⏪ 原适用但已过时",
    }
    L.append(">")
    L.append("> " + _vs_map.get(_vs, _vs_map["unverified"]))
    if _vs == "unverified":
        L.append(">")
        L.append("> 本文来自用户收藏的外部资料，由 AI 整理生成。用户收藏不代表认可其中的"
                 "全部观点。本文中的事实、推断、技术效果及建议**尚未全部经过独立核验**，"
                 "不得将其视为已确认事实、项目规范或权威答案。")
    if rec.get("url"):
        L.append(">")
        L.append("> 原链接：%s" % rec["url"])
    L.append("")

    if summary:
        L.append("## AI 分析")
        L.append("")
        L.append(summary)
        L.append("")

    # 画面理解（2026-10-17 新增）：视觉模型对关键帧的描述。
    # 单独一节而不是塞进「AI 分析」—— 它和字幕是两个独立证据源，
    # 混在一起之后没法判断「这句话是听到的还是看到的」。
    vision = rec.get("vision") or ""
    if vision:
        L.append("## 关键画面（Qwen3-VL）")
        L.append("")
        L.append(vision.strip())
        L.append("")

    if transcript:
        L.append("## 逐字稿（本地 STT）")
        L.append("")
        # 2026-10-18 学 bili-creator-to-knowledge：带可点击时间戳。
        # timed 是 [(起秒, 台词)]；watch_url 空时用本地播放口（面板起播，但跳不了秒）。
        timed = rec.get("timed") or []
        watch = (rec.get("watch_url") or "").strip()
        if timed:
            for sec, line in timed:
                stamp = "%02d:%02d" % (sec // 60, sec % 60)
                if watch:
                    sep = "&" if "?" in watch else "?"
                    L.append("## [%s](%s%st=%d) %s" % (stamp, watch, sep, sec, line))
                else:
                    L.append("**[%s]** %s" % (stamp, line))
            L.append("")
        else:
            L.append(transcript)
            L.append("")
    else:
        L.append("## 逐字稿")
        L.append("")
        L.append("_（尚未生成，跑一次「补字幕」即可）_")
        L.append("")

    if rec.get("video_path"):
        L.append("## 本地文件")
        L.append("")
        L.append("- 视频：`%s`" % rec["video_path"])
        if rec.get("srt_path"):
            L.append("- 字幕：`%s`" % rec["srt_path"])
        L.append("")

    txt = "\n".join(L)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(txt)

    rel = os.path.relpath(dest, os.path.dirname(OBSIDIAN_KB))
    return rel.replace("\\", "/"), dest


def _note_meta(path):
    """读笔记 YAML 头的 (category, author)，供索引聚合。缺就空串。"""
    cat = auth = ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(1200)
        m = re.search(r"^category:\s*(.+)$", head, re.M)
        if m:
            cat = m.group(1).strip()
        m = re.search(r"^author:\s*(.+)$", head, re.M)
        if m:
            auth = m.group(1).strip()
    except Exception:
        pass
    return cat, auth


def update_index():
    """刷新 01-原始采集 的索引（主人 _README 里那套三层结构的入口）。

    2026-10-18 学 bili-creator-to-knowledge：索引不止是文件清单 ——
    顶部先给「按主题」聚合视图（知识分级写进 frontmatter 的 category），
    查资料先按问题定位主题、再点进笔记；收藏夹台账保留在后。
    """
    if not os.path.isdir(KB_RAW):
        return None
    groups, metas = {}, {}
    for root, _d, files in os.walk(KB_RAW):
        for f in files:
            if not f.endswith(".md") or f.startswith("_"):
                continue
            sub = os.path.basename(root)
            p = os.path.join(root, f)
            groups.setdefault(sub, []).append(p)
            metas[p] = _note_meta(p)
    total = sum(len(v) for v in groups.values())
    L = ["---", "name: 抖音知识库-原始采集索引",
         "updated: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
         "tags: [抖音, 知识库, 索引]", "---", "",
         "# 抖音知识库 · 原始采集索引", "",
         "共 %d 篇。查东西先看主题，找不到再看收藏夹台账。" % total, ""]
    bycat = {}
    for p, (cat, _a) in metas.items():
        if cat:
            bycat.setdefault(cat, []).append(p)
    if bycat:
        L.append("## 按主题")
        L.append("")
        for cat in sorted(bycat, key=lambda c: -len(bycat[c])):
            L.append("- **%s**（%d）" % (cat, len(bycat[cat])))
            for p in sorted(bycat[cat])[:8]:
                L.append("    - [[%s]]" % os.path.splitext(os.path.basename(p))[0])
            if len(bycat[cat]) > 8:
                L.append("    - *…另 %d 篇*" % (len(bycat[cat]) - 8))
        L.append("")
    for sub in sorted(groups):
        L.append("## %s（%d）" % (sub, len(groups[sub])))
        L.append("")
        for p in sorted(groups[sub]):
            nm = os.path.splitext(os.path.basename(p))[0]
            cat, auth = metas[p]
            extra = "".join(" ｜ %s" % x for x in (auth, cat) if x and x != "—")
            L.append("- [[%s]]%s" % (nm, extra))
        L.append("")
    dest = os.path.join(KB_RAW, "_索引.md")
    with open(dest, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return dest


def count_notes():
    n = 0
    if os.path.isdir(KB_RAW):
        for root, _d, files in os.walk(KB_RAW):
            n += sum(1 for f in files if f.endswith(".md") and not f.startswith("_"))
    return n
