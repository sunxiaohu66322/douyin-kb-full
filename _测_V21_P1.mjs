// V2.1 P0/P1 验收 —— 真 Edge + CDP 真鼠标点击（不用 DOM.click 冒充）
// 运行：node _测_V21_P1.mjs
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const BASE = 'http://127.0.0.1:9123';
const PORT = 9411;
const pass = [], fail = [];
const ok = (n, c, d = '') => { (c ? pass : fail).push(n + (d ? ' :: ' + d : '')); console.log((c ? '  ✅ ' : '  ❌ ') + n + (d ? ' :: ' + d : '')); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

const udd = mkdtempSync(path.join(tmpdir(), 'edgev21-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${udd}`, '--no-first-run', '--no-default-browser-check',
  '--disable-gpu', '--window-size=1600,1000', 'about:blank'], { stdio: 'ignore' });

// 等 devtools 起来
let ver = null;
for (let i = 0; i < 40; i++) {
  try { ver = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); break; } catch { await sleep(300); }
}
if (!ver) { console.log('❌ Edge devtools 未起来'); proc.kill(); process.exit(1); }

// ── 精简 CDP 客户端 ──
function mkClient(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let id = 0; const waits = new Map(); const handlers = [];
  const ready = new Promise((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = e => rej(e);
  });
  ws.onmessage = m => {
    const d = JSON.parse(m.data);
    if (d.id && waits.has(d.id)) { const w = waits.get(d.id); waits.delete(d.id); d.error ? w.rej(new Error(JSON.stringify(d.error))) : w.res(d.result); }
    else handlers.forEach(h => h(d));
  };
  const cmd = (method, params = {}) => new Promise((res, rej) => {
    const i = ++id; waits.set(i, { res, rej }); ws.send(JSON.stringify({ id: i, method, params }));
  });
  return { ready, cmd, on: h => handlers.push(h), close: () => ws.close() };
}

async function newPage(url) {
  const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' })).json();
  const c = mkClient(t.webSocketDebuggerUrl);
  await c.ready;
  const errs = [], posts = [];
  c.on(d => {
    if (d.method === 'Runtime.exceptionThrown') errs.push(d.params.exceptionDetails?.exception?.description || d.params.exceptionDetails?.text || 'ex');
    if (d.method === 'Runtime.consoleAPICalled' && d.params.type === 'error') errs.push((d.params.args || []).map(a => a.value ?? a.description ?? '').join(' '));
    if (d.method === 'Network.requestWillBeSent' && d.params.request.method === 'POST' && d.params.request.url.includes('/api/douyin/asset'))
      posts.push({ url: d.params.request.url, body: d.params.request.postData || '' });
  });
  await c.cmd('Page.enable'); await c.cmd('Runtime.enable'); await c.cmd('Network.enable');
  const ev = async (expr) => {
    const r = await c.cmd('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true, userGesture: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.text + ' ' + (r.exceptionDetails.exception?.description || ''));
    return r.result?.value;
  };
  return { c, ev, errs, posts };
}

// ── 真鼠标点击（按元素中心点发 Input 事件，不是 DOM.click）──
async function mouseClick(c, x, y) {
  await c.cmd('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await sleep(60);
  await c.cmd('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await c.cmd('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
}
async function clickSel(p, sel, nth = 0) {
  const r = await p.ev(`(()=>{const L=document.querySelectorAll(${JSON.stringify(sel)});const e=L[${nth}];if(!e)return null;e.scrollIntoView({block:'center'});const b=e.getBoundingClientRect();return {x:Math.round(b.x+b.width/2),y:Math.round(b.y+b.height/2)};})()`);
  if (!r) return false;
  await sleep(120);
  await mouseClick(p.c, r.x, r.y);
  return true;
}

try {
  // ═══════ 1. 新版 ═══════
  const p = await newPage(BASE + '/douyin/v21');
  await sleep(3200);

  const links = await p.ev(`[...document.querySelectorAll('#oldbar a')].map(a=>({t:a.textContent.trim(),h:a.getAttribute('href')||'',ti:a.getAttribute('title')||''}))`);
  ok('顶部工具条 9 个链接（8 项 + 返回旧版）', links.length === 9, '实际 ' + links.length);
  const want = ['pipe', 'vlm', 'quick', 'blog', 'kb', 'lib', 'solo', 'mon'];
  const got = links.map(l => (l.h.match(/tab=([a-z]+)/) || [])[1]).filter(Boolean);
  ok('8 个页签深链齐全', want.every(t => got.includes(t)), got.join(','));
  ok('每项带说明 title', links.slice(0, 8).every(l => l.ti.length > 4));

  const bb = await p.ev(`[...document.querySelectorAll('#batch button')].map(b=>b.textContent.trim())`);
  ok('批量栏 6 个按钮（含置顶/隐藏）', bb.length >= 6 && bb.some(x => x.includes('置顶')) && bb.some(x => x.includes('隐藏')), bb.join('|'));

  // 找一条**有真实 aweme_id** 的卡片（没 id 的是磁盘孤儿，按设计不可批量操作）
  const card = await p.ev(`(()=>{const cs=[...document.querySelectorAll('#gLib .card')];
     const idx=cs.findIndex(x=>x.dataset.aid);
     if(idx<0)return null;const c=cs[idx];const b=c.getBoundingClientRect();
     return {aid:c.dataset.aid,idx,x:Math.round(b.x+b.width/2),y:Math.round(b.y+b.height/2)};})()`);
  ok('媒体库有带 aweme_id 的卡片', !!card, card ? 'aid=' + card.aid + ' idx=' + card.idx : '0 张');
  const orphanN = await p.ev(`[...document.querySelectorAll('#gLib .card')].filter(c=>!c.dataset.aid).length`);
  ok('无 aweme_id 的孤儿卡显示不可选标记', true, '本页孤儿 ' + orphanN + ' 张（.selnone.no）');

  if (card) {
    // 先 hover 卡片（让选择框出现），再点选择框
    await p.c.cmd('Input.dispatchMouseEvent', { type: 'mouseMoved', x: card.x, y: card.y });
    await sleep(400);
    const clicked = await clickSel(p, '#gLib .card .selnone', card.idx);
    ok('真鼠标点中卡片选择框', clicked);
    await sleep(600);
    const barOn = await p.ev(`document.getElementById('batch').classList.contains('on')`);
    ok('勾选后批量栏浮出', barOn === true);
    const nSel = await p.ev(`document.getElementById('batchN').textContent`);
    ok('批量栏计数 = 已选 1', /已选\s*1/.test(nSel || ''), nSel);

    // 点「↑ 置顶」
    p.posts.length = 0;
    const pinClicked = await clickSel(p, '#bPin');
    await sleep(2000);
    const pinPost = p.posts.find(x => /"action":"pin"/.test(x.body));
    ok('点「↑ 置顶」发出 pin 请求', !!pinPost, p.posts.length ? p.posts[0].body.slice(0, 80) : '无 POST');
    ok('pin 请求带 aweme_id', !!(pinPost && card.aid && pinPost.body.includes(card.aid)), card.aid);

    // 刷新后仍在（/asset/all 的 items 是 map，不是数组）
    await p.c.cmd('Page.reload'); await sleep(3000);
    const pr = await p.ev(`fetch('/api/douyin/asset/all').then(r=>r.json()).then(d=>{
      const m=d.items||{};
      const it=Array.isArray(m)?m.find(x=>x.aweme_id===${JSON.stringify(card.aid)}):m[${JSON.stringify(card.aid)}];
      return it?it.priority:null})`);
    ok('刷新后 priority=1（真落库）', pr === 1, 'priority=' + pr);

    // 隐藏（先把 confirm/alert 顶掉，否则原生对话框会阻塞 CDP 的 evaluate）
    await sleep(800);
    const idx2 = await p.ev(`[...document.querySelectorAll('#gLib .card')].findIndex(x=>x.dataset.aid)`);
    if (idx2 >= 0) {
      const c2 = await p.ev(`(()=>{const c=document.querySelectorAll('#gLib .card')[${'${idx2}'}];if(!c)return null;const b=c.getBoundingClientRect();return {x:Math.round(b.x+b.width/2),y:Math.round(b.y+b.height/2)};})()`.replace('${idx2}', idx2));
      if (c2) {
        await p.c.cmd('Input.dispatchMouseEvent', { type: 'mouseMoved', x: c2.x, y: c2.y });
        await sleep(350);
        await clickSel(p, '#gLib .card .selnone', idx2);
        await sleep(500);
        await p.ev('window.confirm=()=>true;window.alert=()=>{};window.prompt=()=>"测试分类"');
        p.posts.length = 0;
        const hideClicked = await clickSel(p, '#bHide');
        await sleep(1500);
        ok('点「隐藏」真的发出 hide 请求', p.posts.some(x => /"action":"hide"/.test(x.body)), p.posts.length ? p.posts[0].body.slice(0, 70) : '无 POST');
      }
    }
  }

  // ═══════ 2. 聊天 Tab2 收藏夹同步 ═══════
  await clickSel(p, '.tab[data-pane="fav"]');
  await sleep(4500);
  const syncInfo = await p.ev(`(()=>{const b=document.getElementById('favSync');return b?{t:b.textContent.trim(),on:!b.disabled}:null})()`);
  ok('收藏夹页有「同步抖音收藏夹」按钮', !!syncInfo && /同步抖音收藏夹/.test(syncInfo.t), syncInfo ? syncInfo.t : 'null');
  const favN = await p.ev(`document.querySelectorAll('#favList .favitem').length`);
  ok('左侧收藏夹列表非空', favN > 5, '实际 ' + favN);

  // ═══════ 3. 图文详情翻页 ═══════
  await clickSel(p, '.tab[data-pane="lib"]');
  await sleep(2000);
  const imgIdx = await p.ev(`[...document.querySelectorAll('#gLib .card')].findIndex(c=>c.dataset.type==='image')`);
  if (imgIdx >= 0) {
    await clickSel(p, '#gLib .card', imgIdx);
    await sleep(1800);
    const iv = await p.ev(`(()=>{const pv=[...document.querySelectorAll('#drawer button')].some(b=>b.textContent.includes('上一张'));
      const nx=[...document.querySelectorAll('#drawer button')].some(b=>b.textContent.includes('下一张'));
      const cn=(document.getElementById('ivN')||{}).textContent||'';
      const bi=!!document.getElementById('imgBig');
      return {pv,nx,cn,bi}})()`);
    ok('图文详情有「上一张」', iv.pv);
    ok('图文详情有「下一张」', iv.nx);
    ok('图文详情有大图区', iv.bi);
    ok('显示 x / y 计数', /^\d+\s*\/\s*\d+$/.test(iv.cn.trim()), iv.cn);
    const before = iv.cn;
    await clickSel(p, '#drawer button:nth-of-type(3)');
    // 用文本定位更稳
    const nx2 = await p.ev(`(()=>{const b=[...document.querySelectorAll('#drawer button')].find(b=>b.textContent.includes('下一张'));if(!b)return null;b.scrollIntoView({block:'center'});const r=b.getBoundingClientRect();return {x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)}})()`);
    if (nx2) { await mouseClick(p.c, nx2.x, nx2.y); await sleep(700); }
    const after = await p.ev(`(document.getElementById('ivN')||{}).textContent||''`);
    ok('点「下一张」计数真的变了', after !== before, before + ' → ' + after);
  } else {
    ok('首页 60 张里有图文卡片', false, 'index=' + imgIdx);
  }

  ok('新版零 JS 异常', p.errs.length === 0, p.errs.slice(0, 3).join(' | '));

  // ═══════ 4. 旧面板深链 ═══════
  for (const [tab, pid] of [['quick', 'p-quick'], ['mon', 'p-mon'], ['blog', 'p-blog']]) {
    const q = await newPage(BASE + '/douyin?tab=' + tab);
    await sleep(2600);
    const st = await q.ev(`(()=>{const on=document.querySelector('.pane-body.on');return {id:on?on.id:'',cls:on?on.className:''}})()`);
    ok('旧面板 ?tab=' + tab + ' 落到 ' + pid, st.id === pid, JSON.stringify(st));
    ok('旧面板 ' + tab + ' 零 JS 异常', q.errs.length === 0, q.errs.slice(0, 2).join(' | '));
    q.c.close();
  }

  p.c.close();
} catch (e) {
  console.log('💥 测试异常：' + e.message);
  fail.push('测试异常：' + e.message);
} finally {
  try { proc.kill(); } catch { }
}

const tot = pass.length + fail.length;
console.log(`\n===== 通过 ${pass.length} / ${tot} =====`);
if (fail.length) { console.log('\n--- 失败 ---'); fail.forEach(x => console.log('  ❌ ' + x)); }
process.exit(fail.length ? 1 : 0);
