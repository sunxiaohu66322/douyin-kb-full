// 诊断：/douyin 页面在浏览器里的真实 DOM 状态（分时刻采样）
import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9337;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dydiag-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
  '--headless=new', '--disable-gpu', '--no-first-run', '--window-size=1560,1000',
  'http://127.0.0.1:9100/douyin'], { stdio: 'ignore' });
let tg = null;
for (let i = 0; i < 20; i++) { await sleep(800);
  try { const r = await fetch(`http://127.0.0.1:${PORT}/json`); tg = await r.json();
    if (tg.some(t => (t.url || '').includes('/douyin'))) break; } catch (e) {} }
const page = tg.find(t => (t.url || '').includes('/douyin'));
console.log('targets:', tg.map(t => t.type + ':' + t.url).join(' , '));
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise(r => { ws.onopen = r; });
let mid = 0; const pend = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const send = (method, params = {}) => new Promise(res => { const id = ++mid; pend.set(id, res); ws.send(JSON.stringify({ id, method, params })); });
await send('Runtime.enable');
const raw = async (expr) => {
  const m = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
  return JSON.stringify(m.result).slice(0, 400);
};
for (const t of [2000, 4000, 8000, 12000]) {
  await sleep(t === 2000 ? 2000 : t - 2000);
  console.log(`\n── t≈${t}ms ──`);
  console.log('readyState :', await raw('document.readyState'));
  console.log('url        :', await raw('location.href'));
  console.log('topbar     :', await raw("document.querySelectorAll('.topbar').length"));
  console.log('head-cnt   :', await raw("document.querySelectorAll('.head').length"));
  console.log('fl-chips   :', await raw("document.querySelectorAll('#fl-chips').length"));
  console.log('fl-kpi     :', await raw("document.querySelectorAll('#fl-kpi-total').length"));
  console.log('fl-search  :', await raw("document.querySelectorAll('#fl-search').length"));
  console.log('wrapkids   :', await raw("[...document.body.children].map(c=>c.tagName+'.'+(c.className||'')).join('|')"));
  console.log('scripts    :', await raw('document.scripts.length'));
  console.log('err        :', await raw("(window.__dshErr||[]).length"));
}
ws.close(); proc.kill();
