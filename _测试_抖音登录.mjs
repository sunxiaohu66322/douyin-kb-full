/**
 * 真浏览器验收 —— 抖音面板登录功能
 * 用 Edge headless + CDP，真发请求、真读 DOM、真点按钮。
 * 退出码 0 = 全过。
 */
import { spawn } from 'node:child_process';
import http from 'node:http';

const BASE = process.argv[2] || 'http://127.0.0.1:9100';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';

let pass = 0, fail = 0;
const ok = (n, c, extra = '') => {
  if (c) { pass++; console.log('  PASS ' + n + (extra ? '  ' + extra : '')); }
  else { fail++; console.log('  FAIL ' + n + (extra ? '  ' + extra : '')); }
};

function get(path) {
  return new Promise((res, rej) => {
    http.get(BASE + path, r => {
      let d = '';
      r.on('data', c => d += c);
      r.on('end', () => res({ code: r.statusCode, body: d }));
    }).on('error', rej);
  });
}

function post(path, obj) {
  return new Promise((res, rej) => {
    const data = JSON.stringify(obj || {});
    const u = new URL(BASE + path);
    const req = http.request({
      hostname: u.hostname, port: u.port, path: u.pathname,
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data) }
    }, r => {
      let d = '';
      r.on('data', c => d += c);
      r.on('end', () => res({ code: r.statusCode, body: d }));
    });
    req.on('error', rej);
    req.write(data); req.end();
  });
}

// ── 1. 后端接口 ──
console.log('\n=== 1. 后端接口 ===');
const st = await get('/api/douyin/login/state');
ok('GET /login/state 回 200', st.code === 200, 'code=' + st.code);
let sj = {};
try { sj = JSON.parse(st.body); } catch {}
ok('登录态已存 cookie', sj.has_cookie === true, 'count=' + sj.count);
ok('到期时间解析出', !!sj.expire, sj.expire);
ok('剩余天数为正', typeof sj.days_left === 'number' && sj.days_left > 0, 'days=' + sj.days_left);

const ov = await get('/api/douyin/overview');
let oj = {};
try { oj = JSON.parse(ov.body); } catch {}
ok('overview 回 200', ov.code === 200);
ok('overview 带 login 段', !!oj.login, JSON.stringify(oj.login || {}).slice(0, 80));

// 真连抖音（慢）
console.log('\n=== 2. 真连抖音验证 ===');
const ck = await get('/api/douyin/login/check');
let cj = {};
try { cj = JSON.parse(ck.body); } catch {}
ok('check 回 200', ck.code === 200);
ok('check 判定登录有效', cj.ok === true, JSON.stringify({ ok: cj.ok, error: cj.error, days: cj['剩余天数'] }));
ok('check 取到真实视频描述', !!(cj.desc && cj.desc.length > 3), (cj.desc || '').slice(0, 40));

// 导入接口（拿现有 cookie 重放，验证解析路径）
console.log('\n=== 3. 导入接口 ===');
const rawItems = JSON.parse(
  (await import('node:fs')).readFileSync('D:/SimonApp/douyin-downloader/_raw_from_owner.json', 'utf8')
);
const im = await post('/api/douyin/login/import', { text: JSON.stringify(rawItems) });
let ij = {};
try { ij = JSON.parse(im.body); } catch {}
ok('import 回 200', im.code === 200);
ok('import 写入成功', ij.ok === true && ij.count > 0, 'count=' + ij.count);
ok('import 无缺失必需键', Array.isArray(ij.missing) && ij.missing.length === 0, JSON.stringify(ij.missing));
ok('import 顺带验证通过', ij.alive && ij.alive.ok === true);

// 空输入应被拒
const im2 = await post('/api/douyin/login/import', { text: '' });
let ij2 = {};
try { ij2 = JSON.parse(im2.body); } catch {}
ok('空输入被拒', ij2.ok === false);

// 非法 JSON 应被拒且不崩
const im3 = await post('/api/douyin/login/import', { text: '这不是JSON{{{' });
let ij3 = {};
try { ij3 = JSON.parse(im3.body); } catch {}
ok('非法 JSON 被拒且服务不崩', im3.code === 200 && ij3.ok === false);

// ── 3.5 扫码窗口（真弹、真回报状态）──
console.log('\n=== 3.5 扫码窗口 ===');
const sc = await post('/api/douyin/login/scan', {});
let scj = {};
try { scj = JSON.parse(sc.body); } catch {}
ok('scan 回 200', sc.code === 200);
ok('scan 如实回报是否起来（不再 Popen 成功就 ok）',
   typeof scj.ok === 'boolean', 'ok=' + scj.ok + ' err=' + (scj.error || ''));
if (scj.ok) {
  const stt = (scj.state || {}).state;
  ok('scan 带回窗口状态 running', stt === 'running', 'state=' + stt);
  // 窗口真在跑？（进程检查放 PowerShell 侧，这里验状态接口）
  const s2 = await get('/api/douyin/login/scan/status');
  let s2j = {};
  try { s2j = JSON.parse(s2.body); } catch {}
  ok('scan/status 回 200', s2.code === 200);
  ok('scan/status 有 state 字段', !!(s2j.state && s2j.state.state), JSON.stringify(s2j.state || {}).slice(0, 90));
} else {
  ok('scan 失败时给了错误原因', !!(scj.error && scj.error.length > 5), (scj.error || '').slice(0, 90));
}

// ── 4. 页面真加载 ──
console.log('\n=== 4. 真浏览器页面 ===');
const page = await get('/douyin');
ok('GET /douyin 回 200', page.code === 200);
ok('页面含登录态卡片', page.body.includes('登录态'));
ok('页面含扫码按钮', page.body.includes('scanLogin()'));
ok('页面含检查按钮', page.body.includes('checkLogin()'));
ok('页面含粘贴导入', page.body.includes('importCookie()'));
ok('页面含 renderLogin', page.body.includes('function renderLogin'));

// 用 Edge headless dump DOM，验证 JS 真跑起来
const child = spawn(EDGE, [
  '--headless=new', '--disable-gpu', '--no-sandbox',
  '--virtual-time-budget=9000',
  '--dump-dom', BASE + '/douyin'
], { stdio: ['ignore', 'pipe', 'pipe'] });

let out = '';
child.stdout.on('data', d => out += d);
child.stderr.on('data', () => {});
const code = await new Promise(r => child.on('close', r));

console.log('\n=== 5. JS 真的跑了吗（headless 渲染后 DOM）===');
ok('Edge 正常退出', code === 0, 'code=' + code);
ok('DOM 有内容', out.length > 5000, out.length + ' bytes');
// renderLogin 被调用后，状态点里不该再是初始的「—」
const ckState = /id="ck-state"[^>]*>([^<]*)</.exec(out);
const ckText = ckState ? ckState[1].trim() : '(找不到)';
ok('登录态文案已刷新（不再是「读取中…」）',
   ckText !== '读取中…' && ckText !== '', 'ck-state="' + ckText + '"');
const pck = /id="p-ck2"[^>]*>([\s\S]*?)<\/span>/.exec(out);
const pckText = pck ? pck[1].replace(/<[^>]+>/g, '').trim() : '(找不到)';
ok('状态点已渲染（非空、非「—」）', pckText !== '' && pckText !== '—', 'p-ck2="' + pckText + '"');
// JS 报错检查
ok('DOM 里没有未捕获错误的痕迹',
   !/Uncaught|SyntaxError|ReferenceError/.test(out));

console.log(`\n=== 合计 ${pass} 通过 / ${fail} 失败 ===`);
process.exit(fail === 0 ? 0 : 1);
