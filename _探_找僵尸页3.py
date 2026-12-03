import json, time, sys, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
import websocket
from websocket import WebSocketTimeoutException

VER = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=8).read())
WS = VER["webSocketDebuggerUrl"]

def get_targets():
    ws = websocket.create_connection(WS, timeout=8, suppress_origin=True)
    ws.send(json.dumps({"id":1,"method":"Target.getTargets"}))
    while True:
        m = json.loads(ws.recv())
        if m.get("id") == 1: break
    ws.close()
    return [t for t in m["result"]["targetInfos"] if t.get("type") == "page"]

def test_one(tid, wait=6):
    """单连接内：attach -> evaluate -> detach"""
    t0 = time.time()
    try:
        ws = websocket.create_connection(WS, timeout=wait, suppress_origin=True)
    except Exception as e:
        return False, time.time()-t0, f"connect:{e}"
    try:
        ws.send(json.dumps({"id":1,"method":"Target.attachToTarget","params":{"targetId":tid,"flatten":True}}))
        sid = None
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 1:
                if "error" in m: return False, time.time()-t0, f"attach:{m['error'].get('message','?')}"
                sid = m["result"]["sessionId"]; break
        ws.send(json.dumps({"id":2,"method":"Runtime.evaluate","params":{"expression":"1+1","returnByValue":True},"sessionId":sid}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 2:
                v = m.get("result",{}).get("result",{}).get("value")
                return (v == 2), time.time()-t0, ("ok" if v==2 else f"value={v}")
        return False, time.time()-t0, "no answer"
    except WebSocketTimeoutException:
        return False, time.time()-t0, f"TIMEOUT>{wait}s"
    except Exception as e:
        return False, time.time()-t0, f"{type(e).__name__}:{e}"
    finally:
        try: ws.close()
        except Exception: pass

targets = get_targets()
print(f"共 {len(targets)} 个 page\n", flush=True)
good, bad = [], []
for i, t in enumerate(targets, 1):
    tid = t["targetId"]; label=(t.get("title") or "")[:30]; url=(t.get("url") or "")[:44]
    ok, dt, why = test_one(tid)
    flag = "ok  " if ok else "DEAD"
    print(f"[{i:2}] {flag} {dt:5.2f}s  {label}  {'' if ok else '<- '+why}", flush=True)
    (good if ok else bad).append({"id":tid,"title":label,"url":url,"why":why})

print(f"\n=== 健康 {len(good)} / 僵尸 {len(bad)} ===", flush=True)
for b in bad: print(f"  ZOMBIE {b['id']}  {b['why']}  | {b['title']} | {b['url']}", flush=True)
json.dump(bad, open(r"G:\Users\Administrator\Documents\deepseek-harness\default-workspace\重建车间\logs\_僵尸页.json","w",encoding="utf-8"), ensure_ascii=False, indent=2)
print("已写入 logs\\_僵尸页.json", flush=True)
