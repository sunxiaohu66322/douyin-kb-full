import json, time, sys, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
import websocket

ver = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=8).read())
ws = websocket.create_connection(ver["webSocketDebuggerUrl"], timeout=10, suppress_origin=True)
_id = [0]; buf = []
def cmd(method, params=None, session=None, wait=6):
    _id[0] += 1; mid = _id[0]
    msg = {"id": mid, "method": method, "params": params or {}}
    if session: msg["sessionId"] = session
    ws.send(json.dumps(msg)); ws.settimeout(wait)
    t = time.time()
    while True:
        m = json.loads(ws.recv())
        if m.get("id") == mid:
            return m, time.time() - t
        buf.append(m)

r, _ = cmd("Target.getTargets")
targets = [t for t in r["result"]["targetInfos"] if t.get("type") == "page"]
print(f"共 {len(targets)} 个 page target，逐个 attach + Runtime.evaluate 测活性\n", flush=True)

bad = []
for i, t in enumerate(targets, 1):
    label = (t.get("title") or "")[:30]
    ra, dt = cmd("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True}, wait=5)
    if "error" in ra:
        print(f"[{i:2}] ATTACH_FAIL {dt:5.2f}s  {label}", flush=True)
        bad.append((t["targetId"], label, "attach失败")); continue
    sid = ra["result"]["sessionId"]
    re_, dt2 = cmd("Runtime.evaluate", {"expression": "1+1", "returnByValue": True}, session=sid, wait=5)
    if "error" in re_ or re_.get("result", {}).get("result", {}).get("value") != 2:
        print(f"[{i:2}] DEAD        {dt2:5.2f}s  {label}", flush=True)
        bad.append((t["targetId"], label, "evaluate无响应"))
    else:
        print(f"[{i:2}] ok          {dt2:5.2f}s  {label}", flush=True)
    try: cmd("Target.detachFromTarget", {"sessionId": sid}, wait=3)
    except Exception: pass

print(f"\n=== 结论：{len(bad)} 个异常 ===", flush=True)
for tid, label, why in bad:
    print(f"  {tid}  {why}  {label}", flush=True)
with open(r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\logs\_僵尸页.json", "w", encoding="utf-8") as f:
    json.dump([{"id": tid, "title": label, "why": why} for tid, label, why in bad], f, ensure_ascii=False, indent=2)
ws.close()
