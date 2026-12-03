const http = require('http');
const path = require('path');

function jget(url) {
  return new Promise((res, rej) => {
    http.get(url, r => {
      let b = '';
      r.on('data', d => b += d);
      r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { res({ raw: b.slice(0, 500) }); } });
    }).on('error', rej);
  });
}

(async () => {
  // 找 Edge/Chrome 调试端口
  const ports = [9222, 9333, 9334, 9223];
  let targets = null, port = null;
  for (const p of ports) {
    try { targets = await jget(`http://127.0.0.1:${p}/json`); port = p; break; } catch (e) { }
  }
  if (!targets) { console.log('NO_BROWSER'); return; }
  console.log('browser port', port);
  const list = Array.isArray(targets) ? targets : [];
  let t = list.find(x => (x.url || '').includes('douyin/v21'));
  if (!t) {
    // 新开一个
    const nt = await new Promise((res, rej) => {
      const req = http.request({ host: '127.0.0.1', port, path: '/json/new?' + encodeURIComponent('http://127.0.0.1:9123/douyin/v21'), method: 'PUT' }, r => {
        let b = ''; r.on('data', d => b += d); r.on('end', () => res(JSON.parse(b)));
      });
      req.on('error', rej); req.end();
    });
    t = nt;
    await new Promise(r => setTimeout(r, 4000));
  }
  console.log('target:', (t.url || '').slice(0, 60));

  const WebSocket = require(path.join(process.env.APPDATA || '', 'npm', 'node_modules', 'ws'));
  let WS;
  try { WS = WebSocket; } catch (e) { WS = require('ws'); }
  const ws = new WS(t.webSocketDebuggerUrl);
  let id = 0; const pend = {};
  ws.on('message', m => {
    const d = JSON.parse(m);
    if (d.id && pend[d.id]) { pend[d.id](d); delete pend[d.id]; }
  });
  const send = (method, params) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({ id: i, method, params })); });

  await new Promise(r => ws.on('open', r));
  await send('Runtime.enable');
  const errs = [];
  ws.on('message', m => {
    const d = JSON.parse(m);
    if (d.method === 'Runtime.exceptionThrown') errs.push(JSON.stringify(d.params).slice(0, 200));
    if (d.method === 'Runtime.consoleAPICalled' && d.params.type === 'error') errs.push('console:' + JSON.stringify(d.params.args).slice(0, 200));
  });

  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    return r.result && r.result.result ? r.result.result.value : null;
  };

  const out = await ev(`(() => {
    const cards = document.querySelectorAll('.card, [data-aid]');
    const imgs = [...document.querySelectorAll('img')];
    const withSrc = imgs.filter(i => i.getAttribute('src')).length;
    const broken = imgs.filter(i => i.complete && i.naturalWidth === 0).length;
    const pend = [...document.querySelectorAll('*')].filter(e => (e.textContent||'').includes('封面待确认')).length;
    const dots = {
      g: document.querySelectorAll('.dot.g').length,
      y: document.querySelectorAll('.dot.y').length,
      b: document.querySelectorAll('.dot.b').length,
      s: document.querySelectorAll('.dot.s').length
    };
    const grid = document.querySelector('.grid, #grid, .wall');
    return {
      title: document.title,
      cards: cards.length,
      imgs: imgs.length,
      withSrc, broken,
      pendEls: pend,
      dots,
      gridChildren: grid ? grid.children.length : -1,
      bodyLen: document.body.innerHTML.length,
      firstTitles: [...document.querySelectorAll('.cap, .t, .title')].slice(0,5).map(e=>e.textContent.trim().slice(0,30)),
      stat: (document.querySelector('#stat, .stat, #hint')||{}).textContent || ''
    };
  })()`);

  console.log(JSON.stringify(out, null, 2));
  console.log('JS_ERRORS:', errs.length);
  errs.slice(0, 8).forEach(e => console.log('  ', e));
  // 拿一次 outlist 里第一张图的 src 看是否真能取
  const firstSrc = await ev(`(() => { const i = document.querySelector('img'); return i ? i.getAttribute('src') : null; })()`);
  console.log('firstImgSrc:', firstSrc);
  ws.close();
})();
