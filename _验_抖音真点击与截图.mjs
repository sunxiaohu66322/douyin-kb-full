/* 补验 1) 「抖音」用真鼠标事件点击（带用户手势，不受弹窗拦截）→ 验新 tab 是真实原视频
   补验 2) 窄屏 900px 下五个按钮是否仍全部可见（overflow-x 已改 auto）
   补交 3) 两张截图：整页 + 卡片区（含「采集完成」高亮与前几行操作列） */
import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9367, URL = 'http://127.0.0.1:9123/douyin';
const W = Number(process.argv[2] || 1600), H = Number(process.argv[3] || 1000);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const res = []; const ok = (n, p, note = '') => { res.push([n, !!p]); console.log((p ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : '')); };
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dycz-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
  '--no-first-run', '--no-default-browser-check', `--window-size=${W},${H}`, URL], { stdio: 'ignore' });
const listT = async () => { try { return await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); } catch (e) { return []; } };
let page = null;
for (let i = 0; i < 60; i++) { await sleep(600); const ts = await listT(); page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; }
if (!page) { console.log('FAIL CDP'); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 8000);
  ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
let id = 0; const pend = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const send = (m, p = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method: m, params: p })); });
const ev = async x => { const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
  return r.result?.result?.value; };
await send('Runtime.enable'); await send('Page.enable');
let rows = 0;
for (let i = 0; i < 60; i++) { await sleep(700); rows = await ev("document.querySelectorAll('#fl-items .flrow').length") || 0; if (rows > 0) break; }
await ev(`(function(){var b=[...document.querySelectorAll('#fl-chips button')].find(x=>x.textContent.indexOf('采集完成')>=0); if(b)b.click();})()`);
await sleep(2500);
console.log('视口 ' + W + 'x' + H + ' | 行数 ' + await ev("document.querySelectorAll('#fl-items .flrow').length"));

/* ── 1. 窄屏下五个按钮是否可见 ── */
const narrow = await ev(`(function(){var rs=[...document.querySelectorAll('#fl-items .flrow')];
  var vis=0, tot=0, worst=null;
  rs.forEach(function(r){var rr=r.getBoundingClientRect();var bs=[...r.querySelectorAll('.flacts button')];
    bs.forEach(function(b){tot++;var q=b.getBoundingClientRect();if(q.width>0&&q.height>0&&q.bottom<=rr.bottom+1){vis++;} else if(!worst) worst=b.textContent.trim();});});
  var a=rs[0].querySelector('.flacts');
  var fb=document.getElementById('fl-items');
  return {total:tot, visible:vis, worst:worst, actsW:Math.round(a.getBoundingClientRect().width),
    bodyOverflowX:getComputedStyle(fb).overflowX, scrollW:fb.scrollWidth, clientW:fb.clientWidth};})()`);
ok(W + 'px 下五个按钮全部可见', narrow.visible === narrow.total && narrow.total > 0,
  narrow.visible + '/' + narrow.total + ' 可见 · 操作列' + narrow.actsW + 'px · bodyOverflowX=' + narrow.bodyOverflowX + ' · ' + narrow.clientW + '/' + narrow.scrollW);

/* ── 2. 真鼠标事件点「抖音」── */
const box = await ev(`(function(){var r=document.querySelector('#fl-items .flrow');
  var b=[...r.querySelectorAll('.flacts button')].find(x=>x.textContent.indexOf('抖音')>=0);
  b.scrollIntoView({block:'center'}); var q=b.getBoundingClientRect();
  return {x:Math.round(q.left+q.width/2), y:Math.round(q.top+q.height/2), url:FL.rows[0].url};})()`);
const before = (await listT()).length;
for (const type of ['mousePressed', 'mouseReleased']) {
  await send('Input.dispatchMouseEvent', { type, x: box.x, y: box.y, button: 'left', clickCount: 1 });
  await sleep(120);
}
await sleep(4000);
const ts2 = await listT();
const dv = ts2.find(t => (t.url || '').includes('douyin.com/video'));
ok('真鼠标点「抖音」→ 打开真实原视频页', !!dv, dv ? dv.url : '期望 ' + box.url + ' · target 数 ' + before + '→' + ts2.length + ' [' + ts2.map(t => (t.url || '').slice(0, 60)).join(' | ') + ']');

/* ── 3. 截图（整页 + 卡片区）── */
await ev("window.scrollTo(0,0)");
await sleep(800);
try {
  const full = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
  if (full.result?.data) { const p = path.join(process.cwd(), '_截图-验收A-整页.png');
    fs.writeFileSync(p, Buffer.from(full.result.data, 'base64')); console.log('整页截图: ' + p); }
} catch (e) { console.log('整页截图失败 ' + e.message); }
try {
  const r = await ev(`(function(){var c=document.getElementById('fl-chips').closest('.card');
    var q=(c||document.getElementById('fl-items')).getBoundingClientRect();
    return {x:Math.max(0,Math.round(q.left)), y:Math.max(0,Math.round(q.top+window.scrollY)), w:Math.round(q.width), h:Math.min(900,Math.round(q.height))};})()`);
  const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
    clip: { x: r.x, y: r.y, width: r.w, height: r.h, scale: 1 } });
  if (shot.result?.data) { const p = path.join(process.cwd(), '_截图-验收B-卡片区.png');
    fs.writeFileSync(p, Buffer.from(shot.result.data, 'base64')); console.log('卡片区截图: ' + p + ' clip=' + JSON.stringify(r)); }
} catch (e) { console.log('卡片截图失败 ' + e.message); }

const sc = await ev("(document.getElementById('fl-selfcheck')||{}).textContent");
console.log('自检条: ' + sc);
const pass = res.filter(r => r[1]).length;
console.log('\n通过 ' + pass + '/' + res.length);
await sleep(300); proc.kill(); process.exit(pass === res.length ? 0 : 2);
