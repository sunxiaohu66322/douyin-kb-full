# -*- coding: utf-8 -*-
"""批量补转写：针对「AI 电商商品图」主题的强候选，逐个走 下载+STT 流水线。
产物为 J:\抖音视频\<描述>.mp4/.srt，不写 knowledge_pipeline.db。
可反复跑：已有同名 srt 且非空则跳过。
"""
import subprocess, sys, os, io, time, json, datetime
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

PY = r'F:\pyenvs\douyin\Scripts\python.exe'
PIPE = r'D:\SimonApp\douyin-downloader\douyin_cli_pipeline.py'
VIDEO_DIR = r'J:\抖音视频'
LOG = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\数据\_补转写-电商图候选.log'

# (aweme_id, 预期标题关键词, 备注)
TARGETS = [
    ('7664277187322858767', '八个诀窍', 'AI做电商图的八个诀窍和六步工作流'),
    ('7679067389338116773', 'skill推荐', 'Ai skill推荐-跨境电商版第二期 电商主图制作'),
    ('7536662231661612307', 'AI主图', 'AI主图+修改标题热词+裂变'),
    ('7696819454244763826', '详情页skill', '亚马逊详情页skill 19张详情页'),
    ('7535754024604290330', '同质化', '抖店无货源 主图同质化 美图设计室'),
    ('7615548270119886245', '改字', '电商主图改字工具'),
    ('7584384506715442459', '九宫格', '九宫格出图法'),
    ('7583170321616801070', 'Nano', 'Nano Banana 提示词一致性'),
]


def log(msg):
    line = '[%s] %s' % (datetime.datetime.now().strftime('%H:%M:%S'), msg)
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def existing_srt_for(kw):
    """已有同主题非空 srt 则跳过（判据是磁盘，不看批次记录）。"""
    for name in os.listdir(VIDEO_DIR):
        if name.endswith('.srt') and kw in name:
            p = os.path.join(VIDEO_DIR, name)
            if os.path.getsize(p) >= 20:
                return p
    return None


log('=' * 60)
log('批量补转写开始，目标 %d 条' % len(TARGETS))
ok = skip = fail = 0
for aid, kw, note in TARGETS:
    hit = existing_srt_for(kw)
    if hit:
        log('SKIP  %s  %s  -> 已有 %s (%d B)' % (aid, note, os.path.basename(hit), os.path.getsize(hit)))
        skip += 1
        continue
    url = 'https://www.douyin.com/video/%s' % aid
    log('START %s  %s' % (aid, note))
    t0 = time.time()
    try:
        r = subprocess.run([PY, PIPE, url, '--json'], capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=420)
        out = (r.stdout or '') + (r.stderr or '')
        dt = time.time() - t0
        if '"error": null' in out and dt > 20:
            srt = existing_srt_for(kw)
            if srt:
                log('OK    %s  %.0fs  -> %s (%d B)' % (aid, dt, os.path.basename(srt), os.path.getsize(srt)))
                ok += 1
            else:
                log('WARN  %s  %.0fs  下载完成但未找到 srt（可能无音轨）' % (aid, dt))
                fail += 1
        else:
            log('FAIL  %s  %.0fs  rc=%d  tail=%s' % (aid, dt, r.returncode, out[-160:].replace('\n', ' ')))
            fail += 1
    except subprocess.TimeoutExpired:
        log('TIMEOUT %s  超过 420s' % aid)
        fail += 1
    except Exception as e:
        log('ERR   %s  %s: %s' % (aid, type(e).__name__, e))
        fail += 1

log('=' * 60)
log('完成：成功 %d / 跳过 %d / 失败 %d' % (ok, skip, fail))
