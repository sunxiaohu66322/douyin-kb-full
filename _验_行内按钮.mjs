// 只读探针：看「采集完成」列表里每一行到底渲染出了什么按钮。
// 用法: node _验_行内按钮.mjs
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9346;
const URL = 'http://127.0.0.1:9123/douyin';
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dybtn-'));
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
    '--window-size=1560,1200', URL], { stdio: 'ignore' });

  let page = null;
  for (let i = 0; i < 40; i++) {
    await sleep(800);
    try {
      const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      page = ts.find(t => (t.url || '').includes('/douyin'));
      if (page) break;
    } catch (e) {}
  }
  if (!page) { console.log('FAIL: CDP 没起来'); proc.kill(); process.exit(1); }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    const to = setTimeout(() => rej(new Error('ws 超时')), 8000);
    ws.onopen = () => { clearTimeout(to); res(); };
    ws.onerror = () => { clearTimeout(to); rej(new Error('ws error')); };
  });

  let id = 0;
  const pending = new Map();
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  };
  const send = (method, params = {}) => new Promise(res => {
    const i = ++id; pending.set(i, res);
    ws.send(JSON.stringify({ id: i, method, params }));
  });
  const evalJs = async expr => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result?.exceptionDetails) return { __err: r.result.exceptionDetails.text };
    return r.result?.result?.value;
  };

  await send('Runtime.enable');
  await sleep(6000);   // 等列表真加载

  console.log('=== 页面上所有筛选档文案 ===');
  console.log(await evalJs(`[...document.querySelectorAll('#fl-chips button, .fl-chips button, [id*="chip"] button')].map(b=>b.textContent.trim()).join(' | ') || '(没找到 chips 容器)'`));

  console.log('\n=== 表格行数 ===');
  console.log(await evalJs(`document.querySelectorAll('#fl-items tbody tr, #fl-items tr, #flList tr').length`));

  console.log('\n=== 点「采集完成」档 ===');
  console.log(await evalJs(`(()=>{
    const b=[...document.querySelectorAll('button')].find(x=>x.textContent.trim().startsWith('采集完成'));
    if(!b) return '找不到该按钮';
    b.click(); return 'clicked: '+b.textContent.trim();
  })()`));
  await sleep(2500);

  console.log('\n=== 点完后行数 ===');
  console.log(await evalJs(`document.querySelectorAll('#fl-items tr').length`));

  console.log('\n=== 第一行 outerHTML（前 1600 字）===');
  console.log(await evalJs(`(document.querySelector('#fl-items tr')||{}).outerHTML?.slice(0,1600) || '(空)'`));

  console.log('\n=== 第一行里所有可点元素 ===');
  console.log(await evalJs(`(()=>{
    const tr=document.querySelector('#fl-items tr'); if(!tr) return '(空)';
    return [...tr.querySelectorAll('a,button,[onclick]')].map((e,i)=>
      i+': <'+e.tagName.toLowerCase()+'> text="'+e.textContent.trim().slice(0,14)+'"'
      +(e.getAttribute('href')?' href="'+e.getAttribute('href').slice(0,60)+'"':'')
      +(e.getAttribute('title')?' title="'+e.getAttribute('title')+'"':'')
      +(e.getAttribute('onclick')?' onclick="'+e.getAttribute('onclick').slice(0,50)+'"':'')
    ).join('\\n');
  })()`));

  console.log('\n=== 全局函数是否存在 ===');
  console.log(await evalJs(`['flSrt','cpPath','flFolder','flPlay','playVid','showSrt'].map(n=>n+'='+(typeof window[n])).join('  ')`));

  ws.close(); proc.kill();
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
