# -*- coding: utf-8 -*-
"""测预检：ego.available() + _preflight(['download']) 真返回。

用法：python _测预检.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

print("=" * 60)
print("一、ego_取播放.available()")
print("=" * 60)
try:
    import ego_取播放 as E
    print(json.dumps(E.available(), ensure_ascii=False, indent=1))
except Exception as ex:
    print("FAIL  import 失败：%s" % ex)

print()
print("=" * 60)
print("二、_preflight(['download'])  —— 模拟 exec_module")
print("=" * 60)
p = os.path.join(HERE, "抖音面板路由.py")
try:
    import types
    m = types.ModuleType("_pf_probe")
    m.__file__ = p
    with open(p, encoding="utf-8") as fh:
        code = compile(fh.read(), p, "exec")
    exec(code, m.__dict__)
    r = m._preflight(["download"])
    print(json.dumps(r, ensure_ascii=False, indent=1))
except Exception as ex:
    import traceback
    print("FAIL  %s" % ex)
    traceback.print_exc()

print()
print("=" * 60)
print("三、_preflight(['download', 'srt'])")
print("=" * 60)
try:
    r = m._preflight(["download", "srt"])
    print(json.dumps(r, ensure_ascii=False, indent=1))
except Exception as ex:
    print("FAIL  %s" % ex)
