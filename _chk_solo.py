import re, subprocess, tempfile, os
s = open("抖音面板.html", encoding="utf-8").read()
blocks = re.findall(r"<script[^>]*>(.*?)</script>", s, re.S)
print("script blocks:", len(blocks))
bad = 0
for i, b in enumerate(blocks):
    p = tempfile.mktemp(suffix=".js")
    open(p, "w", encoding="utf-8").write(b)
    r = subprocess.run(["node", "--check", p], capture_output=True)
    print("  block %d: rc=%d %s" % (i, r.returncode, r.stderr.decode("utf-8","replace")[:200]))
    bad += (r.returncode != 0)
    os.remove(p)
# 重复 id 扫描
ids = re.findall(r'id="([^"]+)"', s)
dup = sorted({i for i in ids if ids.count(i) > 1})
print("重复 id:", dup or "0 个")
for k in ['id="p-solo"', "soloTick", "soloStart", 'data-tab="solo"', "🎧 单独处理"]:
    print("  %-22s %s" % (k, k in s))
