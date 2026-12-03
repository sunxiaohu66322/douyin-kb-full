import json, time, sys, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
import websocket
from websocket import WebSocketTimeoutException

VER = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=8).read())
WS = VER["webSocketDebuggerUrl"]

def once(method, params=None, session=None, wait=6):
    """独立连接执行一条命令，异常不抛出"""
    _id = 1
    msg = {"id": _id, "method": method, "params": params or {}}
    if session: msg["sessionId"] = session
    t = time.time()
    try:
        ws = websocket.create_connection(WS, timeout=wait, suppress_origin=True)
    except Exception as e:
        return {"_err": f"connect: {e}"}, time.time()-t, None
    try:
        ws.send(json.dumps(msg))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == _id:
                return m, time.time()-t, ws
    except WebSocketTimeoutException:
        return {"_err": "timeout"}, time.time()-t, ws
    except Exception as e:
        return {"_err": f"{type(e).__name__}: {e}"}, time.time()-t, ws

# 拿 target 列表
ws0 = websocket.create_connection(WS, timeout=8, suppress_origin=True)
ws0.send(json.dumps({"id":1,"method":"Target.getTargets"}))
while True:
    m0 = json.loads(ws0.recv())
    if m0.get("id") == 1: break
ws0.close()
targets = [t for t in m0["result"]["targetInfos"] if t.get("type") == "page"]
print(f"共 {len(targets)} 个 page，逐个测（每页独立 ws，超时 6 秒）\n", flush=True)

good, bad = [], []
for i, t in enumerate(targets, 1):
    tid = t["targetId"]; label = (t.get("title") or "")[:32]; url = (t.get("url") or "")[:46]
    ra, dt1, wsa = once("Target.attachToTarget", {"targetId": tid, "flatten": True}, wait=6)
    if "_err" in ra or "error" in ra:
        print(f"[{i:2}] ATTACH_FAIL {dt1:5.2f}s  {label}", flush=True)
        bad.append({"id": tid, "title": label, "url": url, "why": "attach失败"}); 
        if wsa: wsa.close()
        continue
    sid = ra["result"]["sessionId"]
    re_, dt2, wsb = once("Runtime.evaluate", {"expression": "1+1", "returnByValue": True}, session=sid, wait=6)
    ok = ("_err" not in re_) and re_.get("result", {}).get("result", {}).get("value") == 2
    if ok:
        print(f"[{i:2}] ok           {dt2:5.2f}s  {label}", flush=True)
        good.append(tid)
    else:
        why = re_.get("_err") or json.dumps(re_.get("error", {}), ensure_ascii=False)[:60]
        print(f"[{i:2}] DEAD         {dt2:5.2f}s  {label}  <- {why}", flush=True)
        bad.append({"id": tid, "title": label, "url": url, "why": why})
    if wsa: wsa.close()
    if wsb: wsb.close()

print(f"\n=== 健康 {len(good)} / 僵尸 {len(bad)} ===", flush=True)
for b in bad:
    print(f"  僵尸: {b['id']}  {b['why']}  | {b['title']}  | {b['url']}", flush=True)
out = r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\logs\_僵尸页.json"
json.dump(bad, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"\n已写入 {out}", flush=True)
