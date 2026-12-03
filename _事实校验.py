# -*- coding: utf-8 -*-
"""三级事实校验层 —— 把知识稿切成 A/B/C 三档。

主人 2026-10-12 第三阶段指令：
  A 正式知识：有来源，可执行
  B 待验证知识：模型推测，但没有来源（**不删除**）
  C 丢弃：明显错误或无价值内容

校验对象（六类实体）：命令 / API / 参数 / 文件名 / 配置项 / 产品功能名称
来源优先级：① 字幕逐字稿 ② 画面OCR（VLM 抄下来的文字） ③ 已存在知识库

设计取舍（写清楚，免得后人误解）：
  - **不做语义判断，只做"出处存在性"判定** —— 判据是"这个 token 能不能在来源里找到"，
    这是确定性检查，可复现，不受模型波动影响。
  - **B 类绝不删除**，只搬去 separate 目录，保留原文。
  - **C 类判据严格**：只有"空/重复/明显冲突"才进 C，**不因为"没出处"就判 C**（那是 B）。
"""
import os
import re
import json
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))

# ── 六类实体的识别正则 ────────────────────────────────────────────────
# 命令：反引号包起来的、或典型 shell 形态
RE_CMD = re.compile(r"`([^`\n]{2,80})`")
# 典型标识符：下划线/驼峰/连字符组成的英文 token
RE_IDENT = re.compile(r"\b([A-Za-z][A-Za-z0-9]*(?:[_.\-][A-Za-z0-9]+)+)\b")
# CLI 参数：--xxx 或 -x
RE_FLAG = re.compile(r"(?<![\w-])(--[a-zA-Z][\w-]{1,30})")
# 文件名：带常见扩展名
RE_FILE = re.compile(r"\b([\w\-. ]{2,60}\.(?:py|js|ts|json|ya?ml|md|txt|sh|cmd|bat|exe|gguf|safetensors|toml|ini|cfg|db|srt|mp4|log))\b")
# 形如 KEY=value 的配置项 / 全大写常量
RE_CONF = re.compile(r"\b([A-Z][A-Z0-9_]{3,})\b")

# 噪声：这些即使命中也不算"可疑实体"
NOISE = {
    "ai", "AI", "api", "API", "ok", "OK", "id", "ID", "url", "URL", "json", "JSON",
    "md", "MD", "txt", "true", "false", "True", "False", "None", "null",
    "cpu", "CPU", "gpu", "GPU", "ram", "RAM", "pdf", "PDF", "csv", "CSV",
    "vs", "etc", "eg", "ie", "http", "https", "www", "com", "cn", "io",
    "01", "02", "2024", "2025", "2026", "1.0", "2.0", "3.0", "4.0",
}
# 过短的通用英文词不算实体
MIN_IDENT_LEN = 4


def _norm(s):
    """归一化：去空白、转小写、全角转半角，用于宽松比对。"""
    s = s.lower()
    out = []
    for ch in s:
        o = ord(ch)
        if o == 0x3000:
            out.append(" ")
        elif 0xFF01 <= o <= 0xFF5E:
            out.append(chr(o - 0xFEE0))
        else:
            out.append(ch)
    return re.sub(r"\s+", "", "".join(out))


def extract_entities(text):
    """从知识稿里抽出所有"可验证实体"，返回 [(原文, 类型)]，按出现去重。"""
    found = {}
    for m in RE_CMD.finditer(text):
        t = m.group(1).strip()
        if len(t) >= 2:
            found.setdefault(("cmd", t), None)
    for m in RE_FILE.finditer(text):
        t = m.group(1).strip()
        if len(t) >= 4:
            found.setdefault(("file", t), None)
    for m in RE_FLAG.finditer(text):
        found.setdefault(("flag", m.group(1)), None)
    for m in RE_IDENT.finditer(text):
        t = m.group(1).strip()
        if len(t) >= MIN_IDENT_LEN and t not in NOISE:
            found.setdefault(("ident", t), None)
    for m in RE_CONF.finditer(text):
        t = m.group(1).strip()
        if t not in NOISE and len(t) >= 4:
            found.setdefault(("conf", t), None)
    return sorted(found.keys(), key=lambda x: (x[0], x[1]))


def _hit(token, haystack_norm):
    """token 是否在来源里出现 —— 宽松匹配（忽略大小写/空白/分隔符）。"""
    t = _norm(token)
    if not t or len(t) < 2:
        return True
    if t in haystack_norm:
        return True
    # 拆开再试：media_crawler.py → media crawler py 分别出现
    parts = [p for p in re.split(r"[^a-z0-9]+", t) if len(p) >= 3]
    if parts and all(p in haystack_norm for p in parts):
        return True
    return False


def verify_entities(text, srt_text, ocr_text, kb_text):
    """逐实体判来源。返回 (命中列表, 未命中列表)。
    每个元素：{"token","kind","source"}  source ∈ 字幕/画面OCR/知识库/无
    """
    hs = _norm(srt_text or "")
    ho = _norm(ocr_text or "")
    hk = _norm(kb_text or "")
    hit, miss = [], []
    for kind, tok in extract_entities(text):
        src = None
        if hs and _hit(tok, hs):
            src = "字幕"
        elif ho and _hit(tok, ho):
            src = "画面OCR"
        elif hk and _hit(tok, hk):
            src = "知识库"
        if src:
            hit.append({"token": tok, "kind": kind, "source": src})
        else:
            miss.append({"token": tok, "kind": kind, "source": "无"})
    return hit, miss


# ── 分档 ──────────────────────────────────────────────────────────────
def split_sections(draft):
    """把知识稿按"条目/小节"切开 —— 分档的最小单位。
    优先按 1. 2. 3. / - / * / ### 切；切不动就整篇当一节。
    """
    lines = draft.splitlines()
    secs, cur = [], []
    # 标题行：### 开头 / 1. 1、 (1) 开头 / - * • 开头
    head = re.compile(r"^\s*(?:#{1,6}\s+\S|\(?\d+[.、)]\s*\S|[-*•]\s+\S)")
    for ln in lines:
        if head.match(ln):
            if cur and "".join(cur).strip():
                secs.append("\n".join(cur).strip())
            cur = [ln]
        else:
            cur.append(ln)
    if cur and "".join(cur).strip():
        secs.append("\n".join(cur).strip())
    # 切不出节（全文无标题）→ 按空行分段兜底
    if len(secs) <= 1:
        secs = [p.strip() for p in re.split(r"\n\s*\n", draft) if p.strip()]
    return secs or [draft.strip()]


def grade_sections(draft, srt_text, ocr_text, kb_text):
    """把知识稿切成 A/B/C 三档。返回 dict。"""
    secs = split_sections(draft)
    A, B, C = [], [], []
    for s in secs:
        hit, miss = verify_entities(s, srt_text, ocr_text, kb_text)
        # C 判据：空，或整节没有任何实质内容（只有标点/标题符号）
        plain = re.sub(r"[#*\-\s\d.、:：]", "", s)
        if len(plain) < 4:
            C.append({"text": s, "why": "空节或无实质内容"})
            continue
        if miss:
            B.append({"text": s, "why": "含无来源实体：%s" % "、".join(
                sorted({m["token"] for m in miss})[:6]),
                "suspect": [m["token"] for m in miss],
                "hits": len(hit)})
        else:
            A.append({"text": s, "hits": len(hit),
                      "sources": sorted({h["source"] for h in hit})})
    return {"A": A, "B": B, "C": C, "sections": len(secs)}


def render_a(sections):
    return "\n\n".join(x["text"] for x in sections) if sections else ""


def render_b(sections):
    if not sections:
        return "（无）"
    out = []
    for x in sections:
        out.append("%s\n\n> ⚠️ 待验证：%s" % (x["text"], x["why"]))
    return "\n\n".join(out)


if __name__ == "__main__":
    # 自检
    srt = "用 pip install requests 安装，然后运行 python 脚本.py --limit 10"
    txt = "运行 `python 脚本.py --limit 10` 即可。另外用 `fake_tool --magic-flag` 也能做。"
    r = grade_sections(txt, srt, "", "")
    print(json.dumps({"A": len(r["A"]), "B": len(r["B"]), "C": len(r["C"]),
                      "B内容": [x["suspect"] for x in r["B"]]},
                     ensure_ascii=False, indent=1))
