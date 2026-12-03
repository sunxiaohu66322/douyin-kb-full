# -*- coding: utf-8 -*-
"""标题指纹 —— 唯一口径（磁盘文件名 / 收藏夹标题 / 知识库标题 共用）

为什么要单独一个模块：以前 `流水线台账.norm()` 与 `抖音面板路由._norm()`
是**两份各写各的**，一个取前 24 字、一个取前 20 字，且都先跑
`os.path.splitext()` —— 于是同一个视频在两边算出两个 key，状态永远对不上。

2026-10-10 实测到的真实事故（主人报的）：
    磁盘  J:\\抖音视频\\2026-10-07_MediaCrawler：6.4万Star背后….......mp4   ← 5.9MB 真在
    台账  MediaCrawler：6.4万Star背后，怎样减少爬虫签名维护的麻烦？ …
    旧 norm(台账标题) -> 'mediacrawler6'      ← 只留 13 字！
    旧 norm(磁盘名)   -> 'mediacrawler64万star背后怎样减'
    → 两个 key 不相等 → 前端判定「没下载」→ 灰色无播放按钮

根因两条（都已修）：
  ① `os.path.splitext()` 把标题里的 `.4万Star` 当成文件扩展名切掉，
     5359 条里 213 条中招（如 'codex接dp省token的skill。…' -> 'co'）。
     修法：**只在末尾真的是已知媒体扩展名时才切**，且切之前先看后 6 位。
  ② 硬截断到 20/24 字 —— 标题前段一旦有差异就分叉。
     修法：**不截断**，取全串；差异只在「本来就不同的视频」上出现。

口径（必须与 抖音挂机下载.py 一致）：
    去扩展名 → 去日期前缀 → 去 _时间戳_哈希 后缀 → 去标点空白 → 小写 → 取前 32 字

**为什么仍要截断（这是量出来的，不是拍的）**：
    台账标题尾部常带一堆 `#标签 #我的长长长假 #假期偷偷卷成ai人`，
    而磁盘文件名没有这些 → 不截断就一条都对不上（实测 388 个 mp4 只命中 99）。
    实测各档（388 mp4 / 5059 台账标题）：
        N=20 → 命中 340 · 撞 key 17 组
        N=24 → 命中 340 · 撞 key 16 组
        N=32 → 命中 340 · 撞 key 13 组   ★ 取这档：命中满、误并最少
        N=48 → 命中 316（开始掉）
        全串 → 命中  99
    所以「命中率」由截断保证，「主人报的那条对不上」由修掉 splitext 误伤解决 ——
    两件事分开修，不能只做一半。
"""
import os
import re

# 只认这些扩展名 —— 别的「点号」一律不当扩展名（这就是 ① 的修法）
_MEDIA_EXT = (".mp4", ".srt", ".ass", ".vtt", ".txt", ".json", ".md",
              ".mp3", ".wav", ".m4a", ".flv", ".mkv", ".webm", ".ts",
              ".part", ".tmp", ".srt.txt", ".srt.json")

# 重复下载后缀：_20261009003627_a90f5eaf
_DUP_TAIL = re.compile(r"_20\d{12}_[0-9a-f]{6,}$", re.I)
# 日期前缀：2026-10-07_ / 2026-10-07- / 2026-10-07
_DATE_HEAD = re.compile(r"^\d{4}-\d{2}-\d{2}[_\-\s]*")
# 归一化时去掉的字符
_STRIP = " \t\r\n-—_·,，.。:：;；!！?？\"'“”‘’()（）[]【】{}《》/\\|#@$%^&*+=<>~`、"

# 截断长度 —— 32 是量出来的（见模块头注：低于它丢失尾部无差异，高于它命中率掉）
TRUNC = 32


def _strip_ext(name):
    """去掉扩展名 —— 但只在末尾确实是媒体扩展名时才去。

    绝不用 os.path.splitext()：它按「最后一个点」切，标题里带小数或句号
    就会被腰斩（实测 'codex接dp省token的skill。…' 只剩 'co'）。
    """
    s = os.path.basename(str(name or ""))
    low = s.lower()
    for ext in _MEDIA_EXT:
        if low.endswith(ext):
            return s[: -len(ext)]
    return s


def key(s):
    """标题/文件名 → 指纹（大小写不敏感，取前 32 字）。"""
    if not s:
        return ""
    s = _strip_ext(s)
    s = _DATE_HEAD.sub("", s)
    s = _DUP_TAIL.sub("", s)
    for ch in _STRIP:
        s = s.replace(ch, "")
    return s[:TRUNC].lower()


# 兼容旧名（老代码 import norm）—— 两个旧实现现在都走这一份
norm = key
