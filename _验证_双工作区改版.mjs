// 双工作区改版验收：Edge headless + CDP，真点击 / 真读数 / 真截图。
// 用法: node _验证_双工作区改版.mjs [url]
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9342;
const URL = process.argv[2] || 'http://127.0.0.1:9123/douyin';
const SHOT = 'F:\\Temp\\panel-after.png';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
const ok = (n, pass, note = '') => {
  results.push([n, !!pass, note]);
  console.log((pass ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : ''));
};

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dy2w-'));
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
    '--window-size=1560,1100', URL], { stdio: 'ignore' });

  let page = null;
  for (let i = 0; i < 40; i++) {
    await sleep(800);
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json`);
      const ts = await r.json();
      page = ts.find(t => (t.url || '').includes('/douyin'));
      if (page) break;
    } catch (e) { /* wait */ }
  }
  if (!page) { console.log('FAIL: CDP 没起来'); proc.kill(); process.exit(1); }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    const to = setTimeout(() => rej(new Error('ws 超时')), 8000);
    ws.onopen = () => { clearTimeout(to); res(); };
    ws.onerror = () => { clearTimeout(to); rej(new Error('ws error')); };
  });
  let mid = 0; const pending = new Map(); const errs = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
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
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result && r.result.exceptionDetails) return { __err: String(r.result.exceptionDetails.text) };
    return r.result && r.result.result ? r.result.result.value : undefined;
  };
  await send('Runtime.enable'); await send('Page.enable');

  let ready = false;
  for (let i = 0; i < 40; i++) {
    if (await ev("document.querySelectorAll('.topbar').length") === 1) { ready = true; break; }
    await sleep(800);
  }
  ok('页面就位', ready);
  if (!ready) { proc.kill(); process.exit(1); }
  await ev('window.confirm=function(){return true}; window.alert=function(){}');

  /* ① 导航只剩两个主工作区 */
  const tabs = await ev("Array.from(document.querySelectorAll('.tabs .tab')).map(t=>t.dataset.tab)");
  ok('主导航 = 两个主工作区', Array.isArray(tabs) && tabs.length === 2
    && tabs[0] === 'pipe' && tabs[1] === 'vlm', JSON.stringify(tabs));
  const tabTxt = await ev("Array.from(document.querySelectorAll('.tabs .tab')).map(t=>t.textContent.trim())");
  ok('主标签文字带 ①② 编号', String((tabTxt || []).join('')).includes('①') && String((tabTxt || []).join('')).includes('②'),
    JSON.stringify(tabTxt));

  /* ② 更多工具菜单 */
  const menuHidden0 = await ev("document.getElementById('more-menu').hidden");
  ok('「更多工具」默认收起', menuHidden0 === true);
  const nMenu = await ev("document.querySelectorAll('#more-menu [data-tab]').length");
  ok('菜单里 6 个老入口都在', nMenu === 6, 'n=' + nMenu);
  const menuTabs = await ev("Array.from(document.querySelectorAll('#more-menu [data-tab]')).map(b=>b.dataset.tab)");
  ok('六个入口齐全', ['quick', 'blog', 'kb', 'lib', 'solo', 'mon'].every(k => (menuTabs || []).includes(k)),
    JSON.stringify(menuTabs));

  /* ③ 顶栏收敛：只留「同步收藏夹」一个主按钮 */
  const topBtns = await ev("Array.from(document.querySelectorAll('.topbar button')).map(b=>b.textContent.trim())");
  ok('顶栏只剩「同步收藏夹」一个动作', Array.isArray(topBtns) && topBtns.length === 1
    && topBtns[0].includes('同步收藏夹'), JSON.stringify(topBtns));
  const prim = await ev("Array.from(document.querySelectorAll('.topbar .btn-primary')).length");
  ok('顶栏主按钮唯一', prim === 1, 'n=' + prim);

  /* ④ 采集动作搬进工作区 A 的卡头，三个都在 */
  const cardBtns = await ev("Array.from(document.querySelectorAll('#p-pipe > .card > .card-h button')).map(b=>b.textContent.trim())");
  const cb = (cardBtns || []).join('|');
  ok('卡头有三个本地动作', cb.includes('同步电脑里的资源') && cb.includes('手动添加') && cb.includes('刷新列表'),
    JSON.stringify(cardBtns));

  /* ⑤ 三步骤勾选默认全勾 + 唯一主按钮「一键执行」 */
  const steps = await ev("({dl:$('fl-st-dl').checked, srt:$('fl-st-srt').checked, kb:$('fl-st-kb').checked})");
  ok('三步默认全勾', steps && steps.dl && steps.srt && steps.kb, JSON.stringify(steps));
  const flowBtn = await ev("(function(){var b=Array.from(document.querySelectorAll('#fl-bulkbar button')).find(x=>x.textContent.includes('一键执行'));return b?b.className:null})()");
  ok('「一键执行所选步骤」是主按钮', String(flowBtn || '').includes('btn-primary'), String(flowBtn));
  const noVlmInBulk = await ev("!Array.from(document.querySelectorAll('#fl-bulkbar input[type=checkbox]')).some(c=>/理解/.test(c.parentElement.textContent))");
  ok('本页批量里没有「理解」勾选', noVlmInBulk === true);

  /* ⑥ 去重：作业队列改成收起抽屉，且和列表同源 */
  const jqTag = await ev("document.getElementById('jobq-card').tagName");
  const jqOpen = await ev("document.getElementById('jobq-card').open");
  ok('作业队列已改为默认收起的抽屉', jqTag === 'DETAILS' && jqOpen === false, jqTag + ' open=' + jqOpen);

  /* ⑦ 诊断区：一个父抽屉装四个老抽屉 */
  const diagTag = await ev("document.getElementById('diag-fold').tagName");
  const diagOpen = await ev("document.getElementById('diag-fold').open");
  const nInner = await ev("document.querySelectorAll('#diag-fold details').length");
  ok('诊断与维护是默认收起的父抽屉', diagTag === 'DETAILS' && diagOpen === false, diagTag + ' open=' + diagOpen);
  ok('里面装着 4 个老抽屉（含旧版视图）', nInner >= 4, 'n=' + nInner);

  /* ⑧ KPI 压成一行小条 */
  const kpiH = await ev("document.getElementById('fl-kpi').getBoundingClientRect().height");
  const nKpi = await ev("document.querySelectorAll('#fl-kpi .kpi').length");
  ok('总览五格真数字', nKpi === 5, 'n=' + nKpi);
  ok('总览压到一行（高 < 90px）', kpiH > 0 && kpiH < 90, 'h=' + Math.round(kpiH || 0));

  /* ⑨ 真数据：列表有内容 */
  for (let i = 0; i < 20; i++) {
    if (await ev("window.FL && FL.items && FL.items.length > 0")) break;
    await sleep(800);
  }
  const nItems = await ev("FL.items.length");
  ok('列表读到真数据', nItems > 0, 'FL.items=' + nItems);
  const kpiTotal = await ev("document.getElementById('fl-kpi-total').textContent");
  ok('总览总数不是占位符', kpiTotal && kpiTotal !== '—', 'total=' + kpiTotal);

  /* ⑩ 真点击：更多工具 → 展开 → 点「快速处理」→ 菜单收起 + 页面切走 */
  await ev("$('more-btn').click()");
  await sleep(300);
  const menuOpen = await ev("!document.getElementById('more-menu').hidden");
  ok('点「更多工具」能展开', menuOpen === true);
  await ev("Array.from(document.querySelectorAll('#more-menu [data-tab]')).find(b=>b.dataset.tab==='quick').click()");
  await sleep(600);
  const afterMenu = await ev("({hidden:document.getElementById('more-menu').hidden, pane:document.querySelector('.pane-body.on').id})");
  ok('点菜单里的入口能切页且菜单自动收起',
    afterMenu && afterMenu.hidden === true && afterMenu.pane === 'p-quick', JSON.stringify(afterMenu));

  /* ⑪ 真点击：切到视频理解库 —— 独立工作区仍在 */
  await ev("go('vlm')");
  await sleep(1200);
  const vlm = await ev("({pane:document.querySelector('.pane-body.on').id, tab:(document.querySelector('.tabs .tab.on')||{}).dataset})");
  const vlmPane = await ev("document.querySelector('.pane-body.on').id");
  ok('能切到视频理解库', vlmPane === 'p-vlm', vlmPane);
  const vlmTabsExist = await (async () => {
    for (let i = 0; i < 16; i++) {
      const n = await ev("document.querySelectorAll('#vl-tabs button').length");
      if (n > 0) return n;
      await sleep(600);
    }
    return 0;
  })();
  ok('理解库仍有自己的收藏夹选择器', vlmTabsExist > 0, 'n=' + vlmTabsExist);
  const vlmSelBtn = await ev("!!Array.from(document.querySelectorAll('#p-vlm button')).find(b=>b.textContent.includes('开始理解'))");
  ok('理解库仍有独立启动按钮', vlmSelBtn === true);

  /* ⑫ 切回主区，pane 结构完好 */
  await ev("go('pipe')");
  await sleep(800);
  const panes = await ev("Array.from(document.querySelectorAll('.pane-body')).map(p=>p.id)");
  const parents = await ev("Array.from(document.querySelectorAll('.pane-body')).map(p=>p.id+'@'+(p.parentElement.id||p.parentElement.className||p.parentElement.tagName))");
  ok('八个 pane 都还在（六个进菜单，一个没删）', Array.isArray(panes) && panes.length === 8, JSON.stringify(panes));
  ok('pane 同级、无嵌套',
    new Set((parents || []).map(s => String(s).split('@')[1])).size === 1
    && (await ev("!!document.querySelector('#p-pipe #p-vlm')")) === false, JSON.stringify(parents));

  /* ⑬ 版面顺序与首屏：顶栏 → 页签 → 总览 → 勾选/一键执行 → 列表 → 诊断 */
  const order = await ev(`(function(){
    var y=function(s){var e=document.querySelector(s);return e?Math.round(e.getBoundingClientRect().top+window.scrollY):-1;};
    return {topbar:y('.topbar'),tabs:y('.tabs'),kpi:y('#fl-kpi'),card:y('#p-pipe > .card'),
      bulk:y('#fl-bulkbar'),flow:y('#fl-bulkbar .btn-primary'),list:y('#fl-items'),
      diag:y('#diag-fold'),vh:window.innerHeight};
  })()`);
  ok('版面顺序 = 顶栏→页签→总览→勾选/一键执行→列表→诊断',
    order && order.topbar < order.tabs && order.tabs < order.kpi && order.kpi < order.card
    && order.bulk > order.card && order.flow >= order.bulk && order.list > order.flow
    && order.diag > order.list, JSON.stringify(order));
  ok('「一键执行」在首屏内、不用滚动', order && order.flow > 0 && order.flow < order.vh,
    'flow.top=' + (order || {}).flow + ' 视口高=' + (order || {}).vh);
  const hOver = await ev("document.documentElement.scrollWidth - document.documentElement.clientWidth");
  ok('没有横向溢出', hOver <= 1, 'overflowX=' + hOver);

  /* ⑭ 页面高度（改版前 2240px） */
  const h = await ev("document.documentElement.scrollHeight");
  ok('首屏高度缩短', h < 2100, 'scrollHeight=' + h + '（改版前 2240）');

  /* ⑭ 无 JS 报错 */
  ok('无 JS 报错', errs.length === 0, errs.slice(0, 4).join(' / '));

  /* 截图 */
  await send('Emulation.setDeviceMetricsOverride', { width: 1560, height: 1800, deviceScaleFactor: 1, mobile: false });
  await sleep(600);
  const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
  if (shot.result && shot.result.data) {
    fs.mkdirSync(path.dirname(SHOT), { recursive: true });
    fs.writeFileSync(SHOT, Buffer.from(shot.result.data, 'base64'));
    console.log('截图: ' + SHOT + '  ' + fs.statSync(SHOT).size + ' bytes');
  }

  const pass = results.filter(r => r[1]).length;
  console.log('\n===== ' + pass + '/' + results.length + ' 通过 =====');
  if (pass !== results.length) results.filter(r => !r[1]).forEach(r => console.log('FAIL: ' + r[0] + ' — ' + r[2]));
  ws.close(); proc.kill();
  process.exit(pass === results.length ? 0 : 1);
}
main().catch(e => { console.log('FAIL: ' + e.message); process.exit(1); });
