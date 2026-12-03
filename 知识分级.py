# -*- coding: utf-8 -*-
"""知识分级 —— 判断「这条视频对主人有没有用」，并把有用的按主题分类。

主人 2026-10-11 原话：
    「就是说加上你的理解。就说这些知识有些是有用的，有些是没有用的。
      你看看这些对我哪些是有用的，哪些是没用的，然后做好分类，放到知识库里面」

—— 这就是「四层架构」缺的第三层：前面只有「原料」（下载/字幕/画面），
没有「判断」。本脚本补上判断。

判据从哪来（不是拍脑袋，是从主人 5059 条收藏里统计出来的）：
  主人自述「我的目的一般都是升级我的 AI 系统」—— 所以判据是
  「能不能拿来改造我这套 DSH 系统」，而不是「这个话题热不热」。

三档价值：
  A 干货  有具体做法/参数/命令/开源地址，能照着改自己的系统  → 进 03-成品库
  B 资讯  AI 圈动态、新品发布、有信息量但没法照做          → 进 02-精炼加工/02-提炼精华
  C 泛娱乐 情绪/鸡汤/营销/带货，无技术信息量                → 不进知识库（留原处）

⚠️ 输出是「建议 + 置信度 + 命中的判据」，不是终审 —— 主人可随时改档。
   分级必须可解释：每条都能回答「为什么给它这个档」。

用法：
  python 知识分级.py                    # 全量分（读台账 + _理解/）
  python 知识分级.py --limit 20          # 只看前 20 条
  python 知识分级.py --apply             # 真写文件（默认只算不写）
  python 知识分级.py --report            # 只打印统计
"""
import os
import re
import sys
import json
import argparse
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    import 流水线台账 as L
except Exception:
    L = None

# 主人知识库的正式落点（Obsidian）
KB_ROOT = r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian\10-AI互动库\07-抖音知识库"
VLM_DIR = r"J:\抖音视频\_理解"
OUT_JSON = os.path.join(HERE, "数据", "知识分级.json")

# ---------------------------------------------------------------------------
# 判据表 —— 每一条都是「对主人这套 AI 系统有用」的具体特征
# 打分：命中加分，命中反面减分。最后按总分定档。
# ---------------------------------------------------------------------------

# ① 强干货信号：能直接照做（命令、参数、开源地址、步骤）
HARD = [
    (r"github\.com|github\.io|huggingface\.co|ollama\.com|npmjs|pypi", 4, "有开源地址"),
    (r"git\s+clone|pip install|npm install|npm i |docker run|npx ", 3, "有安装命令"),
    (r"开源|开原|star|GitHub|仓库|repo", 3, "开源项目"),
    (r"教程|保姆|手把手|零基础|从入门|一步步|三步|这[Nn]步|全流程", 3, "教程向"),
    (r"参数|配置|设置|调参|阈值|默认值|config|options?", 2, "涉及配置参数"),
    (r"提示词|prompt|工作流|workflow|agent|智能体|skill|技能", 2, "AI 工作流/提示词"),
    (r"安装|部署|搭建|接入|对接|迁移", 2, "部署接入类"),
    (r"方法|方案|思路|技巧|诀窍|做法|怎么|如何|教你", 2, "方法论"),
    (r"实测|亲测|踩坑|避坑|翻车|错误|报错|修复|解决", 2, "有实测/踩坑经验"),
    (r"对比|区别|选型|该选|哪个好|优于|不如", 1, "有对比选型"),
    (r"免费|白嫖|无需|不用花钱|本地运行|离线", 2, "免费/本地可跑"),
    (r"MCP|API|接口|SDK|命令行|CLI|终端", 2, "技术接口"),
    (r"知识库|向量|RAG|检索|嵌入|embedding", 3, "知识库/检索相关"),
    (r"自动化|批量|脚本|定时|挂机", 2, "自动化"),
    (r"下载|爬|采集|抓取|去水印", 2, "采集下载"),
]

# ② 弱信号：有信息量，但是「谁家发了什么」，照做不了
SOFT = [
    (r"发布|推出|上线|更新|升级|亮相|登场|来袭|官宣", 1, "新品发布"),
    (r"最新|刚刚|今天|本周|本月|近期|近日", 0, ""),
    (r"融资|估值|营收|用户数|下载量|榜单|排名", 1, "行业数据"),
    (r"开源|宣布", 1, ""),
]

# ③ 减分信号：结论是「没用/情绪/带货」
# ⚠️ 两类必须分开（实测踩过）：
#   a) 「主题减分」——整个话题跟 AI 系统无关（瑜伽裤、身材、鸡汤），命中即真降档
#   b) 「腔调减分」——营销腔/标题党，但话题可能真有干货
# 第一版把这两类混在一起 →「DSH又出了个狠插件」因为「狠」被扣 -4 判成 C，
# 而它明明是最该进知识库的那类。所以腔调只在**没有干货信号**时才生效。
#   判据：内容词（插件/模型/agent/工具）命中 ≥1 个 → 腔调减分减半。
NEG_TOPIC = [
    (r"瑜伽裤|穿搭|健身|减肥|身材|性感|美食|探店|旅游|宠物|猫咪|狗狗", -6, "生活娱乐"),
    (r"鸡汤|心态|自律|坚持|梦想|人生|认知觉醒|格局|情绪价值", -5, "鸡汤"),
    # ⚠️ 「情感」类要排除技术语境：实测「狗头军师开源Skill…解决情感问题」是
    # 正经技术分享，却被「情感」二字打成 -5。所以只在**没有技术词**时才算减分，
    # 由 grade() 里的 is_content 统一处理（见 NEG_TOPIC_SOFT）。
    (r"八卦|绯闻|追星|明星同款", -5, "八卦"),
    (r"搞笑|沙雕|段子|整活|尖叫|不要停", -5, "娱乐"),
    (r"必买|推荐购买|下单|优惠|折扣|领券|带货|同款|链接下单", -6, "带货"),
]
# 语境相关减分：命中技术内容时**取消**
NEG_TOPIC_SOFT = [
    (r"情感|恋爱|婚姻|婆媳", -5, "情感话题"),
]
NEG_TONE = [
    (r"太香了|绝了|炸裂|封神|吊打|碾压|王炸|神仙|无敌|离谱|天花板|yyds|狠", -4, "营销腔"),
    (r"震惊|惊呆|没想到|居然|竟然|万万没想到", -3, "标题党"),
    (r"毁掉|毁了一个人|别学|劝退|后悔|血亏", -3, "情绪向"),
    (r"私信|加我|领取|关注我|点赞|三连|评论区|邀请码", -3, "涨粉话术"),
]
# 「这确实是在讲 AI/技术」的判据 —— 有它，腔调就不降档
CONTENT = r"(?i)ai|模型|agent|智能体|插件|工具|代码|编程|提示词|prompt|知识库|工作流|skill|github|开源|api|mcp|token|推理|部署"
NEG = NEG_TOPIC + NEG_TONE

# ④ 主题分类 —— 命中即归入该主题（按优先级从上往下取第一个高分的）
TOPICS = [
    ("Agent与智能体", r"agent|智能体|multi.?agent|子代理|autogen|crewai|langgraph|工作流|workflow|skill|技能"),
    ("编码助手", r"codex|claude.?code|cursor|copilot|windsurf|vibe.?coding|编程助手|ai编程|ide|编辑器"),
    ("知识库与检索", r"知识库|向量|rag|embedding|嵌入|检索|obsidian|语料|知识图谱|graph.?memory|记忆"),
    ("模型与推理", r"模型|llm|大模型|推理|量化|显存|gpu|微调|蒸馏|llama|qwen|deepseek|gpt|上下文|token"),
    ("采集与自动化", r"采集|爬虫|scrap|抓取|下载|自动化|批量|定时|挂机|爬|rpa|影刀|n8n|dify|coze"),
    ("本地部署与工具", r"本地|部署|docker|ollama|llama\.cpp|vllm|环境|配置|安装|终端|cli|shell|脚本|python|node"),
    ("运营与商业", r"运营|电商|抖音|小店|投流|变现|私域|获客|跨境|外贸|选品"),
    ("写作与创作", r"写作|小说|文案|创作|扩写|润色|剧本|分镜|视频生成|配音|剪辑"),
]


def _load_knowledge_text(rec):
    """拼出待判断的全部文本：标题 + 画面理解 + 字幕（截断）。"""
    parts = [rec.get("title") or ""]
    v = rec.get("vision") or ""
    if v:
        parts.append(v[:2500])
    s = rec.get("subtitle_text") or ""
    if s:
        parts.append(s[:2500])
    return "\n".join(parts)


def is_judgeable(text):
    """文本够不够判？
    ⚠️ 实测：C 档里混着一批「标题是空的 / 只有几个乱码字」的条目 ——
    它们不是被判成没用，是**没东西可判**（多数是图集、下载失败、字幕没出的）。
    这类必须单独标「待定」，不能扔进 C 一了百了，否则以后补上字幕还得重新捞。
    判据：去掉话题标签(#xxx)和 @xxx 之后，正文 ≥ 12 个汉字。
    """
    t = re.sub(r"[#＃][^\s#＃]+", " ", text)
    t = re.sub(r"@[^\s@]+", " ", t)
    han = len(re.findall(r"[\u4e00-\u9fa5]", t))
    return han >= 12


def _scan(text, table):
    """返回 (得分, [命中的说明])。"""
    score = 0
    hits = []
    for pat, w, why in table:
        if not w:
            continue
        if re.search(pat, text, re.I):
            score += w
            if why:
                hits.append("%s%+d" % (why, w))
    return score, hits


def grade(title, text):
    """→ (档位, 总分, 命中说明列表, 主题)"""
    hard, hh = _scan(text, HARD)
    soft, sh = _scan(text, SOFT)
    # 主题减分：真降档
    neg_t, nt = _scan(text, NEG_TOPIC)
    # 语境相关减分：「情感/恋爱/婚姻」在技术语境里不是减分项
    soft_t, st = _scan(text, NEG_TOPIC_SOFT)
    is_content = bool(re.search(CONTENT, text, re.I))
    if is_content:
        soft_t = 0
        st = []
    neg_t += soft_t
    # 腔调减分：只有在「看不出是 AI/技术内容」时才全额生效
    tone, th = _scan(text, NEG_TONE)
    if is_content:
        tone = int(tone / 2)          # 有干货信号 → 腔调减半
    neg = neg_t + tone
    total = hard + soft + neg

    # 定档
    if neg_t <= -5 and hard < 6:
        g = "C"                       # 主题就是娱乐/带货/鸡汤
    elif hard >= 5:
        g = "A"
    elif hard >= 2:
        g = "B"
    elif hard >= 1 and is_content:
        g = "B"
    else:
        g = "C"

    # 「知识性标题」兜底：标题短但命中教程/开源类词，抬到 B
    if g == "C" and re.search(r"教程|开源|安装|部署|配置|怎么|如何|方法|技巧|插件|工具", title, re.I):
        g = "B"

    # 主题
    topic = "未分类"
    best = 0
    for name, pat in TOPICS:
        n = len(re.findall(pat, text, re.I))
        if n > best:
            best, topic = n, name

    return g, total, (hh + sh + nt + st + th), topic


# ---------------------------------------------------------------------------

def collect():
    """把「台账里的视频」+「_理解/ 里的画面结果」拼成待判断清单。"""
    rows = {}
    if L:
        try:
            # ⚠️ L.query() 返回的是 {rows,total,per_folder,meta} 这个 dict，
            # 不是行列表 —— 直接 for 它拿到的是 key 字符串（实测踩过）。
            res = L.query(folder="all", limit=8000)
            for r in res.get("rows", []):
                vid = r["aweme_id"]
                rows[vid] = {"aweme_id": vid, "title": r.get("title") or "",
                             "video": r.get("video_path") or "",
                             "srt": r.get("subtitle_path") or "",
                             "date": (r.get("publish_time") or "")[:10]}
        except Exception as e:
            print("读台账失败:", e)

    # 合并 _理解/ 的 json（那里有 title + vision + 视频路径）
    n_vlm = 0
    if os.path.isdir(VLM_DIR):
        for fn in os.listdir(VLM_DIR):
            if not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(VLM_DIR, fn), "r", encoding="utf-8") as f:
                    d = json.load(f)
            except Exception:
                continue
            vid = d.get("aweme_id") or fn[:-5]
            rec = rows.setdefault(vid, {"aweme_id": vid,
                                        "title": d.get("title") or "",
                                        "video": d.get("video") or "",
                                        "srt": d.get("srt") or ""})
            rec["vision"] = d.get("vision") or ""
            rec["vlm_json"] = os.path.join(VLM_DIR, fn)
            if d.get("title"):
                rec["title"] = d["title"]
            n_vlm += 1

    # 补字幕正文（有 srt 的才读，截断）
    for rec in rows.values():
        sp = rec.get("srt")
        if sp and os.path.exists(sp):
            try:
                txt = []
                with open(sp, "r", encoding="utf-8", errors="replace") as f:
                    for ln in f:
                        ln = ln.strip()
                        if ln and not ln.isdigit() and "-->" not in ln:
                            txt.append(ln)
                rec["subtitle_text"] = " ".join(txt)
            except Exception:
                pass
    print("待判断: %d 条（其中带画面理解 %d 条）" % (len(rows), n_vlm))
    return rows


def write_cards(out, apply_write=False):
    """把 A/B 档写成知识卡，落到主人既有的三层知识库里（不另起一套）。

    落点（沿用主人 2026-06-30 定下的 07-抖音知识库 结构）：
        A 干货 → 03-成品库/<主题>/<日期>-<标题>.md
        B 资讯 → 02-精炼加工/02-提炼精华/<日期>-<标题>.md
        C / ?  → 不写（留原处，随时可重判）

    卡里必须带「为什么判这个档」—— 主人要能看明白，也能推翻。
    """
    n_a = n_b = 0
    for it in out:
        g = it["grade"]
        if g not in ("A", "B"):
            continue
        src_md = os.path.join(VLM_DIR, it["aweme_id"] + ".md")
        # _理解/ 里的 md 是按 norm(标题) 命名的，按 aweme_id 找不到就按标题找
        if not os.path.exists(src_md):
            if L:
                stem = L.norm(it["title"])
                src_md = os.path.join(VLM_DIR, stem + ".md")
        body = ""
        if os.path.exists(src_md):
            try:
                with open(src_md, "r", encoding="utf-8", errors="replace") as f:
                    body = f.read()
            except Exception:
                pass

        # ⚠️ 没有画面理解正文时，退回用字幕原文。
        # 实测：5059 条里目前只有 5 条做过画面理解，而 261 条有字幕 ——
        # 若坚持只要理解正文，99% 的卡会是空壳。卡片的价值在「分级 + 归类 + 原文」，
        # 字幕原文本身就是可用内容，理解到位后再补。
        if not body:
            sp = it.get("srt_path") or ""
            if sp and os.path.exists(sp):
                try:
                    rows = []
                    with open(sp, "r", encoding="utf-8", errors="replace") as f:
                        for ln in f:
                            ln = ln.strip()
                            if ln and not ln.isdigit() and "-->" not in ln:
                                rows.append(ln)
                    if rows:
                        body = "## 逐字稿（本地 STT）\n\n" + "".join(rows)
                except Exception:
                    pass
        if not body:
            body = "> ⚠️ 本条尚无字幕、也尚未做画面理解，卡片只保留分级与分类。\n" \
                   "> 补上字幕后重跑 `知识分级.py --apply` 即可自动补全正文。\n"

        d = (it.get("date") or "")[:10] or datetime.now().strftime("%Y-%m-%d")
        safe = re.sub(r'[\\/:*?"<>|\n\r]', "_", it["title"])[:80].strip() or it["aweme_id"]
        sub = ("03-成品库/%s" % it["topic"]) if g == "A" else "02-精炼加工/02-提炼精华"
        dst_dir = os.path.join(KB_ROOT, sub)
        dst = os.path.join(dst_dir, "%s-%s.md" % (d, safe))

        it["card"] = dst
        if not apply_write:
            continue
        os.makedirs(dst_dir, exist_ok=True)
        try:
            with open(dst, "w", encoding="utf-8") as f:
                f.write("---\n")
                f.write("name: %s\n" % safe)
                f.write("aweme_id: %s\n" % it["aweme_id"])
                f.write("grade: %s\n" % g)
                f.write("grade_score: %s\n" % it["score"])
                f.write("topic: %s\n" % it["topic"])
                f.write("视频: %s\n" % (it.get("video") or ""))
                f.write("tags: [抖音, %s, %s]\n" % (it["topic"], "干货" if g == "A" else "资讯"))
                f.write("graded: %s\n" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                f.write("---\n\n")
                f.write("> **分级 %s**（得分 %s）｜ 主题 **%s**\n"
                        % (g, it["score"], it["topic"]))
                f.write("> 判据：%s\n\n" % "、".join(it["hits"][:8]))
                f.write(body or "（无画面/字幕正文）\n")
            if g == "A":
                n_a += 1
            else:
                n_b += 1
        except Exception as e:
            print("  写卡失败 %s: %s" % (safe[:30], e))
    return n_a, n_b



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--apply", action="store_true", help="真写卡到知识库")
    ap.add_argument("--report", action="store_true", help="只打统计")
    args = ap.parse_args()

    rows = collect()
    items = list(rows.values())
    if args.limit:
        items = items[:args.limit]

    out = []
    stat = {"A": 0, "B": 0, "C": 0, "?": 0}
    topics = {}
    for rec in items:
        text = _load_knowledge_text(rec)
        if not is_judgeable(text):
            # 没东西可判 —— 单独挂起，不当成「没用」
            stat["?"] += 1
            out.append({"aweme_id": rec["aweme_id"], "title": rec.get("title") or "",
                        "grade": "?", "score": 0, "hits": ["文本不足，待补字幕/理解"],
                        "topic": "待定", "has_vision": bool(rec.get("vision")),
                        "has_srt": bool(rec.get("srt")),
                        "video": rec.get("video") or ""})
            continue
        g, total, hits, topic = grade(rec.get("title") or "", text)
        stat[g] += 1
        if g == "A":
            topics[topic] = topics.get(topic, 0) + 1
        out.append({"aweme_id": rec["aweme_id"], "title": rec.get("title") or "",
                    "grade": g, "score": total, "hits": hits, "topic": topic,
                    "date": rec.get("date") or "",
                    "srt_path": rec.get("srt") or "",
                    "has_vision": bool(rec.get("vision")),
                    "has_srt": bool(rec.get("srt")),
                    "video": rec.get("video") or ""})

    print("\n=== 分级结果 ===")
    print("A 干货 %d ｜ B 资讯 %d ｜ C 泛娱乐 %d ｜ ? 待定(没东西可判) %d"
          % (stat["A"], stat["B"], stat["C"], stat["?"]))
    print("\n=== A 档主题分布 ===")
    for k, v in sorted(topics.items(), key=lambda x: -x[1]):
        print("  %-16s %d" % (k, v))

    print("\n=== A 档样例（前 15 条）===")
    for it in [x for x in out if x["grade"] == "A"][:15]:
        print("  [%s] %-14s %s" % (it["score"], it["topic"], it["title"][:52]))
    print("\n=== C 档样例（前 10 条）===")
    for it in [x for x in out if x["grade"] == "C"][:10]:
        print("  [%s] %s" % (it["score"], it["title"][:60]))

    n_a, n_b = write_cards(out, args.apply)
    if args.apply:
        print("\n=== 已写知识卡 ===\n03-成品库 %d 张 ｜ 02-提炼精华 %d 张" % (n_a, n_b))
        print("落点: %s" % KB_ROOT)
    else:
        print("\n（预览模式，未写卡；加 --apply 才真写）")

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump({"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "stat": stat, "topics": topics, "items": out},
                  f, ensure_ascii=False, indent=1)
    print("\n已写 %s" % OUT_JSON)
    return 0


if __name__ == "__main__":
    sys.exit(main())
