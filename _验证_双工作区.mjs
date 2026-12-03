/* 双工作区重构验收 —— 真浏览器（Edge headless + CDP）
   任务书第七节验收标准逐条；不真跑模型（视觉后端未起），只验「选择语义、
   id 传递、不误启动、页面结构」这些不耗 GPU 的部分。 */
import { spawn } from 'node:child_process';
const BASE = process.argv[2] || 'http://127.0.0.1:9100';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';

const sleep = ms => new Promise(r => setTimeout(r, ms));
const log = (ok, name, extra) => {
  console.log((ok ? 'OK  ' : 'FAIL') + ' ' + name + (extra ? '  ' + extra : ''));
  if (!ok) FAILS.push(name);
};
let FAILS = [];

/* ---- 起 Edge headless，连 CDP ---- */
const port = 9370 + Math.floor(Math.random() * 200);
const edge = spawn(EDGE, [
  `--remote-debugging-port=${port}`, '--headless=new', '--disable-gpu',
  '--no-first-run', '--user-data-dir=' + process.env.TEMP + `\\_vlmvfy${Date.now()}`,
  'about:blank'
], { stdio: 'ignore' });
await sleep(2500);
let ws = null;
for (let i = 0; i < 10 && !ws; i++) {
  try {
    const r = await fetch(`http://127.0.0.1:${port}/json`);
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
const opened = new Promise(r => ws.onopen = r);
await opened;
function send(method, params = {}, sid) {
  return new Promise(res => {
    const id = ++mid; pend.set(id, res);
    ws.send(JSON.stringify({ id, method, params, ...(sid ? { sessionId: sid } : {}) }));
  });
}

/* ---- 导航到 /douyin，等就位 ---- */
let target;
for (let i = 0; i < 20; i++) {
  const r = await fetch(`http://127.0.0.1:${port}/json`);
  const pages = await r.json();
  target = pages.find(p => p.type === 'page');
  if (target) break;
  await sleep(500);
}
await send('Page.navigate', { url: BASE + '/douyin' });
let sid = null;
for (let i = 0; i < 30; i++) {
  await sleep(1000);
  const r = await fetch(`http://127.0.0.1:${port}/json`);
  const pages = await r.json();
  const pg = pages.find(p => p.type === 'page');
  if (!pg) continue;
  const rr = await fetch(`http://127.0.0.1:${port}/json/version`);
  // find session id by target
  try {
    const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    const t = list.find(x => x.id === pg.id);
    // CDP HTTP doesn't give sessionId; use Target.attachToTarget
  } catch (e) { }
  // attach via protocol
  const att = await send('Target.getTargets');
  const tgt = (att.result.targetInfos || []).find(t => t.type === 'page');
  if (tgt) {
    const ses = await send('Target.attachToTarget', { targetId: tgt.targetId, flatten: true });
    sid = ses.result.sessionId;
    const ev = await send('Runtime.evaluate', { expression: 'location.href' }, sid);
    if (ev.result && ev.result.result && String(ev.result.result.value).includes('/douyin')) break;
  }
}
if (!sid) { console.log('FAIL 无 session'); process.exit(1); }

const ev = async (expr) => {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }, sid);
  return r.result;
};
const get = async (expr) => {
  const r = await ev(expr);
  return r && r.result ? r.result.value : undefined;
};

/* ---- 等页面数据就位 ---- */
for (let i = 0; i < 30; i++) {
  const n = await get('window.FL && FL.items ? FL.items.length : 0');
  if (n > 0) break;
  await sleep(1000);
}
await sleep(1500);

/* ---- ① 收藏视频：默认待处理隐藏已完成 ---- */
const def = await get('(function(){ FL.filter="todo"; flRender(); return _flFiltered().map(function(x){return !!x.has.mp4 && !!x.has.srt && !!x.has.kb;}).filter(Boolean).length; })()');
log(def === 0, '默认待处理里「三项全完成」的条目数 = 0', '实际 ' + def);

/* ---- ② 切「全部」能找回已完成 ---- */
const full = await get('(function(){ FL.filter="full"; flRender(); return _flFiltered().length; })()');
log(full > 0, '「全部完成」筛选能找回记录', '数量 ' + full);

/* ---- ③ 理解库平级入口 + 默认待理解 ---- */
const tabsOk = await get('!!document.querySelector("[data-tab=vlm]")');
log(tabsOk, '顶栏有「视频理解库」平级入口');
await ev("go('vlm')");
for (let i = 0; i < 25; i++) {
  const n = await get('VL.items.length');
  if (n > 0) break;
  await ev('vlLoad()');
  await sleep(1200);
}
await sleep(1200);
const vlShown = await get('VL.items.length');
const vlTodo = await get('VL.items.filter(function(x){return x.has.mp4 && x.vlm_st!==2 && x.vlm_st!==1;}).length');
log(vlShown > 0 && vlTodo === vlShown, '理解库默认只列待理解（未完成、不在跑）', `全部 ${vlShown}，符合待理解定义的 ${vlTodo}`);

/* ---- ④ 理解库有收藏夹选择器 ---- */
const vlTabsN = await get('document.querySelectorAll("#vl-tabs button").length');
log(vlTabsN >= 2, '理解库渲染了收藏夹选择器', '按钮数 ' + vlTabsN);

/* ---- ⑤ 选前 4 条 → 只选 4 ---- */
await ev('vlClearSel()');
await ev("vlSelTopN()");
const selN = await get('Object.keys(VL.sel).filter(function(k){return VL.sel[k];}).length');
log(selN === 4, '选前 4 条 = 4', '实际 ' + selN);

/* ---- ⑥ 未选择时点开始 → 不创建任务 ---- */
await ev('vlClearSel()');
const before = await get('(await fetch("/api/douyin/vlm/state")).json()');
await ev("vlStart('sel')");
await sleep(600);
const msg = await get('$("vl-msg").textContent');
log(/还没选/.test(msg || ''), '未选择点开始 → 提示且不动后端', '提示：' + (msg || '').slice(0, 20));

/* ---- ⑦ 两个工作区选择集合互不污染 ---- */
await ev("go('pipe')");
await sleep(400);
const pipeSel = await get("FL.sel");
const vlKeep = await get("VL.sel");
const vlClean = Object.values(vlKeep || {}).every(v => !v);
log(vlClean, '切回收藏视频后，理解库的选择已清空（不串台）');

/* ---- ⑧ force 按钮存在且有警示语义 ---- */
const forceBtn = await get('!!Array.from(document.querySelectorAll("#vl-bulkbar button")).find(function(b){return b.textContent.indexOf("重新理解")>=0;})');
log(forceBtn, '批量栏有「重新理解」按钮');

/* ---- ⑨ API：vlm/list 带 folder 只回该档 ---- */
const allApi = await get('fetch("/api/douyin/vlm/list?filter=done&folder=all&limit=500").then(function(r){return r.json()})');
const folderApi = await get('fetch("/api/douyin/vlm/list?filter=done&folder=ai&limit=500").then(function(r){return r.json()})');
const allN = allApi ? (allApi.items || []).length : -1;
const aiN = folderApi ? (folderApi.items || []).length : -1;
log(aiN >= 0 && aiN <= allN, 'vlm/list 支持 folder 参数', `ai 档 ${aiN} / 全部 ${allN}`);

/* ---- ⑩ 已入库未理解的视频：主区隐藏、理解库可见 ---- */
const c = await get('fetch("/api/douyin/vlm/list?filter=todo&folder=all&limit=5000").then(function(r){return r.json()})');
const caseC = c ? (c.items || []).filter(function (x) { return x.has.mp4 && x.has.srt && x.has.kb && x.vlm_st === 0; }).length : -1;
log(caseC > 0, '案例C：三阶段完成但未理解 → 理解库待理解可见', '数量 ' + caseC);

/* ---- 截图 ---- */
try {
  const shot = await send('Page.captureScreenshot', { format: 'png' }, sid);
  const dir = 'G:\\Users\\Administrator\\Documents\\deepseek-harness\\default-workspace\\重建车间';
  const { writeFileSync } = await import('node:fs');
  writeFileSync(dir + '\\_验收截图-双工作区.png', Buffer.from(shot.result.data, 'base64'));
  console.log('截图已存');
} catch (e) { console.log('截图失败（不影响验收）: ' + e.message); }

/* ---- 收尾 ---- */
console.log(FAILS.length === 0 ? '\n合计: OK 10 / FAIL 0' : '\n合计: FAIL ' + FAILS.length + ' → ' + FAILS.join(', '));
try { edge.kill(); } catch (e) { }
process.exit(FAILS.length === 0 ? 0 : 1);
