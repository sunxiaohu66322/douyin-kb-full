# -*- coding: utf-8 -*-
"""_批量识别.py —— 先批量下载，再统一识别（主人 2026-10-28 要求）

为什么单独成一个脚本（而不是继续用下载器里的逐条转写）：

  1. **千问启动慢只该付一次。** `F:\\Qwen3-ASR\\asr.py` 是单文件 CLI，每次调用都
     `from_pretrained` 重新加载模型（1.7B 实测约 47 秒）。「下一个转一个」=
     每条视频都先等 47 秒，2300 条就是 30 小时纯加载。
     本脚本**只加载一次**，然后循环转写，加载成本摊到整批。

  2. **下载不该被显卡拖住。** 下载是网络 IO，识别是 GPU。串行两阶段：
     先把视频囤够 → 再一次性识别。下载期间 GPU 完全不碰。

  3. **断点续跑。** 磁盘上已有同名 .srt 的一条不重做；队列每完成一条立即落
     `数据\\批量识别台账.json`，中途被杀下次接着来。

两个引擎（--engine）：
  qwen    —— 本地 Qwen3-ASR（1.7b 默认 / 0.6b 省显存），识别质量优先
  whisper —— 现有 stt-server.exe（127.0.0.1:9977，faster-whisper），不占额外显存

用法：
  F:\\Qwen3-ASR\\.venv\\Scripts\\python.exe _批量识别.py --engine qwen --limit 50
  F:\\Qwen3-ASR\\.venv\\Scripts\\python.exe _批量识别.py --engine whisper
  ... --dry-run     只列队列不动手
  ... --root "J:\\抖音视频" --limit 0     0 = 全部
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT_DEF = Path(r"J:\抖音视频")
LEDGER = HERE / "数据" / "批量识别台账.json"
LOGDIR = HERE / "日志"
SKIP_LIST = HERE / "数据" / "免做清单.json"
SEG_PROG = HERE / "数据" / "STT当前块.json"   # 块级进度

FFMPEG_CANDIDATES = [
    r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffmpeg.exe",
]
TMP = Path(os.environ.get("TMP") or r"D:\DSH_Cache\cache\tmp")

# 自带字幕/无语音的都进免做清单，避免每轮重复扫
MIN_CHARS = 5
MIN_DUR = 3.0

# ★2026-12-02：本轮日志文件（进度台 /douyin/stt 就是解析这个前缀的文件）。
#   文件名沿用「重跑STT-<时间戳>.log」，与看护拉起的那套完全一致，
#   这样不管谁启动的识别，页面都能读到 [i/total] 进度。
LOG_FILE = LOGDIR / ("重跑STT-%s.log" % time.strftime("%Y%m%d-%H%M%S"))


# ★2026-12-02 清理规则：字幕一出，这些目录的视频删掉、只留字幕+主图。
#   9123         = 博主主页 / 快速处理 / 视频库理解等小功能的落地目录 → 删
#   ai           = 指定的 AI 收藏夹 → 删
#   网络运营技术   = 指定的网络运营收藏夹 → 删
#   其余收藏夹（明星同款、美食、小说、影片…）→ **保留视频**
DELETE_DIRS = {"9123", "ai", "网络运营技术"}


def _folder_of(p):
    """取视频所属目录名（J:\\抖音视频\\<folder>\\...），返回小写。"""
    try:
        parts = Path(str(p)).resolve().parts
        for i, seg in enumerate(parts):
            if seg == "抖音视频" and i + 1 < len(parts):
                return parts[i + 1].lower()
    except Exception:
        pass
    return ""


def _extract_main_image(ff, mp4):
    """抽视频第一帧作主图，返回 jpg 路径（失败返回空串）。"""
    jpg = str(mp4)[:-4] + ".jpg"
    try:
        if os.path.exists(jpg) and os.path.getsize(jpg) > 5000:
            return jpg
    except OSError:
        pass
    try:
        subprocess.run([str(ff), "-y", "-loglevel", "error", "-i", str(mp4),
                        "-frames:v", "1", "-q:v", "2", jpg],
                       timeout=90, creationflags=NOWIN,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.exists(jpg) and os.path.getsize(jpg) > 5000:
            return jpg
    except Exception:
        pass
    return ""


def _cleanup_video(ff, mp4, srt):
    """字幕已出后按目录规则清理。返回动作说明字符串。"""
    folder = _folder_of(mp4)
    if folder not in DELETE_DIRS:
        return "keep"                 # 其他收藏夹，保留视频
    jpg = _extract_main_image(ff, mp4)
    try:
        os.remove(str(mp4))
    except OSError:
        return "del_fail"
    return "deleted" + ("+img" if jpg else "")


def log(msg):
    """★2026-12-02：除了 print，还必须**写进日志文件**。

    实测事故：GPU 全量那轮 `log()` 只 print 到 stdout，而 stdout 被
    tqdm / transformers 的进度条拖走，重定向文件一直是 0 字节 ——
    于是 /douyin/stt 进度台解析不到 [i/total]，页面 done 永远停在旧值，
    用户看到的就是「在跑但没进度」。
    现在双写：文件是唯一真源（进度台读它），屏幕只是顺带。
    """
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_json(p, dflt):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return dflt


def save_json(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(p) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def find_ffmpeg():
    for c in FFMPEG_CANDIDATES:
        if Path(c).exists():
            return c
    import shutil as _sh
    w = _sh.which("ffmpeg")
    if w:
        return w
    raise RuntimeError("找不到 ffmpeg")


def audio_dur(ff, src):
    """返回秒数；拿不到返回 0。

    2026-10-29 修的 bug（分块从未生效的真正原因）：
    原实现把 ffprobe 的 -show_entries 参数传给 **ffmpeg.exe**，ffmpeg 不认，
    stdout 为空 → 永远返回 0 → transcribe_long 第一行就 return self.transcribe(wav)
    → 954 秒音频一直在整段识别（十几分钟不动），块级进度自然也不存在。
    修法：wav 直接用 wave 读头（准、零子进程）；其他容器用 ffprobe（与 ffmpeg 同目录）。
    """
    src = str(src)
    if src.lower().endswith(".wav"):
        try:
            import wave
            with wave.open(src, "rb") as w:
                return float(w.getnframes()) / float(w.getframerate() or 1)
        except Exception:
            pass
    try:
        p = os.path.join(os.path.dirname(ff), "ffprobe.exe" if os.name == "nt" else "ffprobe")
        exe = p if os.path.exists(p) else ff
        r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", "-i", src],
                           capture_output=True, text=True, timeout=60)
        return float((r.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def to_wav(ff, src):
    TMP.mkdir(parents=True, exist_ok=True)
    fd, out = tempfile.mkstemp(suffix=".wav", dir=str(TMP))
    os.close(fd)
    cmd = [ff, "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1",
           "-ar", "16000", "-c:a", "pcm_s16le", out]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
        try:
            os.remove(out)
        except OSError:
            pass
        raise RuntimeError("抽音轨失败: %s" % (r.stderr or "")[:200])
    return Path(out)


def _seg_prog(dur, i, n, at_sec, seg_sec):
    """块级进度落盘 —— 954 秒音频要 16 分钟，没有它页面与日志全程零变化。"""
    try:
        SEG_PROG.parent.mkdir(parents=True, exist_ok=True)
        tmp = SEG_PROG.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "dur": round(dur, 1), "seg": i, "total_seg": n,
            "at_sec": round(at_sec, 1), "seg_sec": round(seg_sec, 1),
            "ts": time.strftime("%F %T"), "pid": os.getpid(),
        }, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, SEG_PROG)
    except Exception:
        pass


def cut_seg(ff, src, start, dur):
    """从 wav 切一段（用于长音频分块识别）。"""
    TMP.mkdir(parents=True, exist_ok=True)
    fd, out = tempfile.mkstemp(suffix=".wav", dir=str(TMP))
    os.close(fd)
    cmd = [ff, "-y", "-v", "error", "-ss", "%.2f" % start, "-t", "%.2f" % dur,
           "-i", str(src), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", out]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
        try:
            os.remove(out)
        except OSError:
            pass
        raise RuntimeError("切块失败 @%.1fs: %s" % (start, (r.stderr or "")[:150]))
    return Path(out)


def fmt_ts(sec):
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = sec % 60
    return ("%02d:%02d:%06.3f" % (h, m, s)).replace(".", ",")


def to_srt(stamps):
    out = []
    for i, (a, b, t) in enumerate(stamps, 1):
        out.append("%d\n%s --> %s\n%s\n" % (i, fmt_ts(a), fmt_ts(b), t))
    return "\n".join(out)


def write_atomic(dst, body, archive_dir=None):
    """原子写字幕 + 旧文件归档（--redo-replace 用）。

    顺序不能反 —— 先移走旧 srt 再写新，中途被杀就丢字幕。
    所以：写 .new → 校验字节 → 归档旧文件 → os.replace 顶上。
    任何一步失败，正式文件仍是旧的那份，不会出现「没字幕」。
    """
    import shutil
    dst = Path(dst)
    new = Path(str(dst) + ".new")
    new.write_text(body, encoding="utf-8")
    n = new.stat().st_size
    if n < 10:
        try:
            new.unlink()
        except OSError:
            pass
        raise RuntimeError("新字幕内容异常（%d 字节）" % n)
    if dst.exists() and archive_dir:
        ad = Path(archive_dir)
        ad.mkdir(parents=True, exist_ok=True)
        ag = ad / dst.name
        if ag.exists():
            ag = ad / ("%s__%s%s" % (dst.stem[:80], time.strftime("%H%M%S"), dst.suffix))
        shutil.move(str(dst), str(ag))
    os.replace(str(new), str(dst))
    return n


# ── 时间戳归一化 ───────────────────────────────────────────────────
# 2026-10-28 实测：Qwen3-ASR 的 time_stamps 是 List[ForcedAlignItem]，
#   字段名是 text / start_time / end_time（**不是** (start,end,text) 三元组），
#   所以直接解包会报 `cannot unpack non-iterable ForcedAlignItem object`。
#   而且它是**单字/词级**的，不能一个字一行 —— 必须合并成正常字幕行。
_END_PUNCT = "。！？!?…；;，,"


def _one(it):
    """任意形态的时间戳 → (start, end, text)"""
    if hasattr(it, "start_time"):
        return (float(it.start_time), float(it.end_time), str(getattr(it, "text", "") or ""))
    if isinstance(it, (list, tuple)) and len(it) >= 3:
        return (float(it[0]), float(it[1]), str(it[2]))
    return None


def _merge_stamps(raw, max_chars=18, max_gap=1.5, max_span=20.0):
    """单字级 → 字幕行级（按标点 / 字数 / 长停顿断行），并统一到秒。

    2026-10-28 实测第一版参数太紧（max_gap .7 / max_span 9 / max_chars 16），
    结果每个字单独成行（「独」「闯」「天下千里方」），字幕根本没法读。
    放宽成「攒够 18 字、或停顿超 1.5 秒、或跨度超 20 秒才断行」。
    零时长行统一补到 0.6 秒，否则播放器里一闪而过。
    """
    items = [x for x in (_one(r) for r in (raw or [])) if x]
    if not items:
        return []
    # 毫秒 → 秒（实测部分版本给 int 毫秒）
    if max(i[1] for i in items) > 1000:
        items = [(a / 1000.0, b / 1000.0, t) for a, b, t in items]

    lines = []
    cur = None  # [start, end, text]
    for a, b, t in items:
        t = t.strip()
        if not t:
            continue
        if cur is None:
            cur = [a, b, t]
            continue
        gap = a - cur[1]
        span = b - cur[0]
        joined = cur[2] + t
        if gap > max_gap or len(joined) > max_chars or span > max_span:
            lines.append((cur[0], cur[1], cur[2]))
            cur = [a, b, t]
            continue
        cur[1] = b
        cur[2] = joined
        if t and t[-1] in _END_PUNCT:
            lines.append((cur[0], cur[1], cur[2]))
            cur = None
    if cur:
        lines.append((cur[0], cur[1], cur[2]))
    # 零时长 / 倒挂时间统一修正：播放器里否则一闪而过或整行不显示
    fixed = []
    for a, b, t in lines:
        t = (t or "").strip()
        if not t:
            continue
        if b <= a:
            b = a + 0.6
        fixed.append((a, b, t))
    return fixed


# ── 队列 ───────────────────────────────────────────────────────────
def _prio(p):
    """队列优先级：旧字幕越可疑越先跑。

    2026-10-28 实测：982 个旧 srt 里有 94 个不足 200 字节，内容只有
    「啥?」「一转录」「我要掩埋」这种一两个字 —— 明显是旧 STT 的截断/幻觉。
    先修这些，用户能最快看到改善；其余按字节数从小到大。
    """
    s = Path(str(p.with_suffix("")) + ".srt")
    try:
        n = s.stat().st_size
    except OSError:
        return 2          # 没有旧字幕：最后再补
    if n < 300:
        return 0          # 坏字幕：最先
    return 1              # 有旧字幕但其实可疑：次之


def build_queue(root, limit, ids_file, include_done):
    want = None
    if ids_file:
        want = set(str(x) for x in load_json(Path(ids_file), []))
    q = []
    done = 0
    for dp, _dn, fn in os.walk(root):
        for f in fn:
            if not f.lower().endswith(".mp4"):
                continue
            p = Path(dp) / f
            stem = p.with_suffix("")
            if not include_done and Path(str(stem) + ".srt").exists():
                done += 1
                continue
            if want is not None:
                m = re.search(r"(\d{15,25})", f)
                if not m or m.group(1) not in want:
                    continue
            q.append(p)
    q.sort(key=lambda x: (_prio(x), x.name))
    if limit and limit > 0:
        q = q[:limit]
    return q, done


# ── 引擎 ───────────────────────────────────────────────────────────
class QwenEngine:
    """常驻：模型只加载一次。"""
    def __init__(self, size="1.7b", gpu_frac=0.80, gpu_duty=0.65):
        sys.path.insert(0, r"F:\Qwen3-ASR")
        # ★2026-10-29 主人指令：STT 把显存吃到 96%，整机卡死 —— 给本进程设硬上限。
        #   必须在 import torch 之前设环境变量（分配器初始化时读取）。
        os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        import torch  # noqa
        self._torch = torch
        if gpu_frac and 0 < gpu_frac < 1 and torch.cuda.is_available():
            try:
                torch.cuda.set_per_process_memory_fraction(float(gpu_frac))
                tot = torch.cuda.get_device_properties(0).total_memory / 2 ** 20
                log("[qwen] 显存限额=本进程 %.0f%% ≈ %.0f MiB（整卡 %.0f MiB）"
                    "｜碎片优化=expandable_segments"
                    % (gpu_frac * 100, tot * gpu_frac, tot))
            except Exception as e:
                log("[qwen] 显存限额未设置（不影响识别）: %s" % e)
        # ★2026-11-04 主人指令：显存限额只管「分配多少显存」，管不到「GPU 算力」。
        #   实测本进程独占 3D 引擎 96.7%，DWM 抢不到时间片 → 桌面/浏览器卡。
        #   按「占空比」在每块推理后同步并让出一段空闲，把算力真正让给桌面。
        self.gpu_duty = float(gpu_duty) if gpu_duty and 0 < gpu_duty <= 1 else 0.65
        log("[qwen] GPU 占空比=%.0f%%（每算 1 秒让 %.2f 秒；改 数据/STT占用.txt 可调）"
            % (self.gpu_duty * 100, 1.0 / self.gpu_duty - 1.0))
        from qwen_asr import Qwen3ASRModel
        base = Path(r"F:\Qwen3-ASR\models")
        mdir = base / ("Qwen3-ASR-1.7B" if size == "1.7b" else "Qwen3-ASR-0.6B")
        if not mdir.exists():
            raise RuntimeError("模型目录缺失: %s" % mdir)
        kw = dict(dtype=torch.bfloat16, device_map="cuda:0", max_new_tokens=2048)
        adir = base / "Qwen3-ForcedAligner-0.6B"
        if adir.exists():
            kw["forced_aligner"] = str(adir)
            kw["forced_aligner_kwargs"] = dict(dtype=torch.bfloat16, device_map="cuda:0")
        t0 = time.time()
        self.model = Qwen3ASRModel.from_pretrained(str(mdir), **kw)
        log("[qwen] %s 加载 %.1fs（只付一次）" % (mdir.name, time.time() - t0))

    def _breathe(self, used):
        """推理 used 秒后同步 GPU 并睡一段，把 3D 引擎实际占用压到 gpu_duty 以下。
        先 synchronize 是为了让这一块的 kernel 真的算完，睡眠期间 GPU 才真空闲。"""
        d = self.gpu_duty
        if not d or d >= 0.99 or used <= 0:
            return
        try:
            self._torch.cuda.synchronize()
        except Exception:
            pass
        nap = min(used * (1.0 / d - 1.0), 60.0)   # 单块最多让 60 秒，防呆
        if nap > 0.2:
            log("      [让卡] 本块算 %.1fs，让出 %.1fs（占空比 %.0f%%）" % (used, nap, d * 100))
            time.sleep(nap)

    def transcribe(self, wav, ff=None, chunk=40.0):
        _t0 = time.time()
        try:
            r = self.model.transcribe(audio=str(wav), language=None, return_time_stamps=True)
        except Exception as e:
            # ★限额后的兜底：某块峰值超了，清缓存重试一次，不让整批挂掉
            if "out of memory" not in str(e).lower():
                raise
            self._torch.cuda.empty_cache()
            log("      [显存] OOM，已清缓存重试一次（%s）" % str(e)[:80])
            r = self.model.transcribe(audio=str(wav), language=None,
                                      return_time_stamps=True)
        x = r[0]
        self._breathe(time.time() - _t0)
        # ★ 必须经 _merge_stamps：原始 time_stamps 是 ForcedAlignItem 单字级对象
        return (x.text or ""), _merge_stamps(getattr(x, "time_stamps", None))

    def transcribe_long(self, wav, ff, chunk=40.0):
        """长音频切块识别。

        2026-10-28 实测：209 秒音频直接整段解码 **8 分钟以上未出结果**
        （19 秒的只要 22 秒），复杂度随长度超线性 —— 2754 条按整段跑要三天。
        切成 40 秒块后每块独立解码，总耗时线性化。
        块间留 0.4 秒重叠，避免正好切在字中间；拼接时按时间戳去重。
        """
        dur = audio_dur(ff, wav)
        if not dur or dur <= chunk * 1.2:
            return self.transcribe(wav)
        step = chunk - 0.4
        n_total = max(1, int((dur - 0.5 + step - 0.001) // step) + 1)
        texts, stamps, t, nseg = [], [], 0.0, 0
        while t < dur - 0.5:
            seg = cut_seg(ff, wav, t, chunk)
            _t1 = time.time()
            try:
                txt, st = self.transcribe(seg)
                nseg += 1
            finally:
                try:
                    seg.unlink()
                except OSError:
                    pass
            if txt.strip():
                texts.append(txt.strip())
            for a, b, s in st:
                a, b = a + t, b + t
                if stamps and a <= stamps[-1][0] + 0.05:
                    continue  # 重叠区的重复内容
                stamps.append((a, b, s))
            _used = time.time() - _t1
            _seg_prog(dur, nseg, n_total, min(t + chunk, dur), _used)
            log("      [分块 %d/%d] 已到 %.0fs/%.0fs · 本块 %.1fs"
                % (nseg, n_total, min(t + chunk, dur), dur, _used))
            t += chunk - 0.4
        log("      [分块完成] %.0fs 音频 → %d 块，%d 段" % (dur, nseg, len(stamps)))
        return "".join(texts), stamps


class WhisperEngine:
    """走现有 stt-server.exe（9977），不额外占显存。"""
    URL = "http://127.0.0.1:9977/v1/audio/transcriptions"

    def __init__(self):
        import urllib.request
        try:
            urllib.request.urlopen("http://127.0.0.1:9977/", timeout=5)
        except Exception:
            pass

    def transcribe(self, wav, ff=None, chunk=0.0):
        import urllib.request
        import uuid
        boundary = "----dsh" + uuid.uuid4().hex
        with open(wav, "rb") as f:
            data = f.read()
        parts = []
        for k, v in (("model", "whisper-1"), ("response_format", "verbose_json")):
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                          % (boundary, k, v)).encode())
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\n"
                      "Content-Type: audio/wav\r\n\r\n" % boundary).encode())
        parts.append(data)
        parts.append(("\r\n--%s--\r\n" % boundary).encode())
        body = b"".join(parts)
        req = urllib.request.Request(self.URL, data=body, headers={
            "Content-Type": "multipart/form-data; boundary=%s" % boundary})
        with urllib.request.urlopen(req, timeout=3600) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
        segs = j.get("segments") or []
        stamps = [(s.get("start", 0), s.get("end", 0), (s.get("text") or "").strip()) for s in segs]
        return (j.get("text") or ""), stamps


# ── 主流程 ─────────────────────────────────────────────────────────
def _duty_default():
    """GPU 占空比旋钮：数据/STT占用.txt 写一个 0.30~1.0 的小数即生效（重启 worker 后）。"""
    try:
        v = float((Path(__file__).parent / "数据" / "STT占用.txt").read_text(encoding="utf-8").strip())
        if 0.30 <= v <= 1.0:
            return v
    except Exception:
        pass
    return 0.65


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="qwen", choices=["qwen", "whisper"])
    ap.add_argument("--model", default="1.7b", choices=["1.7b", "0.6b"])
    ap.add_argument("--root", default=str(ROOT_DEF))
    ap.add_argument("--limit", type=int, default=0, help="0 = 全部")
    ap.add_argument("--ids-file", default="")
    ap.add_argument("--include-done", action="store_true", help="已有 srt 也重做")
    ap.add_argument("--redo-replace", action="store_true",
                    help="全量换新：已有 srt 也重做，成功后旧 srt 移入 <root>\\_旧STT\\ 留档")
    ap.add_argument("--chunk-sec", type=float, default=40.0,
                    help="长音频切块秒数（0=不切，实测整段跑长视频会慢到不可用）")
    ap.add_argument("--gpu-frac", type=float, default=0.80,
                    help="本进程最多允许占整卡显存的比例（主人指令：留 15-20%% 给别的程序）")
    ap.add_argument("--gpu-duty", type=float, default=_duty_default(),
                    help="GPU 算力占空比上限（默认读 数据/STT占用.txt，缺省 0.65；越小越让着桌面）")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    # ---- 单实例闸门（2026-10-29）：两个识别进程同抢一张显卡会把彼此拖到几分钟一条 ----
    PID_F = HERE / "数据" / "STT_worker.pid"

    def _pid_alive(pid):
        """★2026-11-10 修「僵尸锁导致反复秒退」：OpenProcess 对已终止但句柄
        未回收的进程仍会成功（实测陈旧锁 22064 OpenProcess 拿到句柄、
        GetExitCodeProcess 退出码 4294967295 而非 STILL_ACTIVE）。
        只判句柄会让每个新 worker 误以为「已有进程在跑」直接退出，
        看护每 60 秒拉起一次、每次秒退，进度自 11-06 起死锁。
        必须再问退出码：259 = STILL_ACTIVE 才算真活。
        """
        try:
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            h = k32.OpenProcess(0x1000, False, int(pid))   # QUERY_LIMITED_INFORMATION
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == 259                    # STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        except Exception:
            return False

    if PID_F.exists():
        try:
            _old = int((PID_F.read_text(encoding="utf-8") or "").strip() or 0)
        except Exception:
            _old = 0
        if _old and _pid_alive(_old):
            print("[跳过] 已有识别进程在跑 pid=%d，本进程直接退出" % _old, flush=True)
            return
    PID_F.parent.mkdir(parents=True, exist_ok=True)
    PID_F.write_text(str(os.getpid()), encoding="utf-8")

    import atexit

    def _drop_pidfile():
        try:
            if int((PID_F.read_text(encoding="utf-8") or "").strip() or 0) == os.getpid():
                PID_F.unlink(missing_ok=True)
        except Exception:
            pass

    atexit.register(_drop_pidfile)

    LOGDIR.mkdir(parents=True, exist_ok=True)
    lg = LOGDIR / ("批量识别-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    sys.stdout = _Tee(sys.stdout, open(lg, "a", encoding="utf-8", buffering=1))

    q, done = build_queue(Path(a.root), a.limit, a.ids_file,
                          a.include_done or a.redo_replace)
    log("[队列] 根=%s ｜ 已有 srt %d ｜ 本次待识别 %d ｜ 引擎=%s ｜ 换新模式=%s"
        % (a.root, done, len(q), a.engine, a.redo_replace))
    if a.dry_run:
        for p in q[:20]:
            print("  ", p.name[:80])
        log("[dry-run] 结束（未调用任何引擎）")
        return
    if not q:
        log("[完成] 队列为空")
        return

    ff = find_ffmpeg()
    eng = QwenEngine(a.model, a.gpu_frac, a.gpu_duty) if a.engine == "qwen" else WhisperEngine()
    led = load_json(LEDGER, {})
    REG_PATH = HERE / "数据" / "STT重跑登记.json"
    REG = load_json(REG_PATH, {})
    rootp = Path(a.root)
    skip = load_json(SKIP_LIST, {})
    ok = fail = nospeech = 0
    t_start = time.time()

    for i, p in enumerate(q, 1):
        srt = Path(str(p.with_suffix("")) + ".srt")
        try:
            _rel = p.parent.relative_to(rootp)
        except ValueError:
            _rel = Path(".")
        arch_dir = (rootp / "_旧STT" / _rel) if a.redo_replace else None
        t0 = time.time()
        wav = None
        try:
            dur = audio_dur(ff, p)
            if dur and dur < MIN_DUR:
                nospeech += 1
                skip[str(p)] = {"why": "过短", "dur": dur, "at": time.strftime("%F %T")}
                save_json(SKIP_LIST, skip)
                log("[%d/%d] 跳过（%.1fs 过短） %s" % (i, len(q), dur, p.name[:50]))
                # ★2026-12-03：无语音/过短也按目录清理 —— 指定文件夹（9123/ai/网络运营技术）
                #   的删掉（留主图），其他收藏夹（明星同款等）保留。
                _act = _cleanup_video(ff, p, srt)
                if _act and _act != "keep":
                    log("      [清理·过短] %s → %s" % (p.name[:40], _act))
                continue
            wav = to_wav(ff, p)
            if isinstance(eng, QwenEngine) and a.chunk_sec > 0:
                text, stamps = eng.transcribe_long(wav, ff, a.chunk_sec)
            else:
                text, stamps = eng.transcribe(wav)
            text = (text or "").strip()
            if len(text) < MIN_CHARS:
                nospeech += 1
                skip[str(p)] = {"why": "无语音", "chars": len(text), "at": time.strftime("%F %T")}
                save_json(SKIP_LIST, skip)
                log("[%d/%d] 无语音（%d 字） %s" % (i, len(q), len(text), p.name[:50]))
                # ★2026-12-03：无语音也按目录清理 —— 指定文件夹删（留主图），其他收藏夹保留。
                _act = _cleanup_video(ff, p, srt)
                if _act and _act != "keep":
                    log("      [清理·无语音] %s → %s" % (p.name[:40], _act))
                continue
            body = to_srt(stamps) if stamps else (
                # 无时间戳时按整段一条，至少不丢文字
                "1\n00:00:00,000 --> 99:59:59,000\n%s\n" % text)
            old_bytes = srt.stat().st_size if srt.exists() else -1
            new_bytes = write_atomic(srt, body, arch_dir)
            ok += 1
            rec = {"srt": str(srt), "chars": len(text), "segs": len(stamps),
                   "engine": a.engine, "model": a.model if a.engine == "qwen" else "",
                   "sec": round(time.time() - t0, 1), "at": time.strftime("%F %T"),
                   "old_bytes": old_bytes, "new_bytes": new_bytes,
                   "replaced": bool(old_bytes >= 0)}
            led[str(p)] = rec
            save_json(LEDGER, led)
            REG[str(p)] = rec
            if i % 10 == 0 or i == len(q):
                save_json(REG_PATH, REG)
            log("[%d/%d] ok %d 字 / %d 段 / %.1fs ｜ 累计 ok=%d fail=%d 无语音=%d"
                % (i, len(q), len(text), len(stamps), time.time() - t0, ok, fail, nospeech))
            # ★2026-12-02 清理：字幕已落盘，按目录规则删视频、留字幕+主图。
            #   只对「真正出了字幕」的条目做（无语音/过短已 continue，不动）。
            _act = _cleanup_video(ff, p, srt)
            if _act and _act != "keep":
                log("      [清理] %s → %s" % (p.name[:40], _act))
        except Exception as ex:
            fail += 1
            led[str(p)] = {"err": str(ex)[:300], "at": time.strftime("%F %T")}
            save_json(LEDGER, led)
            log("[%d/%d] FAIL %s ｜ %s" % (i, len(q), p.name[:50], str(ex)[:160]))
        finally:
            if wav and wav.exists():
                try:
                    wav.unlink()
                except OSError:
                    pass

    log("[完成] 共 %d 条 ｜ ok=%d fail=%d 无语音/过短=%d ｜ 用时 %.1f 分钟 ｜ 日志 %s"
        % (len(q), ok, fail, nospeech, (time.time() - t_start) / 60.0, lg))


class _Tee:
    def __init__(self, *fs):
        self.fs = fs

    def write(self, s):
        for f in self.fs:
            try:
                f.write(s)
            except Exception:
                pass

    def flush(self):
        for f in self.fs:
            try:
                f.flush()
            except Exception:
                pass


if __name__ == "__main__":
    main()
