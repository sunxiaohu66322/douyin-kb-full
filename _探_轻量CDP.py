import json, time, sys, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
import websocket

VID = sys.argv[1] if len(sys.argv) > 1 else "7693574142063274083"
ver = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=8).read())
ws = websocket.create_connection(ver["webSocketDebuggerUrl"], timeout=15, suppress_origin=True)
_id = [0]
def cmd(method, params=None, session=None, wait=20):
    _id[0] += 1
    mid = _id[0]
    msg = {"id": mid, "method": method, "params": params or {}}
    if session: msg["sessionId"] = session
    ws.send(json.dumps(msg))
    ws.settimeout(wait)
    t = time.time()
    while True:
        m = json.loads(ws.recv())
        if m.get("id") == mid:
            return m, time.time() - t

t0 = time.time()
print(f"[1] ws 已连 {time.time()-t0:.2f}s", flush=True)

# 新建一个页（不动任何现有标签）
url = f"https://www.douyin.com/video/{VID}"
r, dt = cmd("Target.createTarget", {"url": url})
if "error" in r:
    print(f"createTarget 失败: {r['error']}", flush=True); sys.exit(1)
tid = r["result"]["targetId"]
print(f"[2] createTarget OK {dt:.2f}s  id={tid}", flush=True)

r, dt = cmd("Target.attachToTarget", {"targetId": tid, "flatten": True})
sid = r["result"]["sessionId"]
print(f"[3] attachToTarget OK {dt:.2f}s  session={sid[:12]}...", flush=True)

for m in ("Page.enable", "Runtime.enable"):
    r, dt = cmd(m, session=sid)
    print(f"[4] {m} {'OK' if 'error' not in r else 'ERR'} {dt:.2f}s", flush=True)

# 等视频元素出现并取 src
deadline = time.time() + 25
found = None
while time.time() < deadline:
    expr = "(()=>{const v=document.querySelector('video');if(!v)return null;return {src:(v.src||'').slice(0,120),cur:v.currentTime,dur:v.duration,srcs:(v.querySelectorAll('source').length)}})()"
    r, dt = cmd("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": False}, session=sid, wait=10)
    val = r.get("result", {}).get("result", {}).get("value")
    if val and val.get("src"):
        found = val
        break
    time.sleep(1.2)

if found:
    print(f"[5] 取到 video: {json.dumps(found, ensure_ascii=False)}", flush=True)
else:
    r, dt = cmd("Runtime.evaluate", {"expression": "document.title+'|'+location.href", "returnByValue": True}, session=sid)
    print(f"[5] 未取到 video，页面状态: {r.get('result',{}).get('result',{}).get('value')}", flush=True)

# 关掉这个探针页
r, dt = cmd("Target.closeTarget", {"targetId": tid})
print(f"[6] closeTarget {'OK' if 'error' not in r else 'ERR'} {dt:.2f}s", flush=True)
ws.close()
print(f"总计 {time.time()-t0:.2f}s", flush=True)
