import re
s = open("抖音面板.html", encoding="utf-8").read()
i = s.find("tabs")
print("tabs idx:", i)
print(s[i-200:i+1400])
