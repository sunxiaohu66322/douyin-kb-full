# -*- coding: utf-8 -*-
"""存量回填二期：把「带粗体时间戳但不可点」的笔记升级成可点链接。

背景：一期 _kb_build 回填时拿不到原链接（watch_url 留空），
write_note 落了 ** [mm:ss] ** 纯文本形态。本期按四级来源反查 URL：

  ① frontmatter url: 已是 http → 直接用
  ② aweme_id 是纯数字 → https://www.douyin.com/video/<id>
  ③ 台账 挂机下载台账.json：srt 绝对路径 → video_id → www 链接
  ④ 收藏夹库 raw_favorites / favorite_page_items：标题前缀匹配 → video_id

命中就把正文里 `**[mm:ss]** 台词` 整行换成 `## [mm:ss](url&t=秒) 台词`，
并把 frontmatter 的 `url: —` 补成真链接。幂等：只动粗体形态的行。

向量库不用重嵌：embedding 存的是台词文本本身，这里只改 md 渲染。
"""
import os
import re
import json
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(HERE, "数据", "挂机下载台账.json")
KB = (r"G:\Users\Administrator\Documents\BaiduSyncdisk\obsidian"
      r"\10-AI互动库\07-抖音知识库\01-原始采集")
FAV_DB = (r"G:\Users\Administrator\Documents\抖音收藏转知识库"
          r"\db\douyin_kb.sqlite")
RESULT = os.path.join(HERE, "数据", "回填可点链接结果.json")

_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _norm(s):
    """标题归一：非法字符→_、空白折叠、去首尾。与写盘 _safe 对齐但不截断。"""
    s = _BAD.sub("_", (s or ""))
    return re.sub(r"\s+", " ", s).strip(" .")


def www(video_id):
    return "https://www.douyin.com/video/%s" % video_id


def build_maps():
    m = {}
    # ③ 台账：srt 绝对路径 → video_id
    srt2id = {}
    try:
        led = json.load(open(LEDGER, encoding="utf-8"))
        for vid, v in led.items():
            sp = v.get("srt") or ""
            if sp:
                srt2id[os.path.normcase(os.path.abspath(sp))] = vid
    except Exception as ex:
        print("台账读取失败:", ex)
    # ④ 收藏夹库：归一标题 → video_id（两个表都灌进来）
    t2id = []
    try:
        c = sqlite3.connect(FAV_DB)
        for sql in ("select title, video_id, share_url from raw_favorites",
                    "select title, video_id, '' from favorite_page_items"):
            for title, vid, share in c.execute(sql):
                if not vid:
                    continue
                key = _norm(title)
                if key:
                    t2id.append((key, vid, share or ""))
        c.close()
    except Exception as ex:
        print("收藏库读取失败:", ex)
    t2id.sort(key=lambda x: len(x[0]))
    return srt2id, t2id


def resolve(url_field, aid, srt_field, stem, srt2id, t2id):
    if url_field.startswith("http"):
        return url_field
    if aid.isdigit():
        return www(aid)
    if srt_field:
        vid = srt2id.get(os.path.normcase(os.path.abspath(srt_field)))
        if vid:
            return www(vid)
    # 标题前缀：文件名 = 日期-安全标题(50字)，剥日期后与库里全标题比前缀
    if len(stem) >= 12:
        for full, vid, share in t2id:
            if full.startswith(stem[:40]):
                return share if share.startswith("http") else www(vid)
    return ""


def main(dry=False):
    srt2id, t2id = build_maps()
    st = {"notes": 0, "linked": 0, "bold_left": 0, "url_added": 0,
          "no_url": 0, "lines_converted": 0}
    out = []
    for dp, _dn, fn in os.walk(KB):
        for f in fn:
            if not f.endswith(".md") or f == "_索引.md":
                continue
            p = os.path.join(dp, f)
            t = open(p, encoding="utf-8").read()
            st["notes"] += 1
            if "**[" not in t:
                continue
            head = t[:1500]
            aid = (re.search(r"(?m)^aweme_id:\s*(\S+)", head) or [None, ""])[1]
            url_field = (re.search(r"(?m)^url:\s*(\S+)", head) or [None, ""])[1]
            srt_field = (re.search(r"(?m)^subtitle:\s*(.+)", head) or [None, ""])[1].strip()
            if srt_field == "—":
                srt_field = ""
            stem = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", f[:-3])
            u = resolve(url_field or "", aid or "", srt_field, stem, srt2id, t2id)
            if not u:
                st["no_url"] += 1
                continue
            # 逐行换：只有确实带粗体时间戳行的才动
            n = [0]

            def conv(mo):
                mm, ss = int(mo.group(1)), int(mo.group(2))
                n[0] += 1
                return "## [%02d:%02d](%s&t=%d) %s" % (mm, ss, u, mm * 60 + ss, mo.group(3))

            new = re.sub(r"(?m)^\*\*\[(\d{2}):(\d{2})\]\*\* (.*)$", conv, t)
            if n[0] == 0:
                continue
            if not url_field.startswith("http") and u.startswith("http"):
                new = new.replace("url: —", "url: %s" % u, 1)
                st["url_added"] += 1
            st["linked"] += 1
            st["lines_converted"] += n[0]
            if not dry:
                open(p, "w", encoding="utf-8").write(new)
            if len(out) < 3:
                out.append(f)
    # 剩余仍是粗体形态的（反查不到 url）
    for dp, _dn, fn in os.walk(KB):
        for f in fn:
            if not f.endswith(".md") or f == "_索引.md":
                continue
            t = open(os.path.join(dp, f), encoding="utf-8").read()
            if re.search(r"(?m)^\*\*\[\d{2}:\d{2}\]\*\* ", t):
                st["bold_left"] += 1
    st["dry"] = dry
    st["samples"] = out
    print(json.dumps(st, ensure_ascii=False))
    if not dry:
        json.dump(st, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return st


if __name__ == "__main__":
    import sys
    main(dry=("--dry" in sys.argv))
