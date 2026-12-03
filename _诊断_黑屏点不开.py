# -*- coding: utf-8 -*-
"""诊断「网络运营技术」夹里视频黑 / 点不开 / 有进度无画面。"""
import json
import os
import subprocess
import urllib.parse
import urllib.request

B = "http://127.0.0.1:9123"
FOLDER = "网络运营技术"


def get(u):
    return json.load(urllib.request.urlopen(B + u, timeout=60))


print("=" * 70)
print("一、favlist 返回什么（★这是面板列表用的那条接口）")
print("=" * 70)
u = "/api/douyin/favlist?folder=" + urllib.parse.quote(FOLDER) + "&limit=12"
try:
    d = get(u)
except Exception as e:
    print("  失败:", e)
    d = {}

items = d.get("items") or d.get("list") or []
print("  顶层键:", list(d.keys()))
print("  条目数:", len(items))
if items:
    print("  单条全部字段:", list(items[0].keys()))
    print()
    for it in items[:8]:
        aid = it.get("aweme_id") or it.get("id") or ""
        print("  --- %s ---" % (it.get("title") or it.get("desc") or "")[:36])
        for k in ("cover", "play", "video_path", "video", "audio_only", "duration", "media_type"):
            v = it.get(k)
            if isinstance(v, str) and len(v) > 86:
                v = v[:86] + "…"
            print("      %-11s = %r" % (k, v))
        vp = it.get("video_path") or ""
        if vp:
            print("      文件存在    = %s  %s"
                  % (os.path.exists(vp),
                     ("%.2fMB" % (os.path.getsize(vp) / 1048576.0)) if os.path.exists(vp) else ""))
        cv = it.get("cover") or ""
        if cv:
            p2 = cv.split("?")[0].replace("/api/douyin/file?p=", "")
            print("      封面可读    = %s" % os.path.exists(urllib.parse.unquote(p2)))

print()
print("=" * 70)
print("二、抽 4 个真文件做 ffprobe（有没有画面 / 编码 / 时长 / 是否损坏）")
print("=" * 70)
paths = [it.get("video_path") for it in items if it.get("video_path")]
paths = [p for p in paths if p and os.path.exists(p)][:4]
if not paths:
    print("  ★没有一条带可读 video_path —— 这就是「点不开」的直接原因")
    # 退一步：用 outlist 里这个夹的文件
    try:
        o = get("/api/douyin/outlist?limit=400")
        rows = [r for r in (o.get("items") or []) if (r.get("folder") or "") == FOLDER]
        print("  outlist 里该夹条数: %d" % len(rows))
        paths = [r.get("path") or r.get("video_path") for r in rows]
        paths = [p for p in paths if p and os.path.exists(p)][:4]
    except Exception as e:
        print("  outlist 失败:", e)

for p in paths:
    print("\n  %s  %.2fMB" % (os.path.basename(p)[:64], os.path.getsize(p) / 1048576.0))
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=index,codec_type,codec_name,width,height,duration,nb_frames",
             "-show_entries", "format=duration,size,format_name",
             "-of", "json", p],
            capture_output=True, timeout=45)
        txt = (r.stdout or b"").decode("utf-8", "replace")
        try:
            j = json.loads(txt)
        except Exception:
            print("      ffprobe 解析失败:", txt[:200], (r.stderr or b"")[:200])
            continue
        st = j.get("streams") or []
        fm = j.get("format") or {}
        kinds = [s.get("codec_type") for s in st]
        print("      streams = %s" % kinds)
        for s in st:
            if s.get("codec_type") == "video":
                print("      video  = %s %sx%s dur=%s frames=%s"
                      % (s.get("codec_name"), s.get("width"), s.get("height"),
                         s.get("duration"), s.get("nb_frames")))
            if s.get("codec_type") == "audio":
                print("      audio  = %s dur=%s" % (s.get("codec_name"), s.get("duration")))
        print("      format = %s dur=%s" % (fm.get("format_name"), fm.get("duration")))
        if "video" not in kinds:
            print("      ★★ 没有 video 流 —— 播放器只会转圈、永远不出画面")
    except FileNotFoundError:
        print("      ★ffprobe 不在 PATH")
        break
    except Exception as e:
        print("      ffprobe 异常:", e)
