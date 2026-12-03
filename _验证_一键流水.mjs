/* 一键流水验收 —— 真浏览器（Edge headless + CDP）
   ① 页面有步骤勾选 × 一键按钮（4 个勾选框、默认勾 3 步、理解默认不勾）
   ② 采集设置抽屉已删（ba-folder/dl-limit 元素消失、baStart/dlStart 函数不存在）
   ③ 真跑：选 2 条已完成的条目 → 全步骤流水 → 每步如实「做0·跳2」→ 状态 done  */
import { spawn } from 'node:child_process';
const BASE = process.argv[2] || 'http://127.0.0.1:9100';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const sleep = ms => new Promise(r => setTimeout(r, ms));
let FAILS = [];
const log = (ok, name, extra) => {
  console.log((ok ? 'OK  ' : 'FAIL') + '  ' + name + (extra ? '  ' + extra : ''));
  if (!ok) FAILS.push(name);
};

const port = 9470 + Math.floor(Math.random() * 100);
const edge = spawn(EDGE, [
  '--remote-debugging-port=' + port, '--headless=new', '--disable-gpu',
  '--no-first-run', '--user-data-dir=' + process.env.TEMP + '\\_flfy' + Date.now(),
  'about:blank'
], { stdio: 'ignore' });
await sleep(2500);
let ws = null;
for (let i = 0; i < 10 && !ws; i++) {
  try {
    const r = await fetch('http://127.0.0.1:' + port + '/json');
    const pages = await r.json();
    const pg = pages.find(p => p.type === 'page');
    if (pg) ws = new WebSocket(pg.webSocketDebuggerUrl);
  } catch (e) { await sleep(800); }
}
if (!ws) { console.log('FAIL 无法连接 CDP'); process.exit(1); }
let mid = 0; const pend = new Map();
ws.onmessage = ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
};
await new Promise(r => ws.onopen = r);
function send(method, params = {}, sid) {
  return new Promise(res => {
    const id = ++mid; pend.set(id, res);
    ws.send(JSON.stringify({ id, method, params, ...(sid ? { sessionId: sid } : {}) }));
  });
}
await send('Page.navigate', { url: BASE + '/douyin' });
await sleep(1500);
let sid = null;
for (let i = 0; i < 25 && !sid; i++) {
  const att = await send('Target.getTargets');
  const tgt = (att.result.targetInfos || []).find(t => t.type === 'page');
  if (tgt) {
    const ses = await send('Target.attachToTarget', { targetId: tgt.targetId, flatten: true });
    sid = ses.result.sessionId;
  } else await sleep(800);
}
if (!sid) { console.log('FAIL 无 session'); process.exit(1); }
const ev = async expr => {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }, sid);
  return r.result;
};
const get = async expr => {
  const r = await ev(expr);
  if (!r) return undefined;
  if (r.exceptionDetails) {
    return { __exc: (r.exceptionDetails.exception && r.exceptionDetails.exception.description)
      || r.exceptionDetails.text || 'unknown exc' };
  }
  return r.result ? r.result.value : undefined;
};

for (let i = 0; i < 30; i++) {
  const ok = await get('typeof flFlowStart === "function"');
  if (ok) break;
  await sleep(1000);
}

/* ① 步骤勾选 × 一键按钮存在、默认状态对 */
const ui = await get(`(function(){
  var cb = ['fl-st-dl','fl-st-srt','fl-st-kb','fl-st-vlm'].map(function(id){
    var e = document.getElementById(id); return e ? e.checked : null; });
  var btn = document.querySelector('button[onclick="flFlowStart()"]');
  return {cb: cb, btn: !!btn};
})()`);
log(ui && ui.btn && ui.cb.filter(v => v === null).length === 0,
  '① 步骤勾选框×4 + 一键按钮在页面上', JSON.stringify(ui));
log(ui && ui.cb[0] === true && ui.cb[1] === true && ui.cb[2] === true && ui.cb[3] === false,
  '② 默认勾 下载/转写/知识入库，理解默认不勾', JSON.stringify(ui && ui.cb));

/* ② 采集设置抽屉已删：元素消失、函数不存在 */
const gone = await get(`(function(){
  return {baFolder: !!document.getElementById('ba-folder'), baPreview: !!document.getElementById('ba-preview'),
          dlLimit: !!document.getElementById('dl-limit'), dlRunPill: !!document.getElementById('dl-run'),
          fBa: typeof baStart, fDl: typeof dlStart, fFold: typeof baFolders,
          progKept: !!document.getElementById('dl-stat')};
})()`);
log(gone && !gone.baFolder && !gone.baPreview && !gone.dlLimit && gone.dlRunPill === false,
  '③ 抽屉入口元素已删', JSON.stringify(gone));
log(gone && gone.fBa === 'undefined' && gone.fDl === 'undefined' && gone.fFold === 'undefined',
  '④ 已删函数不再存在', 'baStart=' + gone.fBa + ' dlStart=' + gone.fDl + ' baFolders=' + gone.fFold);
log(gone && gone.progKept === true,
  '⑤ 下载进度显示（dl-stat/dl-items）保留', 'dl-stat=' + gone.progKept);

/* ③ 真跑一键流水（STT 服务不在线时的现实配对）：
   A = 四项全完成条目（全步跳过）；B = 有视频有字幕、没进知识库（kb 步骤真做1条）
   步骤 = 下载 + 知识入库 + 理解（转写不勾 —— 服务停着，不硬跑） */
for (let i = 0; i < 30; i++) {
  const n = await get('FL.items.length');
  if (n > 0) break; else await sleep(1000);
}
const pre = await get(`(function(){ return (async function(){
  var r = await (await fetch('/api/douyin/flow/state')).json();
  if (r.state && r.state.state === 'running') return {busy: true, since: r.state.started_at};
  await flSwitch('all');
  for (var w = 0; w < 30 && FL.items.length < 4000; w++) await new Promise(function (r2) { setTimeout(r2, 1000); });
  var doneA = FL.items.filter(function(x){ return x.has.mp4 && x.has.srt && x.has.kb && x.has.vd; });
  var noKb  = FL.items.filter(function(x){ return x.has.mp4 && x.has.vd && x.has.srt && !x.has.kb; });
  if (!doneA.length || !noKb.length) return {noseed: true, a: doneA.length, b: noKb.length};
  var ids = [doneA[0].video_id, noKb[0].video_id];
  FL.sel = {}; ids.forEach(function(i){ FL.sel[i] = 1; });
  document.getElementById('fl-st-dl').checked = true;
  document.getElementById('fl-st-srt').checked = false;
  document.getElementById('fl-st-kb').checked = true;
  document.getElementById('fl-st-vlm').checked = true;
  await flFlowStart();
  return {busy:false, ids: ids, steps: ['download','kb','vlm']};
})() })()`);
log(pre && !pre.busy && !pre.noseed && !pre.__exc && pre.ids && pre.ids.length === 2,
  '⑥ 已选中2条并启动流水（步骤=download+kb+vlm；A全完成只跳过，B缺知识库真灌1条）',
  pre ? JSON.stringify(pre.__exc ? {exc: String(pre.__exc).slice(0, 200)}
        : (pre.busy ? {busy: true, since: pre.since}
           : (pre.noseed ? {noseed: true, a: pre.a, b: pre.b} : pre.ids))) : 'null');

/* 轮询等 done（最多 240 秒 —— 后端每步要读台账+重扫） */
let stt = null, last = '';
for (let i = 0; i < 60; i++) {
  await sleep(4000);
  const s = await get(`(function(){ return (async function(){
    var r = await (await fetch('/api/douyin/flow/state')).json();
    var st = r.state || {};
    var msg = document.getElementById('fl-flowmsg').textContent;
    return {s: st.state, n: st.note, r: st.results, msg: msg};
  })() })()`);
  stt = s; last = (s && s.msg) || '';
  if (s && (s.s === 'done' || s.s === 'failed')) break;
}
log(stt && (stt.s === 'done' || stt.s === 'failed'),
  '⑦ 流水收敛（done/failed）', 'state=' + (stt && stt.s) + ' msg=' + last.slice(0, 60));
const res = (stt && stt.r) || [];
const dl = res.find(x => x.step === 'download') || {};
const kb = res.find(x => x.step === 'kb') || {};
const vl = res.find(x => x.step === 'vlm') || {};
log(res.length === 3 && dl.todo === 0 && dl.skip === 2 && vl.todo === 0 && vl.skip === 2,
  '⑧ 下载/理解两步如实跳过（各做0·跳2）',
  res.map(x => x.label + ':' + x.todo + '/' + x.skip).join(' ｜ '));
log(kb.todo === 1 && kb.skip === 1 && /灌库 成功/.test(kb.note || ''),
  '⑨ 知识入库步骤真做了1条、跳过1条、灌库成功（still_missing 如实=台账读数，台账由知识文档管线回写）',
  'kb: 做' + kb.todo + ' 跳' + kb.skip + ' 仍缺' + kb.still_missing + ' ｜ ' + (kb.note || ''));
let pageMsg = stt && stt.msg || '';
for (let i = 0; i < 4 && pageMsg.indexOf('一键流水完成') < 0; i++) {
  await sleep(2000);   /* 等 UI 的 4 秒 tick 把 done 对账行画出来 */
  const m2 = await get('document.getElementById("fl-flowmsg").textContent');
  if (typeof m2 === 'string') pageMsg = m2;
}
log(pageMsg.indexOf('一键流水完成') >= 0,
  '⑩ 页面显示完成对账行', pageMsg.slice(0, 90));

console.log(FAILS.length === 0 ? '\n合计: OK / FAIL 0' : '\n合计: FAIL ' + FAILS.length + ' → ' + FAILS.join(', '));
try { edge.kill(); } catch (e) { }
process.exit(FAILS.length === 0 ? 0 : 1);
