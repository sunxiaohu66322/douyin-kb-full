# -*- coding: utf-8 -*-
"""诊断豆包登录态：一次连上、连续查三次，并截图看真实页面。"""
import sys, os, time
sys.path.insert(0, r"D:\SimonApp\douyin-downloader")
os.chdir(r"D:\SimonApp\douyin-downloader")
from doubao_lite_v3 import DoubaoLiteV3

c = DoubaoLiteV3()
try:
    c.connect()
    print("=== 连上，连续检测 3 次（每次间隔 3 秒，观察是否稳定）===")
    for i in range(3):
        r = c.check_login()
        print("  第 %d 次: %s" % (i + 1, r))
        # 顺带把页面关键信息抓出来
        try:
            info = c.page.evaluate("""() => ({
                url: location.href,
                title: document.title,
                has_textarea: !!document.querySelector('textarea'),
                ph: (document.querySelector('textarea')||{}).placeholder || '',
                login_btns: Array.from(document.querySelectorAll('button'))
                    .map(b=>b.innerText||'').filter(t=>t.includes('登录')||t.includes('登陆')),
                body_head: (document.body.innerText||'').slice(0,220)
            })""")
            print("     url=%s" % info.get("url"))
            print("     title=%s" % info.get("title"))
            print("     textarea=%s ph=%r" % (info.get("has_textarea"), info.get("ph")))
            print("     登录按钮=%s" % info.get("login_btns"))
            print("     页面开头=%r" % (info.get("body_head", "")[:150]))
        except Exception as e:
            print("     抓取失败:", e)
        time.sleep(3)

    print("\n=== 截图 ===")
    shot = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\_豆包当前页.png"
    c.page.screenshot(path=shot, full_page=False)
    print("  已存:", shot)
finally:
    try:
        c.close()
    except Exception:
        pass
