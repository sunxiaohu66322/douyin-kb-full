import json, urllib.request, websocket, time, sys, subprocess, os, tempfile
tmp = tempfile.mkdtemp(prefix='dyprobe2-')
p = subprocess.Popen([r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                      '--remote-debugging-port=9336', '--user-data-dir=' + tmp,
                      '--headless=new', '--disable-gpu', '--no-first-run',
                      '--window-size=1560,980',
                      'http://127.0.0.1:9100/douyin'],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
page = None
for i in range(30):
    time.sleep(1)
    try:
        ts = json.loads(urllib.request.urlopen('http://127.0.0.1:9336/json', timeout=6).read())
        pg = [t for t in ts if 'douyin' in (t.get('url') or '')]
        if pg:
            page = pg[0]; break
    except Exception:
        pass
if not page:
    print('no page'); p.kill(); sys.exit(1)
print('page url:', page['url'])
ws = websocket.create_connection(page['webSocketDebuggerUrl'], timeout=30, suppress_origin=True)
_mid = [0]
def ev(expr, aw=True):
    _mid[0] += 1
    my = _mid[0]
    ws.send(json.dumps({'id': my, 'method': 'Runtime.evaluate',
                         'params': {'expression': expr, 'returnByValue': True,
                                    'awaitPromise': aw}}))
    t0 = time.time()
    while time.time() - t0 < 25:
        r = json.loads(ws.recv())
        if r.get('id') == my:
            res = r.get('result', {})
            if res.get('exceptionDetails'):
                return {'__exc': res['exceptionDetails'].get('exception', {}).get('description', '')[:200]}
            return res.get('result', {}).get('value')
    return {'__timeout': True}
# 先 Page.navigate 强制导航（headless=new 有时不主动加载 about:blank 起始页）
ws.send(json.dumps({'id': 900, 'method': 'Page.enable'}))
time.sleep(1)
ws.send(json.dumps({'id': 901, 'method': 'Page.navigate',
                    'params': {'url': 'http://127.0.0.1:9100/douyin'}}))
# 等导航事件
t0 = time.time()
while time.time() - t0 < 20:
    r = json.loads(ws.recv())
    if r.get('id') == 901:
        print('navigate result:', r.get('result', {}).get('frameId', '')[:12], r.get('result', {}).get('errorText', ''))
        break
time.sleep(5)
# 连接后要重新绑定？不 —— Page.navigate 同一 ws 上继续 eval 即可
print('location =', ev('location.href'))
print('readyState =', ev('document.readyState'))
print('title =', ev('document.title'))
print('typeof FL =', ev('typeof FL'))
print('typeof flSelFiltered =', ev('typeof flSelFiltered'))
print('typeof manualAdd =', ev('typeof manualAdd'))
print('typeof favSync =', ev('typeof favSync'))
print('fl-selbar =', ev('!!document.getElementById("fl-selbar")'))
print('同步按钮 =', ev('Array.from(document.querySelectorAll(".head button")).map(b=>b.textContent.trim()).join(" | ")'))
print('flRender 存在 =', ev('typeof flRender'))
print('FL.items 数 =', ev('typeof FL !== "undefined" ? FL.items.length : -1'))
ws.close(); p.kill()
