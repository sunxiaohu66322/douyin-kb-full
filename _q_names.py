import re
s = open("抖音面板路由.py", encoding="utf-8").read()
for name in ["NO_WINDOW_FLAG", "def now_str", "PYENV =", "DOUYIN_DIR =", "def _run_bg", "def _j(", "def _vlm_proc_count", "^import subprocess", "^import sys", "^from datetime"]:
    for m in re.finditer(name, s, re.M):
        ln = s[:m.start()].count("\n") + 1
        print("%-24s %s | %s" % (name, ln, s.splitlines()[ln-1].strip()[:100]))
