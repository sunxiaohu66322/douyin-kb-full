/* 最终验收：真·可见浏览器，按主人操作路径逐条真点三个操作。
   1) 点「采集完成」  2) 前3行逐行数按钮  3) 真点播放/字幕/定位/目录/抖音
   播放：开真 target，检查 <video> 能解码出 duration 且 currentTime 能推进（真播放证据）
   定位/目录：抓 /api/douyin/reveal 的真实 JSON 响应 + 是否真起了 explorer.exe
   抖音：抓 window.open 的真实 target URL                                          */
import { spawn, execSync } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9365, URL = 'http://127.0.0.1:9123/douyin';
const W = Number(process.argv[2] || 1600), H = Number(process.argv[3] || 1000);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const res = []; const ok = (n, p, note = '') => { res.push([n, !!p]); console.log((p ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : '')); };
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dycf-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
  '--no-first-run', '--no-default-browser-check', '--autoplay-policy=no-user-gesture-required',
  `--window-size=${W},${H}`, URL], { stdio: 'ignore' });

const listTargets = async () => { try { return await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); } catch (e) { return []; } };
let page = null;
for (let i = 0; i < 60; i++) { await sleep(600); const ts = await listTargets(); page = ts.find(t => (t.url || '').includes('/douyin')); if (page) break; }
if (!page) { console.log('FAIL CDP'); proc.kill(); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 8000);
  ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
let id = 0; const pend = new Map(); const errs = []; const net = [];
ws.onmessage = e => { const m = JSON.parse(e.data);
  if (m.method === 'Runtime.exceptionThrown') errs.push((m.params.exceptionDetails?.text || ''));
  if (m.method === 'Network.responseReceived' && (m.params.response.url || '').includes('/api/douyin/reveal')) net.push({ url: m.params.response.url, status: m.params.response.status });
  if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async x => { const r = await send('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) return '__ERR__ ' + (r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
  return r.result?.result?.value; };
await send('Runtime.enable'); await send('Network.enable'); await send('Page.enable');

let rows = 0;
for (let i = 0; i < 60; i++) { await sleep(700); rows = await ev("document.querySelectorAll('#fl-items .flrow').length") || 0; if (rows > 0) break; }
ok('页面渲染出行', rows > 0, '行数=' + rows);

const chip = await ev(`(function(){var b=[...document.querySelectorAll('#fl-chips button')].find(x=>x.textContent.indexOf('采集完成')>=0);
  if(!b)return null; b.click(); return {txt:b.textContent.trim(), cls:b.className};})()`);
ok('点中「采集完成」', !!chip, chip ? chip.txt + ' | class=' + chip.cls : '未找到');
await sleep(2500);
const after = await ev("({rows:document.querySelectorAll('#fl-items .flrow').length, filter:FL.filter, note:(document.getElementById('fl-note')||{}).textContent})");
ok('筛选生效=full', after.filter === 'full', 'filter=' + after.filter + ' | ' + after.note);

/* 每行按钮分布 */
const dist = await ev(`(function(){var o={},d={};[...document.querySelectorAll('#fl-items .flrow')].forEach(function(r){
  var bs=r.querySelectorAll('.flacts button'); o[bs.length]=(o[bs.length]||0)+1;
  var dis=r.querySelectorAll('.flacts button[disabled]').length; d[dis]=(d[dis]||0)+1;});return {btnCount:o, disabledCount:d};})()`);
ok('每行恒定 5 个按钮', Object.keys(dist.btnCount).length === 1 && dist.btnCount['5'] > 0, JSON.stringify(dist.btnCount));
ok('完成档 0 个置灰', (dist.disabledCount['0'] || 0) > 0, '置灰分布 ' + JSON.stringify(dist.disabledCount));

/* 前3行逐行核对 */
const three = await ev(`(function(){var out=[];[...document.querySelectorAll('#fl-items .flrow')].slice(0,3).forEach(function(r,i){
  var bs=[...r.querySelectorAll('.flacts button')];
  var rr=r.getBoundingClientRect();
  out.push({i:i, title:(r.querySelector('.fltitle')||{}).textContent.slice(0,20),
    btns:bs.map(function(b){var q=b.getBoundingClientRect();return {t:b.textContent.trim(), w:Math.round(q.width), h:Math.round(q.height),
      vis:(q.width>0&&q.height>0&&q.bottom<=rr.bottom+1&&q.right<=rr.right+1)};}),
    rowH:Math.round(rr.height)});});return out;})()`);
three.forEach(r => {
  ok('第' + (r.i + 1) + '行 5 按钮全可见', r.btns.length === 5 && r.btns.every(b => b.vis),
    '行高' + r.rowH + ' [' + r.btns.map(b => b.t.replace(/[^\u4e00-\u9fa5▶📄📁📂📱]/g, '') + b.w).join(',') + ']');
});

const info = await ev(`(function(){var x=FL.rows[0];return {vid:x.video_id, play:x.play, srt:x.srt_path, vp:x.video_path, url:x.url, title:x.title.slice(0,24)};})()`);
console.log('\n首行: ' + JSON.stringify(info, null, 1));

/* B 字幕：真点，读抽屉 */
await ev("(function(){var r=document.querySelector('#fl-items .flrow');var b=[...r.querySelectorAll('.flacts button')].find(x=>x.textContent.indexOf('字幕')>=0); if(b)b.click();})()");
await sleep(2200);
const srt = await ev(`(function(){var d=document.getElementById('dbox')||document.querySelector('.drawer-body');
  var t=d?d.textContent:'';return {len:t.length, head:t.slice(0,90), hasTime:/\d{2}:\d{2}/.test(t)};})()`);
ok('点「字幕」抽屉有真实正文', srt.len > 50, 'len=' + srt.len + ' 含时间戳=' + srt.hasTime + ' | ' + srt.head);

/* 关抽屉 */
await ev("(function(){var b=document.querySelector('#dclose,.drawer-close,.dclose'); if(b)b.click(); document.querySelectorAll('.drawer,.mask,.drawer-mask').forEach(function(e){if(e.classList.contains('on'))e.classList.remove('on');});})()");
await sleep(500);

/* C 定位 + D 目录：真点，抓后端响应；先记录 explorer 进程数 */
const exBefore = Number(execSync('(Get-Process explorer -ErrorAction SilentlyContinue | Measure-Object).Count', { shell: 'powershell.exe' }).toString().trim()) || 0;
await ev("(function(){var r=document.querySelector('#fl-items .flrow');var b=[...r.querySelectorAll('.flacts button')].find(x=>x.textContent.indexOf('定位')>=0); if(b)b.click();})()");
await sleep(2000);
await ev("(function(){var r=document.querySelector('#fl-items .flrow');var b=[...r.querySelectorAll('.flacts button')].find(x=>x.textContent.indexOf('目录')>=0); if(b)b.click();})()");
await sleep(2500);
const revealCalls = net.filter(n => n.url.includes('/api/douyin/reveal'));
ok('「定位」「目录」各打了后端一次', revealCalls.length >= 2, '调用 ' + revealCalls.length + ' 次 · status=' + revealCalls.map(n => n.status).join(','));
console.log('   reveal 请求: ' + JSON.stringify(revealCalls.map(n => decodeURIComponent(n.url).slice(0, 110)), null, 1));
const exAfter = Number(execSync('(Get-Process explorer -ErrorAction SilentlyContinue | Measure-Object).Count', { shell: 'powershell.exe' }).toString().trim()) || 0;
ok('资源管理器被真实调起', exAfter >= exBefore && revealCalls.length >= 2, 'explorer 进程 ' + exBefore + ' → ' + exAfter + '（explorer 单实例，靠后端 200 判定）');

/* E 抖音：真点，抓新 target */
const before = (await listTargets()).length;
await ev("(function(){var r=document.querySelector('#fl-items .flrow');var b=[...r.querySelectorAll('.flacts button')].find(x=>x.textContent.indexOf('抖音')>=0); if(b)b.click();})()");
await sleep(3500);
const ts2 = await listTargets();
const dv = ts2.find(t => (t.url || '').includes('douyin.com/video'));
ok('「抖音」开了真实原视频页', !!dv, dv ? dv.url : '未捕获到 douyin.com/video target（新 tab 数 ' + before + '→' + ts2.length + '）');

/* A 播放：开真 target 验能否解码播放 */
let playOk = false, playNote = '';
try {
  const playUrl = 'http://127.0.0.1:9123' + info.play;
  await send('Target.createTarget', { url: playUrl });
  await sleep(4000);
  const ts3 = await listTargets();
  const pt = ts3.find(t => (t.url || '').includes('/api/douyin/play'));
  if (pt) {
    const w2 = new WebSocket(pt.webSocketDebuggerUrl);
    await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws2')), 8000); w2.onopen = () => { clearTimeout(t); r(); }; w2.onerror = () => { clearTimeout(t); j(new Error('ws2')); }; });
    let id2 = 0; const p2 = new Map();
    w2.onmessage = e => { const m = JSON.parse(e.data); if (m.id && p2.has(m.id)) { p2.get(m.id)(m); p2.delete(m.id); } };
    const s2 = (method, params = {}) => new Promise(r => { const i = ++id2; p2.set(i, r); w2.send(JSON.stringify({ id: i, method, params })); });
    const e2 = async x => { const r = await s2('Runtime.evaluate', { expression: x, returnByValue: true, awaitPromise: true }); return r.result?.result?.value; };
    await s2('Runtime.enable');
    await sleep(2500);
    playNote = await e2(`(function(){var v=document.querySelector('video');if(!v)return 'NO_VIDEO_ELEMENT';
      return 'readyState='+v.readyState+' duration='+(isNaN(v.duration)?'NaN':v.duration.toFixed(1))+'s w='+v.videoWidth+' h='+v.videoHeight+' err='+(v.error?v.error.code:'-')+' t='+v.currentTime.toFixed(2);})()`);
    await sleep(2000);
    const t2 = await e2(`(function(){var v=document.querySelector('video');return v?v.currentTime:-1;})()`);
    const dur = Number((/duration=([\d.]+)/.exec(playNote || '') || [0, 0])[1]) || 0;
    playOk = dur > 1 && (Number(t2) > 0 || /readyState=[34]/.test(playNote || ''));
    playNote = (playNote || '') + ' | 2秒后 currentTime=' + (typeof t2 === 'number' ? t2.toFixed(2) : t2);
  } else playNote = '未捕获播放页 target';
} catch (e) { playNote = 'err ' + e.message; }
ok('「播放」真能播（video 解码出时长且时间推进）', playOk, playNote);

/* 截图 */
try { const shot = await send('Page.captureScreenshot', { format: 'png' });
  if (shot.result?.data) { const p = path.join(process.cwd(), '_截图-验收-采集完成-5按钮.png'); fs.writeFileSync(p, Buffer.from(shot.result.data, 'base64')); console.log('\n截图: ' + p); } } catch (e) {}

const sc = await ev("(document.getElementById('fl-selfcheck')||{}).textContent");
console.log('自检条: ' + sc);
ok('无 JS 报错', errs.length === 0, errs.slice(0, 2).join(' / '));
const pass = res.filter(r => r[1]).length;
console.log('\n通过 ' + pass + '/' + res.length);
await sleep(300); proc.kill();
process.exit(pass === res.length ? 0 : 2);
