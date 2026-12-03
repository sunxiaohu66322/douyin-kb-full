import re
s = open("抖音面板.html", encoding="utf-8").read()
i = s.find("<div class=\"tabs\"")
print("idx:", i)
print(s[i:i+1200])
print("=== pane divs ===")
for m in re.finditer(r"<div[^>]*id=\"p-[a-z]+\"[^>]*>", s):
    print(m.start(), m.group(0))
