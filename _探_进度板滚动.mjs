// 一次性探测：进度板那一行为什么滚不到位（只读，不改页面）
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9353; const URL = 'http://127.0.0.1:9123/douyin';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dypr-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`, '--no-first-run', '--window-size=1560,1200', URL], { stdio: 'ignore' });
let page = null;
for (let i = 0; i < 50; i++) { await sleep(600); try { const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; } catch (e) {} }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 10000); ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
let id = 0; const pend = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.j(m.error) : p.r(m.result); } };
const send = (method, params = {}) => new Promise((r, j) => { const i = ++id; pend.set(i, { r, j }); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async (expr) => { const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); return r.exceptionDetails ? { __err: r.exceptionDetails.text } : r.result?.value; };
await send('Runtime.enable'); await sleep(2600);
await ev(`(()=>{var f=document.getElementById('bd-fold'); if(f) f.open=true; return 1;})()`);
await sleep(500);
await ev(`(async()=>{ if(typeof bdLoad==='function') await bdLoad(); return 1;})()`);
await sleep(1200);

const out = await ev(`(()=>{
  var tr=[...document.querySelectorAll('#bd-rows tr')][0];
  var b=tr? tr.querySelector('td.bdacts button') : null;
  function desc(el){
    if(!el) return null;
    var cs=getComputedStyle(el);
    return {tag:el.tagName, cls:String(el.className||'').slice(0,40), id:el.id||'',
      ch:el.clientHeight, sh:el.scrollHeight, st:Math.round(el.scrollTop),
      oy:cs.overflowY, ox:cs.overflowX, pos:cs.position, h:cs.height, bh:cs.scrollBehavior,
      rectTop:Math.round(el.getBoundingClientRect().top)};
  }
  var chain=[], p=b;
  while(p && chain.length<16){ chain.push(desc(p)); p=p.parentElement; }
  var w=document.scrollingElement;
  return {vh:innerHeight, scrollY:Math.round(scrollY),
    doc:desc(w), body:desc(document.body),
    btn: b? {t:b.textContent.trim(), rect:(function(r){return {t:Math.round(r.top),l:Math.round(r.left),h:Math.round(r.height),w:Math.round(r.width)};})(b.getBoundingClientRect())} : null,
    chain:chain};
})()`);
console.log(JSON.stringify(out, null, 1));
// 试：把文档滚到底，看按钮 y 变化
const after = await ev(`(()=>{
  var w=document.scrollingElement; w.scrollTop=w.scrollHeight;
  var tr=[...document.querySelectorAll('#bd-rows tr')][0];
  var b=tr? tr.querySelector('td.bdacts button') : null;
  var r=b? b.getBoundingClientRect() : null;
  return {scrollY:Math.round(scrollY), docST:Math.round(w.scrollTop), docSH:w.scrollHeight,
          btnTop:r?Math.round(r.top):null, vh:innerHeight};
})()`);
console.log('AFTER_SCROLL_TO_BOTTOM=' + JSON.stringify(after));
try { ws.close(); } catch (e) {}
try { proc.kill(); } catch (e) {}
process.exit(0);
