// 结构探针：页面到底有几个列表、当前显示哪个、收藏列表为什么 0 行。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9347;
const URL = 'http://127.0.0.1:9123/douyin';
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyst-'));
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

  let id = 0; const pending = new Map(); const errs = [];
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.method === 'Runtime.exceptionThrown') errs.push(m.params.exceptionDetails?.text + ' :: ' + (m.params.exceptionDetails?.exception?.description || '').slice(0, 200));
    if (m.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(m.params.type))
      errs.push('console.' + m.params.type + ': ' + m.params.args.map(a => a.value || a.description || '').join(' ').slice(0, 200));
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  };
  const send = (method, params = {}) => new Promise(res => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async expr => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result?.exceptionDetails) return '__ERR__ ' + r.result.exceptionDetails.text;
    return r.result?.result?.value;
  };

  await send('Runtime.enable');
  await sleep(9000);

  console.log('=== 所有 pane（id / 是否可见 / 子行数）===');
  console.log(await ev(`[...document.querySelectorAll('[id^="p-"]')].map(e=>e.id+' visible='+(e.offsetParent!==null)+' rows='+e.querySelectorAll('tr').length).join('\\n')`));

  console.log('\n=== 所有 chips 容器 ===');
  console.log(await ev(`[...document.querySelectorAll('[id*="chip"],[class*="chip"]')].map(e=>e.id||e.className).slice(0,10).join(' , ')`));
  console.log(await ev(`[...document.querySelectorAll('[id*="chip"]')].map(e=>e.id+' => '+[...e.querySelectorAll('button')].map(b=>b.textContent.trim()).join('|')).join('\\n')`));

  console.log('\n=== #fl-items 状态 ===');
  console.log(await ev(`(()=>{const e=document.getElementById('fl-items'); if(!e) return '不存在'; return 'tag='+e.tagName+' rows='+e.querySelectorAll('tr').length+' htmlLen='+e.innerHTML.length+' head='+e.innerHTML.slice(0,200);})()`));

  console.log('\n=== FL 对象 ===');
  console.log(await ev(`(typeof FL==='object') ? Object.keys(FL).map(k=>k+'='+(Array.isArray(FL[k])?('arr['+FL[k].length+']'):String(FL[k]).slice(0,30))).join('\\n') : 'FL 未定义'`));

  console.log('\n=== 当前导航状态 ===');
  console.log(await ev(`'hash='+location.hash+'  activeTab='+(document.querySelector('.tab.active,.tabs button.active')?.textContent||'?')+'  activePane='+([...document.querySelectorAll('[id^="p-"]')].find(e=>e.offsetParent!==null)?.id||'?')`));

  console.log('\n=== 直接调接口看返回 ===');
  console.log(await ev(`fetch('/api/douyin/favlist?folder=ai&page=1&size=3').then(r=>r.json()).then(j=>'ok='+j.ok+' matched='+j.matched+' items='+(j.items||[]).length+' counts='+JSON.stringify(j.counts))`));

  console.log('\n=== 页面报错 ===');
  console.log(errs.length ? errs.slice(0, 12).join('\n') : '(无)');

  ws.close(); proc.kill();
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
