// 诊断：页面为什么看起来"空了" —— 用真 Edge 打开同一个 URL 查渲染实况
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9412;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeDiag-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${udd}`, '--no-first-run', '--no-default-browser-check',
  '--disable-gpu', '--window-size=1600,1000', 'about:blank'], { stdio: 'ignore' });

let ver = null;
for (let i = 0; i < 40; i++) {
  try { ver = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); break; } catch { await sleep(300); }
}
if (!ver) { console.log('Edge 未起'); proc.kill(); process.exit(1); }

const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: 'PUT' })).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id = 0; const pend = {};
const logs = [];
ws.addEventListener('message', ev => {
  const d = JSON.parse(ev.data);
  if (d.id && pend[d.id]) { pend[d.id](d); delete pend[d.id]; }
  if (d.method === 'Runtime.exceptionThrown') logs.push('EXC ' + JSON.stringify(d.params.exceptionDetails).slice(0, 220));
  if (d.method === 'Runtime.consoleAPICalled' && d.params.type === 'error') logs.push('ERR ' + JSON.stringify(d.params.args.map(a => a.value || a.description)).slice(0, 220));
});
const send = (method, params) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({ id: i, method, params })); });
await new Promise(r => ws.addEventListener('open', r));
await send('Runtime.enable');
await send('Page.enable');
await send('Page.navigate', { url: 'http://127.0.0.1:9123/douyin/v21' });
await sleep(6000);

const ev = async (expr) => {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) return 'EXPR_ERR: ' + JSON.stringify(r.result.exceptionDetails).slice(0, 200);
  return r.result?.result?.value;
};

const out = await ev(`(() => {
  const q = s => document.querySelectorAll(s).length;
  const imgs = [...document.querySelectorAll('img')];
  return {
    title: document.title,
    bodyLen: document.body.innerHTML.length,
    cards: q('.card') + q('[data-aid]'),
    imgs: imgs.length,
    imgWithSrc: imgs.filter(i => i.getAttribute('src')).length,
    imgBroken: imgs.filter(i => i.complete && i.naturalWidth === 0).length,
    imgNoAttr: imgs.filter(i => !i.getAttribute('src')).length,
    dotG: q('.dot.g'), dotY: q('.dot.y'), dotB: q('.dot.b'), dotS: q('.dot.s'),
    badges: q('.badges'),
    pendText: [...document.querySelectorAll('*')].filter(e => e.children.length===0 && (e.textContent||'').includes('封面待确认')).length,
    gridEl: (()=>{const g=document.querySelector('.grid,.wall,#grid'); return g? g.children.length : -1;})(),
    firstSrcs: imgs.slice(0,4).map(i => (i.getAttribute('src')||'(none)').slice(0,80)),
    firstTexts: [...document.querySelectorAll('.card,.wallcard')].slice(0,3).map(e=>e.textContent.trim().replace(/\\s+/g,' ').slice(0,60)),
    stat: (document.querySelector('#stat,.stat,#hint,.hint')||{}).textContent || ''
  };
})()`);
console.log(JSON.stringify(out, null, 2));

// 直接测封面代理能不能取
const coverTest = await ev(`(async () => {
  const r = await fetch('/api/douyin/outlist');
  const d = await r.json();
  const it = (d.items||[]).find(x => x.cover);
  if (!it) return {noCover: true, total: (d.items||[]).length};
  const src = it.cover.startsWith('/') ? it.cover : '/api/douyin/img?p=' + encodeURIComponent(it.cover);
  try {
    const cr = await fetch(src, {method:'GET'});
    return { total: (d.items||[]).length, hasCover: true, src: src.slice(0,90), status: cr.status, ctype: cr.headers.get('content-type'), len: (await cr.blob()).size };
  } catch(e) { return { src, err: String(e) }; }
})()`);
console.log('COVER_TEST:', JSON.stringify(coverTest, null, 2));
console.log('JS_ERRORS:', logs.length);
logs.slice(0, 10).forEach(l => console.log('  ', l));
ws.close(); proc.kill();
