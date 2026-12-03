// 资源对账 + 视频理解库 验收：Edge headless + CDP，真点击 / 真读数 / 真截图。
// 用法: node _验证_资源对账与理解库.mjs [url]
//
// ⚠️ 2026-10-22：本脚本验的是**改版前**的版式（顶栏 4 个动作 / 6 个 pane / 8 个页签）。
//    改版后顶栏只剩「同步收藏夹」、主区卡头接管本地三个动作、页签收成 2 个主 + 更多工具，
//    因此本脚本里「顶栏四个动作齐」「六个工作区齐」这类断言必然不过 —— **不是产品坏了**。
//    新版式的验收入口：_验证_双工作区改版.mjs（28 项）。本文件保留作历史回归参考，未删。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9338;
const URL = process.argv[2] || 'http://127.0.0.1:9100/douyin';
const SHOT = 'F:\\Temp\\douyin-resources-vlm.png';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
const ok = (n, pass, note = '') => {
  results.push([n, pass, note]);
  console.log((pass ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : ''));
};

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyres-'));
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--headless=new', '--disable-gpu', '--no-first-run', '--window-size=1560,1000', URL],
    { stdio: 'ignore' });

  let targets = null;
  for (let i = 0; i < 30; i++) {
    await sleep(1000);
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json`);
      targets = await r.json();
      if (targets.some(t => (t.url || '').includes('/douyin'))) break;
    } catch (e) { /* wait */ }
  }
  if (!targets) { console.log('FAIL: CDP 没起来'); proc.kill(); process.exit(1); }
  const page = targets.find(t => (t.url || '').includes('/douyin'));
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    const to = setTimeout(() => rej(new Error('ws 超时')), 6000);
    ws.onopen = () => { clearTimeout(to); res(); };
    ws.onerror = () => { clearTimeout(to); rej(new Error('ws error')); };
  });

  let mid = 0; const pending = new Map(); const errs = [];
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p(m); return; }
    if (m.method === 'Runtime.consoleAPICalled' && (m.params || {}).type === 'error')
      errs.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 160));
    if (m.method === 'Runtime.exceptionThrown')
      errs.push('EXCEPTION ' + JSON.stringify(m.params.exceptionDetails || {}).slice(0, 160));
  };
  const send = (method, params = {}) => new Promise(res => {
    const id = ++mid; pending.set(id, res); ws.send(JSON.stringify({ id, method, params }));
  });
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate',
      { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result && r.result.exceptionDetails) return { __err: String(r.result.exceptionDetails.text) };
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  await send('Runtime.enable'); await send('Page.enable');

  // 等导航真落地（上一轮踩过：CDP 连上时上下文还是 about:blank）
  let ready = false;
  for (let i = 0; i < 30; i++) {
    const u = await ev('location.href');
    if (typeof u === 'string' && u.includes('/douyin')) {
      if (await ev("document.querySelectorAll('.topbar').length") === 1) { ready = true; break; }
    }
    await sleep(1000);
  }
  ok('页面就位', ready, ready ? 'topbar 已渲染' : '30 秒未就位');
  await ev('window.confirm = function(){ return true; }');

  /* ── 结构：六个 pane 是否同级（防 p-pipe 那种没闭合导致内容错位）── */
  const panes = await ev("Array.from(document.querySelectorAll('.pane-body')).map(p=>p.id)");
  ok('六个工作区齐', Array.isArray(panes) && panes.length === 6, JSON.stringify(panes));
  const parents = await ev("Array.from(document.querySelectorAll('.pane-body')).map(p=>p.id+'@'+(p.parentElement.id||p.parentElement.className||p.parentElement.tagName))");
  ok('六个 pane 同级（父级一致）',
    new Set((parents || []).map(s => String(s).split('@')[1])).size === 1, JSON.stringify(parents));
  const nested = await ev("!!document.querySelector('#p-pipe #p-vlm') || !!document.querySelector('#p-vlm #p-lib')");
  ok('没有 pane 互相嵌套', nested === false);

  /* ── 顶栏：三个动作齐 + 主按钮只有一个 ── */
  const btns = await ev("Array.from(document.querySelectorAll('.topbar button')).map(b=>b.textContent.trim())");
  ok('顶栏四个动作齐', Array.isArray(btns) && btns.length === 4, JSON.stringify(btns));
  const hasRes = (btns || []).some(b => b.includes('同步电脑里的资源'));
  ok('新增「同步电脑里的资源」按钮', hasRes);
  const prim = await ev("Array.from(document.querySelectorAll('.topbar button.btn-primary')).map(b=>b.textContent.trim())");
  ok('主按钮只有「同步收藏夹」', Array.isArray(prim) && prim.length === 1 && prim[0].includes('同步收藏夹'), JSON.stringify(prim));
  const tabs = await ev("Array.from(document.querySelectorAll('.tabs .tab')).map(t=>t.dataset.tab)");
  ok('导航含视频理解库', Array.isArray(tabs) && tabs.includes('vlm'), JSON.stringify(tabs));

  /* ── 主工作区：默认「待处理」+ 选择器语义 ── */
  await ev("go('pipe')");
  for (let i = 0; i < 20; i++) {
    if (await ev("window.FL && FL.items && FL.items.length > 0")) break;
    await sleep(1000);
  }
  const f1 = await ev("FL.filter");
  ok('主区默认筛选 = 待处理', f1 === 'todo', 'FL.filter=' + f1);
  const chipOn = await ev("(Array.from(document.querySelectorAll('#fl-chips button')).find(b=>b.classList.contains('on'))||{}).textContent");
  ok('默认 chip 高亮「待处理」', String(chipOn || '').includes('待处理'), String(chipOn || '').trim());
  const kpi = await ev("({total:+document.getElementById('fl-kpi-total').textContent, todo:+document.getElementById('fl-kpi-todo').textContent, done:+document.getElementById('fl-kpi-done').textContent, fail:+document.getElementById('fl-kpi-fail').textContent})");
  ok('总览五项是真数字', kpi && kpi.total > 0, JSON.stringify(kpi));
  const nTodo = await ev("FL.items.length");
  const rowsTodo = await ev("FL.rows.length");
  ok('待处理列表与计数一致', nTodo >= rowsTodo, 'items=' + nTodo + ' rows=' + rowsTodo);
  // FL.items 永远是「本档全量」，筛选后的条数看 _flFiltered()（与渲染同一套条件）
  await ev("(Array.from(document.querySelectorAll('#fl-chips button')).find(b=>b.textContent.indexOf('全部')===0)||{}).click()");
  await sleep(700);
  const nAllF = await ev("_flFiltered().length");
  await ev("(Array.from(document.querySelectorAll('#fl-chips button')).find(b=>b.textContent.includes('待处理')&&b.textContent.indexOf('全部')<0)||{}).click()");
  await sleep(700);
  const nTodoF = await ev("_flFiltered().length");
  ok('切「全部」条数 > 待处理（隐藏≠删除）', (nAllF * 1) > (nTodoF * 1),
    '全部=' + nAllF + ' 待处理=' + nTodoF);

  const sel = async () => ev("Object.keys(FL.sel).filter(k=>FL.sel[k]).length");
  await ev("document.getElementById('fl-n4').value='4'; flSelTopN();");
  await sleep(300);
  const s4 = await sel();
  ok('主区：选择前 4 条 = 4', s4 === 4, '已选 ' + s4);
  await ev("flClearSel()"); await sleep(200);
  await ev("flSelPage()"); await sleep(300);
  const sp = await sel();
  const rr = await ev("FL.rows.length");
  ok('主区：全选当前页 = 可见行数', sp === rr, 'sel=' + sp + ' rows=' + rr);
  await ev("flClearSel()"); await sleep(200);
  ok('主区：取消选择归零', (await sel()) === 0);
  const bulkTxt = await ev("document.getElementById('fl-bulkbar').textContent");
  ok('主区批量栏已移除「视频理解」任务入口', !String(bulkTxt).includes('视频理解已') && String(bulkTxt).includes('去视频理解库'), String(bulkTxt).replace(/\s+/g, ' ').slice(0, 90));

  /* ── 视频理解库 ── */
  await ev("go('vlm')");
  for (let i = 0; i < 20; i++) {
    if (await ev("window.VL && VL.items && VL.items.length > 0")) break;
    await sleep(1000);
  }
  const vc = await ev("VL.counts");
  ok('理解库读到真实计数', vc && (vc.all > 0), JSON.stringify(vc));
  const vdef = await ev("VL.filter");
  ok('理解库默认只列「待理解」', vdef === 'todo', 'filter=' + vdef);
  const vrows = await ev("VL.rows.length");
  const vtodo = vc ? vc.todo : 0;
  ok('理解库列表 = 待理解条数（≤500 截断）', vrows === Math.min(vtodo, 500), 'rows=' + vrows + ' todo=' + vtodo);
  const badge = await ev("document.getElementById('c-vlm').textContent");
  ok('导航徽章 = 待理解数', String(badge) === String(vtodo), 'badge=' + badge);
  const vsel = async () => ev("Object.keys(VL.sel).filter(k=>VL.sel[k]).length");
  await ev("document.getElementById('vl-n4').value='4'; vlSelTopN();"); await sleep(300);
  ok('理解库：选择前 4 条 = 4', (await vsel()) === 4);
  await ev("vlSelCond('todo')"); await sleep(300);
  const vsTodos = await vsel();
  ok('理解库：选「待理解」= 全部待理解', vsTodos === vtodo, 'sel=' + vsTodos + ' todo=' + vtodo);
  await ev("vlClearSel()"); await sleep(200);
  ok('理解库：取消选择归零', (await vsel()) === 0);

  // 「开始理解」在未选时不得启动任何任务（默认不自动跑）
  const j0 = await ev("fetch('/api/douyin/vlm/state').then(r=>r.json()).then(d=>(d.job||{}).total||0)");
  await ev("vlStart('sel')"); await sleep(1200);
  const msg = await ev("document.getElementById('vl-msg').textContent");
  const j1 = await ev("fetch('/api/douyin/vlm/state').then(r=>r.json()).then(d=>(d.job||{}).total||0)");
  ok('未选择时点「开始理解」不启动任务',
    j0 === j1 && String(msg).includes('还没选任何条目'),
    'msg=' + JSON.stringify(String(msg)) + ' job ' + j0 + '->' + j1);
  const vdone = await ev("(Array.from(document.querySelectorAll('#vl-chips button')).find(b=>b.textContent.includes('已理解'))||{}).textContent");
  ok('理解库有「已理解」筛选且计数来自台账', /已理解\s*\d+/.test(String(vdone || '')), String(vdone || '').trim());

  /* ── 同步电脑里的资源：真按钮 → 真后端 ── */
  await ev("resSync()");
  let r1 = null;
  for (let i = 0; i < 40; i++) {
    await sleep(1000);
    r1 = await ev("document.getElementById('res-body').textContent");
    if (r1 && r1.includes('可修正')) break;
  }
  ok('资源对账：按钮真的调后端并回差异', !!r1 && r1.includes('磁盘证据') && r1.includes('台账')
    && r1.includes('可修正') && r1.includes('异常'), String(r1 || '').slice(0, 70));
  const shown = await ev("document.getElementById('res-card').style.display !== 'none'");
  ok('对账结果卡可见', shown === true);
  const applyEnabled = await ev("!document.getElementById('res-apply').disabled");
  ok('「确认同步」可点（要先看预览再确认）', applyEnabled === true);
  await ev("resApply()");
  let r2 = null;
  for (let i = 0; i < 40; i++) {
    await sleep(1000);
    r2 = await ev("document.getElementById('res-body').textContent");
    if (r2 && r2.includes('本次已修正')) break;
  }
  ok('确认同步走真后端并报本次修正数', !!r2 && r2.includes('本次已修正'), String(r2 || '').slice(0, 70));
  const after = await ev("document.getElementById('res-at').textContent");
  ok('同步后按钮变「已同步」（幂等提示）', String(after).includes('已同步'), String(after));

  const shot = await send('Page.captureScreenshot', { format: 'png' });
  if (shot && shot.result && shot.result.data) {
    fs.writeFileSync(SHOT, Buffer.from(shot.result.data, 'base64'));
    ok('截图已存', true, SHOT);
  } else ok('截图已存', false);

  ok('无 JS 报错', errs.length === 0, errs.slice(0, 3).join(' | '));

  const pass = results.filter(r => r[1]).length;
  console.log('\n合计: OK ' + pass + ' / FAIL ' + (results.length - pass) + '（共 ' + results.length + ' 项）');
  ws.close(); proc.kill();
  process.exit(results.length - pass === 0 ? 0 : 1);
}
main().catch(e => { console.log('崩了: ' + (e && e.stack || e)); process.exit(2); });
