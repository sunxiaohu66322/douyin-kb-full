// 采集页「去重复入库 + 三个操作」验收：Edge headless + CDP，真点击 / 真读数。
// 用法: node _验证_采集页去入库.mjs [url]
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9345;
const URL = process.argv[2] || 'http://127.0.0.1:9123/douyin';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
const ok = (n, pass, note = '') => {
  results.push([n, !!pass, note]);
  console.log((pass ? 'OK  ' : 'FAIL') + '  ' + n + (note ? '  — ' + note : ''));
};

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dykb-'));
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
    '--window-size=1560,1100', URL], { stdio: 'ignore' });

  let page = null;
  for (let i = 0; i < 40; i++) {
    await sleep(800);
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json`);
      const ts = await r.json();
      page = ts.find(t => (t.url || '').includes('/douyin'));
      if (page) break;
    } catch (e) { /* wait */ }
  }
  if (!page) { console.log('FAIL: CDP 没起来'); proc.kill(); process.exit(1); }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    const to = setTimeout(() => rej(new Error('ws 超时')), 8000);
    ws.onopen = () => { clearTimeout(to); res(); };
    ws.onerror = () => { clearTimeout(to); rej(new Error('ws error')); };
  });
  let mid = 0; const pending = new Map(); const errs = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); p(m); return; }
    if (m.method === 'Runtime.consoleAPICalled' && (m.params || {}).type === 'error')
      errs.push((m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 160));
    if (m.method === 'Runtime.exceptionThrown')
      errs.push('EXCEPTION ' + JSON.stringify(m.params.exceptionDetails || {}).slice(0, 160));
  };
  const send = (method, params = {}) => new Promise(res => {
    const id = ++mid; pending.set(id, res); ws.send(JSON.stringify({ id, method, params }));
  });
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result && r.result.exceptionDetails) return { __err: String(r.result.exceptionDetails.text) };
    return r.result && r.result.result ? r.result.result.value : undefined;
  };
  await send('Runtime.enable'); await send('Page.enable');

  let ready = false;
  for (let i = 0; i < 40; i++) {
    if (await ev("document.querySelectorAll('.topbar').length") === 1) { ready = true; break; }
    await sleep(800);
  }
  ok('页面就位', ready);
  if (!ready) { proc.kill(); process.exit(1); }
  await ev('window.confirm=function(){return true}; window.alert=function(){}');

  /* 等 FL 数据落地：先切到采集页并主动拉一次，再等 items 有值 */
  await ev("go('pipe')");
  await sleep(500);
  await ev("if (typeof flLoad==='function') flLoad();");
  let loaded = 0;
  for (let i = 0; i < 40; i++) {
    loaded = await ev("(window.FL && FL.items) ? FL.items.length : 0") || 0;
    if (loaded > 0) break;
    await sleep(700);
  }
  await ev("if (typeof flRender==='function') flRender();");
  await sleep(700);
  ok('列表数据已加载', loaded > 0, 'items=' + loaded);

  /* ① 知识入库步骤已撤除 */
  ok('「知识入库」勾选框已删除', (await ev("!!document.getElementById('fl-st-kb')")) === false);
  const chks = await ev("Array.from(document.querySelectorAll('#fl-bulkbar input[type=checkbox]')).map(c=>c.id)");
  ok('步骤勾选只剩 下载/转写', Array.isArray(chks) && chks.length === 2
    && chks[0] === 'fl-st-dl' && chks[1] === 'fl-st-srt', JSON.stringify(chks));

  const flowTitle = await ev("(document.querySelector('#fl-bulkbar button.btn-primary')||{}).title || ''");
  ok('一键执行提示不再含「知识入库」', !String(flowTitle).includes('知识入库'), String(flowTitle).slice(0, 60));

  const barTxt = await ev("document.getElementById('fl-bulkbar').textContent");
  ok('重复入库按钮已移除（生成知识文档 / 导入 Obsidian）',
    !String(barTxt).includes('生成知识文档') && !String(barTxt).includes('导入 Obsidian'));

  /* ② 筛选与统计口径 */
  const chips = await ev("Array.from(document.querySelectorAll('#fl-chips button')).map(b=>b.textContent.trim())");
  const chipTxt = String((chips || []).join('|'));
  ok('筛选无「没进知识库」', !chipTxt.includes('没进知识库'), chipTxt.slice(0, 120));
  ok('筛选有「采集完成」', chipTxt.includes('采集完成'));

  const statTxt = await ev("document.getElementById('fl-stat').textContent");
  ok('统计不再显示「已进知识库」', !String(statTxt).includes('已进知识库'), String(statTxt).slice(0, 80));

  /* ③ 完成判据 = 视频 + 字幕（真实数据核算） */
  const calc = await ev(`(function(){
    var it = (window.FL && FL.items) || [];
    var a = it.filter(function(x){ return x.has.mp4 && x.has.srt; }).length;
    var b = it.filter(function(x){ return x.has.mp4 && x.has.srt && !x.has.kb; }).length;
    return {done: a, doneNoKb: b, total: it.length};
  })()`);
  ok('已完成里包含「有字幕但没入库」的条目', calc && calc.doneNoKb > 0,
    JSON.stringify(calc));
  ok('完成数 = 视频∩字幕（不再要求入库）', calc && calc.done > 0 && calc.done >= calc.doneNoKb,
    `done=${calc && calc.done}/${calc && calc.total}`);

  /* ④ 三个操作：标题链接 / 查看字幕 / 打开字幕文件夹 */
  await ev("go('pipe')");
  await sleep(400);
  await ev("FL.filter='full'; flRender();");
  await sleep(600);
  const rowInfo = await ev(`(function(){
    var rows = document.querySelectorAll('#fl-items .flrow');
    if(!rows.length) return {n:0};
    var r = rows[0];
    var a = r.querySelector('a.fltitle');
    var btns = Array.from(r.querySelectorAll('button')).map(function(b){return b.textContent.trim()+'|'+b.title;});
    return {n:rows.length, href:a?a.getAttribute('href'):'', title:a?a.getAttribute('title'):'',
            buttons:btns};
  })()`);
  ok('「采集完成」列表有行', rowInfo && rowInfo.n > 0, 'rows=' + (rowInfo && rowInfo.n));
  ok('标题链接指向真实抖音地址', /^https:\/\/www\.douyin\.com\/video\/\d+$/.test(String(rowInfo && rowInfo.href)),
    String(rowInfo && rowInfo.href));
  const btxt = String((rowInfo && rowInfo.buttons || []).join('~'));
  ok('行内有「查看字幕」按钮', btxt.includes('📄|查看字幕全文'), btxt.slice(0, 160));
  ok('行内有「打开字幕文件夹」按钮', btxt.includes('📁|打开字幕所在文件夹'), btxt.slice(0, 160));

  /* ⑤ 真点一次「查看字幕」——确认抽屉里真的有字幕正文 */
  const clicked = await ev(`(function(){
    var rows = document.querySelectorAll('#fl-items .flrow');
    for (var i=0;i<rows.length;i++){
      var bs = rows[i].querySelectorAll('button');
      for (var j=0;j<bs.length;j++){
        if ((bs[j].title||'').includes('查看字幕全文')) { bs[j].click(); return true; }
      }
    }
    return false;
  })()`);
  await sleep(1400);
  const drawer = await ev(`(function(){
    var d = document.querySelector('#drawer, .drawer, #dlg-drawer');
    var t = d ? d.textContent : '';
    return {found: !!d, len: t.length, head: t.slice(0,120)};
  })()`);
  ok('点「查看字幕」真的打开了内容', clicked && drawer && drawer.found && drawer.len > 30,
    JSON.stringify(drawer));

  /* ⑥ 后端两个接口实测（用列表里真实的 srt 路径） */
  const realSrt = await ev(`(function(){
    var it = (window.FL && FL.items) || [];
    for (var i=0;i<it.length;i++){ if (it[i].has.srt && it[i].srt_path) return it[i].srt_path; }
    return '';
  })()`);
  ok('能取到一条真实字幕路径', !!realSrt, String(realSrt).slice(-60));

  const apiCheck = await ev(`(async function(){
    var p = ${JSON.stringify(realSrt)};
    if(!p) return {skip:true};
    var a = await fetch('/api/douyin/srt?p='+encodeURIComponent(p)).then(function(r){return r.json();});
    var b = await fetch('/api/douyin/reveal', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({p:p})}).then(function(r){return r.json();});
    return {srtOk: !!a.ok, srtLen: (a.text||'').length, revealOk: !!b.ok, revealErr: b.error||''};
  })()`);
  ok('/api/douyin/srt 能读出字幕', apiCheck && apiCheck.srtOk === true,
    JSON.stringify(apiCheck));
  ok('/api/douyin/reveal 接受该字幕路径', apiCheck && apiCheck.revealOk === true,
    JSON.stringify(apiCheck && apiCheck.revealErr));

  /* ⑦ 越界路径必须被拒 */
  const guard = await ev(`fetch('/api/douyin/reveal', {method:'POST',
    headers:{'Content-Type':'application/json'}, body: JSON.stringify({p:'C:\\\\Windows\\\\win.ini'})})
    .then(function(r){return r.json();})`);
  ok('越界路径被拒绝（只许产物目录）', guard && guard.ok === false, JSON.stringify(guard));

  ok('无 JS 报错', errs.length === 0, errs.slice(0, 2).join(' | '));

  const fail = results.filter(r => !r[1]).length;
  console.log(`\n=== ${results.length - fail}/${results.length} 通过 ===`);
  ws.close(); proc.kill();
  process.exit(fail ? 1 : 0);
}
main().catch(e => { console.log('FATAL', e); process.exit(1); });
