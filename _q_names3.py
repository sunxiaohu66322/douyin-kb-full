import re
s = open("抖音面板路由.py", encoding="utf-8").read()
lines = s.splitlines()
for pat in [r"CREATE_NO_WINDOW", r"creationflags=", r"def _vlm_state", r"HERE =", r"def _read_ini_path", r"def _ledger_mod"]:
    hits = [(i+1, lines[i].strip()[:100]) for i in range(len(lines)) if re.search(pat, lines[i])]
    print("== %s ==" % pat)
    for h in hits[:5]:
        print("   ", h)
