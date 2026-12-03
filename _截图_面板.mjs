// 面板整页截图：Edge headless + CDP。用法: node _截图_面板.mjs <url> <outPng> [tab]
// 只做截图，不改任何东西。给「改版前 / 改版后」对比用。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9341;
const URL = process.argv[2] || 'http://127.0.0.1:9123/douyin';
const OUT = process.argv[3] || 'F:\\Temp\\douyin-panel.png';
const TAB = process.argv[4] || 'pipe';
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyshot-'));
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
  let mid = 0; const pending = new Map();
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p(m); }
  };
  const send = (method, params = {}) => new Promise(res => {
    const id = ++mid; pending.set(id, res); ws.send(JSON.stringify({ id, method, params }));
  });
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  await send('Runtime.enable'); await send('Page.enable');

  let ready = false;
  for (let i = 0; i < 40; i++) {
    const n = await ev("document.querySelectorAll('.topbar').length");
    if (n === 1) { ready = true; break; }
    await sleep(800);
  }
  if (!ready) { console.log('FAIL: 页面 30 秒未就位'); proc.kill(); process.exit(1); }

  if (TAB && TAB !== 'pipe') { await ev(`go('${TAB}')`); }
  // 等数据落地（列表/KPI 有真数字再截）
  for (let i = 0; i < 25; i++) {
    const t = await ev("(document.getElementById('fl-kpi-total')||{}).textContent");
    if (t && t !== '—') break;
    await sleep(700);
  }
  await sleep(1500);

  const h = await ev("Math.min(2400, Math.max(900, document.documentElement.scrollHeight))");
  await send('Emulation.setDeviceMetricsOverride',
    { width: 1560, height: Number(h) || 1400, deviceScaleFactor: 1, mobile: false });
  await sleep(600);
  const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
  const data = shot.result && shot.result.data;
  if (!data) { console.log('FAIL: 截图无数据'); proc.kill(); process.exit(1); }
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  fs.writeFileSync(OUT, Buffer.from(data, 'base64'));
  const stat = fs.statSync(OUT);
  const title = await ev('document.title');
  console.log('OK ' + OUT + '  ' + stat.size + ' bytes  title=' + title + '  height=' + h);
  ws.close(); proc.kill();
  process.exit(0);
}
main().catch(e => { console.log('FAIL: ' + e.message); process.exit(1); });
