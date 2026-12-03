// 补验：进度板那两条 window.open 型按钮（播放 / 抖音）打开后是不是真能用
// 用 CDP 直接打开与按钮 onclick 完全相同的 URL，读页面自证状态。
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9355;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const res = [];
const ok = (n, p, note = '') => { res.push([n, !!p]); console.log((p ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : '')); };

// 取第一条「mp4 + srt 都有」的记录，拿它的真实路径与链接
const st = await (await fetch('http://127.0.0.1:9123/api/douyin/board/state?limit=60')).json();
const row = (st.rows || []).find(r => r.video_path && r.srt_path);
if (!row) { console.log('FAIL 没有符合条件的样本'); process.exit(1); }
console.log('样本 aid=' + row.aid + '\n  mp4=' + row.video_path + '\n  srt=' + row.srt_path + '\n  url=' + row.url);

const PLAY = 'http://127.0.0.1:9123/api/douyin/play?p=' + encodeURIComponent(row.video_path);
const DY = row.url;

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dypl-'));
const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`, '--no-first-run',
  '--window-size=1400,900', 'about:blank'], { stdio: 'ignore' });
let page = null;
for (let i = 0; i < 50; i++) { await sleep(600); try { const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json(); page = ts.find(t => (t.type || '') === 'page'); if (page) break; } catch (e) {} }
if (!page) { console.log('FAIL CDP 没起来'); proc.kill(); process.exit(1); }

async function probe(url, waitMs, expr) {
  const p2 = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' })).json();
  const ws = new WebSocket(p2.webSocketDebuggerUrl);
  await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws')), 8000); ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
  let id = 0; const pend = new Map();
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); p.r(m.result); } };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, { r }); ws.send(JSON.stringify({ id: i, method, params })); });
  await sleep(waitMs);
  let val = null;
  for (let i = 0; i < 12; i++) {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    val = r?.result?.value;
    if (val && (val.rs >= 2 || val.title)) break;
    await sleep(700);
  }
  try { ws.close(); } catch (e) {}
  return val;
}

// ① 播放：与按钮 onclick 完全同一个 URL
const v = await probe(PLAY, 2200, `(()=>{var v=document.querySelector('video');
  return v? {rs:v.readyState, d:Math.round(v.duration||0), w:v.videoWidth, h:v.videoHeight, t:+v.currentTime.toFixed(2)} : {rs:-1};})()`);
ok('播放：打开该行本地 mp4 并解码成功', v && v.rs >= 2 && v.d > 0,
  `readyState=${v?.rs} duration=${v?.d}s 尺寸=${v?.w}x${v?.h}`);

// ② 抖音：与按钮 onclick 完全同一个 URL
const d = await probe(DY, 5000, `(()=>({title:(document.title||'').slice(0,70), url:location.href.slice(0,90),
  hasVideo: !!document.querySelector('video')}))()`);
ok('抖音：打开该条真实原视频页', d && d.url && d.url.includes(row.aid),
  `${d?.title} ｜ ${d?.url}`);

const pass = res.filter(x => x[1]).length;
console.log(`\n通过 ${pass}/${res.length}`);
try { proc.kill(); } catch (e) {}
process.exit(pass === res.length ? 0 : 1);
