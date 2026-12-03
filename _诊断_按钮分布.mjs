/* 诊断：按用户操作路径打开 9123/douyin，点「采集完成」，逐行统计按钮数量分布。
   目的：区分「CSS 裁切」与「条件分支只渲染了抖音」。 */
import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9361, URL = 'http://127.0.0.1:9123/douyin';
const W = Number(process.argv[2] || 1560), H = Number(process.argv[3] || 1200);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyc-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
  '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
  `--window-size=${W},${H}`, URL], { stdio: 'ignore' });

let page = null;
for (let i = 0; i < 50; i++) {
  await sleep(600);
  try { const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
        page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; } catch (e) {}
}
if (!page) { console.log('FAIL CDP'); proc.kill(); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 8000);
  ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
let id = 0; const pend = new Map(); const errs = [];
ws.onmessage = e => { const m = JSON.parse(e.data);
  if (m.method === 'Runtime.exceptionThrown') errs.push((m.params.exceptionDetails?.text || '') + (m.params.exceptionDetails?.exception?.description || '').slice(0, 150));
  if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async x => { const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) return '__ERR__ ' + (r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
  return r.result?.result?.value; };
await send('Runtime.enable'); await send('Network.enable'); await send('Network.setCacheDisabled', { cacheDisabled: true });

console.log('视口: ' + W + 'x' + H);
let rows = 0;
for (let i = 0; i < 50; i++) { await sleep(700); rows = await ev("document.querySelectorAll('#fl-items .flrow').length") || 0; if (rows > 0) break; }
console.log('初始行数: ' + rows + ' | FL.items=' + await ev("(FL.items||[]).length") + ' | filter=' + await ev('FL.filter'));

const chips = await ev("JSON.stringify([...document.querySelectorAll('#fl-chips button')].map(b=>b.textContent.trim()))");
console.log('筛选档: ' + chips);

/* 按用户路径点「采集完成」 */
const clicked = await ev(`(function(){var b=[...document.querySelectorAll('#fl-chips button')].find(x=>x.textContent.indexOf('采集完成')>=0);
  if(!b) return 'no-chip'; b.click(); return b.textContent.trim()+' | active='+b.className;})()`);
console.log('点击结果: ' + clicked);
await sleep(2500);

const diag = await ev(`(function(){
  var rs=[...document.querySelectorAll('#fl-items .flrow')];
  var dist={}, samples=[], oneBtn=[], noAct=[];
  rs.forEach(function(r,i){
    var a=r.querySelector('.flacts');
    var btns=a?[...a.querySelectorAll('button')]:[];
    var real=btns.filter(function(b){return !b.disabled;});
    var k=real.length;
    dist[k]=(dist[k]||0)+1;
    var d={i:i, n:k, txt:real.map(function(b){return b.textContent.trim();}),
             title:(r.querySelector('.fltitle')||{}).textContent?r.querySelector('.fltitle').textContent.slice(0,22):'',
             vid:((r.querySelector('.fltitle')||{}).getAttribute?r.querySelector('.fltitle').getAttribute('onclick'):'')};
    if(k<=1){ if(oneBtn.length<6) oneBtn.push(d); }
    if(k===0){ if(noAct.length<6) noAct.push(d); }
    if(samples.length<3) samples.push(d);
  });
  /* 后端原始字段对照：拿前3行的 video_id 去 FL.items 里查 */
  var flds=[];
  rs.slice(0,6).forEach(function(r){
    var oc=(r.querySelector('.fltitle')||{}).getAttribute?r.querySelector('.fltitle').getAttribute('onclick'):'';
    var m=/flPlay\\(event,'([^']*)'\\)/.exec(oc||''); var vid=m?m[1]:null;
    var it=(FL.items||[]).find(function(x){return String(x.video_id)===String(vid);});
    flds.push({vid:vid, has:it?it.has:null, play:!!(it&&it.play), srt:!!(it&&it.srt),
               srt_path:!!(it&&it.srt_path), video_path:!!(it&&it.video_path), url:!!(it&&it.url),
               nbtn:[...r.querySelectorAll('.flacts button')].length});
  });
  /* 列几何 */
  var first=rs[0]; var acts=first?first.querySelector('.flacts'):null; var ar=acts?acts.getBoundingClientRect():null; var rr=first?first.getBoundingClientRect():null;
  var cols=getComputedStyle(first||document.body).gridTemplateColumns;
  var af=acts?getComputedStyle(acts):null;
  return {rowCount:rs.length, dist:dist, samples:samples, oneBtn:oneBtn, noAct:noAct, flds:flds,
          geom:{rowW:rr?Math.round(rr.width):0, rowRight:rr?Math.round(rr.right):0, colW:ar?Math.round(ar.width):0,
                cols:cols, flexWrap:af?af.flexWrap:null, overflow:af?af.overflow:null, justify:af?af.justifyContent:null},
          filter:FL.filter, totalItems:(FL.items||[]).length,
          note:document.getElementById('fl-note')?document.getElementById('fl-note').textContent:''};
})()`);
console.log('\n=== 按钮数量分布 ===');
console.log(JSON.stringify(diag.dist));
console.log('行数=' + diag.rowCount + ' | filter=' + diag.filter + ' | items=' + diag.totalItems);
console.log('note: ' + diag.note);
console.log('\n=== 列几何 ===');
console.log(JSON.stringify(diag.geom));
console.log('\n=== 前 3 行样本 ===');
console.log(JSON.stringify(diag.samples, null, 1));
console.log('\n=== 只有 ≤1 个按钮的行（最多6条）===');
console.log(JSON.stringify(diag.oneBtn, null, 1));
console.log('\n=== 零可用操作的行（最多6条）===');
console.log(JSON.stringify(diag.noAct, null, 1));
console.log('\n=== 前6行 后端字段 vs 实际按钮数 ===');
console.log(JSON.stringify(diag.flds, null, 1));
console.log('\nJS 报错: ' + (errs.length ? errs.slice(0, 3).join(' / ') : '无'));
proc.kill(); process.exit(0);
