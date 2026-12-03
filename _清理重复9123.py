# -*- coding: utf-8 -*-
"""清理 J:\\抖音视频\\9123 内字节级重复的视频。

判定三层：size -> 首尾各1MB快哈希 -> 全文件 MD5
保留策略（打分最高者留）：
  +100 无 _2026xxxxxxxx_xxxxxxxx 派生后缀（原始名）
  +100 文件名不带 __dupN
  +40  有同名 srt
  +mtime 越早越高（最多 +30）
"""
import os, sys, re, json, time, hashlib, sqlite3, argparse

D = r'J:\抖音视频\9123'
DB = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\knowledge_pipeline.db'
RE_DERIVED = re.compile(r'_\d{14}_[0-9a-fA-F]{8}\.mp4$')
RE_DUP = re.compile(r'__dup\d+\.mp4$', re.I)
MB = 1 << 20


def qhash(p, sz):
    h = hashlib.md5()
    with open(p, 'rb') as f:
        h.update(f.read(MB))
        if sz > 2 * MB:
            f.seek(-MB, os.SEEK_END)
            h.update(f.read(MB))
    return h.hexdigest()


def fhash(p):
    h = hashlib.md5()
    with open(p, 'rb') as f:
        while True:
            b = f.read(4 * MB)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def score(p, srt_ok, mt):
    s = 0.0
    if not RE_DERIVED.search(p):
        s += 100
    if not RE_DUP.search(p):
        s += 100
    if srt_ok:
        s += 40
    # 越早越高，最多 30
    s += max(0, 30 - (mt - MT_MIN) / 86400.0) if MT_MIN else 0
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--out', default=os.path.join(os.path.dirname(__file__), '数据', '清理重复9123.json'))
    args = ap.parse_args()

    files = [f for f in os.listdir(D) if f.lower().endswith('.mp4')]
    info = {}
    for n in files:
        p = os.path.join(D, n)
        st = os.stat(p)
        info[n] = {'path': p, 'size': st.st_size, 'mtime': st.st_mtime,
                   'srt': os.path.exists(os.path.join(D, os.path.splitext(n)[0] + '.srt'))}

    global MT_MIN
    MT_MIN = min(v['mtime'] for v in info.values()) if info else 0

    by_size = {}
    for n, v in info.items():
        by_size.setdefault(v['size'], []).append(n)
    cand = {k: v for k, v in by_size.items() if len(v) > 1}

    groups = []
    quick_calls = full_calls = 0
    for sz, names in cand.items():
        q = {}
        for n in names:
            qh = qhash(info[n]['path'], sz)
            quick_calls += 1
            q.setdefault(qh, []).append(n)
        for qh, ns in q.items():
            if len(ns) < 2:
                continue
            # 全量确认
            m = {}
            for n in ns:
                mh = fhash(info[n]['path'])
                full_calls += 1
                m.setdefault(mh, []).append(n)
            for mh, ms in m.items():
                if len(ms) < 2:
                    continue
                ms.sort(key=lambda n: (-score(n, info[n]['srt'], info[n]['mtime']), n))
                keeper = ms[0]
                groups.append({'size': sz, 'md5': mh, 'keeper': keeper, 'drop': ms[1:]})

    drop_files, drop_srt_rename = [], []
    for g in groups:
        kn = g['keeper']
        kstem = os.path.splitext(kn)[0]
        for d in g['drop']:
            dstem = os.path.splitext(d)[0]
            dsrt = dstem + '.srt'
            action = 'del_mp4'
            if os.path.exists(dsrt):
                if info[kn]['srt']:
                    action = 'del_mp4+srt'
                else:
                    action = 'del_mp4_keep_srt_as_keeper'
                    drop_srt_rename.append((dsrt, kstem + '.srt'))
                    info[kn]['srt'] = True
            g.setdefault('actions', []).append((d, action))

    drop_paths = [os.path.join(D, d) for g in groups for d in g['drop']]
    freed = sum(os.path.getsize(p) for p in drop_paths if os.path.exists(p))
    srt_freed = 0
    for g in groups:
        for d, act in g.get('actions', []):
            if act == 'del_mp4+srt':
                sp = os.path.join(D, os.path.splitext(d)[0] + '.srt')
                if os.path.exists(sp):
                    srt_freed += os.path.getsize(sp)

    print(f"mp4 总数        {len(files)}")
    print(f"总字节          {sum(v['size'] for v in info.values())/1024**3:.2f} GB")
    print(f"同大小组        {len(cand)}   涉及文件 {sum(len(v) for v in cand.values())}")
    print(f"快哈希调用      {quick_calls}   全量MD5调用 {full_calls}")
    print(f"确认重复组      {len(groups)}")
    print(f"可删文件        {len(drop_paths)}")
    print(f"可释放          {freed/1024**3:.2f} GB (视频) + {srt_freed/1024/1024:.1f} MB (字幕)")
    print(f"srt 需改归属    {len(drop_srt_rename)}")

    # 台账引用
    refs = {}
    con = sqlite3.connect(DB) if os.path.exists(DB) else None
    cur = con.cursor() if con else None
    if cur:
        for vp, aid in cur.execute("SELECT video_path, aweme_id FROM videos WHERE video_path IS NOT NULL AND video_path<>''"):
            refs.setdefault(os.path.basename(vp), []).append((aid, vp))
    hit = [d for d in drop_paths if os.path.basename(d) in refs]
    print(f"台账引用命中可删文件 {len(hit)} 条")
    for h_ in hit[:10]:
        print("   ", os.path.basename(h_)[:70], '-> aweme', [i for i, _ in refs[os.path.basename(h_)]])
    # keeper 若已被其它行引用
    keeper_dup_rows = []
    for g in groups:
        kb = g['keeper']
        ids = {a for a, _ in refs.get(kb, [])}
        for d in g['drop']:
            for a, _ in refs.get(d, []):
                if a in ids:
                    keeper_dup_rows.append((a, d))
    print(f"keeper 已存在同一 aweme 记录的情况 {len(keeper_dup_rows)}")

    result = {'dir': D, 'total': len(files), 'groups': groups,
              'drop': [os.path.basename(p) for p in drop_paths],
              'srt_rename': drop_srt_rename,
              'refs': {k: v for k, v in refs.items() if k in {os.path.basename(p) for p in drop_paths}}}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(f"清单已写 {args.out}")

    if not args.apply:
        print("\n[dry-run] 未删除任何文件")
        return

    # 执行
    import shutil
    bakdir = os.path.join(os.path.dirname(args.out), '_backup-清理重复-%s' % time.strftime('%Y%m%d-%H%M%S'))
    os.makedirs(bakdir, exist_ok=True)
    db_bak = os.path.join(bakdir, 'knowledge_pipeline.db')
    shutil.copy2(DB, db_bak)
    print(f"台账已备份 {db_bak}")

    for sp, dp in drop_srt_rename:
        if os.path.exists(sp) and not os.path.exists(dp):
            os.replace(sp, dp)
    ok = bad = 0
    removed = []
    for p in drop_paths:
        try:
            os.remove(p); ok += 1; removed.append(p)
        except Exception as e:
            bad += 1
            print("删除失败", p, e)
    for g in groups:
        for d, act in g.get('actions', []):
            if act == 'del_mp4+srt':
                sp = os.path.join(D, os.path.splitext(d)[0] + '.srt')
                if os.path.exists(sp):
                    try:
                        os.remove(sp)
                    except Exception as e:
                        print("字幕删除失败", sp, e)
    print(f"\n[APPLY] 删除成功 {ok} 失败 {bad}")

    # 台账改指向 keeper
    keeper_of = {}
    for g in groups:
        for d in g['drop']:
            keeper_of[os.path.basename(d)] = g['keeper']
    upd = 0
    if con:
        for p in removed:
            b = os.path.basename(p)
            k = keeper_of.get(b)
            if not k:
                continue
            newp = os.path.join(D, k)
            for aid, _old in refs.get(b, []):
                cur.execute("UPDATE videos SET video_path=?, updated_at=datetime('now','localtime') WHERE aweme_id=? AND video_path=?",
                            (newp, aid, _old))
                upd += cur.rowcount
        # 字幕路径失效检查
        cur.execute("SELECT count(*) FROM videos WHERE subtitle_path IS NOT NULL AND subtitle_path<>'' AND video_path LIKE '%9123%'")
        before = cur.fetchone()[0]
        con.commit()
    print(f"台账 video_path 改指 keeper {upd} 行")
    if con:
        con.close()

    left = [f for f in os.listdir(D) if f.lower().endswith('.mp4')]
    print(f"剩余 mp4 {len(left)}  剩余 srt {len([f for f in os.listdir(D) if f.lower().endswith('.srt')])}")
    tot = sum(os.path.getsize(os.path.join(D, f)) for f in left)
    print(f"剩余占用 {tot/1024**3:.2f} GB")


if __name__ == '__main__':
    main()
