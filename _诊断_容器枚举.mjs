/* 枚举 9123/douyin 上所有「列表/表格」容器，逐个统计行数与每行按钮数。
   目的：定位用户实际看到的是哪一张表。 */
import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9362, URL = 'http://127.0.0.1:9123/douyin';
const W = Number(process.argv[2] || 1920), H = Number(process.argv[3] || 1080);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyc-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
  '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
  `--window-size=${W},${H}`, URL], { stdio: 'ignore' });
let page = null;
for (let i = 0; i < 50; i++) { await sleep(600);
  try { const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
        page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; } catch (e) {} }
if (!page) { console.log('FAIL CDP'); proc.kill(); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 8000);
  ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
let id = 0; const pend = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async x => { const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) return '__ERR__ ' + (r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
  return r.result?.result?.value; };
await send('Runtime.enable');
let rows = 0;
for (let i = 0; i < 50; i++) { await sleep(700); rows = await ev("document.querySelectorAll('#fl-items .flrow').length") || 0; if (rows > 0) break; }

console.log('视口 ' + W + 'x' + H + ' | #fl-items 行数 ' + rows);
const clicked = await ev(`(function(){var b=[...document.querySelectorAll('#fl-chips button')].find(x=>x.textContent.indexOf('采集完成')>=0);
  if(!b)return 'no-chip'; b.click(); return b.textContent.trim();})()`);
console.log('点「采集完成」→ ' + clicked);
await sleep(2500);

const out = await ev(`(function(){
  var res=[];
  /* 1) 所有带 .flrow 的容器 */
  document.querySelectorAll('.flrow').length && res.push({sel:'.flrow', n:document.querySelectorAll('.flrow').length,
     parent:(document.querySelector('.flrow').parentElement.id||document.querySelector('.flrow').parentElement.className||'?'),
     btnPerRow:(function(r){var o={};[...document.querySelectorAll('.flrow')].forEach(function(x){var k=x.querySelectorAll('.flacts button:not([disabled])').length;o[k]=(o[k]||0)+1;});return o;})(),
     note:'主表 fl-items'});
  /* 2) 所有 table */
  document.querySelectorAll('table').forEach(function(t,i){
    var trs=[...t.querySelectorAll('tbody tr')];
    if(!trs.length) return;
    var dist={};
    trs.forEach(function(tr){var k=tr.querySelectorAll('button,a').length;dist[k]=(dist[k]||0)+1;});
    var head=[...t.querySelectorAll('thead th')].map(function(h){return h.textContent.trim();}).join('|');
    var act=(t.getAttribute('id')||t.className||('table#'+i));
    var box=t.getBoundingClientRect();
    res.push({sel:'table:'+act, n:trs.length, dist:dist, head:head.slice(0,160),
      visible:box.width>0&&box.height>0, y:Math.round(box.top+ (window.scrollY||0)),
      card:(t.closest('.card')?((t.closest('.card').querySelector('h2')||{}).textContent||'').trim():'')});
  });
  /* 3) 其他常见列表容器 */
  ['#dl-items','#fl-kpi','#vl-items','#qk-items','#jq-items'].forEach(function(s){
    var e=document.querySelector(s); if(!e) return;
    var kids=[...e.children].filter(function(c){return c.offsetHeight>0;});
    if(!kids.length) return;
    var dist={}; kids.forEach(function(c){var k=c.querySelectorAll('button,a').length;dist[k]=(dist[k]||0)+1;});
    res.push({sel:s, n:kids.length, dist:dist,
      card:(e.closest('.card')?((e.closest('.card').querySelector('h2')||{}).textContent||'').trim():'')});
  });
  /* 4) 页面所有卡片标题 */
  var cards=[...document.querySelectorAll('.card h2')].map(function(h){return h.textContent.trim();});
  return {containers:res, cards:cards, scrollH:document.body.scrollHeight};
})()`);
console.log('\n=== 所有列表/表格容器 ===');
console.log(JSON.stringify(out.containers, null, 1));
console.log('\n=== 页面卡片标题 ===');
console.log(JSON.stringify(out.cards, null, 1));
proc.kill(); process.exit(0);
