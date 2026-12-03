import re
s = open("抖音面板路由.py", encoding="utf-8").read()
lines = s.splitlines()
for pat in [r"NO_WINDOW_FLAG\s*=", r"def now_str", r"def _j\b", r"def _vlm_proc_count", r"^import subprocess", r"^import sys", r"from datetime import"]:
    hits = [(i+1, lines[i].strip()[:90]) for i in range(len(lines)) if re.search(pat, lines[i])]
    print("%-26s %s" % (pat, hits[:3] if hits else "**缺失**"))
