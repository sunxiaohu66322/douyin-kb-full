# -*- coding: utf-8 -*-
"""全盘视频资产盘点：按目录聚合视频数量与体积，找出真正的视频库。

跳过系统目录、软件安装目录、依赖目录、缓存目录。
输出：Top 目录表（CSV + 控制台）
"""
import os, sys, json, time

EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.m4v',
        '.mpg', '.mpeg', '.ts', '.rmvb', '.rm', '.3gp', '.m2ts', '.vob', '.asf', '.f4v'}

SKIP_DIRS = {
    'windows', 'program files', 'program files (x86)', 'programdata',
    '$recycle.bin', 'system volume information', 'recovery', 'perflogs',
    'node_modules', '.git', '.cache', 'cache', 'temp', 'tmp', 'appdata',
    'windowsapps', 'msocache', 'config.msi', 'drivers', 'driverstore',
    '$windows.~bt', '$windows.~ws', 'boot', 'efi', 'intel', 'amd',
    'packages', 'pnpm-store', 'npm-cache', 'pip', 'site-packages',
    'lib', 'libs', 'bin', 'obj', 'build', 'dist', 'release',
}

# 已知包含大量视频但属于软件/游戏资源的路径片段（不排除，只标记）
MARK = ('steamapps', 'game', '游戏', 'cache', 'cache2', 'temp', 'tmp',
        'thumbnails', 'preview', '素材', 'resource')


def scan_root(root, depth_limit=3, min_bytes=1):
    """返回 {二级目录: [count, bytes]}"""
    agg = {}
    t0 = time.time()
    n_seen = 0
    stack = [(root, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            it = os.scandir(cur)
        except (PermissionError, OSError):
            continue
        with it:
            for e in it:
                n_seen += 1
                try:
                    if e.is_dir(follow_symlinks=False):
                        low = e.name.lower()
                        if low in SKIP_DIRS or low.startswith('$'):
                            continue
                        if depth < depth_limit:
                            stack.append((e.path, depth + 1))
                    elif e.is_file(follow_symlinks=False):
                        ext = os.path.splitext(e.name)[1].lower()
                        if ext in EXTS:
                            try:
                                sz = e.stat(follow_symlinks=False).st_size
                            except OSError:
                                sz = 0
                            if sz < min_bytes:
                                continue
                            rel = os.path.relpath(cur, root)
                            key = root if rel == '.' else os.path.join(root, rel.split(os.sep)[0])
                            a = agg.setdefault(key, [0, 0])
                            a[0] += 1
                            a[1] += sz
                except OSError:
                    continue
        if n_seen % 200000 == 0:
            print('  [%s] 已遍历 %d 项  %.0fs' % (root, n_seen, time.time() - t0), flush=True)
    return agg, n_seen, time.time() - t0


def main():
    roots = sys.argv[1:] or ['J:\\', 'G:\\', 'H:\\', 'I:\\', 'F:\\', 'D:\\', 'E:\\']
    allagg = {}
    for r in roots:
        if not os.path.isdir(r):
            continue
        print('[扫描] %s' % r, flush=True)
        agg, seen, cost = scan_root(r)
        print('[完成] %s 遍历 %d 项 · %.0fs · 命中目录 %d' % (r, seen, cost, len(agg)), flush=True)
        for k, v in agg.items():
            a = allagg.setdefault(k, [0, 0])
            a[0] += v[0]
            a[1] += v[1]

    rows = sorted(allagg.items(), key=lambda kv: -kv[1][1])
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), '数据', '视频盘点.csv')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8-sig') as f:
        f.write('目录,视频数,总GB,平均MB\n')
        for k, (c, b) in rows:
            f.write('%s,%d,%.2f,%.1f\n' % (k, c, b / 1024 ** 3, b / 1024 ** 2 / max(c, 1)))
    tot_c = sum(v[0] for v in allagg.values())
    tot_b = sum(v[1] for v in allagg.values())
    print('\n=== 合计 %d 个视频 · %.1f GB ===' % (tot_c, tot_b / 1024 ** 3))
    print('%-70s %8s %10s' % ('目录', '视频数', 'GB'))
    for k, (c, b) in rows[:40]:
        flag = ' [疑似软件/游戏资源]' if any(m in k.lower() for m in MARK) else ''
        print('%-70s %8d %10.2f%s' % (k[:70], c, b / 1024 ** 3, flag))
    print('\n清单 -> %s' % out)


if __name__ == '__main__':
    main()
