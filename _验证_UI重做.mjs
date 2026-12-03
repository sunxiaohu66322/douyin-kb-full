// UI 重做验收：Edge headless + CDP 打开 /douyin，逐项真点击、真读数、真实截图。
// 用法: node _验证_UI重做.mjs [url]
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9336;
const URL = process.argv[2] || 'http://127.0.0.1:9100/douyin';
const SHOT = 'F:\\Temp\\douyin-ui-redesign.png';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
const ok = (n, pass, note = '') => { results.push([n, pass, note]); console.log((pass ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : '')); };

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyui-'));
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
      errs.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 200));
    if (m.method === 'Runtime.exceptionThrown')
      errs.push('EXCEPTION ' + JSON.stringify(m.params.exceptionDetails || {}).slice(0, 200));
  };
  const send = (method, params = {}) => new Promise(res => {
    const id = ++mid; pending.set(id, res); ws.send(JSON.stringify({ id, method, params }));
  });
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result && r.result.exceptionDetails) return { __err: r.result.exceptionDetails.text };
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  await send('Runtime.enable'); await send('Page.enable');

  // ⚠️ 必须等导航真正落地：CDP 连上时上下文可能还是 about:blank
  // （2026-10-19 实测踩到：前 7 项断言全在空白页上跑，全部假失败）
  let ready = false;
  for (let i = 0; i < 30; i++) {
    const u = await ev("location.href");
    if (typeof u === 'string' && u.includes('/douyin')) {
      const has = await ev("document.querySelectorAll('.topbar').length");
      if (has === 1) { ready = true; break; }
    }
    await sleep(1000);
  }
  ok('页面导航到位（非 about:blank）', ready);
  await sleep(4000);   // 再等首屏数据（台账 + 收藏夹清单）拉完
  for (let i = 0; i < 20; i++) {           // 等列表真正出数据
    if ((await ev("document.querySelectorAll('#fl-items .flrow').length")) > 0) break;
    await sleep(1000);
  }

  // ① 顶栏：主按钮唯一且显眼
  ok('顶栏存在（sticky）', await ev("!!document.querySelector('.topbar')") === true);
  ok('「同步收藏夹」是主按钮', await ev("(()=>{var b=[...document.querySelectorAll('.topbar button')].find(x=>x.textContent.includes('同步收藏夹'));return !!b && b.classList.contains('btn-primary') && b.classList.contains('btn-lg');})()") === true);
  ok('「刷新列表」与同步分开', await ev("(()=>{var bs=[...document.querySelectorAll('.topbar button')].map(b=>b.textContent.trim());return bs.includes('刷新列表') && bs.includes('＋ 手动添加视频');})()") === true);
  ok('登录/同步状态可见', await ev("(()=>{var a=document.getElementById('p-ck'),b=document.getElementById('fs-badge');return !!a && !!b && a.textContent.trim().length>2;})()") === true);

  // ② KPI：真实数字（不是占位破折号）
  const kpi = await ev("['fl-kpi-total','fl-kpi-todo','fl-kpi-doing','fl-kpi-fail','fl-kpi-done'].map(i=>(document.getElementById(i)||{}).textContent)");
  ok('总览五项已填真实数字', Array.isArray(kpi) && kpi.every(v => v && v !== '—'), JSON.stringify(kpi));

  // ③ 搜索框（唯一一个，不在筛选条里重复）
  ok('主区搜索框唯一（视频库那只已改名区分）', await ev("document.querySelectorAll('#p-pipe input[placeholder*=\"搜标题\"]').length") === 1
    && await ev("[...document.querySelectorAll('input')].filter(i=>i.placeholder.includes('搜标题')).length") <= 2);
  const before = await ev("document.querySelectorAll('#fl-items .flrow').length");
  await ev("(()=>{var i=document.getElementById('fl-search');i.value='__不可能命中的词__';i.dispatchEvent(new Event('input'));})()");
  await sleep(2500);
  const after = await ev("document.querySelectorAll('#fl-items .flrow').length");
  ok('搜索真的过滤列表', before > 0 && after === 0, `${before} → ${after}`);
  await ev("(()=>{var i=document.getElementById('fl-search');i.value='';i.dispatchEvent(new Event('input'));})()");
  await sleep(2500);

  // ④ 状态筛选：数量来自真实数据，切换后列表一致
  const chips = await ev("[...document.querySelectorAll('#fl-chips button')].map(b=>b.textContent.trim())");
  ok('状态筛选含 全部/待处理/处理中/部分失败/全部完成',
    ['全部', '待处理', '处理中', '部分失败', '全部完成'].every(k => (chips || []).some(c => c.startsWith(k))), (chips || []).join(' | '));
  const nums = await ev("[...document.querySelectorAll('#fl-chips button')].map(b=>parseInt((b.textContent.match(/(\\d+)$/)||[])[1]||'-1',10))");
  ok('筛选项都带真实数量', Array.isArray(nums) && nums.every(n => n >= 0), JSON.stringify(nums));

  // ⑤ 选择范围：全选当前页 / 前 N 条 / 取消
  await ev("document.querySelector('#fl-chips button').click()"); await sleep(1200);
  const visRows = await ev("document.querySelectorAll('#fl-items .flrow').length");
  await ev("flSelPage()"); await sleep(600);
  const sel1 = await ev("Object.keys(FL.sel).filter(k=>FL.sel[k]).length");
  ok('全选当前页 = 可见行数', visRows > 0 && sel1 === visRows, `可见 ${visRows} / 已选 ${sel1}`);
  await ev("flClearSel()"); await sleep(400);
  ok('取消选择归零', await ev("Object.keys(FL.sel).filter(k=>FL.sel[k]).length") === 0);
  await ev("(()=>{document.getElementById('fl-n4').value=4;})()");
  await ev("flSelTopN()"); await sleep(800);
  const sel4 = await ev("Object.keys(FL.sel).filter(k=>FL.sel[k]).length");
  ok('选择前 4 条 = 4', sel4 === 4, '已选 ' + sel4);
  const hl = await ev("document.querySelectorAll('#fl-items .flrow.sel').length");
  ok('选中行与列表高亮一致', hl === sel4, `高亮 ${hl}`);
  await ev("flClearSel()"); await sleep(300);

  // ⑥ 批量栏：按钮齐全且都接真后端函数
  const bulk = await ev("[...document.querySelectorAll('#fl-bulkbar button')].map(b=>b.textContent.trim())");
  ok('批量栏六项齐全', ['下载视频', '生成转写', '视频理解', '生成知识文档', '导入 Obsidian', '重试失败阶段']
    .every(k => (bulk || []).some(b => b.includes(k))), (bulk || []).join(' | '));
  ok('批量/同步/刷新都指向真实函数',
    await ev("['flBulkDo','flSelTopN','flSelFiltered','flSelCond','favSync','refreshAll','flLoad','manualAdd'].every(f=>typeof window[f]==='function')") === true);

  // ⑦ 手动添加弹窗真能开
  await ev("manualAdd()"); await sleep(500);
  ok('「手动添加视频」弹窗可开', await ev("getComputedStyle(document.getElementById('ma-overlay')).display") !== 'none');
  await ev("maClose()"); await sleep(300);

  // ⑧ 次级区域：默认收起、能展开；次级 tab 能切
  const folds = await ev("[...document.querySelectorAll('#p-pipe details.fold')].map(d=>d.open)");
  ok('次级折叠区默认收起', Array.isArray(folds) && folds.length >= 2 && folds.every(o => o === false), JSON.stringify(folds));
  await ev("document.querySelectorAll('#p-pipe details.fold')[1].querySelector('summary').click()"); await sleep(400);
  ok('「采集设置」能展开', await ev("document.querySelectorAll('#p-pipe details.fold')[1].open") === true);
  const tabs = await ev("[...document.querySelectorAll('.tabs .tab')].map(b=>b.textContent.replace(/\\s+/g,' ').trim())");
  ok('导航分区：主区 + 次级分组', Array.isArray(tabs) && tabs.length === 5 && (await ev("!!document.querySelector('.tab-sep')")) === true, tabs.join(' | '));
  await ev("go('mon')"); await sleep(900);
  ok('切到次级「处理队列·历史·环境」', await ev("document.getElementById('p-mon').classList.contains('on') && !document.getElementById('p-pipe').classList.contains('on')") === true);
  await ev("go('pipe')"); await sleep(600);
  ok('切回主区「收藏视频」', await ev("document.getElementById('p-pipe').classList.contains('on')") === true);

  // ⑨ 结构一致性：旧重复控制条已消失
  ok('页面只剩一份「开始挂机采集」', await ev("[...document.querySelectorAll('button')].filter(b=>b.textContent.includes('开始挂机采集')).length") === 1);
  ok('页面只剩一份「全选当前页」', await ev("[...document.querySelectorAll('button')].filter(b=>b.textContent.includes('全选当前页')).length") === 1);

  // ⑩ 无 JS 报错 + 截图
  ok('浏览器无 JS 报错', errs.length === 0, errs.slice(0, 2).join(' | '));
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  if (shot.result && shot.result.data) {
    fs.writeFileSync(SHOT, Buffer.from(shot.result.data, 'base64'));
    ok('截图已保存', fs.existsSync(SHOT), SHOT + ' ' + fs.statSync(SHOT).size + 'B');
  } else ok('截图', false, 'captureScreenshot 无返回');

  const fail = results.filter(r => !r[1]).length;
  console.log(`\n合计: OK ${results.length - fail} / FAIL ${fail}`);
  ws.close(); proc.kill();
  process.exit(fail ? 1 : 0);
}
main().catch(e => { console.log('FATAL', e && e.stack || e); process.exit(1); });
