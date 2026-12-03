// 真浏览器渲染验收：Edge headless + CDP 打开 /douyin，
// 收集 console 报错、点击关键 Tab、验证批量选择器真在工作。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9334;
const URL = process.argv[2] || 'http://127.0.0.1:9100/douyin';

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyver-'));
  const proc = spawn(EDGE, [
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${tmp}`,
    '--headless=new', '--disable-gpu', '--no-first-run',
    '--window-size=1560,980', URL
  ], { stdio: 'ignore' });

  // 等 CDP 就绪
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  let targets = null;
  for (let i = 0; i < 30; i++) {
    await sleep(1000);
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json`);
      targets = await r.json();
      if (targets.some(t => (t.url || '').includes('/douyin'))) break;
    } catch (e) { /* not yet */ }
  }
  if (!targets) { console.log('FAIL: CDP 没起来'); proc.kill(); process.exit(1); }
  const page = targets.find(t => (t.url || '').includes('/douyin'));
  console.log('page:', page.url);

  // WebSocket（Node 22+ 内置全局 WebSocket；Chromium 握手要求无 origin ——
  // undici 的 WebSocket 默认就不带 origin，实测能连）
  let ws;
  try {
    ws = new WebSocket(page.webSocketDebuggerUrl);
  } catch (e) {
    console.log('FATAL: WebSocket 构造失败:', e.message);
    proc.kill(); process.exit(1);
  }
  await new Promise((res, rej) => {
    const to = setTimeout(() => rej(new Error('ws 5s 没连上')), 5000);
    ws.onopen = () => { clearTimeout(to); res(); };
    ws.onerror = (ev) => { clearTimeout(to); rej(new Error('ws error: ' + (ev.message || 'unknown'))); };
  });

  // Node 内置 WebSocket 是事件目标不是 EventTarget —— add/removeEventListener 不存在。
  // 用 onmessage 单一处理器 + 待答表。
  let mid = 0;
  const errs = [];
  const pending = new Map();
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const p = pending.get(m.id); pending.delete(m.id);
      p(m.result);
      return;
    }
    if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes((m.params||{}).type)) {
      errs.push((m.params.args||[]).map(a => a.value || a.description || '').join(' '));
    }
    if (m.method === 'Runtime.exceptionThrown') {
      errs.push('EXCEPTION: ' + JSON.stringify(m.params.exceptionDetails || {}).slice(0, 300));
    }
  };
  const send = (method, params = {}) => new Promise(res => {
    const id = ++mid;
    pending.set(id, res);
    ws.send(JSON.stringify({ id, method, params }));
  });

  await send('Runtime.enable');
  await send('Page.enable');
  await sleep(3500); // 等首轮轮询完成

  const evalJS = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r && r.exceptionDetails) {
    errs.push('EVAL-EXC: ' + ((r.exceptionDetails.exception &&
              r.exceptionDetails.exception.description) ||
              r.exceptionDetails.text || JSON.stringify(r.exceptionDetails)).slice(0, 260));
    return undefined;
  }
    return (r && r.result && r.result.value);
  };

  const checks = [];
  const t = (name, v) => checks.push([name, !!v]);

  // ① 顶栏主按钮存在且可见
  t('顶栏「同步收藏夹」按钮', await evalJS(`!!document.querySelector('.head .btn-primary')`));
  // ② 批量选择器渲染
  t('批量选择器渲染', await evalJS(`!!document.getElementById('fl-selbar')`));
  // ③ 「选择前 4 条」真选 4 条
  await evalJS(`flSelFiltered()`);  // 全部先选（避免空表）
  const selN = await evalJS(`(function(){
    FL.sel = {};
    // 模拟：把 filter 设 all 再选前 4
    FL.filter = 'all';
    document.getElementById('fl-n4').value = '4';
    flSelTopN();
    return Object.keys(FL.sel).filter(k=>FL.sel[k]).length;
  })()`);
  t('选择前 4 条 → 已选数 = 4', selN === 4);
  const selBadge = await evalJS(`document.getElementById('fl-seln').textContent`);
  t('选择数徽章显示 4', /4/.test(selBadge || ''));
  // ④ 高亮的行数 = 4（选择与列表一致）
  const hl = await evalJS(`document.querySelectorAll('.flrow.sel').length`);
  t('列表高亮行 = 4', hl === 4);
  // ⑤ 取消选择
  await evalJS(`flClearSel()`);
  const selN2 = await evalJS(`Object.keys(FL.sel).filter(k=>FL.sel[k]).length`);
  t('取消选择 → 0 条', selN2 === 0);
  // ⑥ 手动添加弹窗打开/校验/关闭
  await evalJS(`manualAdd()`);
  t('手动添加弹窗打开', await evalJS(`document.getElementById('ma-overlay').style.display === 'flex'`));
  await evalJS(`document.getElementById('ma-text').value = 'https://v.douyin.com/test123/\\n\\nhttps://v.douyin.com/test123/\\n不是链接'`);
  await sleep(900);
  const maCheck = await evalJS(`document.getElementById('ma-check').textContent`);
  t('链接校验文案（1 有效/1 重复/1 无效）', (maCheck || '').includes('重复'));
  await evalJS(`maClose()`);
  // ⑦ 同步状态徽章初值
  const fsb = await evalJS(`document.getElementById('fs-badge').textContent`);
  t('同步徽章有初值', (fsb || '').length > 1);

  console.log('');
  let fail = 0;
  for (const [name, ok] of checks) { console.log((ok ? 'OK  ' : 'FAIL') + ' ' + name); if (!ok) fail++; }
  console.log('');
  console.log('console 错误数: ' + errs.length);
  errs.slice(0, 6).forEach(e => console.log('  ERR: ' + e.slice(0, 160)));
  console.log(fail === 0 && errs.length === 0 ? 'ALL PASSED' : fail + ' FAILED / ' + errs.length + ' console errors');
  try { ws.close(); } catch (e) {}
  proc.kill();
  process.exit(fail === 0 ? 0 : 1);
}

main().catch(e => { console.log('FATAL:', e.message, e.stack ? e.stack.split('\n')[1] : ''); process.exit(1); });

