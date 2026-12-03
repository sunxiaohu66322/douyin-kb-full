# -*- coding: utf-8 -*-
"""一次性补丁：停用「下载/转写后删视频」，改成只在「视频理解完成」后才允许删。

主人指令（2026-10-09）：
  下载完视频会删掉视频文件 —— 这个功能放弃。
  要在视频理解模型理解完视频以后，才做这个动作。TTS 之后不要删。

做法（手术刀式）：
  1) 每个文件先备份到同目录 _backup-不删视频-<时间戳>/
  2) 逐条精确替换，断言「原文恰好出现 1 次」，不满足就整条跳过（不猜）
  3) 改完 py_compile 校验
"""
import os
import re
import json
import shutil
import py_compile
from datetime import datetime

TS = datetime.now().strftime("%Y%m%d-%H%M%S")

DL = r"D:\SimonApp\douyin-downloader"
CK = r"G:\Users\Administrator\Documents\抖音收藏转知识库\scripts"

# ---------- 目标替换 ----------

ONE_CLICK_OLD = '''# === 视频清理（STT 转写后删除原始视频，释放磁盘空间） ===
def cleanup_video_file(video_path, subtitle_path=None):
    """删除视频文件，保留字幕和报告。"""
    if not video_path or not os.path.exists(video_path):
        return False
    try:
        os.remove(video_path)
        log.info(f"[清理] 已删除视频文件: {video_path}")
        return True
    except Exception as e:
        log.warning(f"[清理] 删除视频失败: {e}")
        return False
'''

ONE_CLICK_NEW = '''# === 视频清理（策略：只有「视频理解」完成后才允许删） ===
# 2026-10-09 主人指令：下载/转写之后一律不删视频。
# 只有视频理解模型跑完、留下标记，才允许清理。
UNDERSTAND_DIR = os.environ.get("DOUYIN_UNDERSTAND_DIR", r"J:\\抖音视频\\_理解")


def understood(video_path):
    """视频理解完成了吗？只看标记文件。没有标记 = 不许删。"""
    if not video_path:
        return False
    stem = os.path.splitext(os.path.basename(video_path))[0]
    for key in (stem, os.path.splitext(stem)[0]):
        if os.path.exists(os.path.join(UNDERSTAND_DIR, key + ".json")):
            return True
    return False


def cleanup_video_file(video_path, subtitle_path=None):
    """删除视频文件，保留字幕和报告。**仅在视频理解完成后生效。**"""
    if not video_path or not os.path.exists(video_path):
        return False
    if not understood(video_path):
        log.info(f"[清理] 跳过：视频理解未完成，保留视频 {video_path}")
        return False
    try:
        os.remove(video_path)
        log.info(f"[清理] 已删除视频文件（视频理解已完成）: {video_path}")
        return True
    except Exception as e:
        log.warning(f"[清理] 删除视频失败: {e}")
        return False
'''

PATCHES = [
    # ---- A. one_click：删函数改为「理解完成才删」 ----
    (os.path.join(DL, "douyin_one_click.py"), "exact", ONE_CLICK_OLD, ONE_CLICK_NEW),
    # ---- A2. one_click：run_pipeline 默认值 True -> False ----
    (os.path.join(DL, "douyin_one_click.py"), "exact",
     '''def run_pipeline(url_or_text, no_stt=False, no_doubao=False, no_deep=False,
                 delete_video=True, max_pipeline_retries=3, source_id=None):
    """单视频流水线。delete_video 默认 True（STT后清理视频省空间）。"""''',
     '''def run_pipeline(url_or_text, no_stt=False, no_doubao=False, no_deep=False,
                 delete_video=False, max_pipeline_retries=3, source_id=None):
    """单视频流水线。delete_video 默认 False（2026-10-09 起下载后不删视频）。"""'''),
    # ---- A3. one_click CLI 默认值 ----
    (os.path.join(DL, "douyin_one_click.py"), "exact",
     '''    # 默认清理视频；--keep-video 保留
    delete_video = not args.keep_video''',
     '''    # 2026-10-09 起：一律不删。--keep-video 保留兼容（本来就等于不删）
    delete_video = False'''),
    # ---- B. pipeline_wrapper ----
    (os.path.join(DL, "pipeline_wrapper.py"), "regex",
     r"^delete_video = not args\.keep_video$",
     "delete_video = False  # 2026-10-09 起一律不删（只在视频理解完成后才允许）"),
    # ---- C/D. fallback_transcribe（两处）：把条件改成恒假 ----
    (os.path.join(DL, "fallback_transcribe.py"), "regex",
     r"^    if not keep_video:$",
     "    if False:  # 2026-10-09 起不删视频（只在视频理解完成后才允许）"),
    (os.path.join(CK, "fallback_transcribe.py"), "regex",
     r"^    if not keep_video:$",
     "    if False:  # 2026-10-09 起不删视频（只在视频理解完成后才允许）"),
    # ---- E. run_pipeline_scheduler：删前加理解闸门 ----
    (os.path.join(CK, "run_pipeline_scheduler.py"), "exact",
     '''    # 删除视频文件（保留字幕，Phase3/4可能需要）
    for vf in video_files:''',
     '''    # 2026-10-09 起：删除只在「视频理解完成」后允许（标记文件存在）
    if not _understood(video_id):
        log(f"  跳过清理: 视频理解未完成，保留视频 video_id={video_id}")
        return

    # 删除视频文件（保留字幕，Phase3/4可能需要）
    for vf in video_files:'''),
    (os.path.join(CK, "run_pipeline_scheduler.py"), "exact",
     '''def safe_cleanup_video(video_id):''',
     '''UNDERSTAND_DIR = os.environ.get("DOUYIN_UNDERSTAND_DIR", r"J:\\抖音视频\\_理解")


def _understood(video_id):
    """视频理解完成了吗？只看标记文件。没有标记 = 不许删。"""
    if not video_id:
        return False
    return os.path.exists(os.path.join(UNDERSTAND_DIR, f"{video_id}.json"))


def safe_cleanup_video(video_id):'''),
]


def backup(path, root):
    d = os.path.join(os.path.dirname(path), f"_backup-不删视频-{TS}")
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, os.path.basename(path))
    if not os.path.exists(dst):
        shutil.copy2(path, dst)
    return dst


report = []
touched = {}
for path, mode, old, new in PATCHES:
    name = os.path.basename(path)
    if not os.path.exists(path):
        report.append(f"SKIP  {name}: 文件不存在 {path}")
        continue
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()

    if mode == "exact":
        n = src.count(old)
        if n != 1:
            report.append(f"SKIP  {name}: 原文出现 {n} 次（要求恰好 1 次）")
            continue
        out = src.replace(old, new, 1)
        desc = "exact"
    else:
        ms = list(re.finditer(old, src, flags=re.M))
        if len(ms) != 1:
            report.append(f"SKIP  {name}: 正则命中 {len(ms)} 处（要求恰好 1 处）")
            continue
        out = src[:ms[0].start()] + new + src[ms[0].end():]
        desc = "regex"

    if path not in touched:
        bk = backup(path, DL)
        touched[path] = bk
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(out)
    report.append(f"OK    {name}: [{desc}] 已替换")

report.append("---- py_compile ----")
for path in touched:
    try:
        py_compile.compile(path, doraise=True)
        report.append(f"OK    {os.path.basename(path)}: 语法通过")
    except Exception as e:
        report.append(f"FAIL  {os.path.basename(path)}: {e}")

report.append("---- 备份 ----")
for path, bk in touched.items():
    report.append(f"{os.path.basename(path)} -> {bk}")

report.append("---- 复查：还有没有裸删视频的地方 ----")
for path in sorted(set(touched)):
    with open(path, "r", encoding="utf-8") as f:
        s = f.read()
    for i, line in enumerate(s.splitlines(), 1):
        if "os.remove(" in line and ("video" in line or "vf" in line):
            report.append(f"  仍有: {os.path.basename(path)}:{i}: {line.strip()}")

print("\n".join(report))
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "数据", f"补丁-不删视频-{TS}.json"), "w",
          encoding="utf-8") as f:
    json.dump({"ts": TS, "report": report}, f, ensure_ascii=False, indent=2)
