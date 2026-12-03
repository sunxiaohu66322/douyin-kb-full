# -*- coding: utf-8 -*-
"""验证新抽帧口径：帧数按时长自适应，且覆盖全片（不再只看片头）。"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 视频理解 as M

cands = []
for root, _, files in os.walk(r"J:\抖音视频"):
    for f in files:
        if f.lower().endswith(".mp4"):
            candidates = os.path.join(root, f)
            cands.append((os.path.getsize(candidates), candidates))
cands.sort(reverse=True)
samples = [c[1] for c in cands[:1]]
# 再找一个最短的做对比
small = sorted((os.path.getsize(p), p) for _, p in [(0, c[1]) for c in cands])[:1]
samples += [small[0][1]] if small else []

for v in samples:
    dur = M.duration_of(v)
    n = M.target_frames_for(dur)
    fr = M.grab_frames(v, n=n)
    step = (dur / len(fr)) if fr else 0
    print("%-52s 时长 %6.1f 秒 → 目标 %2d 帧 → 实得 %2d 帧（%.1f 秒/帧）"
          % (os.path.basename(v)[:50], dur, n, len(fr), step))
    print("   旧逻辑会得到: 4 帧，且只覆盖前 24 秒（fps=1/6 × 4）")
