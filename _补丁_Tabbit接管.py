# -*- coding: utf-8 -*-
"""补丁 2：抖音取数一律走 Tabbit（9222），不再另开一个没登录态的浏览器。

主人指令（2026-10-09）：用 Tabbit 浏览器打开抖音，这样就不用考虑登录的问题。

背景（实测）：
  douyin_cli_pipeline.fetch 详情失败时的兜底是 douyin_pw_api.fetch_aweme_detail，
  而 douyin_pw_api.ensure_browser() 用的是自带 chrome-profile
  （D:\SimonApp\douyin-downloader\chrome-profile）—— 那里面没有主人的登录态，
  所以报「API+浏览器均失败，可能需要重新登录」。
  修法：优先 connect_over_cdp 接管 Tabbit（默认 9222），接管失败才退回自带 profile。
"""
import os
import re
import json
import shutil
import py_compile
from datetime import datetime

TS = datetime.now().strftime("%Y%m%d-%H%M%S")
DL = r"D:\SimonApp\douyin-downloader"
DRV = (r"G:\Users\Administrator\Documents\deepseek-harness"
       r"\default-workspace\重建车间\抖音挂机下载.py")

PW_OLD = '''    _pw = sync_playwright().start()
    CHROME_PROFILE.mkdir(exist_ok=True)
    try:
        _context = _pw.chromium.launch_persistent_context('''

PW_NEW = '''    _pw = sync_playwright().start()
    CHROME_PROFILE.mkdir(exist_ok=True)

    # 2026-10-09：优先接管主人日常在用的 Tabbit（复用其登录态）。
    # 默认 9222（Tabbit 的 --remote-debugging-port），可用 DOUYIN_CDP_PORT 覆盖；
    # 置 0 或 off 可关掉这条、退回自带 profile（老行为）。
    import os as _os
    _cdp = (_os.environ.get("DOUYIN_CDP_PORT") or "9222").strip()
    if _cdp and _cdp.lower() not in ("0", "off", "none"):
        _url = "http://127.0.0.1:%s" % _cdp
        try:
            _br = _pw.chromium.connect_over_cdp(_url)
            _context = (_br.contexts[0] if _br.contexts else _br.new_context())
            _page = _context.pages[0] if _context.pages else _context.new_page()
            _log(f"已接管现有浏览器 {_url}（复用主人的登录态）")
            return _page
        except Exception as _e:
            _log(f"接管 {_url} 失败，退回自带 profile: {_e}")

    try:
        _context = _pw.chromium.launch_persistent_context('''

DRV_ANCHOR = "sys.path.insert(0, DL_DIR)\n"
DRV_ADD = '''# 2026-10-09 主人指令：抖音一律走 Tabbit（9222），复用它的登录态。
# Tabbit 由主人自己启动（带 --remote-debugging-port=9222），我们只接管、不另开浏览器。
os.environ.setdefault("DOUYIN_CDP_PORT", "9222")

sys.path.insert(0, DL_DIR)
'''

PATCHES = [
    (os.path.join(DL, "douyin_pw_api.py"), "exact", PW_OLD, PW_NEW),
    (os.path.join(DL, "pipeline_wrapper.py"), "regex",
     r"^(\s*)delete_video = not args\.keep_video\s*$",
     r"\1delete_video = False  # 2026-10-09 起一律不删（只在视频理解完成后才允许）"),
    (DRV, "exact", DRV_ANCHOR, DRV_ADD),
]

report = []
touched = {}
for path, mode, old, new in PATCHES:
    name = os.path.basename(path)
    if not os.path.exists(path):
        report.append(f"SKIP  {name}: 不存在")
        continue
    src = open(path, "r", encoding="utf-8").read()
    if src.count(new.split("\n")[0]) and mode == "exact" and new.startswith("    _pw"):
        pass
    if mode == "exact":
        n = src.count(old)
        if n != 1 and old not in (DRV_ANCHOR,):
            report.append(f"SKIP  {name}: 原文出现 {n} 次")
            continue
    ms = list(re.finditer(old, src, flags=re.M)) if mode == "regex" else None
    if mode == "regex":
        if len(ms) != 1:
            report.append(f"SKIP  {name}: 正则命中 {len(ms)} 处")
            continue
        out = src[:ms[0].start()] + ms[0].expand(new) + src[ms[0].end():]
    else:
        if old == DRV_ANCHOR:
            m = re.search(r"^sys\.path\.insert\(0, DL_DIR\)\n", src, flags=re.M)
            if not m:
                report.append(f"SKIP  {name}: 找不到锚点")
                continue
            out = src[:m.start()] + DRV_ADD + src[m.end():]
        else:
            out = src.replace(old, new, 1)

    if path not in touched:
        d = os.path.join(os.path.dirname(path), f"_backup-Tabbit接管-{TS}")
        os.makedirs(d, exist_ok=True)
        shutil.copy2(path, os.path.join(d, os.path.basename(path)))
        touched[path] = os.path.join(d, os.path.basename(path))
    open(path, "w", encoding="utf-8", newline="").write(out)
    report.append(f"OK    {name}: 已改")

report.append("---- py_compile ----")
for p in touched:
    try:
        py_compile.compile(p, doraise=True)
        report.append(f"OK    {os.path.basename(p)}: 语法通过")
    except Exception as e:
        report.append(f"FAIL  {os.path.basename(p)}: {e}")

report.append("---- 界面确认 ----")
for p in touched:
    for i, line in enumerate(open(p, "r", encoding="utf-8").read().splitlines(), 1):
        if "9222" in line or "delete_video = False" in line or "connect_over_cdp" in line:
            report.append(f"  {os.path.basename(p)}:{i}: {line.strip()[:100]}")

print("\n".join(report))
