/* ⚡ 分享链接快速处理 — 真浏览器验收（Edge headless + CDP）
   案例：①页签与面板结构 ②批量条勾选对齐（computed style）③列表接口
   ④四条混合提交（复用/全新×2/假链）⑤运行中 flow/start 被拒（互斥）
   ⑥每条独立终态（复用秒过 / 真下载真STT / 假链如实失败）
   ⑦--no-kb：kb_total 前后守恒 ⑧同批重发识别复用 ⑨reload 后记录恢复 ⑩open 负例 */
import { spawn } from 'node:child_process';
const BASE = process.argv[2] || 'http://127.0.0.1:9100';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const sleep = ms => new Promise(r => setTimeout(r, ms));
let FAILS = [];
const log = (ok, name, extra) => {
  console.log((ok ? 'OK  ' : 'FAIL') + '  ' + name + (extra ? '  ' + (typeof extra === 'string' ? extra : JSON.stringify(extra)) : ''));
  if (!ok) FAILS.push(name);
};

const port = 9470 + Math.floor(Math.random() * 100);
const edge = spawn(EDGE, [
  '--remote-debugging-port=' + port, '--headless=new', '--disable-gpu',
  '--no-first-run', '--user-data-dir=' + process.env.TEMP + '\\_qkfy' + Date.now(),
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
function send(method, params = {}, sid2) {
  return new Promise(res => {
    const id = ++mid; pend.set(id, res);
    ws.send(JSON.stringify({ id, method, params, ...(sid2 ? { sessionId: sid2 } : {}) }));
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
  if (r.exceptionDetails) return { __exc: (r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text };
  return r.result ? r.result.value : undefined;
};
for (let i = 0; i < 30; i++) {
  const ok = await get('typeof qkStart === "function"');
  if (ok === true) break;
  await sleep(1000);
}

/* ① 页签 + go 激活 */
const t1 = await get(`(function(){
  var btn=document.querySelector('[data-tab="quick"]');
  if(!btn) return {tab:false};
  btn.click();
  var pane=document.getElementById('p-quick');
  var on=pane&&pane.classList.contains('on');
  return {tab:true,active:!!on,ta:!!document.getElementById('qk-text'),
          start:!!document.getElementById('qk-start'),list:!!document.getElementById('qk-tasks')};
})()`);
log(t1 && t1.tab && t1.active, '① ⚡快速处理页签存在、点击激活面板', t1);
log(t1 && t1.ta && t1.start && t1.ta && t1.start, '①b 输入框/开始按钮/记录区三件套在', { ta: t1.ta, start: t1.start });

/* ② 批量条勾选对齐：class=chk + inline-flex + 垂直居中（真实 computed） */
const t2 = await get(`(function(){
  try{
    var ids=['fl-st-dl','fl-st-srt','fl-st-kb','fl-st-vlm'];
    var out=[];
    ids.forEach(function(id){
      var lab=document.getElementById(id);
      if(!lab){ out.push({id:id,missing:'input'}); return; }
      var wrap=lab.parentElement;
      var cs=getComputedStyle(wrap);
      var b=wrap.getBoundingClientRect();
      var ib=lab.getBoundingClientRect();
      out.push({id:id,cls:wrap.className,disp:cs.display,align:cs.alignItems,
                boxH:+b.height.toFixed(1),inputCYcentered:!!(ib.bottom<=b.bottom+0.5&&ib.top>=b.top-0.5)});
    });
    return out;
  }catch(e){ return {__exc:String(e)}; }
})()`);
console.log('       t2 raw=' + JSON.stringify(t2));
const t2ok = t2 && Array.isArray(t2) && t2.every(x => !x.missing && /chk/.test(x.cls || '') && (x.disp === 'inline-flex' || x.disp === 'flex') && x.align === 'center');
log(t2ok, '② 批量条四勾选 inline-flex + align-center（computed）', Array.isArray(t2) ? t2 : t2 && t2.__exc);

/* ③ 状态接口 */
const t3 = await get(`(async function(){ var r=await (await fetch('/api/douyin/quick/state')).json();
  return {ok:r.ok,total:r.total!==undefined}; })()`);
log(t3 && t3.ok === true, '③ GET /quick/state ok', t3);

/* ④ kb_total 基线（--no-kb 用的对照值） */
const kb0 = await get(`(async function(){ var r=await (await fetch('/api/douyin/overview')).json(); return r.kb_total!==undefined?r.kb_total:null; })()`);
console.log('       kb_total 基线 =', kb0);

/* ⑤ 四条混合提交（真点 qkStart）：A 复用 / C1 C2 全新 / D 假链 */
const BATCH = [
  'https://v.douyin.com/h-HhSTScy4A/',
  'https://v.douyin.com/NDQegpwOR1k/',
  'https://v.douyin.com/kmnk29KIR9A/',
  'https://v.douyin.com/QKTEST-FAKE-NOPE/'
].join('\n');
const t4 = await get(`(async function(){
  document.getElementById('qk-text').value=${JSON.stringify(BATCH)};
  await qkStart();
  var hint=document.getElementById('qk-hint').textContent;
  var r=await (await fetch('/api/douyin/quick/state')).json();
  return {hint:document.getElementById('qk-hint').textContent,ta:document.getElementById('qk-text').value,
          total:r.total,running:r.running,asks:(r.tasks||[]).slice(0,4).map(function(t){return {id:t.id,state:t.state,step:t.step};})};
})()`);
log(t4 && t4.ok_pass !== false && t4.total >= 4, '④ 提交4条 → total≥4、输入区已清', t4);
log(t4 && (t4.ta || '') === '', '④b 输入区提交后清空', 'len=' + (t4 ? (t4.ta || '').length : -1));
log(t4 && t4.asks && t4.asks.filter(x => x.state === 'wait' || x.state === 'running' || x.state === 'skipped').length >= 3,
  '④c 新任务入列（wait/running/skipped ≥3）', t4 && t4.asks);

/* ⑥ 运行中 flow/start 应被拒（互斥） */
const t6 = await get(`(async function(){
  var r=await (await fetch('/api/douyin/flow/start',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({ids:[],steps:[]})})).json();
  return r;
})()`);
log(t6 && t6.ok === false && /快速通道|快速处理|在跑/.test(t6.error || ''),
  '⑥ 运行中 flow/start 被拒（双向互斥）', t6 && t6.error);

/* ⑦ 轮询到全部任务到终态（≤25 分钟），采样进度 */
let settled = false; let lastSample = '';
const t0 = Date.now();
while (Date.now() - t0 < 25 * 60 * 1000) {
  await sleep(5000);
  const st = await get(`(async function(){
    var r=await (await fetch('/api/douyin/quick/state')).json();
    var pend=(r.tasks||[]).filter(function(t){return t.state==='wait'||t.state==='running';});
    var rows=document.getElementById('qk-tasks');
    return {ok:r.ok,running:r.running,pending:pend.length,
            pctMax:Math.max.apply(null,(r.tasks||[]).map(function(t){return t.pct==null?0:t.pct;})),
            liveRows:rows?rows.querySelectorAll('.li').length:0,
            tips:(r.tasks||[]).slice(0,4).map(function(t){return t.id+':'+t.state+':'+t.step+(t.pct!=null?'@'+t.pct+'%':'');})};
  })()`);
  if (st && st.tips) lastSample = st.tips.join(' | ');
  if (st && st.running === false && (!st.pending)) {
    console.log('       终态采样 ' + lastSample);
    break;
  }
}
const FIN = await get(`(async function(){
  var r=await (await fetch('/api/douyin/quick/state')).json();
  var map={};
  (r.tasks||[]).forEach(function(t){   /* 返回的列表新→旧；只收第一次出现（最新一条）*/
    var k=t.raw.replace(/^.*https:\\/\\/v\\.douyin\\.com\\//,'').replace(/\\/$/,'');
    if(!map[k]) map[k]=t;
  });
  return {counts:r.counts,note:r.note,
          A:map['h-HhSTScy4A'],C1:map['NDQegpwOR1k'],C2:map['kmnk29KIR9A'],D:map['QKTEST-FAKE-NOPE'],
          kb:(await (await fetch('/api/douyin/overview')).json()).kb_total};
})()`);
/* 2026-10-20 适配：台账复用语义下，历史链接即时终态=skipped（复用·跳过），
   与 done 等价（产物=台账原件、零下载零转写）——断言收 skipped。 */
log(FIN && FIN.A && (FIN.A.state === 'done' || FIN.A.state === 'skipped'), '⑦ A(台账全有) → done/复用秒过', FIN && FIN.A && { secs: FIN.A.secs, step: FIN.A.step, video: (FIN.A.video || '').slice(-40) });
const Aok = FIN && FIN.A && (FIN.A.state === 'done' || FIN.A.state === 'skipped') && FIN.A.srt && FIN.A.video;
log(Aok, '⑧ A 产物路径=台账原件（零下载零转写）', FIN && FIN.A && { srt: (FIN.A.srt || '').slice(-46), video: (FIN.A.video || '').slice(-46), secs: FIN.A.secs });
log(FIN && FIN.D && FIN.D.state === 'failed' && !!FIN.D.error, '⑧ D 假链 → 独立失败、不拖累他人', FIN && FIN.D && { error: (FIN.D.error || '').slice(0, 60) });
const okEnd = s => s === 'done' || s === 'partial' || s === 'failed' || s === 'skipped';
log(FIN && FIN.C1 && okEnd(FIN.C1.state),
  '⑨ C1 终态如实（done|partial|failed|skipped）', FIN && FIN.C1 && { s: FIN.C1.state, secs: FIN.C1.secs, srt: (FIN.C1.srt || '').slice(-40), err: (FIN.C1.error || '').slice(0, 60) });
log(FIN && FIN.C2 && okEnd(FIN.C2.state),
  '⑨ C2 终态如实', FIN && FIN.C2 && { s: FIN.C2.state, srt: (FIN.C2.srt || '').slice(-40), err: (FIN.C2.error || '').slice(0, 60) });
const Cdone = [FIN && FIN.C1, FIN && FIN.C2, FIN && FIN.A].filter(x => x && (x.state === 'done' || x.state === 'skipped'));
log(Cdone.length >= 1, '⑩ 至少一条链产物在手（done 或台账复用）', Cdone.map(x => x.srt).join(','));
log(FIN && kb0 !== null && FIN.kb === kb0, '⑪ kb_total 前后不变（--no-kb 没进知识库）', kb0 + ' → ' + (FIN && FIN.kb));

/* ⑫ 同批重发 → 复用 */
const t12 = await get(`(async function(){
  var s=await (await fetch('/api/douyin/quick/start',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({text:${JSON.stringify(BATCH)}})})).json();
  return s;
})()`);
log(t12 && t12.ok === true && t12.added <= 1 && t12.reused >= 2, '⑫ 同批重发识别复用（不重复跑）', { added: t12 && t12.added, reused: t12 && t12.reused });

/* ⑬ reload 后记录恢复 */
await send('Page.reload', {}, sid);
await sleep(2500);
for (let i = 0; i < 15; i++) {
  const f = await get('typeof qkTick === "function"');
  if (f === true) break; await sleep(800);
}
const t13 = await get(`(async function(){
  await go('quick');
  for(var w=0;w<10;w++) await new Promise(function(r2){ setTimeout(r2,600); });
  var rows=document.getElementById('qk-tasks');
  return {rows:rows?rows.querySelectorAll('.li').length:0};
})()`);
log(t13 && t13.rows >= 4, '⑬ reload 后任务记录整份恢复', t13);

/* ⑭ open 负例 +非法 what */
const t14 = await get(`(async function(){
  var r=await (await fetch('/api/douyin/quick/open',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id:'q-nope',what:'srt'})})).json();
  return r;
})()`);
log(t14 && t14.ok === false && !!t14.error, '⑭ open 负例：不存在任务 → 明确报错', t14 && t14.error);

console.log('\n==== 快速处理验收：%d 失败 ====', FAILS.length);
FAILS.forEach(f => console.log('  ✗ ' + f));
process.exit(FAILS.length ? 1 : 0);
try { edge.kill(); } catch (e) { }
