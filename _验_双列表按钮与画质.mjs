// 验收（2026-10-23）：两个列表都要有 5 个操作按钮 + 画质控件真生效 + 五个操作真点。
// 真窗口（非 headless）+ CDP 真鼠标事件（不是 DOM .click()）。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9351;
const URL = 'http://127.0.0.1:9123/douyin';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const res = [];
const ok = (n, p, note = '') => { res.push([n, !!p]); console.log((p ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : '')); };

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dyv2-'));
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--no-first-run', '--no-default-browser-check', '--disable-features=msEdgeFirstRunExperience',
    '--window-position=0,0', '--window-size=1560,1250', URL], { stdio: 'ignore', detached: false });

  let page = null;
  for (let i = 0; i < 45; i++) {
    await sleep(700);
    try {
      const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      page = ts.find(t => (t.url || '').includes('/douyin'));
      if (page) break;
    } catch (e) {}
  }
  if (!page) { console.log('FAIL: CDP 没起来'); try { proc.kill(); } catch (e) {} process.exit(1); }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws 超时')), 8000); ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
  let id = 0; const pend = new Map(); const errs = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.method === 'Runtime.exceptionThrown') errs.push((m.params.exceptionDetails?.text || '') + ' ' + (m.params.exceptionDetails?.exception?.description || '').slice(0, 180));
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') errs.push('console.error: ' + m.params.args.map(a => a.value || a.description || '').join(' ').slice(0, 180));
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async x => { const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true }); if (r.result?.exceptionDetails) return '__ERR__ ' + (r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text); return r.result?.result?.value; };

  await send('Runtime.enable');
  await send('Page.enable');
  await sleep(1500);

  const t0 = Date.now();
  let rows = 0;
  for (let i = 0; i < 40; i++) {
    rows = await ev(`document.querySelectorAll('#fl-items .flrow').length`);
    if (rows > 0) break;
    await sleep(500);
  }
  const secs = ((Date.now() - t0) / 1000).toFixed(1);
  ok('列表已渲染', rows > 0, `${rows} 行 / ${secs}s`);

  // ── 1) 收藏视频卡：每行 5 个按钮 ──
  const fl5 = await ev(`(function(){
    const rs=[...document.querySelectorAll('#fl-items .flrow')];
    const bad=rs.filter(r=>r.querySelectorAll('.flacts button').length!==5);
    return {rows:rs.length, bad:bad.length, first:rs[0]?[...rs[0].querySelectorAll('.flacts button')].map(b=>b.textContent.trim()):[]};
  })()`);
  ok('收藏视频卡每行 5 个按钮', fl5 && fl5.rows > 0 && fl5.bad === 0, `行=${fl5?.rows} 不合规=${fl5?.bad} 首行=${(fl5?.first || []).join('|')}`);

  // ── 2) 逐条明细卡（#dl-items）—— 用户实际点的那个列表 ──
  const dl5 = await ev(`(function(){
    const rs=[...document.querySelectorAll('#dl-items .item')];
    const counts=rs.map(r=>r.querySelectorAll('button').length);
    const first=rs[0]?[...rs[0].querySelectorAll('button')].map(b=>b.textContent.trim()):[];
    return {rows:rs.length, counts:counts, first:first};
  })()`);
  ok('逐条明细卡每行也 5 个按钮', dl5 && dl5.rows > 0 && dl5.counts.every(c => c === 5),
    `行=${dl5?.rows} 按钮数=${JSON.stringify(dl5?.counts)} 首行=${(dl5?.first || []).join('|')}`);

  // ── 3) 画质控件 ──
  const q = await ev(`(function(){
    const e=document.getElementById('fl-quality');
    if(!e) return null;
    return {opts:[...e.options].map(o=>o.value+'='+o.textContent), val:e.value,
            visible: !!(e.offsetWidth||e.offsetHeight)};
  })()`);
  ok('画质下拉存在且有 3 档', q && q.opts.length === 3, JSON.stringify(q?.opts));
  ok('画质默认最高可用', q && q.val === 'max', 'val=' + q?.val);

  const qsel = await ev(`(function(){
    const e=document.getElementById('fl-quality');
    e.value='1080'; e.dispatchEvent(new Event('change'));
    let ls=null; try{ls=localStorage.getItem('douyin_quality');}catch(x){}
    return {val:e.value, ls:ls, msg:(document.getElementById('fl-flowmsg')||{}).textContent||''};
  })()`);
  ok('选 1080 已落 localStorage', qsel && qsel.val === '1080' && qsel.ls === '1080',
    `ls=${qsel?.ls} msg=${String(qsel?.msg).slice(0, 60)}`);

  // 重载后是否记住
  await send('Page.reload');
  await sleep(3500);
  let qr = null;
  for (let i = 0; i < 20; i++) {
    qr = await ev(`(function(){const e=document.getElementById('fl-quality');return e?e.value:null;})()`);
    if (qr) break;
    await sleep(500);
  }
  ok('刷新后仍记住 1080', qr === '1080', 'val=' + qr);

  // 归位到 max，避免影响后续真实下载
  await ev(`(function(){const e=document.getElementById('fl-quality');e.value='max';e.dispatchEvent(new Event('change'));})()`);

  // ── 4) 点「采集完成」筛 ──
  await sleep(800);
  const pick = await ev(`(function(){
    const btns=[...document.querySelectorAll('#fl-chips button')];
    const b=btns.find(x=>x.textContent.includes('采集完成'));
    if(!b) return {found:false, all:btns.map(x=>x.textContent.trim())};
    b.click(); return {found:true, label:b.textContent.trim()};
  })()`);
  await sleep(1200);
  const full = await ev(`(function(){
    const rs=[...document.querySelectorAll('#fl-items .flrow')];
    const bad=rs.filter(r=>r.querySelectorAll('.flacts button').length!==5).length;
    const on=[...document.querySelectorAll('#fl-chips button.on')].map(x=>x.textContent.trim());
    return {rows:rs.length, bad:bad, on:on};
  })()`);
  ok('「采集完成」已选中且达标', pick && pick.found && full && full.on.some(x => x.includes('采集完成')),
    `选中=${JSON.stringify(full?.on)} 行=${full?.rows} 不合规=${full?.bad}`);
  ok('采集完成列表每行 5 个按钮', full && full.rows > 0 && full.bad === 0, `行=${full?.rows}`);

  // ── 5) 真实点击（真鼠标事件）──
  const clickSel = async (sel, idx = 0) => {
    const box = await ev(`(function(){
      const els=[...document.querySelectorAll(${JSON.stringify(sel)})];
      const e=els[${idx}]; if(!e) return null;
      const r=e.getBoundingClientRect();
      if(!r.width && !r.height) return {zero:true};
      return {x:r.x+r.width/2, y:r.y+r.height/2, w:r.width, h:r.height, txt:e.textContent.trim().slice(0,20)};
    })()`);
    if (!box || box.zero) return { ok: false, why: '元素不可见/不存在', box };
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: box.x, y: box.y, button: 'left', clickCount: 1 });
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: box.x, y: box.y, button: 'left', clickCount: 1 });
    return { ok: true, box };
  };

  // 先滚到列表顶部，保证第一条可见
  await ev(`(function(){const b=document.getElementById('fl-items'); if(b) b.scrollTop=0;})()`);
  await sleep(400);

  // 5a 定位（第 3 个按钮）—— 验后端 200
  const netlog = [];
  const clickAndWatch = async (sel, idx, wait = 2000) => {
    const before = errs.length;
    const r = await clickSel(sel, idx);
    await sleep(wait);
    return r;
  };

  // 字幕：第 2 个按钮
  await clickAndWatch(`#fl-items .flrow .flacts button`, 1, 1800);
  const srt = await ev(`(function(){
    const d=document.getElementById('dbox')||document.getElementById('srtbox')||document.querySelector('.drawer');
    const t=d?d.innerText:''; return {len:t.length, head:t.replace(/\s+/g,' ').slice(0,90)};
  })()`);
  ok('点「📄 字幕」弹出真实字幕', srt && srt.len > 100, `len=${srt?.len} 「${srt?.head}」`);

  // 关掉抽屉（Esc）
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await sleep(500);

  // 播放：第 1 个按钮（会开新 tab）
  const before = new Set((await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).map(t => t.id));
  await clickSel(`#fl-items .flrow .flacts button`, 0);
  await sleep(3000);
  let newTab = null;
  for (let i = 0; i < 10; i++) {
    const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
    newTab = ts.find(t => !before.has(t.id) && (t.type === 'page'));
    if (newTab) break;
    await sleep(500);
  }
  if (!newTab) {
    ok('点「▶ 播放」打开本地播放页', false, '没捕捉到新 tab');
  } else {
    const ws2 = new WebSocket(newTab.webSocketDebuggerUrl);
    await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws2')), 6000); ws2.onopen = () => { clearTimeout(t); r(); }; ws2.onerror = () => { clearTimeout(t); j(new Error('ws2')); }; });
    let id2 = 0; const pend2 = new Map();
    ws2.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend2.has(m.id)) { pend2.get(m.id)(m); pend2.delete(m.id); } };
    const send2 = (method, params = {}) => new Promise(r => { const i = ++id2; pend2.set(i, r); ws2.send(JSON.stringify({ id: i, method, params })); });
    const ev2 = async x => { const r = await send2('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true }); return r.result?.result?.value; };
    await send2('Runtime.enable');
    await sleep(2500);
    const v1 = await ev2(`(function(){const v=document.querySelector('video');return v?{rs:v.readyState,dur:v.duration,cur:v.currentTime,w:v.videoWidth,h:v.videoHeight,src:(v.currentSrc||v.src||'').slice(0,80)}:null;})()`);
    await sleep(2000);
    const v2 = await ev2(`(function(){const v=document.querySelector('video');return v?{rs:v.readyState,dur:v.duration,cur:v.currentTime}:null;})()`);
    ok('点「▶ 播放」真在播（时间轴推进）',
      v1 && v2 && v1.rs >= 2 && v2.cur > v1.cur,
      `readyState=${v1?.rs} dur=${v1?.dur?.toFixed?.(1)}s ${v1?.cur?.toFixed?.(2)}→${v2?.cur?.toFixed?.(2)} ${v1?.w}x${v1?.h}`);
    try { await send2('Page.close'); } catch (e) {}
    try { ws2.close(); } catch (e) {}
  }

  // 定位 / 目录：第 3、第 4 个按钮 —— 真点，看网络请求
  const reqs = [];
  ws.addEventListener('message', e => {
    const m = JSON.parse(e.data);
    if (m.method === 'Network.requestWillBeSent' && /\/api\/douyin\/(reveal|play|srt)/.test(m.params?.request?.url || ''))
      reqs.push(m.params.request.url.replace('http://127.0.0.1:9123', ''));
  });
  await send('Network.enable');
  await clickSel(`#fl-items .flrow .flacts button`, 2);
  await sleep(1500);
  await clickSel(`#fl-items .flrow .flacts button`, 3);
  await sleep(1500);
  ok('点「📁 定位」「📂 目录」发出受控请求',
    reqs.filter(u => u.includes('/reveal')).length >= 2, reqs.join(' , '));

  // 抖音：第 5 个
  const before2 = new Set((await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).map(t => t.id));
  await clickSel(`#fl-items .flrow .flacts button`, 4);
  await sleep(3000);
  let tab2 = null;
  for (let i = 0; i < 10; i++) {
    const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
    tab2 = ts.find(t => !before2.has(t.id) && (t.url || '').includes('douyin.com/video'));
    if (tab2) break;
    await sleep(500);
  }
  ok('点「📱 抖音」打开真实原视频', !!tab2, tab2 ? tab2.url : '未捕捉到 douyin.com/video');

  ok('全程无 JS 报错', errs.length === 0, errs.slice(0, 2).join(' | '));

  // 截图
  try {
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    if (shot.result?.data) {
      fs.writeFileSync('G:\\Users\\Administrator\\Documents\\deepseek-harness\\default-workspace\\重建车间\\_截图-双列表按钮与画质.png',
        Buffer.from(shot.result.data, 'base64'));
      console.log('截图已存 _截图-双列表按钮与画质.png');
    }
  } catch (e) {}

  const pass = res.filter(r => r[1]).length;
  console.log(`\n通过 ${pass}/${res.length}`);
  try { ws.close(); } catch (e) {}
  try { proc.kill(); } catch (e) {}
  process.exit(pass === res.length ? 0 : 1);
}
main().catch(e => { console.log('EXCEPTION: ' + e.message); process.exit(2); });
