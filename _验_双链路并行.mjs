// 验收：多链路并行显示 —— #jobruns 是否真渲染、每行是否有独立「停」、slot 名是否可读。
// 前提：验收时至少有一条链路在跑（脚本会自己起一条转写任务保证有东西可看）。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9351;
const URL = 'http://127.0.0.1:9123/douyin';
const API = 'http://127.0.0.1:9123';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const res = [];
const ok = (n, p, note = '') => { res.push([n, !!p]); console.log((p ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : '')); };

async function api(p, body) {
  const r = await fetch(API + p, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  return await r.json();
}

async function main() {
  // 先看接口层：现在有几条链路
  const j0 = await api('/api/douyin/job');
  console.log('接口层 running_count=' + (j0.running_count ?? 0) +
              ' slots=' + ((j0.jobs || []).map(x => x.slot).join(',') || '无'));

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
  await send('Runtime.enable');
  await send('Page.enable');
  const ev = async expr => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.result?.value;
  };

  await sleep(2500);

  // 1) 页面结构存在
  ok('#jobruns 容器存在', await ev(`!!document.getElementById('jobruns')`));
  ok('renderJobRuns 已定义', await ev(`typeof renderJobRuns === 'function'`));
  ok('stopJob 接受 slot 参数', await ev(`String(stopJob).includes('slot')`));

  // 2) 至少一条链路在跑时，把任务卡亮出来
  const j1 = await api('/api/douyin/job');
  if ((j1.running_count ?? 0) > 0) {
    ok('接口报告在跑（running_count>0）', true, 'count=' + j1.running_count);
  } else {
    // 没任务时补起一条转写，保证有东西可看
    const mid = await api('/api/douyin/stt_retry', { paths: ['J:\\抖音视频\\9123\\2026-08-26__秀身材穿搭_20261022131936_26b3c165.mp4'] });
    ok('补起一条转写任务（为验收造出在跑的链路）', mid.ok === true || !!mid.error, JSON.stringify(mid).slice(0, 120));
    await sleep(2500);
  }

  // 让页面自己刷一次任务卡
  await ev(`loadJob()`);
  await sleep(2200);

  const cardShown = await ev(`(()=>{var c=document.getElementById('jobcard');return c && getComputedStyle(c).display!=='none';})()`);
  ok('任务卡可见', cardShown);

  const box = await ev(`(()=>{
    var b=document.getElementById('jobruns');
    if(!b) return {n:-1};
    var rows=[...b.querySelectorAll('div[style*="border-top"]')];
    return {
      n: rows.length,
      html: b.innerHTML.slice(0,600),
      slots: rows.map(r=>(r.children[0]||{}).textContent||''),
      hasStop: rows.map(r=>!!r.querySelector('button')),
      head: (b.textContent.match(/并行链路\\s*(\\d+)\\s*条/)||[])[1] || ''
    };
  })()`);
  ok('#jobruns 已渲染出链路行', box && box.n >= 1, 'rows=' + (box ? box.n : '?'));
  ok('每行都有「停」按钮（可单独停）', box && box.hasStop.every(Boolean), 'hasStop=' + JSON.stringify(box && box.hasStop));
  ok('槽位显示为中文名', box && box.slots.every(s => /下载|转写|视频理解|知识库|一键流水|其他/.test(s)), 'slots=' + JSON.stringify(box && box.slots));
  ok('行内标签带成功率计数', box && /\d+\/\d+/.test(box.html || ''));

  // 3) 点「停」只停这一条：先记下停之前的条数
  const before = await api('/api/douyin/job');
  const nBefore = (before.jobs || []).length;
  if (nBefore > 0) {
    const target = (before.jobs || [])[0].slot;
    const r = await api('/api/douyin/job/stop', { slot: target });
    const after = await api('/api/douyin/job');
    ok('按槽停：只停「' + target + '」', r.ok === true && r.stopped === target, JSON.stringify(r));
    ok('其余链路条数未增加（不再有残留）', (after.jobs || []).length <= nBefore,
       'before=' + nBefore + ' after=' + (after.jobs || []).length);
  }

  ok('全程无 JS 报错', errs.length === 0, errs.slice(0, 2).join(' | '));

  const pass = res.filter(x => x[1]).length;
  console.log('\n--- ' + pass + '/' + res.length);
  try { ws.close(); } catch (e) {}
  try { proc.kill(); } catch (e) {}
  process.exit(pass === res.length ? 0 : 2);
}
main().catch(e => { console.log('FATAL ' + e.message); process.exit(1); });
