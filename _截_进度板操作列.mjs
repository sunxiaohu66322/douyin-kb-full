// 生成「迅雷式进度板」完整区域截图（含每行操作列），不受视口高度限制
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9357;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dysh-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`, '--no-first-run',
  '--window-size=1600,1200', 'http://127.0.0.1:9123/douyin'], { stdio: 'ignore' });
let page = null;
for (let i = 0; i < 50; i++) { await sleep(600); try { const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; } catch (e) {} }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 10000); ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
let id = 0; const pend = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.j(m.error) : p.r(m.result); } };
const send = (method, params = {}) => new Promise((r, j) => { const i = ++id; pend.set(i, { r, j }); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async (expr) => { const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); return r.result?.value; };

await send('Runtime.enable'); await send('Page.enable');
await sleep(2600);
await ev(`(()=>{var d=document.getElementById('diag-fold'); if(d) d.open=true; var f=document.getElementById('bd-fold'); if(f) f.open=true; var b=document.getElementById('jobq-card'); if(b) b.open=false; return 1;})()`);
await ev(`(async()=>{ if(typeof bdLoad==='function') await bdLoad(); return 1;})()`);
await sleep(1500);

const rect = await ev(`(()=>{
  var f=document.getElementById('bd-fold');
  var r=f.getBoundingClientRect();
  var y=r.top + window.scrollY;
  return {x:0, y:Math.max(0, Math.round(y)-6), w:Math.round(r.width)||1560, h:Math.min(1400, Math.round(r.height))};
})()`);
console.log('CLIP=' + JSON.stringify(rect));
const cap = await send('Page.captureScreenshot', {
  format: 'png', captureBeyondViewport: true,
  clip: { x: rect.x, y: rect.y, width: rect.w, height: rect.h, scale: 1 }
});
const out = 'G:\\Users\\Administrator\\Documents\\deepseek-harness\\default-workspace\\重建车间\\_截图-迅雷式进度板操作列.png';
fs.writeFileSync(out, Buffer.from(cap.data, 'base64'));
console.log('SHOT=' + out + '  ' + Math.round(fs.statSync(out).size / 1024) + ' KB');
// 同时统计截图区域内的按钮数，确认截图里真的有按钮
const n = await ev(`[...document.querySelectorAll('#bd-rows td.bdacts button')].length`);
console.log('按钮总数=' + n);
try { ws.close(); } catch (e) {}
try { proc.kill(); } catch (e) {}
process.exit(0);
