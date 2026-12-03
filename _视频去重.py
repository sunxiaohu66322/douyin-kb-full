# -*- coding: utf-8 -*-
"""
视频重复筛选 —— 分层流程，能抓「转码/改名/改分辨率/加片头」后的同一个视频。

L0 字节级   size -> 头部1MB sha1 -> 全文件 sha256      （转码后失效）
L1 元数据   时长(±1s) + 分辨率 + 帧率 + 有无音轨       （只用来缩小候选范围，不单独定罪）
L2 画面指纹 每秒抽 1 帧 -> 9x8 灰度 -> dHash 64bit 序列
           对齐比较：覆盖率>=阈值 且 最长连续命中>=阈值  -> 判重复
           转码/改分辨率/改码率/改容器 画面几乎不变 -> 能抓
           改名不影响（不看文件名）

用法：
  python _视频去重.py --root "J:\\抖音视频\\9123" --stage meta        # 只跑元数据，出候选
  python _视频去重.py --root "J:\\抖音视频\\9123" --stage full        # 全流程
  python _视频去重.py --root "J:\\抖音视频\\9123" --stage full --apply # 真删（默认不删）
"""
import os, sys, json, argparse, subprocess, hashlib, time, io
from concurrent.futures import ThreadPoolExecutor, as_completed

FFMPEG  = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffmpeg.exe"
FFPROBE = r"F:\视频下载器\ffmpeg-9.0.1-essentials_build\bin\ffprobe.exe"
NOWIN = 0x08000000
BELOW = 0x00004000     # BELOW_NORMAL_PRIORITY_CLASS：让前台程序优先
EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v',
        '.mpg', '.mpeg', '.ts', '.rmvb', '.rm', '.3gp', '.m2ts'}


def run(cmd, timeout=1800):
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout,
                              creationflags=NOWIN | BELOW)
    except subprocess.TimeoutExpired:
        return None


def hd(a, b):
    return bin(a ^ b).count('1')


# ---------- L0 字节级 ----------
def head_hash(path, n=1024 * 1024):
    try:
        with open(path, 'rb') as f:
            return hashlib.sha1(f.read(n)).hexdigest()
    except Exception:
        return ''


def full_hash(path):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(4 * 1024 * 1024), b''):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ''


# ---------- L1 元数据 ----------
def probe(path):
    r = run([FFPROBE, '-v', 'error', '-print_format', 'json',
             '-show_format', '-show_streams', path], 90)
    if r is None:
        return {'path': path, 'err': 'timeout'}
    try:
        j = json.loads(r.stdout.decode('utf-8', 'ignore') or '{}')
    except Exception as e:
        return {'path': path, 'err': 'json:%s' % str(e)[:40]}
    streams = j.get('streams', [])
    v = [s for s in streams if s.get('codec_type') == 'video']
    a = [s for s in streams if s.get('codec_type') == 'audio']
    try:
        dur = float(j.get('format', {}).get('duration') or 0)
    except Exception:
        dur = 0.0
    w = h = 0
    fps = 0.0
    if v:
        w = int(v[0].get('width') or 0)
        h = int(v[0].get('height') or 0)
        fr = v[0].get('avg_frame_rate') or '0/1'
        try:
            n, d = fr.split('/')
            fps = round(float(n) / float(d), 2) if float(d) else 0.0
        except Exception:
            fps = 0.0
    try:
        size = os.path.getsize(path)
    except Exception:
        size = 0
    return {'path': path, 'size': size, 'dur': round(dur, 2), 'w': w, 'h': h,
            'fps': fps, 'audio': len(a) > 0, 'vtrack': len(v), 'err': ''}


# ---------- L2 画面指纹 ----------
def frame_hashes(path, fps=1.0, W=9, H=8, threads=2, duration=0.0, segs=0, seg_len=60.0):
    """每秒 fps 帧 -> 9x8 灰度 -> 每行 8 个相邻比较 = 64bit dHash
    同时算一份左右镜像哈希，用于抓「镜像搬运」的同一个视频。

    segs>0 且视频够长时，只抽「片头/中段/片尾」若干窗口，每窗 seg_len 秒。
    长视频（影片/录像）用这个模式：解码量从整片降到几十秒，快 10~30 倍。
    两份视频长度相近时窗口起点几乎一致，序列仍可逐帧对齐。"""
    if segs and duration > seg_len * 1.5:
        if segs == 1:
            starts = [0.0]
        else:
            span = max(0.0, duration - seg_len)
            starts = [span * i / (segs - 1) for i in range(segs)]
        chunks = []
        for s in starts:
            cmd = [FFMPEG, '-v', 'error', '-threads', str(threads),
                   '-ss', '%.2f' % s, '-t', '%.1f' % seg_len, '-i', path,
                   '-vf', 'fps=%s,scale=%d:%d:flags=area,format=gray' % (fps, W, H),
                   '-f', 'rawvideo', '-pix_fmt', 'gray', '-']
            r = run(cmd, 600)
            if r and r.stdout:
                chunks.append(r.stdout)
        data = b''.join(chunks)
    else:
        cmd = [FFMPEG, '-v', 'error', '-threads', str(threads), '-i', path,
               '-vf', 'fps=%s,scale=%d:%d:flags=area,format=gray' % (fps, W, H),
               '-f', 'rawvideo', '-pix_fmt', 'gray', '-']
        r = run(cmd, 1800)
        data = r.stdout if (r and r.stdout) else b''
    if not data:
        return {'f': [], 'm': []}
    n = W * H
    fw, mr = [], []
    for off in range(0, len(data) - n + 1, n):
        fr = data[off:off + n]
        v = vm = 0
        for y in range(H):
            base = y * W
            for x in range(W - 1):
                a, b = fr[base + x], fr[base + x + 1]
                v = (v << 1) | (1 if a < b else 0)
                vm = (vm << 1) | (1 if b < a else 0)
        fw.append(v)
        mr.append(vm)
    return {'f': fw, 'm': mr}


def seq_similarity(A, B, thresh=20, window=150):
    """A/B 为 {'f':[...], 'm':[...]}。取 正向-正向 与 正向-镜像 的较大值。"""
    best = (0.0, 0)
    for ka, kb in (('f', 'f'), ('f', 'm')):
        r = _sim(A.get(ka, []), B.get(kb, []), thresh, window)
        if r > best:
            best = r
    return best


def _sim(a, b, thresh=20, window=150):
    if len(a) > len(b):
        a, b = b, a
    if not a or not b:
        return 0.0, 0
    cands = [k for k in range(0, min(len(b), len(a) + window))
             if hd(b[k], a[0]) <= 22]
    if not cands:
        cands = list(range(0, min(len(b), 200), 20))
    best = (0.0, 0)
    for k in cands[:40]:
        m = total = 0
        run_ = maxrun = 0
        for i, x in enumerate(a):
            j = k + i
            if j >= len(b):
                break
            total += 1
            if hd(x, b[j]) <= thresh:
                m += 1
                run_ += 1
                if run_ > maxrun:
                    maxrun = run_
            else:
                run_ = 0
        if total:
            cover = m / total
            if (cover, maxrun) > best:
                best = (cover, maxrun)
    return best


# ---------- 并查集 ----------
class DSU:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def collect(root, skip_dirs=()):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith('_')]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext in EXTS:
                files.append(os.path.join(dirpath, fn))
    return files


def mb(x):
    return round(x / 1024 / 1024, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', required=True)
    ap.add_argument('--stage', default='full', choices=['meta', 'full'])
    ap.add_argument('--cover', type=float, default=0.85)
    ap.add_argument('--runlen', type=int, default=15)
    ap.add_argument('--tol', type=float, default=2.0)
    ap.add_argument('--fps', type=float, default=1.0)
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--threads', type=int, default=2)
    ap.add_argument('--segs', type=int, default=0)
    ap.add_argument('--seg-len', type=float, default=60.0)
    ap.add_argument('--cache', default='')
    ap.add_argument('--out', default='')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--skip-exact', action='store_true')
    args = ap.parse_args()

    root = os.path.abspath(args.root)
    outdir = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      '数据', '去重_' + os.path.basename(root))
    os.makedirs(outdir, exist_ok=True)
    cachef = args.cache or os.path.join(outdir, '_meta.json')

    files = collect(root)
    print('[扫描] %s -> %d 个视频' % (root, len(files)), flush=True)
    if not files:
        return

    # ---- L1 元数据 ----
    meta = {}
    if os.path.exists(cachef):
        try:
            meta = json.load(open(cachef, 'r', encoding='utf-8'))
        except Exception:
            meta = {}
    todo = [f for f in files if f not in meta]
    print('[元数据] 已缓存 %d，待解析 %d' % (len(meta) - len(todo), len(todo)), flush=True)
    t0 = time.time()
    if todo:
        done = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(probe, p): p for p in todo}
            for fu in as_completed(futs):
                r = fu.result()
                meta[r['path']] = r
                done += 1
                if done % 100 == 0:
                    print('  %d/%d  %.0fs' % (done, len(todo), time.time() - t0), flush=True)
        json.dump(meta, open(cachef, 'w', encoding='utf-8'), ensure_ascii=False)
    ok = [m for m in meta.values() if not m.get('err') and m.get('dur', 0) > 0]
    bad = [m for m in meta.values() if m.get('err')]
    print('[元数据] 有效 %d，解析失败 %d，耗时 %.0fs' % (len(ok), len(bad), time.time() - t0), flush=True)

    # ---- 字节级完全重复（顺手）----
    by_size = {}
    for m in ok:
        by_size.setdefault(m['size'], []).append(m)
    exact = []
    if not args.skip_exact:
        for size, grp in by_size.items():
            if len(grp) < 2:
                continue
            by_head = {}
            for m in grp:
                by_head.setdefault(head_hash(m['path']), []).append(m)
            for hh, g2 in by_head.items():
                if len(g2) < 2:
                    continue
                by_full = {}
                for m in g2:
                    by_full.setdefault(full_hash(m['path']), []).append(m)
                for fh, g3 in by_full.items():
                    if len(g3) >= 2:
                        exact.append(g3)
    else:
        print('[L0] 已跳过字节级全哈希（--skip-exact），完全相同由 L2 画面指纹兜底', flush=True)

    # ---- 候选桶：时长相近（±tol）----
    ok.sort(key=lambda x: x['dur'])
    cands = []
    for i in range(len(ok)):
        for j in range(i + 1, len(ok)):
            if ok[j]['dur'] - ok[i]['dur'] > args.tol:
                break
            a, b = ok[i], ok[j]
            if a['path'] == b['path']:
                continue
            # 同分辨率+同时长 = 强候选；不同分辨率也可能是转码 -> 也留
            cands.append((a, b))
    print('[L1] 时长相近候选对 %d' % len(cands), flush=True)

    if args.stage == 'meta':
        with open(os.path.join(outdir, '候选对.txt'), 'w', encoding='utf-8') as f:
            for a, b in cands:
                f.write('%s\n  vs %s\n  dur %.1f/%.1f  %dx%d/%dx%d  %dMB/%dMB\n'
                        % (a['path'], b['path'], a['dur'], b['dur'],
                           a['w'], a['h'], b['w'], b['h'], mb(a['size']), mb(b['size'])))
        print('[meta] 候选清单 -> %s' % os.path.join(outdir, '候选对.txt'))
        return

    # ---- L2 画面指纹：所有视频都抽（抽帧是主成本，比对是纯 CPU）----
    need = set(p['path'] for p in ok)
    fp_cache_f = os.path.join(outdir, '_frames.json')
    fps_cache = {}
    if os.path.exists(fp_cache_f):
        try:
            fps_cache = json.load(open(fp_cache_f, 'r', encoding='utf-8'))
        except Exception:
            fps_cache = {}
    todo = [p for p in need if p not in fps_cache]
    print('[L2] 需要抽帧 %d 个（已缓存 %d）' % (len(todo), len(need) - len(todo)), flush=True)
    t1 = time.time()
    if todo:
        done = 0
        durs = {m['path']: m.get('dur', 0.0) for m in ok}
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(frame_hashes, p, args.fps, 9, 8, args.threads,
                              durs.get(p, 0.0), args.segs, args.seg_len): p for p in todo}
            for fu in as_completed(futs):
                p = futs[fu]
                try:
                    fps_cache[p] = fu.result()
                except Exception:
                    fps_cache[p] = {'f': [], 'm': []}
                done += 1
                if done % 20 == 0:
                    print('  %d/%d  %.0fs' % (done, len(todo), time.time() - t1), flush=True)
                if done % 100 == 0:
                    json.dump(fps_cache, open(fp_cache_f, 'w', encoding='utf-8'))
        json.dump(fps_cache, open(fp_cache_f, 'w', encoding='utf-8'))

    # ---- 判定 ----
    dsu = DSU()
    pairs = []
    for a, b in cands:
        fa, fb = fps_cache.get(a['path'], []), fps_cache.get(b['path'], [])
        if not fa or not fb:
            continue
        cover, maxrun = seq_similarity(fa, fb)
        shortest = min(len(fa), len(fb))
        c_th = 0.9 if shortest < 20 else args.cover
        r_th = max(3, min(args.runlen, int(shortest * 0.5)))
        if cover >= c_th and maxrun >= r_th:
            pairs.append({'a': a['path'], 'b': b['path'], 'cover': round(cover, 3),
                          'maxrun': maxrun, 'frames': shortest})
            dsu.union(a['path'], b['path'])

    groups = {}
    for p in dsu.p:
        groups.setdefault(dsu.find(p), []).append(p)
    groups = [sorted(v) for v in groups.values() if len(v) >= 2]

    # ---- 报告 ----
    rep = {'root': root, 'scanned': len(files), 'valid': len(ok), 'bad': len(bad),
           'candidate_pairs': len(cands), 'exact_groups': exact,
           'perceptual_pairs': pairs, 'groups': groups,
           'generated': time.strftime('%Y-%m-%d %H:%M:%S')}
    json.dump(rep, open(os.path.join(outdir, '重复报告.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)

    lines = ['# 视频去重报告', '',
             '目录: `%s`' % root,
             '扫描: %d 个视频 · 有效 %d · 解析失败 %d' % (len(files), len(ok), len(bad)),
             '字节级完全相同: %d 组' % len(exact),
             '画面指纹相同: %d 对 · 合并为 %d 组' % (len(pairs), len(groups)),
             '判据: 覆盖率 >= %.0f%% 且 连续命中 >= %d 帧（短片用 90%%）'
             % (args.cover * 100, args.runlen), '']
    if exact:
        lines.append('## 一、字节级完全相同（必删）')
        for i, g in enumerate(exact, 1):
            lines.append('### E%d  %d 个 · %s MB' % (i, len(g), mb(g[0]['size'])))
            for m in g:
                lines.append('- `%s`' % m['path'])
            lines.append('')
    if groups:
        lines.append('## 二、画面相同（转码/改名/改分辨率）')
        for i, g in enumerate(groups, 1):
            tot = sum(meta[p]['size'] for p in g if p in meta)
            lines.append('### P%d  %d 个 · 合计 %s MB' % (i, len(g), mb(tot)))
            for p in g:
                m = meta.get(p, {})
                lines.append('- `%s`  (%s×%s, %.1fs, %s MB)'
                             % (p, m.get('w'), m.get('h'), m.get('dur', 0), mb(m.get('size', 0))))
            lines.append('')
    open(os.path.join(outdir, '重复报告.md'), 'w', encoding='utf-8').write('\n'.join(lines))
    print('[完成] 组数 %d（字节级 %d + 画面 %d）' % (len(exact) + len(groups), len(exact), len(groups)))
    print('[报告] %s' % os.path.join(outdir, '重复报告.md'))

    if args.apply:
        # 每组保留体积最大（通常码率最高=画质最好），其余删除
        removed, freed = 0, 0
        for g in exact + groups:
            keep = max(g, key=lambda p: meta.get(p, {}).get('size', 0))
            for p in g:
                if p == keep:
                    continue
                sz = meta.get(p, {}).get('size', 0)
                try:
                    os.remove(p)
                    removed += 1
                    freed += sz
                    srt = os.path.splitext(p)[0] + '.srt'
                    if os.path.exists(srt):
                        os.remove(srt)
                except Exception as e:
                    print('  删除失败 %s: %s' % (p, e))
        print('[执行] 删除 %d 个，释放 %s MB' % (removed, mb(freed)))


if __name__ == '__main__':
    main()
