// 验收：列表能否真渲染、行内按钮是否齐全不被裁、点标题播放、点字幕弹全文。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9348;
const URL = 'http://127.0.0.1:9123/douyin';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const res = [];
const ok = (n, p, note = '') => { res.push([n, !!p]); console.log((p ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : '')); };

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyv-'));
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
    '--window-size=1560,1200', URL], { stdio: 'ignore' });

  let page = null;
  for (let i = 0; i < 40; i++) {
    await sleep(700);
    try {
      const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      page = ts.find(t => (t.url || '').includes('/douyin'));
      if (page) break;
    } catch (e) {}
  }
  if (!page) { console.log('FAIL: CDP 没起来'); proc.kill(); process.exit(1); }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws 超时')), 8000); ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
  let id = 0; const pend = new Map(); const errs = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.method === 'Runtime.exceptionThrown') errs.push((m.params.exceptionDetails?.text || '') + ' ' + (m.params.exceptionDetails?.exception?.description || '').slice(0, 160));
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errs.push('console.error: ' + m.params.args.map(a => a.value || a.description || '').join(' ').slice(0, 160));
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async x => { const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true }); if (r.result?.exceptionDetails) return '__ERR__ ' + r.result.exceptionDetails.text; return r.result?.result?.value; };

  await send('Runtime.enable');
  const t0 = Date.now();
  let rows = 0;
  for (let i = 0; i < 45; i++) {
    await sleep(1000);
    rows = await ev(`document.querySelectorAll('#fl-items .flrow').length`);
    if (rows > 0) break;
  }
  ok('列表在 45 秒内渲染出行', rows > 0, `行数=${rows} 用时=${((Date.now() - t0) / 1000).toFixed(1)}s`);

  console.log('\n筛选档：', await ev(`[...document.querySelectorAll('#fl-chips button')].map(b=>b.textContent.trim()).join(' | ')`));

  await ev(`(()=>{const b=[...document.querySelectorAll('#fl-chips button')].find(x=>/采集完成|已就绪|全部/.test(x.textContent)); if(b) b.click();})()`);
  await sleep(1500);
  const rows2 = await ev(`document.querySelectorAll('#fl-items .flrow').length`);
  ok('筛选后仍有行', rows2 > 0, `行数=${rows2}`);

  console.log('\n第一行按钮：', await ev(`[...document.querySelectorAll('#fl-items .flrow')[0].querySelectorAll('.flacts .btn')].map(b=>b.textContent.trim()+'|t='+b.title).join('  ;  ')`));

  const btnTexts = await ev(`[...document.querySelectorAll('#fl-items .flrow')[0].querySelectorAll('.flacts .btn')].map(b=>b.textContent.trim())`);
  ok('行内有「字幕」按钮', (btnTexts || []).some(t => t.includes('字幕')), JSON.stringify(btnTexts));
  ok('行内有「播放」或「抖音」按钮', (btnTexts || []).some(t => t.includes('播放') || t.includes('抖音')));

  const clipOk = await ev(`(()=>{const a=document.querySelector('#fl-items .flrow .flacts'); if(!a) return 'no-act'; return a.scrollWidth<=a.clientWidth+2;})()`);
  const clipNum = await ev(`(()=>{const a=document.querySelector('#fl-items .flrow .flacts'); return a? a.scrollWidth+'/'+a.clientWidth : 'no';})()`);
  ok('操作列未被裁切', clipOk === true, String(clipNum));

  ok('标题不再是抖音外链', await ev(`(()=>{const a=document.querySelector('#fl-items .flrow .fltitle'); return a && a.getAttribute('href')==='#' && /flPlay/.test(a.getAttribute('onclick')||'');})()`));

  // 点标题：覆写 window.open 捕获目标，再看 flPlay 是否真的走了播放分支
  const playTarget = await ev(`(()=>{
    const orig = window.open; let got = null;
    window.open = function(u){ got = u; return null; };
    const a = document.querySelector('#fl-items .flrow .fltitle');
    a.click();
    window.open = orig;
    return got;
  })()`);
  ok('点标题触发播放/打开', playTarget !== null && playTarget !== '', String(playTarget).slice(0, 70));
  ok('播放目标指向本地 play 接口或抖音', /\/api\/douyin\/play\?p=/.test(String(playTarget)) || /douyin\.com\/video\//.test(String(playTarget)), '');

  // 点字幕按钮 → 抽屉
  const drawer = await ev(`(async()=>{
    const btns=[...document.querySelectorAll('#fl-items .flrow')[0].querySelectorAll('.flacts .btn')];
    const b=btns.find(x=>x.textContent.includes('字幕'));
    if(!b) return 'no-btn';
    b.click();
    await new Promise(r=>setTimeout(r,4000));
    const d=document.querySelector('.drawer-body, #drawer, .drawer');
    return d ? ('len='+d.textContent.trim().length+' head='+d.textContent.trim().slice(0,80)) : 'no-drawer';
  })()`);
  ok('点「字幕」弹出字幕内容', /len=\d+/.test(String(drawer)) && !/len=0/.test(String(drawer)) && !/失败|不存在/.test(String(drawer)), String(drawer).slice(0, 130));

  console.log('\n页面报错：', errs.length ? errs.slice(0, 6).join('\n') : '(无)');
  ok('无 JS 报错', errs.filter(e => !/loadOverview|outdir/.test(e)).length === 0);

  console.log('\n通过 ' + res.filter(r => r[1]).length + '/' + res.length);
  ws.close(); proc.kill();
  process.exit(res.every(r => r[1]) ? 0 : 1);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
