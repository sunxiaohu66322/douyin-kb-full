/* 同步进度渲染验收 —— 真浏览器（Edge headless + CDP）
   调页面真函数 fsRenderRunning(st) 喂三帧真结构 state，读徽章与消息文案；
   再查 /api/douyin/favsync/state 接口带新进度字段。 */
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
  '--no-first-run', '--user-data-dir=' + process.env.TEMP + '\\_fsvfy' + Date.now(),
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
  return r && r.result ? r.result.value : undefined;
};

for (let i = 0; i < 30; i++) {
  const ok = await get('typeof fsRenderRunning === "function"');
  if (ok) break;
  await sleep(1000);
}

const frames = [
  { state: 'running', note: '正在连浏览器（45s）', folders_total: 0, folders_done: 0, current: '', current_total: 0, added: 0, dup: 0, started_at: '2026-10-19 23:30:00' },
  { state: 'running', note: '第 3/35 夹：ai（已滚动 45s）', folders_total: 35, folders_done: 2, current: 'ai', current_total: 3281, added: 0, dup: 1870, started_at: '2026-10-19 23:30:00' },
  { state: 'running', note: '第 3/35 夹 ai 完成', folders_total: 35, folders_done: 3, current: '', current_total: 0, added: 5, dup: 2340, started_at: '2026-10-19 23:30:00' }
];
const out = [];
for (const f of frames) {
  await get('fsRenderRunning(' + JSON.stringify(f) + '); 1');
  const badge = await get('document.getElementById("fs-badge").textContent');
  const msg = await get('document.getElementById("fs-msg").textContent');
  out.push({ badge: String(badge || ''), msg: String(msg || '') });
}
log(out[0].badge.indexOf('同步中') >= 0 && out[0].msg.indexOf('45s') >= 0,
  '① 连浏览器心跳帧（等待秒数可见）', out[0].msg.slice(0, 70));
log(out[1].badge.indexOf('2/35') >= 0 && out[1].msg.indexOf('ai') >= 0 && out[1].msg.indexOf('3281') >= 0,
  '② 第3夹滚动帧（徽章N/35 + 夹名 + 条数）', out[1].badge.trim() + ' | ' + out[1].msg.slice(0, 60));
log(out[2].msg.indexOf('已入库 5') >= 0 && out[2].msg.indexOf('重复 2340') >= 0 && out[2].msg.indexOf('用时') >= 0,
  '③ 夹完成帧（已入库/重复/用时）', out[2].msg.slice(0, 70));

const st = await get('fetch("/api/douyin/favsync/state").then(r=>r.json())');
log(st && st.ok === true && st.state && !!st.state.state,
  '④ state 接口可达', 'state=' + (st && st.state ? st.state.state : '?'));
const stt = st && st.state ? st.state.state : '';
if (stt === 'running' || stt === 'done') {
  log(st.state && ('folders_total' in st.state),
    '⑤ 运行/完成态 state 带进度字段 folders_total', 'folders_total=' + st.state.folders_total);
} else {
  log(true, '⑤ 当前为 ' + stt + ' 态，无进度字段属设计内（失败/从未跑过不带）', '跳过');
}

console.log(FAILS.length === 0 ? '\n合计: OK / FAIL 0' : '\n合计: FAIL ' + FAILS.length + ' → ' + FAILS.join(', '));
try { edge.kill(); } catch (e) { }
process.exit(FAILS.length === 0 ? 0 : 1);
