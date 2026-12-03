# -*- coding: utf-8 -*-
"""预校验：语法 + 真加载 + 关键函数可调（不只看 ast.parse）"""
import importlib.util, sys, traceback

P = r'G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\抖音面板路由.py'

# 1. 语法
src = open(P, encoding='utf-8').read()
try:
    compile(src, P, 'exec')
    print('[1] 语法 compile  OK')
except SyntaxError as e:
    print('[1] 语法 FAIL:', e)
    sys.exit(1)

# 2. 真加载（ast.parse 查不出 global 位置这类编译期错误）
spec = importlib.util.spec_from_file_location('dy_panel_test', P)
m = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(m)
    print('[2] 真加载 exec_module  OK')
except Exception:
    print('[2] 真加载 FAIL:')
    traceback.print_exc()
    sys.exit(1)

# 3. 关键函数真调
try:
    st = m._login_state()
    print('[3] _login_state()  OK ->', {k: st.get(k) for k in
          ('has_cookie', 'count', 'expire', 'days_left', 'source')})
except Exception:
    print('[3] _login_state FAIL:')
    traceback.print_exc()
    sys.exit(1)

try:
    e, ts = m._cookie_expiry()
    print('[4] _cookie_expiry()  OK ->', e, ts)
except Exception:
    print('[4] _cookie_expiry FAIL:')
    traceback.print_exc()
    sys.exit(1)

# 4. 路由真调（GET 只测不联网的）
try:
    r = m.routes_get('/api/douyin/login/state', '')
    print('[5] GET /api/douyin/login/state  ->', r[0], r[1].decode('utf-8')[:120])
except Exception:
    print('[5] 路由 FAIL:')
    traceback.print_exc()
    sys.exit(1)

print()
print('全部通过')
