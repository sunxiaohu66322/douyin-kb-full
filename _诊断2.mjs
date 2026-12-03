import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9413;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeDiag2-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${udd}`, '--no-first-run', '--no-default-browser-check',
  '--disable-gpu', '--window-size=1600,1000', 'about:blank'], { stdio: 'ignore' });
let ver = null;
for (let i = 0; i < 40; i++) { try { ver = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); break; } catch { await sleep(300); } }
if (!ver) { console.log('Edge 未起'); proc.kill(); process.exit(1); }
const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: 'PUT' })).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id = 0; const pend = {};
ws.addEventListener('message', ev => { const d = JSON.parse(ev.data); if (d.id && pend[d.id]) { pend[d.id](d); delete pend[d.id]; } });
const send = (m, p) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({ id: i, method: m, params: p })); });
await new Promise(r => ws.addEventListener('open', r));
await send('Runtime.enable');
await send('Page.navigate', { url: 'http://127.0.0.1:9123/douyin/v21' });
await sleep(7000);
const ev = async (e) => {
  const r = await send('Runtime.evaluate', { expression: e, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) return 'ERR:' + JSON.stringify(r.result.exceptionDetails).slice(0, 300);
  return r.result?.result?.value;
};

console.log('--- 全局变量探测 ---');
console.log(await ev(`JSON.stringify(Object.keys(window).filter(k => /^(D|state|LIB|S|APP|V2|data)$/i.test(k) || /lib|state|items/i.test(k)).slice(0,20))`));

console.log('--- state / D 内容 ---');
console.log(await ev(`(() => {
  const cands = ['state','D','LIB','APP'];
  const out = {};
  for (const c of cands) {
    const v = window[c];
    if (v && typeof v === 'object') {
      out[c] = { keys: Object.keys(v).slice(0,14), items: (v.items||[]).length, all: (v.all||[]).length, lib: (v.lib||[]).length, sel: v.sel ? v.sel.size : undefined };
    }
  }
  return JSON.stringify(out);
})()`));

console.log('--- grid 内 HTML 前 400 ---');
console.log(await ev(`(document.querySelector('.grid,#grid,.wall')||{innerHTML:'nogrid'}).innerHTML.slice(0,400)`));

console.log('--- render 函数存在性 ---');
console.log(await ev(`JSON.stringify({render: typeof render, _toLib: typeof _toLib, loadLib: typeof loadLib, renderLib: typeof renderLib, __batchVlm: typeof __batchVlm, loadFavLive: typeof loadFavLive})`));

console.log('--- 手动调一次渲染看结果 ---');
console.log(await ev(`(async () => {
  try {
    if (typeof renderLib === 'function') { renderLib(); return 'renderLib ok, cards=' + document.querySelectorAll('.card').length; }
    if (typeof render === 'function') { render(); return 'render ok, cards=' + document.querySelectorAll('.card').length; }
    return 'no render fn';
  } catch(e) { return 'THROW: ' + e.message + ' | ' + (e.stack||'').split('\\n')[1]; }
})()`));

console.log('--- 页面里所有 script 的最后一个是否执行完 ---');
console.log(await ev(`JSON.stringify({scripts: document.scripts.length, lastLen: (document.scripts[document.scripts.length-1]||{textContent:''}).textContent.length})`));

ws.close(); proc.kill();
