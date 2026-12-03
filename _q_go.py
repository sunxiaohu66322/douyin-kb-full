import re
s = open("抖音面板.html", encoding="utf-8").read()
# go() 函数与启动 IIFE
i = s.find("function go(")
print("=== go() ===")
print(s[i:i+700])
j = s.find("go4")
for kw in ["localStorage", "go(", "flTick", "dlTick"]:
    pass
k = s.rfind("addEventListener(\"DOMContentLoaded")
if k < 0:
    k = s.rfind("(function")
print("=== tail IIFE idx", k, "===")
print(s[k:k+900])
