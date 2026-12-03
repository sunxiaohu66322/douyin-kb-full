/* 真·可见窗口（非 headless）测按钮几何 —— 排除 headless 字体渲染差异。
   用法: node _诊断_真实窗口.mjs [宽] [高] */
import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9363, URL = 'http://127.0.0.1:9123/douyin';
const W = Number(process.argv[2] || 1600), H = Number(process.argv[3] || 1000);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dycv-'));
/* 不加 --headless：真窗口，真字体栈 */
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
  '--no-first-run', '--no-default-browser-check', `--window-size=${W},${H}`, URL], { stdio: 'ignore' });
let page = null;
for (let i = 0; i < 60; i++) { await sleep(600);
  try { const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
        page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; } catch (e) {} }
if (!page) { console.log('FAIL CDP'); proc.kill(); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 8000);
  ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
let id = 0; const pend = new Map(); const errs = [];
ws.onmessage = e => { const m = JSON.parse(e.data);
  if (m.method === 'Runtime.exceptionThrown') errs.push((m.params.exceptionDetails?.text || ''));
  if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async x => { const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) return '__ERR__ ' + (r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
  return r.result?.result?.value; };
await send('Runtime.enable'); await send('Page.enable');
let rows = 0;
for (let i = 0; i < 60; i++) { await sleep(800); rows = await ev("document.querySelectorAll('#fl-items .flrow').length") || 0; if (rows > 0) break; }
console.log('【真窗口】视口=' + await ev('innerWidth+"x"+innerHeight') + ' | 行数=' + rows);
await ev(`(function(){var b=[...document.querySelectorAll('#fl-chips button')].find(x=>x.textContent.indexOf('采集完成')>=0); if(b)b.click();})()`);
await sleep(2500);
console.log('filter=' + await ev('FL.filter') + ' | 行数=' + await ev("document.querySelectorAll('#fl-items .flrow').length"));

const g = await ev(`(function(){
  var rs=[...document.querySelectorAll('#fl-items .flrow')];
  var dist={}; var wrapRows=0; var maxBtnsBottom=0;
  rs.forEach(function(r){
    var a=r.querySelector('.flacts'); if(!a)return;
    var k=a.querySelectorAll('button:not([disabled])').length; dist[k]=(dist[k]||0)+1;
    /* 按钮是否超出 .flacts 自身 340px 容器的右边界 */
    var ar=a.getBoundingClientRect();
    var kids=[...a.querySelectorAll('button')];
    var rightMax=Math.max.apply(null,kids.map(function(b){return b.getBoundingClientRect().right;}));
    /* 按钮底部是否超出行底部（=被 height:56px 裁/溢出） */
    var rr=r.getBoundingClientRect();
    var botMax=Math.max.apply(null,kids.map(function(b){return b.getBoundingClientRect().bottom;}));
    if(botMax>rr.bottom+1) wrapRows++;
    if(botMax>maxBtnsBottom) maxBtnsBottom=botMax;
  });
  var f=rs[0], a=f.querySelector('.flacts');
  var kids=[...a.querySelectorAll('button')].map(function(b){var q=b.getBoundingClientRect();
    return {t:b.textContent.trim(), w:+q.width.toFixed(1), h:+q.height.toFixed(1), top:+q.top.toFixed(1), bottom:+q.bottom.toFixed(1), right:+q.right.toFixed(1)};});
  var ar=a.getBoundingClientRect(), rr=f.getBoundingClientRect();
  var fb=document.querySelector('#fl-items');
  return {dist:dist, wrapRows:wrapRows, rowCount:rs.length,
    rowBox:{w:+rr.width.toFixed(1),h:+rr.height.toFixed(1),right:+rr.right.toFixed(1),bottom:+rr.bottom.toFixed(1)},
    actsBox:{w:+ar.width.toFixed(1),top:+ar.top.toFixed(1),bottom:+ar.bottom.toFixed(1)},
    btns:kids, btnTotalW:+(kids.reduce(function(s,b){return s+b.w;},0)).toFixed(1),
    gap:getComputedStyle(a).gap, wrap:getComputedStyle(a).flexWrap,
    bodyOverflowX:getComputedStyle(fb).overflowX, bodyClientW:fb.clientWidth, bodyScrollW:fb.scrollWidth,
    fontUsed:getComputedStyle(f.querySelector('.fltitle')).fontFamily,
    dpr:window.devicePixelRatio, zoom:getComputedStyle(document.body).zoom,
    selfcheck:(document.getElementById('fl-selfcheck')||{}).textContent||'(缺自检条)',
    disabledPerRow:(function(){var o={};rs.forEach(function(r){var k=r.querySelectorAll('.flacts button[disabled]').length;o[k]=(o[k]||0)+1;});return o;})(),
    rowOverflowHidden:getComputedStyle(f).overflow};
})()`);
console.log('\n=== 真窗口几何 ===');
console.log(JSON.stringify(g, null, 1));
try { const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
  if (shot.result?.data) { const p = path.join(process.cwd(), '_截图-真窗口-采集完成.png');
    fs.writeFileSync(p, Buffer.from(shot.result.data, 'base64')); console.log('\n截图已存: ' + p); } } catch (e) { console.log('截图失败 ' + e.message); }
console.log('JS 报错: ' + (errs.length ? errs.slice(0, 2).join(' / ') : '无'));
await sleep(400); proc.kill(); process.exit(0);
