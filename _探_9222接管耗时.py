import sys, time, json
sys.stdout.reconfigure(encoding="utf-8")
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:9222"
t0 = time.time()
try:
    with sync_playwright() as p:
        print(f"[{time.strftime('%H:%M:%S')}] playwright 启动 {time.time()-t0:.2f}s", flush=True)
        t1 = time.time()
        b = p.chromium.connect_over_cdp(URL, timeout=60000)
        dt = time.time() - t1
        print(f"[{time.strftime('%H:%M:%S')}] connect_over_cdp 成功，耗时 {dt:.2f}s", flush=True)
        ctxs = b.contexts
        print(f"contexts = {len(ctxs)}", flush=True)
        for i, c in enumerate(ctxs):
            pages = c.pages
            print(f"  ctx[{i}] pages = {len(pages)}", flush=True)
            for j, pg in enumerate(pages[:5]):
                try:
                    print(f"    [{j}] {pg.url[:80]}", flush=True)
                except Exception as e:
                    print(f"    [{j}] url 读取失败: {e}", flush=True)
        # 关键：试着开一个新页（下载器就是这么干的）
        t2 = time.time()
        try:
            np = ctxs[0].new_page()
            print(f"[{time.strftime('%H:%M:%S')}] new_page 成功 {time.time()-t2:.2f}s  url={np.url}", flush=True)
            np.close()
            print("新页已关闭", flush=True)
        except Exception as e:
            print(f"new_page 失败 {time.time()-t2:.2f}s: {type(e).__name__}: {e}", flush=True)
        print(f"总计 {time.time()-t0:.2f}s", flush=True)
        # 不调 b.close()：接管态只断开，不关浏览器
except Exception as e:
    print(f"整体失败 {time.time()-t0:.2f}s: {type(e).__name__}: {e}", flush=True)
