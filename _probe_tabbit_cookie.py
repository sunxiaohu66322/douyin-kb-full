# -*- coding: utf-8 -*-
"""读 Tabbit 的 cookie 库，看抖音/豆包登录态还在不在（只读，不修改）。

Chromium 的 Cookie 是加密的（DPAPI），但**域名与到期时间不加密** ——
先只看到期时间就能判断登录态是否还活着，不需要解密。
"""
import os, shutil, sqlite3, tempfile, time
from datetime import datetime

SRC = r"D:\Users\Administrator\AppData\Local\Tabbit\User Data\Default\Network\Cookies"
if not os.path.exists(SRC):
    print("找不到 cookie 库:", SRC)
    raise SystemExit(1)

# 浏览器在跑 → 库被锁，先拷一份出来读
tmp = os.path.join(tempfile.gettempdir(), "_tabbit_cookies_probe.db")
try:
    shutil.copy2(SRC, tmp)
except Exception as e:
    print("拷贝失败（浏览器在跑会锁库）:", e)
    raise SystemExit(1)

c = sqlite3.connect(tmp)
c.row_factory = sqlite3.Row

print("=" * 62)
print("Tabbit 里的登录态（只看到期时间，不解密）")
print("=" * 62)

for domain in ("douyin.com", "doubao.com"):
    print("\n### %s" % domain)
    rows = c.execute(
        "SELECT host_key,name,expires_utc,is_httponly,is_secure "
        "FROM cookies WHERE host_key LIKE ? ORDER BY name", ("%" + domain,)).fetchall()
    if not rows:
        print("   （没有 cookie → 没登录过）")
        continue
    now_win = time.time() + 11644473600          # unix → Windows FILETIME 秒
    alive = expired = session = 0
    key_ones = []
    for r in rows:
        exp = r["expires_utc"]
        if exp and exp > 0:
            exp_s = exp / 1e6
            if exp_s > now_win:
                alive += 1
            else:
                expired += 1
            when = datetime.fromtimestamp(exp_s - 11644473600).strftime("%Y-%m-%d %H:%M")
        else:
            session += 1
            when = "会话级"
        if r["name"] in ("sessionid", "sid_guard", "sid_tt", "sessionid_ss",
                         "passport_assist_user", "uid_tt"):
            key_ones.append((r["name"], when, exp_s > now_win if exp and exp > 0 else None))
    print("   共 %d 条 ｜ 未过期 %d ｜ 已过期 %d ｜ 会话级 %d" % (
        len(rows), alive, expired, session))
    print("   关键登录 cookie:")
    for n, w, ok in key_ones:
        flag = "✅" if ok else ("❌ 已过期" if ok is False else "○")
        print("     %s %-22s 到期 %s" % (flag, n, w))

print("\n" + "=" * 62)
print("其他域（前 12 个，看这台浏览器都登了啥）")
print("=" * 62)
rows = c.execute("SELECT host_key,COUNT(*) n FROM cookies GROUP BY 1 "
                 "ORDER BY 2 DESC LIMIT 12").fetchall()
for r in rows:
    print("   %-42s %d 条" % (r["host_key"], r["n"]))

c.close()
try:
    os.remove(tmp)
except Exception:
    pass
