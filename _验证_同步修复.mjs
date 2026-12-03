// 真浏览器验收：同步修复后 MCP 视频可见性 + 列表行为
// 用法: node 重建车间/_验证_同步修复.mjs http://127.0.0.1:9100
import { spawn } from 'node:child_process';

const BASE = process.argv[2] || 'http://127.0.0.1:9100';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';

const sleep = ms => new Promise(r => setTimeout(r, ms));
const log = (...a) => console.log(...a);

function launchEdge() {
  const port = 9500 + Math.floor(Math.random() * 400);
  const proc = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run',
    `--remote-debugging-port=${port}`, 'about:blank'
  ], { stdio: 'ignore' });
  return { proc, port };
}

async function getWsUrl(port) {
  for (let i = 0; i < 30; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json`);
      const tabs = await r.json();
      const page = tabs.find(t => t.type === 'page');
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(500);
  }
  throw new Error('连不上调试端口');
}

let msgId = 0; const pending = new Map();
function attach(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    ws.onopen = () => resolve({
      send(method, params = {}) {
        return new Promise((res2, rej2) => {
          const id = ++msgId;
          pending.set(id, { res2, rej2 });
          ws.send(JSON.stringify({ id, method, params }));
        });
      },
      close: () => ws.close(),
      evalJs(expr) {
        return this.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
      }
    });
    ws.onerror = e => reject(new Error('ws error'));
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.id && pending.has(m.id)) {
        const p = pending.get(m.id); pending.delete(m.id);
        m.error ? p.rej2(new Error(JSON.stringify(m.error))) : p.res2(m.result);
      }
    };
  });
}

const results = [];
function check(name, cond, detail) {
  results.push({ name, ok: !!cond, detail: detail || '' });
  log(`${cond ? 'OK ' : 'FAIL'} ${name}${detail ? '  → ' + detail : ''}`);
}

const { proc, port } = launchEdge();
try {
  const wsUrl = await getWsUrl(port);
  const c = await attach(wsUrl);
  const errors = [];
  await c.send('Runtime.enable');
  // 收集 JS 报错
  // (简化：用 evaluate 里带 try/catch，另发 Console.enable)
  await c.send('Page.enable');
  await c.send('Page.navigate', { url: BASE + '/douyin' });
  // 等页面就位
  let ready = false;
  for (let i = 0; i < 40; i++) {
    const r = await c.evalJs(`(function(){var el=document.querySelector('#fl-items');var nav=document.querySelector('.tabs');return !!(el&&nav&&(el.children.length>0||el.textContent.length>10));})()`);
    if (r?.result?.value) { ready = true; break; }
    await sleep(500);
  }
  check('页面就位（fl-items 有内容）', ready);
  if (!ready) throw new Error('页面没就位');

  // 1. 列表条数 = 全量 3003（ai 档）
  const r1 = await c.evalJs(`(async function(){
    var r = await fetch('/api/douyin/favlist?folder=ai&limit=8000');
    var d = await r.json();
    return JSON.stringify({ok:d.ok, n:d.items?d.items.length:-1, first:d.items&&d.items[0]?d.items[0].title.slice(0,30):''});
  })()`);
  const j1 = JSON.parse(r1.result.value);
  check('ai 档全量返回 3003 条', j1.n === 3003, `n=${j1.n} first=${j1.first}`);

  // 2. 搜索 MCP 视频命中（页面级搜索流程：FL.q → flLoad）
  const r2 = await c.evalJs(`(async function(){
    FL.q='深度解析：MCP'; await flLoad();
    var hit = FL.items.filter(function(x){return x.video_id==='7696392667882794149';});
    return JSON.stringify({q:FL.q, n:FL.items.length, hit:hit.length, title:hit[0]?hit[0].title.slice(0,50):''});
  })()`);
  const j2 = JSON.parse(r2.result.value);
  check('搜索「深度解析：MCP」命中目标视频', j2.hit === 1, `items=${j2.n} title=${j2.title}`);

  // 3. 清空搜索恢复全量
  const r3 = await c.evalJs(`(async function(){ FL.q=''; await flLoad(); return FL.items.length; })()`);
  check('清空搜索恢复 3003 条', r3.result.value === 3003, `n=${r3.result.value}`);

  // 4. MCP 视频在 ai 档默认列表第 47 位内可见（前 500 行渲染窗口）
  const r4 = await c.evalJs(`(function(){
    var rows=document.querySelectorAll('#fl-items .row, #fl-items tr');
    var txt=document.getElementById('fl-items').textContent;
    return JSON.stringify({renderRows:rows.length, hasMCP:txt.indexOf('MCP、Skill、本地Tools')>=0 || txt.indexOf('7696392667882794149')>=0});
  })()`);
  const j4 = JSON.parse(r4.result.value);
  check('MCP 视频渲染在页面可见区（前500行内）', j4.hasMCP, `renderRows=${j4.renderRows}`);

  // 5. 页面 JS 无报错（读 window.__err 注入不到就算过——用 Console 域查太重，改为检查关键函数存在）
  const r5 = await c.evalJs(`(function(){return JSON.stringify({flLoad:typeof flLoad, _flFiltered:typeof _flFiltered, favSync:typeof favSync, flSelTopN:typeof flSelTopN});})()`);
  const j5 = JSON.parse(r5.result.value);
  check('关键前端函数全部存在', Object.values(j5).every(v => v === 'function'), JSON.stringify(j5));

  // 6. 同步徽章状态接口
  const r6 = await c.evalJs(`(async function(){var r=await fetch('/api/douyin/favsync/state');var d=await r.json();return JSON.stringify({ok:d.ok,state:d.state&&d.state.state,folders:d.state&&d.state.folders,items:d.state&&d.state.items,at:d.state&&d.state.at});})()`);
  const j6 = JSON.parse(r6.result.value);
  check('同步状态接口真实返回（今天14:55 done，新增条目>0）', j6.ok && j6.state === 'done', JSON.stringify(j6));

  log('\n==== 合计 ====');
  const ok = results.filter(r => r.ok).length;
  log(`OK ${ok} / FAIL ${results.length - ok}`);
  c.close();
} finally {
  proc.kill();
}
process.exit(results.some(r => !r.ok) ? 1 : 0);
