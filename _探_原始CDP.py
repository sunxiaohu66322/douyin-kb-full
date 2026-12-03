import json, time, sys
sys.stdout.reconfigure(encoding="utf-8")
import urllib.request
try:
    import websocket  # websocket-client
except ImportError:
    print("没有 websocket-client，退出"); sys.exit(2)

ver = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=8).read())
ws_url = ver["webSocketDebuggerUrl"]
print(f"ws url = {ws_url}", flush=True)

t0 = time.time()
try:
    ws = websocket.create_connection(ws_url, timeout=10, suppress_origin=True)
    print(f"ws 连接成功 {time.time()-t0:.2f}s", flush=True)
except Exception as e:
    print(f"ws 连接失败: {type(e).__name__}: {e}", flush=True); sys.exit(1)

def call(method, params=None, mid=1, wait=10):
    t = time.time()
    ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
    ws.settimeout(wait)
    try:
        while True:
            raw = ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == mid:
                return msg, time.time()-t
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}"}, time.time()-t

for method in ["Browser.getVersion", "Target.getTargets"]:
    msg, dt = call(method, mid=hash(method) % 10000)
    if "_error" in msg:
        print(f"  {method}: 失败 {dt:.2f}s -> {msg['_error']}", flush=True)
    else:
        r = msg.get("result", {})
        if method == "Target.getTargets":
            infos = r.get("targetInfos", [])
            print(f"  {method}: OK {dt:.2f}s  targets={len(infos)}", flush=True)
            from collections import Counter
            print("   类型分布:", dict(Counter(i.get('type') for i in infos)), flush=True)
        else:
            print(f"  {method}: OK {dt:.2f}s -> {r.get('product')} {r.get('protocolVersion')}", flush=True)

# 试 attach 到一个 page，看是否也卡
msg, dt = call("Target.attachToTarget", {"targetId": "", "flatten": True}, mid=99, wait=5)
print(f"  Target.attachToTarget(空id，预期报错): {dt:.2f}s -> {json.dumps(msg.get('error', msg), ensure_ascii=False)[:150]}", flush=True)

ws.close()
print(f"总计 {time.time()-t0:.2f}s", flush=True)
