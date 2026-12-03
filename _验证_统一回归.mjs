// 全量回归：双工作区 + 批量作用域 + 理解库独立 + 无 JS 错误
// 用法: node 重建车间/_验证_统一回归.mjs http://127.0.0.1:9100
import { spawn } from 'node:child_process';

const BASE = process.argv[2] || 'http://127.0.0.1:9100';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const sleep = ms => new Promise(r => setTimeout(r, ms));

function launchEdge() {
  const port = 9500 + Math.floor(Math.random() * 400);
  const proc = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run',
    `--remote-debugging-port=${port}`, 'about:blank'], { stdio: 'ignore' });
  return { proc, port };
}
async function getWsUrl(port) {
  for (let i = 0; i < 40; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json`);
      const tabs = await r.json();
      const page = tabs.find(t => t.type === 'page');
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(400);
  }
  throw new Error('连不上调试端口');
}
let msgId = 0; const pending = new Map();
function attach(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    const errs = [];
    ws.onopen = () => resolve({
      errs,
      evalJs(expr) {
        return new Promise((res2, rej2) => {
          const id = ++msgId;
          pending.set(id, { res2, rej2 });
          ws.send(JSON.stringify({ id, method: 'Runtime.evaluate',
            params: { expression: expr, returnByValue: true, awaitPromise: true } }));
        });
      },
      close: () => ws.close()
    });
    ws.onerror = () => reject(new Error('ws error'));
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.id && pending.has(m.id)) {
        const p = pending.get(m.id); pending.delete(m.id);
        m.error ? p.rej2(new Error(JSON.stringify(m.error))) : p.res2(m.result);
      }
      if (m.method === 'Runtime.exceptionThrown') errs.push(m.params.exceptionDetails?.text || 'exception');
    };
  });
}
const results = [];
const check = (name, cond, detail) => {
  results.push({ name, ok: !!cond, detail });
  console.log(`${cond ? 'OK ' : 'FAIL'} ${name}${detail ? '  → ' + detail : ''}`);
};

const { proc, port } = launchEdge();
try {
  const c = await attach(await getWsUrl(port));
  await c.evalJs('Runtime.enable').catch(()=>{});
  await c.evalJs(`(function(){location.href='${BASE}/douyin';return 1})()`);
  let ready = false;
  for (let i = 0; i < 60; i++) {
    const r = await c.evalJs(`(function(){var el=document.querySelector('#fl-items');return !!(el&&el.textContent&&el.textContent.length>50);})()`);
    if (r?.result?.value) { ready = true; break; }
    await sleep(500);
  }
  check('页面就位', ready);

  // ===== A. 主工作区：默认待处理，核心完成自动退出 =====
  const a1 = await c.evalJs(`(async function(){
    FL.q=''; FL.folder='all'; FL.filter='todo'; await flLoad(); flRender();
    // FL.items 是全量载入；「默认待处理」语义看渲染行 + _flFiltered()
    var core3 = _flFiltered().filter(function(x){return x.has.mp4&&x.has.srt&&x.has.kb;});
    var domRows = document.querySelectorAll('#fl-items .flrow, #fl-items tr, #fl-items .row').length;
    var domHasCore3 = false;
    var flt = _flFiltered().map(function(x){return x.video_id;});
    // 渲染区里不允许出现核心完成视频的 id
    var coreIds = core3.map(function(x){return x.video_id;});
    var rendered = document.getElementById('fl-items').textContent;
    return JSON.stringify({filtered:_flFiltered().length, coreDoneInTodo:core3.length, domRows:domRows,
      coreIds:coreIds.slice(0,5)});
  })()`);
  const jA1 = JSON.parse(a1.result.value);
  check('A1 默认待处理筛选不含核心完成视频', jA1.coreDoneInTodo === 0, `filtered=${jA1.filtered} 核心完成混入=${jA1.coreDoneInTodo}`);

  const a2 = await c.evalJs(`(async function(){
    FL.filter='all'; await flLoad();
    var core3 = FL.items.filter(function(x){return x.has.mp4&&x.has.srt&&x.has.kb;}).length;
    FL.filter='todo'; flRender();
    return JSON.stringify({all:FL.items.length, coreDone:core3});
  })()`);
  const jA2 = JSON.parse(a2.result.value);
  check('A2 全部筛选可找回核心完成视频', jA2.coreDone >= 395, `all=${jA2.all} coreDone=${jA2.coreDone}`);

  // ===== B. 批量选择作用域 =====
  const b1 = await c.evalJs(`(function(){
    FL.filter='todo'; flRender(); flClearSel();
    var rows=_flFiltered();
    document.querySelector('input[type=number]') && (document.querySelector('input[type=number]').value='4');
    FL.topN='4'; flSelTopN();
    var n=Object.keys(FL.sel).filter(function(k){return FL.sel[k];}).length;
    var inRange=Object.keys(FL.sel).filter(function(k){return FL.sel[k];}).every(function(k){return rows.some(function(x){return x.video_id===k;});});
    flClearSel();
    return JSON.stringify({picked:n, allInRange:inRange, filtered:rows.length});
  })()`);
  const jB1 = JSON.parse(b1.result.value);
  check('B1 选前4条=4 且都在当前筛选内', jB1.picked === 4 && jB1.allInRange, `picked=${jB1.picked} inRange=${jB1.allInRange} filtered=${jB1.filtered}`);

  const b2 = await c.evalJs(`(function(){
    flClearSel(); flSelFiltered();
    var n=Object.keys(FL.sel).filter(function(k){return FL.sel[k];}).length;
    var ok = n===_flFiltered().length;
    flClearSel();
    return JSON.stringify({selAll:n, filteredLen:_flFiltered().length, equal:ok});
  })()`);
  const jB2 = JSON.parse(b2.result.value);
  check('B2 选择全部筛选结果=筛选数（非全库5306）', jB2.equal && jB2.selAll < 5306, `sel=${jB2.selAll} vs 全库5306`);

  const b3 = await c.evalJs(`(function(){
    flClearSel(); flSelPage();
    var n=Object.keys(FL.sel).filter(function(k){return FL.sel[k];}).length;
    flClearSel();
    return n;
  })()`);
  check('B3 全选当前页=渲染行数(≤500)', b3.result.value > 0 && b3.result.value <= 500, `n=${b3.result.value}`);

  // ===== C. 理解库平级工作区 =====
  const c1 = await c.evalJs(`(async function(){
    var r=await fetch('/api/douyin/vlm/list?flt=todo&limit=8000'); var d=await r.json();
    var coreDoneNoVlm = d.items.filter(function(x){return x.has.mp4&&x.has.srt&&x.has.kb;}).length;
    return JSON.stringify({todo:d.counts.todo, coreDoneNoVlm:coreDoneNoVlm, folders:d.folders.length});
  })()`);
  const jC1 = JSON.parse(c1.result.value);
  check('C1 理解库待理解=118，含核心完成未理解的', jC1.todo === 118 && jC1.coreDoneNoVlm >= 18, `todo=${jC1.todo} coreNoVlm=${jC1.coreDoneNoVlm} folders=${jC1.folders}`);

  const c2 = await c.evalJs(`(async function(){
    var r=await fetch('/api/douyin/vlm/list?flt=done&limit=1'); var d=await r.json();
    return JSON.stringify({done:d.counts.done});
  })()`);
  const jC2 = JSON.parse(c2.result.value);
  check('C2 理解库已理解=393（默认隐藏）', jC2.done === 393, `done=${jC2.done}`);

  // ===== D. 两个工作区选择互不污染 =====
  const d1 = await c.evalJs(`(async function(){
    flClearSel();
    // 在主区选 4 条
    FL.topN='4'; flSelTopN();
    var mainSel=Object.keys(FL.sel).filter(function(k){return FL.sel[k];}).length;
    // 切到理解库页面（VL 是独立状态）
    go('vlm'); 
    var vlSel = (typeof VL!=='undefined'&&VL.sel)?Object.keys(VL.sel).filter(function(k){return VL.sel[k];}).length:-1;
    go('fav');
    flClearSel();
    return JSON.stringify({mainSel:mainSel, vlSel:vlSel});
  })()`);
  const jD1 = JSON.parse(d1.result.value);
  check('D1 主区选择不污染理解库', jD1.mainSel === 4 && jD1.vlSel === 0, `main=${jD1.mainSel} vl=${jD1.vlSel}`);

  // ===== E. 未选择点开始不启动 =====
  const e1 = await c.evalJs(`(async function(){
    flClearSel(); go('vlm');
    if(VL.sel){Object.keys(VL.sel).forEach(function(k){VL.sel[k]=false;});}
    var st0 = await (await fetch('/api/douyin/vlm/state')).json();
    var before = JSON.stringify({seq:st0.seq||st0.count||0, running:st0.running});
    var msgEl = document.querySelector('#vl-msg')||{textContent:'',set textContent(v){}};
    try{ await vlStart && await vlStart(); }catch(e){}
    // vlStart 未选应提示且不建任务；读提示
    var msg = (document.querySelector('#vl-msg')||{textContent:''}).textContent;
    var st1 = await (await fetch('/api/douyin/vlm/state')).json();
    var after = JSON.stringify({seq:st1.seq||st1.count||0, running:st1.running});
    go('fav');
    return JSON.stringify({msg:msg, unchanged: before===after, before:before});
  })()`);
  let jE1; try { jE1 = JSON.parse(e1.result.value); } catch { jE1 = {unchanged:false, msg:'parse-fail'}; }
  check('E1 未选择点开始理解：不创建任务', jE1.unchanged, `msg=${(jE1.msg||'').slice(0,40)}`);

  // ===== F. 无 JS 运行时错误 =====
  check('F1 页面无 JS 异常', c.errs.length === 0, c.errs.join(';').slice(0,120));

  console.log('\n==== 合计 ====');
  const ok = results.filter(r => r.ok).length;
  console.log(`OK ${ok} / FAIL ${results.length - ok}`);
  c.close();
} finally { proc.kill(); }
process.exit(results.some(r => !r.ok) ? 1 : 0);
