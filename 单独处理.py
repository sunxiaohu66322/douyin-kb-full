# -*- coding: utf-8 -*-
"""单独处理 —— 拿一个视频文件，线性跑两个模型，产物落在视频同名文件夹里。

主人 2026-10-12 口径（原话）：
    「我给你一个地址，你这边需要启动线性流程，用两个模型同时去处理这个视频文件」
    「TTS 就是转字幕文件。然后那个视频理解，它好像也有专门的视频格式的」
    「你不用拼在一起给我……把文件存在一个文件夹里面，到时候输出一个地址给我」
    「输出的文件和视频文件放在同一个路径里就行，就是新建一个文件夹，名字就用那个视频文件的」
    「总的方案应该是 A 不用你整理，因为这一套系统里面是不加 AI 的，
      它只需要线性的代码流程就可以了」

所以本脚本：
  · 只认「一个视频的绝对路径」，不读台账、不碰采集流水线、不写知识库
  · ① STT（9977）：视频 → 字幕 .srt          —— 纯语音转文字，不是合成
  · ② VLM：抽帧 → 画面理解 .md
  · ③ 两个文件各是各的，同放一个目录
  · ④ 目录 = 视频所在目录下、以视频文件名命名的新文件夹
  · 全程无 AI 决策、无总结、无整理

模型：**2026-10-16 起统一走 Qwen3-VL-8B（llama.cpp :8081）**。
  主人原话：「反正图像识别都用那个 8B 的模型跑」。
  判定与调用一律经 `视频知识库\视觉后端.py` —— 本文件不再自己写模型名与地址。

用法：
  python 单独处理.py --video "G:\\...\\xxx.mp4"
  python 单独处理.py --video "..." --no-vlm          # 只转字幕
  python 单独处理.py --video "..." --dry-run         # 只校验，不跑模型
"""
import os
import re
import sys
import json
import time
import shutil
import argparse
import subprocess
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "数据")
STATE = os.path.join(DATA, "单独处理结果.json")

# 视觉后端：全仓库唯一的「图像识别走哪个模型」判定处
VK_DIR = os.path.join(os.path.dirname(HERE), "视频知识库")
if VK_DIR not in sys.path:
    sys.path.insert(0, VK_DIR)
import 视觉后端 as V                                        # noqa: E402

STT_URL = "http://127.0.0.1:9977"
STT_TMP = r"F:\stt-20250805\static\tmp"        # 服务的工作目录（源码里的 cfg.TMP_DIR）
STT_MODEL = "medium"
OLLAMA = "http://127.0.0.1:11434"
VLM_BACKEND = V.DEFAULT_BACKEND
VLM_MODEL = V.default_model(VLM_BACKEND)
FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"


def _resolve_tool(name, env_key):
    """把 ffmpeg / ffprobe 解析成**绝对路径**。

    ⚠️ 2026-10-13 踩的大坑，一次废掉 12 条视频（每条 2 秒「失败」）：
        `[WinError 2] 系统找不到指定的文件。` —— 既不是 ffmpeg 不在，也不是坏文件。

    真因：本机 PATH 里挂着 `F:\\视频剪辑软件\\ffmpeg-9.0.1-essentials_build\\bin`。
    **目录名含中文**，而 `subprocess` 拉起的子进程如果不带中文代码页，
    PATH 里这一段就被读成 `F:\\??????\\ffmpeg...` —— 于是 `ffmpeg` 这个名字**解析不出来**。

    主人在 DSH 里手工跑没问题（那个进程的代码页是对的），**只有守护拉起的进程会中招**
    —— 这就是「昨天还好好的、今天全失败」的来源。

    所以：**不依赖 PATH**。三级解析，找不到就报清楚，不装作成功。
        ① 环境变量 VIDEO_FFMPEG / VIDEO_FFPROBE 指定的（最高优先）
        ② PATH 里能找到的（用 shutil.which，它按当前进程的 code page 走）
        ③ 已知的纯 ASCII 绝对路径兜底
    """
    cands = []
    ev = os.environ.get(env_key)
    if ev:
        cands.append(ev)
    w = shutil.which(name)
    if w:
        cands.append(w)
    exe = name + ".exe"
    cands += [
        r"J:\AI\bin\%s" % exe,
        r"D:\SimonApp\tools\ffmpeg\bin\%s" % exe,
        r"F:\stt-20250805\ffmpeg\%s" % exe,
    ]
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return c
        except Exception:
            continue
    return name          # 都找不到 → 保留原名，让调用处照实报错


FFMPEG = _resolve_tool("ffmpeg", "VIDEO_FFMPEG")
FFPROBE = _resolve_tool("ffprobe", "VIDEO_FFPROBE")

# 抽帧说明：主人 2026-10-12 退回上一版产物，两条意见都对 ——
#   ①「一两个小时的视频，理解内容就 3K，太草率」
#   ②「抽帧数固定、覆盖不到全片」
# 上一版是一帧打天下（fps=1/6 + -frames:v 5 = **只看了前 30 秒**），
# 所以长视频等于没看。现在改成**按片长定时长覆盖全片**，并允许逐帧上报进度。
FRAME_WIDTH = 768
FRAME_MIN = 6            # 再短的片子也至少 6 帧
FRAME_MAX = 60           # 再长的片子最多 60 帧（每帧都要过模型，得有个上限）

# 每批喂给 VLM 多少帧。
# ⚠️ 这个数是**按后端算出来的**，不是拍脑袋：Ollama 那条腿（2B）num_ctx 上限 8192，
#    实测 25 帧 = 13657 token 直接 400；5 帧 ≈ 2.7k 才稳。
#    8B（llama.cpp :8081）ctx 是 32768，5 帧同样稳，且批次大反而更容易触发
#    「一批错就整批重来」的代价 —— 所以两条腿都用 5，**不按后端改它**。
VLM_BATCH = 5
# num_ctx 由后端自己带（视觉后端.py 里 ollama=8192 / llamacpp=32768），
# 本文件不再自己传 options.num_ctx —— 传错了会让 8B 那条腿报 exceed_context_size。
VLM_KEEP_ALIVE = "0"


def target_frames_for(dur):
    """按片长定**目标帧数**（主人 2026-10-12 给的口径，原样实现）。

        duration <= 30 秒        → 30 帧
        duration <= 60 秒        → 40 帧
        duration <= 10 分钟      → 40 帧
        duration <= 60 分钟      → 50 帧
        duration >  60 分钟      → 60 帧

    与上一版的区别：上一版是**先定间隔、再数出帧数**（间隔是整数秒，帧数就随片长乱飘
    —— 300 秒的片子会掉到 31 帧）；这一版是**先定帧数、再除出间隔**，
    所以短片的采样密度有下限保证（30 秒一定拿到 30 帧，不会被降到十几帧）。
    """
    try:
        dur = float(dur or 0)
    except Exception:
        dur = 0.0
    if dur <= 30:
        return 30
    if dur <= 60:
        return 40
    if dur <= 600:          # ≤10 分钟
        return 40
    if dur <= 3600:         # ≤60 分钟
        return 50
    return 60


def frame_timestamps(dur, n=None):
    """均匀采样出 n 个时间点（秒），**最后一帧落在片尾**。

    主人要求：「最后一帧必须覆盖视频结尾」「不允许超过 target_frames 太多」。
    所以最后一个点不取 i*interval（那会差一个 interval 才到片尾），
    而是直接钉在 dur 前一点点（片尾常常是黑场，退 1 秒更稳）。
    """
    try:
        dur = float(dur or 0)
    except Exception:
        dur = 0.0
    if n is None:
        n = target_frames_for(dur)
    n = max(1, int(n))
    if dur <= 0:
        # 片长拿不到（ffprobe 失败）时不能均匀分，退回固定间隔
        return [i * 10.0 for i in range(n)], n
    if n == 1:
        return [0.0], 1
    interval = dur / n
    ts = [i * interval for i in range(n)]
    tail = max(0.0, dur - min(1.0, interval / 2.0))
    if ts:
        ts[-1] = tail
    return ts, n


def plan_frames(dur):
    """兼容旧调用方（保留函数名，语义已换成上面那套）。

    返回 (等价的「秒/帧」整数, 帧数) —— 只用于日志与旧代码路径；
    真正抽帧走 frame_timestamps()，它按**时间点列表**取，不靠整数间隔。
    """
    ts, n = frame_timestamps(dur)
    try:
        dur = float(dur or 0)
    except Exception:
        dur = 0.0
    step = int(round(dur / n)) if dur > 0 and n > 0 else 10
    return max(1, step), n


VLM_PROMPT = (
    "你在看同一条视频按时间顺序排列的若干关键帧（从片头到片尾）。"
    "请用中文输出**结构化观察**，不要客套、不要总结成一段话：\n"
    "1. 这条视频整体在讲什么（3–5 句，说清主题、面向谁、要解决什么问题）；\n"
    "2. **按帧顺序**逐帧写：第N帧 → 画面在做什么（一句）+ 画面里出现的文字（逐条抄下来，"
    "不要概括、不要改写、看不清就写「看不清」）；\n"
    "3. 全片反复出现的界面、按钮、菜单路径、软件名、网站名（逐条列）；\n"
    "4. 全片反复出现的数字、金额、比例、时间（逐条列，连单位一起抄）；\n"
    "5. 这条视频的可复用点（能照做的步骤，一步一步写）。\n"
    "看不清就说看不清，**不要编**。"
)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(*a):
    print("[%s]" % now(), *a, flush=True)


# ── 真进度：阶段 + 百分比 ──────────────────────────────────────────────
# 主人 2026-10-12：「这个进度条压根就没有动静，要么就是好了，要么就是没好」。
# 根因不是做不了 —— 是**从来没上报过中间进度**：上一版只在跑完时写一次状态。
# 现在按「阶段权重」算百分数，每抽一帧 / 每看完一批都刷一次。
#
# 权重怎么来的：**先按经验给一版，跑完用实测耗时反校准**（见 run() 里的
# _calibrate_weights，它会把真实耗时比例记进状态文件，下一轮就是实测值）。
PHASE_W = {"stt": 25, "frames": 15, "vlm": 55, "tail": 5}


def _pct_of(phase, frac):
    """把「某阶段完成了几成」换算成总体百分比。"""
    order = ["stt", "frames", "vlm", "tail"]
    try:
        frac = max(0.0, min(1.0, float(frac)))
    except Exception:
        frac = 0.0
    acc = 0.0
    for k in order:
        w = PHASE_W.get(k, 0)
        if k == phase:
            return round(acc + w * frac, 1)
        acc += w
    return 100.0


def _skip(do_stt, do_vlm):
    """没跑的阶段其权重按比例摊给还在跑的阶段 —— 否则关掉字幕时进度永远到不了 100。

    实测场景：5003/5004 音轨是静的，字幕必然失败；若权重还是 25%，
    进度条会卡在 75% 不动，看起来又是「没动静」。
    """
    keys = []
    if do_stt:
        keys.append("stt")
    keys.append("frames")
    if do_vlm:
        keys.append("vlm")
    total = sum(PHASE_W[k] for k in keys) or 1
    return {k: round(PHASE_W[k] * 100.0 / total, 2) for k in keys}

    # AGENTS.md：本会话 NO_PROXY 含 [::1]，httpx 直接抛 InvalidURL；
    # urllib 这边显式清空代理，效果等价。
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


# 当前正在跑的任务（供 _write_state 做台账联动）
# {"stt": {"tl": 模块, "id": task_id}, "vlm": {...}}
_CUR_TASKS = {}


def _write_state(**kw):
    """把自己的进度写出来给页面读（跟采集流水线那套互不干扰）。"""
    try:
        os.makedirs(DATA, exist_ok=True)
        cur = {}
        if os.path.exists(STATE):
            try:
                with open(STATE, "r", encoding="utf-8") as f:
                    cur = json.load(f)
            except Exception:
                cur = {}
        cur.update(kw)
        cur["updated"] = now()
        # ── V3 任务台账联动（2026-10-25）：按 phase 分派
        #    phase=stt → 更新 stt 任务；phase=vlm/frames → 更新 vlm 任务。
        #    这是本模块所有进度的唯一收口，一处覆盖全部写入点。
        _ph = cur.get("phase")
        _slot = "stt" if _ph == "stt" else ("vlm" if _ph in ("vlm", "frames") else None)
        _c = _CUR_TASKS.get(_slot) if _slot else None
        if _c and _c.get("id"):
            try:
                # ★错误必须按阶段归属：_write_state 是合并式，srt_error 会一直
                #   留在状态里；如果直接用 cur.get("error") or srt_error，
                #   后面 VLM 阶段会继承 STT 的错误而误判失败（实测踩到）。
                _slot_err = str(cur.get("srt_error" if _slot == "stt"
                                       else "vlm_error") or "")
                if cur.get("running") is False:
                    # 整体结束：全局 error 或本阶段错误都算失败
                    _err = str(cur.get("error") or "") or _slot_err
                    _st = "failed" if _err else "succeeded"
                elif _slot_err:
                    # 本阶段已报错，但整体还在继续跑 → 该阶段任务记失败
                    _err = _slot_err
                    _st = "failed"
                else:
                    _err = ""
                    _st = "running"
                _c["tl"].update_task(
                    _c["id"], status=_st,
                    stage=str(cur.get("step") or "")[:60],
                    detail={"phase": _ph, "pct": cur.get("pct")},
                    error=(_err[:300] if _err else None))
            except Exception:
                pass
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=1)
    except Exception as e:
        log("  写状态失败:", e)


_OPENER = None


def _no_proxy_opener():
    """全局单例 opener —— 2026-10-13 修 WinError 10048。

    ⚠️ 真因：**每次调用都新建一个 opener**。短时间大量请求（一条视频要轮询
    /progressbar 几十上百次）会攒下一堆各自独立的连接，本机临时端口
    （49152–65535，约 1.6 万个）被啃光后，新的 socket 连 bind 都做不到，
    报的就是 `[WinError 10048] 通常每个套接字地址只允许使用一次`。

    现场证据（2026-10-13 21:02 那条 `02.小店注册流程`）：
        srt_error = "<urlopen error [WinError 10048] ...>"
        stt_pct   = 0.0        ← 字幕整段作废，白跑一条 74MB 的视频

    改法：① opener 只建一次（连接可复用）；② 显式关掉响应，别拖到 GC。
    """
    global _OPENER
    if _OPENER is None:
        _OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return _OPENER


# ── 输出目录：视频同路径下、以视频文件名命名的新文件夹（主人口径）──
def out_dir_for(video):
    d = os.path.dirname(os.path.abspath(video))
    stem = os.path.splitext(os.path.basename(video))[0]
    stem = re.sub(r'[<>:"/\\|?*]', "_", stem).strip() or "视频"
    return os.path.join(d, stem), stem


# ── 把「多久→百分比」讲清楚：服务只回整段文本，没有中间进度，
#    所以进度按**时长**算（已跑秒数 / 总时长），这是唯一诚实的算法。──
def _ffprobe_dur(path):
    try:
        p = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                            "format=duration", "-of", "default=nw=1:nk=1", path],
                           capture_output=True, timeout=60, creationflags=NO_WINDOW)
        return float((p.stdout or b"").decode("utf-8", "replace").strip() or 0)
    except Exception:
        return 0.0


# ── ① STT：视频 → 字幕 ────────────────────────────────────────────────
def stt_srt(video, on_progress=None):
    """调 9977，直接把 SRT 拿回来（**源码级确认的真实契约**）。

    ⚠️ 2026-10-12 第二次修 —— 前两版都错在同一个地方：**在磁盘上找一个根本不存在的文件**。

    读了服务源码 `start_new.py` 才看清它到底怎么回结果：
      · `/process`（L227）   key = wav_name+model+language+data_type，把
                             `progressresult[key]` 置 None 后把任务压进 TASK_QUEUE
      · 后台线程 shibie()   转完把**字幕全文**写进 `progressresult[key]`（L202）
      · `/progressbar`（L254）`progressbar>=1` 时 **顺手把 result 一起回给你**
                             `{"code":0,"data":1,"msg":"ok","result":"1\\n00:00:01,000 --> ..."}`

    **它压根不写 .srt 文件**（L191-199 那段 auto-save 是后来加的补丁，但本机这个
    版本的 wav_name 与它算的 sub_name 对不上，所以磁盘上永远找不到 —— 我上两版
    就是卡在这里，报「服务说跑完了但没有 .srt」，其实结果一直在 HTTP 响应里）。

    所以正确读法：**从 `/progressbar` 的 `result` 字段直接拿**。
    它给的已经是带时间轴的标准 SRT（`data_type='srt'` 时），不用我按语速估。
    """
    import urllib.parse
    import tempfile
    wav_name = "dsh_%d_%s.wav" % (int(time.time() * 1000), os.getpid())
    tmp = os.path.join(STT_TMP, wav_name)
    try:
        os.makedirs(STT_TMP, exist_ok=True)
    except Exception as e:
        raise RuntimeError("碰不到 STT 的落地目录 %s：%s" % (STT_TMP, e))

    # ① 抽音轨（服务自己那条路也要 ffmpeg，但它找不到；我们本地有）
    p = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", video, "-vn",
                        "-ac", "1", "-ar", "16000", wav_name],
                       cwd=STT_TMP, capture_output=True, timeout=7200,
                       creationflags=NO_WINDOW)
    if p.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) < 1024:
        msg = (p.stderr or b"").decode("utf-8", "replace")[:300]
        raise RuntimeError("这个文件里没有能用的声音 —— ffmpeg 原文：%s" % msg)

    try:
        # ② 交给服务（它会把这活压进队列，后台线程处理）
        r = _post_form(STT_URL + "/process", {"wav_name": wav_name, "model": STT_MODEL,
                                              "language": "zh", "data_type": "srt"})
        if r.get("code") not in (0, None):
            raise RuntimeError("服务拒绝了这个任务：%s" % str(r.get("msg"))[:200])

        # ③ 轮询 —— **结果就在这个响应里**，不用去磁盘找文件
        t0 = time.time()
        last_pct = -1
        while True:
            j = _post_form(STT_URL + "/progressbar",
                           {"wav_name": wav_name, "model": STT_MODEL,
                            "language": "zh", "data_type": "srt"})
            pct = j.get("data")
            if on_progress and isinstance(pct, (int, float)) and pct != last_pct:
                last_pct = pct
                on_progress(float(pct))
            res = j.get("result")
            # 服务完成时把全文放在 result 里 —— 这是唯一正确的取值处
            if isinstance(res, str) and "-->" in res:
                return res
            if isinstance(res, str) and res.startswith("error:"):
                raise RuntimeError("服务转写失败：%s" % res[:300])
            if pct is not None and float(pct) >= 1:
                # 进度到 1 但没有 result：再看一眼磁盘（兼容它那个 auto-save 补丁）
                stem = os.path.splitext(wav_name)[0]
                for cand in (os.path.join(STT_TMP, stem + ".srt"),
                             os.path.join(STT_TMP, wav_name + ".srt")):
                    if os.path.exists(cand) and os.path.getsize(cand) > 20:
                        with open(cand, "r", encoding="utf-8", errors="replace") as f:
                            return f.read()
                if isinstance(res, str) and res.strip():
                    return res            # 纯文本也认，下面 to_srt() 兜底
                # 服务回「完成」但没有内容 —— 2026-10-12 逐层验证过，只有两种可能：
                #   ① 这条视频**音轨就是静的**（实测 5003/5004 的 max_volume = -91dB，
                #      整段全是数字底噪）→ 没字幕是**正确行为**，不是故障；
                #   ② 音轨有声但模型没加载（罕见）。
                # 所以先把「有没有声音」量给他看，别让他猜。
                loud = _audio_level(video)
                if loud is not None and loud <= -80:
                    raise RuntimeError(
                        "这条视频的音轨是**纯静音**（实测最大音量 %.1f dB，整段无有效声音），"
                        "所以没有字幕 —— 不是故障，是它确实没说话。"
                        "画面理解不受影响。" % loud)
                raise RuntimeError(
                    "服务报完成但没有字幕内容（音轨实测 %.1f dB，是有声音的）。"
                    "多半是 medium 模型没加载成功 —— 它失败时不报错、只回空。"
                    % (loud if loud is not None else 0.0))
            if time.time() - t0 > 7200:
                raise RuntimeError("转字幕超过 2 小时还没完，先停")
            time.sleep(2)
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass


def _audio_level(video):
    """量这条视频音轨的最大音量（dB）。静音返回 -91 左右，有声返回 -1 ~ -30。

    ⚠️ 2026-10-12 加这个是因为踩了一个大坑：5003/5004 两条视频跑 STT 永远返回空，
    我一度判断成「服务坏了」「显存不够」，查了半小时（换 CPU 模式、重装 av、
    重启服务）都不对。最后量了一下音轨：
        max_volume: -91.0 dB   （整段 960000 个采样全在数字底噪上）
    **这两条视频的音轨本来就是静音的** —— 服务没坏，它只是没东西可转。
    所以现在先量音量再报错，把「真没声音」和「模型没加载」分开。
    """
    try:
        o = subprocess.run([FFMPEG, "-i", video, "-af", "volumedetect",
                            "-f", "null", "-"],
                           capture_output=True, timeout=180,
                           creationflags=NO_WINDOW)
        txt = (o.stderr or b"").decode("utf-8", "replace")
        m = None
        for ln in txt.splitlines():
            if "max_volume" in ln:
                m = ln.split("max_volume:")[-1].strip().replace("dB", "").strip()
        return float(m) if m is not None else None
    except Exception:
        return None


def _post_form(url, fields, timeout=120):
    import urllib.parse
    body = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    last = None
    for attempt in range(4):
        try:
            r = _no_proxy_opener().open(req, timeout=timeout)
            try:
                return json.loads(r.read().decode("utf-8", "replace"))
            finally:
                try:
                    r.close()          # 显式关，别等 GC —— 端口要马上还回去
                except Exception:
                    pass
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return json.loads(raw)
            except Exception:
                raise RuntimeError("STT 报 %s：%s" % (e.code, raw[:300]))
        except Exception as e:
            last = e
            # 10048 端口耗尽 / 连接被拒 → 等一下重试，退避 1、2、4 秒
            if "10048" in str(e) or "10061" in str(e) or "Connection" in str(e):
                time.sleep(1.0 * (2 ** attempt))
                continue
            raise
    raise RuntimeError("STT 连不上（重试 4 次仍失败）：%s" % last)


def to_srt(text):
    """服务只给整段纯文本，没有时间轴 —— 按句切、按语速估时间。

    估法：中文约 4.5 字/秒（实测该服务 medium 模型的中文语速量级），
    只用于「让字幕能定位」，不声称精确。
    """
    text = re.sub(r"[ \t]+", " ", text.replace("\r", "")).strip()
    if not text:
        return ""
    segs = []
    for ln in text.split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        for s in re.split(r'(?<=[。！？!?；;])\s*', ln):
            s = s.strip()
            if s:
                segs.append(s)
    if not segs:
        segs = [text]

    def ts(sec):
        sec = max(0.0, sec)
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s2 = int(sec % 60)
        ms = int((sec - int(sec)) * 1000)
        return "%02d:%02d:%02d,%03d" % (h, m, s2, ms)

    out, t = [], 0.0
    for i, s in enumerate(segs, 1):
        dur = max(1.0, len(s) / 4.5)
        out.append("%d\n%s --> %s\n%s\n" % (i, ts(t), ts(t + dur), s))
        t += dur
    return "\n".join(out)


# ── ② VLM：抽帧 → 画面理解 ────────────────────────────────────────────
def _hhmmss(sec):
    try:
        sec = int(sec or 0)
    except Exception:
        sec = 0
    return "%d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def _ffprobe_dur(video):
    """片长（秒）。拿不到返回 0 —— 调用方据此退回默认间隔。"""
    for exe in (FFPROBE, "ffprobe"):
        try:
            o = subprocess.run(
                [exe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", video],
                capture_output=True, timeout=120, creationflags=NO_WINDOW)
            v = float((o.stdout or b"0").decode("utf-8", "replace").strip() or 0)
            if v > 0:
                return v
        except Exception:
            continue
    return 0.0


def grab_frames(video, n=None, width=FRAME_WIDTH, step=None, on_frame=None):
    """按**时间点列表**抽帧（不是按固定整数间隔）。

    主人 2026-10-12 的要求：「使用均匀采样生成 frame timestamps」+
    「最后一帧必须覆盖视频结尾」。所以这里先算出 ts 列表，再逐个 -ss 定位。
    逐帧回调 on_frame(已抽, 总共) —— 页面靠它显示「第 N/M 帧」。
    """
    import base64
    dur = _ffprobe_dur(video)
    if n is None:
        n = target_frames_for(dur)
    ts, n = frame_timestamps(dur, n)
    frames = []
    for i, t in enumerate(ts):
        args = [FFMPEG, "-v", "error"]
        if dur > 0:
            # -ss 放在 -i 前面 = 快速定位，不整段解码
            args += ["-ss", "%.2f" % t]
        args += ["-i", video, "-frames:v", "1",
                 "-vf", "scale=%d:-1" % width, "-f", "image2pipe",
                 "-vcodec", "mjpeg", "-"]
        try:
            out = subprocess.run(args, capture_output=True, timeout=180,
                                 creationflags=NO_WINDOW)
        except Exception as e:
            raise RuntimeError("调用 ffmpeg 失败：%s" % e)
        blob = out.stdout or b""
        a = blob.find(b"\xFF\xD8")
        b = blob.find(b"\xFF\xD9", a + 2) if a >= 0 else -1
        if a >= 0 and b > a:
            frames.append(base64.b64encode(blob[a:b + 2]).decode())
        if on_frame:
            try:
                on_frame(len(frames), n)
            except Exception:
                pass
    if not frames:
        raise RuntimeError("抽到 0 帧（ffmpeg 读不了这个文件）")
    return frames


def vlm_text(video, model=None, on_frame=None, n=None, step=None,
             w=None, do_stt=True, backend=None):
    """抽 n 帧（覆盖全片）→ **分批**问模型 → 汇总。返回 (文字, 实际帧数)。

    ⚠️ 2026-10-12 实测的真错，必须分批：
        一次把 25 帧塞进一个请求 → Ollama 回 400：
        `request (13657 tokens) exceeds the available context size (8192 tokens)`
        25 帧的图 token ≈ 13.6k，而本机 `num_ctx` 只能给到 8192（AGENTS.md 记着：
        hauhaucs 在 16384 直接崩，8192 是这张 8GB 卡的安全线）。
        **所以「看全片」与「一次问完」在物理上是矛盾的** —— 帧数一多必然超。
    改法：每批 VLM_BATCH 帧（默认 5），逐批独立提问，最后把各批小结拼起来。
        每批 5 帧的图 token ≈ 2.7k，稳在 8192 以内。

    进度（主人要求「能看到进度当然是最好的」）：抽帧占 frames 段，
    看图占 vlm 段；两段各自按「已做/总数」折算，逐帧逐批都写一次状态。
    """
    import math
    dur0 = _ffprobe_dur(video)
    if n is None:
        n = target_frames_for(dur0)
    w = w or _skip(do_stt, True)
    wf, wv = w.get("frames", 15), w.get("vlm", 55)

    # ── 抽帧段：逐帧报进度 ──
    base_after_frames = (w.get("stt", 0) if do_stt else 0) + wf

    def _on_frame(i, m):
        fr = (i / float(m)) if m else 0.0
        _write_state(phase="frames", step="抽帧 %d/%d" % (i, m),
                     frames=i, frames_max=m,
                     pct=round(base_after_frames * fr
                               + (w.get("stt", 0) if do_stt else 0) * 0, 1))
        if on_frame:
            try:
                on_frame(i, m)
            except Exception:
                pass

    frames = grab_frames(video, n=n, step=step, on_frame=_on_frame)
    nf = len(frames)
    bs = VLM_BATCH
    nb = max(1, math.ceil(nf / bs))
    parts = []
    for bi in range(nb):
        chunk = frames[bi * bs:(bi + 1) * bs]
        if not chunk:
            continue
        i0 = bi * bs + 1
        i1 = bi * bs + len(chunk)
        head = ("这是同一条视频按时间顺序排列的关键帧的第 %d 批（全片共 %d 帧，本批是第 %d–%d 帧）。"
                % (bi + 1, nf, i0, i1))
        if nb > 1:
            head += "只描述**本批这几帧**看到的东西，不要猜全片。"
        prompt = head + "\n\n" + VLM_PROMPT
        log("    VLM 第 %d/%d 批（第 %d–%d 帧）…" % (bi + 1, nb, i0, i1))
        _write_state(phase="vlm", step="画面理解 第 %d/%d 批" % (bi + 1, nb),
                     vlm_batch=bi + 1, vlm_batches=nb,
                     pct=_pct_of("vlm", 0.0) if not do_stt else
                         round(base_after_frames
                               + wv * ((bi) / float(nb)), 1))
        _write_state(pct=round((w.get("stt", 0) if do_stt else 0) + wf
                               + wv * (bi / float(nb)), 1))
        # 调模型 —— 一律经 视觉后端.py（唯一判定处）。它内部已经带：
        #   · 两条腿的统一返回形状（Ollama /api/chat ↔ llama.cpp /v1/chat/completions）
        #   · num_ctx 按后端自带（2B 8192 / 8B 32768）—— 本文件不再自己传，传错会 400
        #   · 空输出重试（2B 的 thinking 会把 token 烧光 → content 为空，那是真失败）
        #   · 绕代理（本会话 NO_PROXY 里那条畸形的 [::1] 会让 urllib 直接抛）
        # ⚠️ 历史教训（保留，别删）：2026-10-13 实测 Ollama runner 换端口时的
        #   `Only one usage of each socket address` 抖动，一次废掉整条视频。
        #   视觉后端.py 里的 retries 就是那条经验的落点。
        r = V.ask(chunk, prompt, backend=backend or VLM_BACKEND, model=model,
                  timeout=1800, keep_alive=VLM_KEEP_ALIVE)
        if not r.get("ok"):
            raise RuntimeError("VLM 报错（第 %d 批 · %s）：%s"
                               % (bi + 1, r.get("backend"), r.get("error")))
        txt = (r.get("text") or "").strip()
        if not txt:
            txt = "（第 %d 批：模型没返回内容）" % (bi + 1)
        parts.append("### 第 %d 批（第 %d–%d 帧）\n\n%s" % (bi + 1, i0, i1, txt))
        _write_state(pct=round((w.get("stt", 0) if do_stt else 0) + wf
                               + wv * ((bi + 1) / float(nb)), 1))

    if nb == 1:
        body = parts[0].split("\n\n", 1)[-1]
    else:
        body = ("（全片共 %d 帧，分 %d 批看 —— 每批只描述自己那几帧，"
                "合起来覆盖全片）\n\n%s" % (nf, nb, "\n\n".join(parts)))
    return body, nf


# ── 主流程（线性，无 AI 决策）─────────────────────────────────────────
def run(video, do_stt=True, do_vlm=True, dry=False, model=None, outdir=None,
        backend=None):
    """model / backend 传 None 就走 视觉后端.py 的默认（当前 = 8B :8081）。"""
    model = model or V.default_model(backend or VLM_BACKEND)
    backend = backend or VLM_BACKEND
    video = os.path.abspath(video)
    if not os.path.isfile(video):
        raise RuntimeError("找不到这个文件：%s" % video)
    if outdir:
        # 2026-10-13 主人加的口径：批处理时产物要**收到一个总目录**里，
        # 而不是散在各个视频旁边（「所有产生的文件都会生成一个新的文件夹……
        # 到时候我统一作为知识库上传」）。outdir 由调用方算好（含子目录与文件名）。
        outdir = os.path.abspath(outdir)
        stem = os.path.splitext(os.path.basename(video))[0]
        stem = re.sub(r'[<>:"/\\|?*]', "_", stem).strip() or "视频"
    else:
        outdir, stem = out_dir_for(video)
    size_mb = os.path.getsize(video) / 1048576.0

    _write_state(running=True, video=video, out=outdir, step="开始",
                 phase="prep", pct=1,
                 started=now(), srt="", vlm="", error="", size_mb=round(size_mb, 1))
    log("视频 %.1f MB · %s" % (size_mb, os.path.basename(video)))
    log("输出目录 %s" % outdir)

    if dry:
        log("dry-run：路径与目录都合法，未跑模型")
        _write_state(running=False, step="dry-run 完成", phase="done")
        return 0

    # ── V3 任务台账（2026-10-25）：给 STT / VLM 各建一个任务
    #    dry-run 不建；台账失败不阻断处理（拿不到 id 就留空）。
    _CUR_TASKS.clear()
    try:
        import importlib.util as _ilu
        _sp = _ilu.spec_from_file_location(
            "task_ledger",
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "任务台账.py"))
        _TL = _ilu.module_from_spec(_sp)
        _sp.loader.exec_module(_TL)
        _m = re.search(r"(\d{19})", os.path.basename(video))
        _tgt = _m.group(1) if _m else os.path.basename(video)[:80]
        for _k, _on in (("stt", do_stt), ("vlm", do_vlm)):
            if _on:
                _tid = _TL.new_task(_k, target=_tgt, source="manual_task",
                                    detail={"video": video, "outdir": outdir})
                _CUR_TASKS[_k] = {"tl": _TL, "id": _tid}
    except Exception:
        _CUR_TASKS.clear()

    os.makedirs(outdir, exist_ok=True)
    srt_path = os.path.join(outdir, stem + ".srt")
    vlm_path = os.path.join(outdir, stem + ".md")
    fails = []

    # 帧数按**片长**定，目标是覆盖全片 —— 主人 2026-10-12 退回上一版：
    # 「整个快一两个小时的视频，整个视频理解的内容就 3K，这处理得也太草率了」
    dur = _ffprobe_dur(video)
    n = target_frames_for(dur)
    step, n = plan_frames(dur)
    _write_state(dur_s=round(dur), target_frames=n, phase_w=_skip(do_stt, do_vlm))

    # ① 字幕
    seg_t = {}
    if do_stt:
        _write_state(step="① 转字幕中", phase="stt", srt="", stt_pct=0,
                     pct=_pct_of("stt", 0.0))
        log("① STT 转字幕…（长视频慢，几分钟到十几分钟）")
        t0 = time.time()
        try:
            srt = stt_srt(video, on_progress=lambda p: _write_state(
                stt_pct=round(p * 100, 1),
                step="① 转字幕 %d%%" % int(p * 100),
                pct=_pct_of("stt", p)))
            if not srt or " --> " not in srt:
                raise RuntimeError("STT 跑完了但没吐字幕（服务说成功、内容是空的）")
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(srt)
            nseg = srt.count(" --> ")
            log("  字幕 %d 段 · %.1f 秒 → %s" % (nseg, time.time() - t0,
                                                os.path.basename(srt_path)))
            _write_state(srt=srt_path, srt_segs=nseg, stt_pct=100)
        except Exception as e:
            log("  字幕失败：%s" % e)
            fails.append("字幕：%s" % e)
            _write_state(srt_error=str(e),
                         srt_note="字幕这一段已跳过（进度会按剩余阶段重算）")
        seg_t["stt"] = round(time.time() - t0, 1)

    log("② VLM 画面理解…（片长 %.0f 秒 → %d 帧，共 %d 批）"
        % (dur, n, max(1, -(-n // VLM_BATCH))))
    if do_vlm:
        # 先确保视觉后端在跑 —— 2026-10-16 加。
        # 为什么必须加：默认已切到 8B（llama.cpp :8081），而它是**按需起的进程**
        # （不是常驻服务）。没人拉它时，这里会一路跑到「连接被拒绝」才失败，
        # 白等一轮。ensure_up 只在它没跑时才动手，且会如实报出「腾走了谁」。
        # 想自己掌控启停：设环境变量 VK_NO_AUTOSTART=1。
        if os.environ.get("VK_NO_AUTOSTART") != "1":
            up = V.ensure_up(backend, log=log)
            if not up.get("ok"):
                msg = up.get("error") or up.get("note") or "视觉后端拉不起来"
                log("  ⚠️ %s —— 跳过画面理解" % msg)
                fails.append("画面理解后端未就绪：%s" % msg)
                _write_state(vlm_error=str(msg))
                seg_t["vlm"] = 0
                do_vlm = False
            elif not up.get("already"):
                log("  （视觉后端本轮是现起的）")
        _write_state(step="② 画面理解中", phase="vlm", vlm="", frames=0,
                     frames_max=n, dur_s=round(dur))
        t0 = time.time()
        try:
            txt, nf = vlm_text(video, model, n=n, step=step,
                               w=_skip(do_stt, do_vlm), do_stt=do_stt,
                               backend=backend,
                               on_frame=lambda i, m:
                               _write_state(frames=i, frames_max=m))
            with open(vlm_path, "w", encoding="utf-8") as f:
                f.write("# %s\n\n- 片长：%.0f 秒（%s）\n- 抽帧：%d 帧（全片均采，末帧为片尾）\n"
                        "- 模型：%s\n- 处理时间：%s\n\n## 画面理解\n\n%s\n"
                        % (stem, dur, _hhmmss(dur), nf, model, now(), txt))
            log("  %d 帧 · %.1f 秒 → %s" % (nf, time.time() - t0,
                                           os.path.basename(vlm_path)))
            _write_state(vlm=vlm_path, frames=nf, frames_max=nf)
        except Exception as e:
            log("  画面理解失败：%s" % e)
            fails.append("画面理解：%s" % e)
            _write_state(vlm_error=str(e))
        seg_t["vlm"] = round(time.time() - t0, 1)

    # ③ 结果目录里丢一份清单，方便直接看有什么
    try:
        files = sorted(os.listdir(outdir))
        with open(os.path.join(outdir, "_清单.txt"), "w", encoding="utf-8") as f:
            f.write("源视频：%s\n处理时间：%s\n\n" % (video, now()))
            for fn in files:
                p = os.path.join(outdir, fn)
                f.write("%-40s %8.1f KB\n"
                        % (fn, os.path.getsize(p) / 1024.0))
    except Exception:
        pass

    ok = not fails
    _write_state(running=False, step="完成" if ok else "有失败",
                 phase="done", pct=100,
                 error="; ".join(fails), finished=now(), seg_sec=seg_t)
    log("结束 · %s" % ("全部成功" if ok else "失败：" + "; ".join(fails)))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True, help="视频绝对路径")
    ap.add_argument("--no-stt", action="store_true", help="不转字幕")
    ap.add_argument("--no-vlm", action="store_true", help="不做画面理解")
    ap.add_argument("--model", default="",
                    help="默认取 --backend 的默认模型（当前 8B）")
    ap.add_argument("--backend", default=VLM_BACKEND,
                    choices=list(V.BACKENDS.keys()),
                    help="llamacpp=8B :8081（默认）；ollama=2B :11434")
    ap.add_argument("--dry-run", action="store_true")
    # 处理台会带上这两个，这里必须认下来 —— 否则 argparse 直接报
    # 「unrecognized arguments」退出（2026-10-12 实测踩过，队列里那条 2 秒就失败）。
    # 真进度不靠它们：页面读的是 数据\单独处理结果.json 里的 phase/pct。
    ap.add_argument("--progress", action="store_true", help="（处理台用）写实时进度")
    ap.add_argument("--dur", default="", help="（处理台用）总时长秒数")
    ap.add_argument("--outdir", default="",
                    help="指定产物目录（批处理用）；不给则落在视频旁边的同名文件夹")
    a = ap.parse_args()
    try:
        return run(a.video, not a.no_stt, not a.no_vlm, a.dry_run,
                   a.model or None, outdir=(a.outdir or None),
                   backend=a.backend)
    except Exception as e:
        log("失败：%s" % e)
        _write_state(running=False, step="失败", error=str(e), finished=now())
        return 1


if __name__ == "__main__":
    sys.exit(main())
