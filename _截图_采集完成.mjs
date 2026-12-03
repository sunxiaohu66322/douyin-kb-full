// 截「采集完成」档的实际画面（真浏览器）。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9349;
const URL = 'http://127.0.0.1:9123/douyin';
const OUT = 'G:\\Users\\Administrator\\Documents\\deepseek-harness\\default-workspace\\重建车间\\_截图-采集完成列表.png';
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyshot-'));
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
    '--force-device-scale-factor=1', '--window-size=1560,1400', URL], { stdio: 'ignore' });
  let page = null;
  for (let i = 0; i < 40; i++) {
    await sleep(700);
    try { const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; } catch (e) {}
  }
  if (!page) { console.log('FAIL CDP'); proc.kill(); process.exit(1); }
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 8000); ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
  let id = 0; const pend = new Map();
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async x => (await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true })).result?.result?.value;
  await send('Runtime.enable'); await send('Page.enable');
  await sleep(9000);
  await ev(`(()=>{const b=[...document.querySelectorAll('#fl-chips button')].find(x=>x.textContent.includes('采集完成')); if(b) b.click();})()`);
  await sleep(2500);
  console.log('行数', await ev(`document.querySelectorAll('#fl-items .flrow').length`));
  console.log('按钮', await ev(`[...document.querySelectorAll('#fl-items .flrow')[0].querySelectorAll('.flacts .btn')].map(b=>b.textContent.trim()).join(' ')`));
  const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
  fs.writeFileSync(OUT, Buffer.from(shot.result.data, 'base64'));
  console.log('已保存', OUT, fs.statSync(OUT).size, 'bytes');
  ws.close(); proc.kill();
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
