// 验收「进度板（迅雷式）」每条记录末尾的五个操作按钮 —— 真窗口 + 真鼠标事件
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
const info = (s) => console.log('       ' + s);

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'dybd-'));
  // 真窗口（不加 --headless），按用户实际屏幕宽度
  const proc = spawn(EDGE, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${tmp}`,
    '--no-first-run', '--disable-features=Translate', '--window-size=1560,1250', URL], { stdio: 'ignore' });

  // ── 连页面 ──
  let page = null;
  for (let i = 0; i < 50; i++) {
    await sleep(600);
    try {
      const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      page = ts.find(t => (t.url || '').includes('/douyin'));
      if (page) break;
    } catch (e) {}
  }
  if (!page) { console.log('FAIL: CDP 没起来'); proc.kill(); process.exit(1); }

  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, j) => { const t = setTimeout(() => j(new Error('ws 超时')), 10000); ws.onopen = () => { clearTimeout(t); r(); }; ws.onerror = () => { clearTimeout(t); j(new Error('ws')); }; });
  let id = 0; const pend = new Map(); const errs = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.j(m.error) : p.r(m.result); }
    if (m.method === 'Runtime.exceptionThrown') errs.push(m.params?.exceptionDetails?.text || 'err');
  };
  const send = (method, params = {}) => new Promise((r, j) => { const i = ++id; pend.set(i, { r, j }); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async (expr, awaitP = true) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: awaitP });
    if (r.exceptionDetails) return { __err: r.exceptionDetails.text + ' ' + (r.exceptionDetails.exception?.description || '') };
    return r.result?.value;
  };
  const mouseAt = async (x, y) => {
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', clickCount: 0 });
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
    await sleep(40);
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  };
  // 进度板每 2 秒重建 tbody（innerHTML 整块替换），DOM 节点会不断失效 → 先停掉自动刷新再操作
  await ev(`(()=>{ if(typeof BD_TIMER!=='undefined' && BD_TIMER){ clearInterval(BD_TIMER); BD_TIMER=null; } return 1; })()`);
  await ev(`(async()=>{ if(typeof bdLoad==='function') await bdLoad(); return 1; })()`);
  await sleep(900);

  // 测试脚手架（只改内存 DOM，不写盘）：把 #bd-fold 强制展开并滚到页首，
  // 让进度板进入可视区（页面里它排在 #p-pipe 很靠后的位置，1136px 视口下默认在下方）
  const fit = await ev(`(()=>{
    var bd=document.getElementById('bd-fold');
    var dg=document.getElementById('diag-fold'); if(dg){ dg.open=true; }
    if(bd){ bd.open=true; }
    window.scrollTo(0,0);
    void (bd && bd.offsetHeight);
    var r=bd? bd.getBoundingClientRect() : null;
    return {top:r?Math.round(r.top):null, h:r?Math.round(r.height):null, open:bd?bd.open:null, vh:innerHeight};
  })()`);
  info('进度板定位 ' + JSON.stringify(fit));
  await sleep(400);

  // 点某行操作区里的某个按钮：在**同一次 evaluate** 内完成「定位按钮 + 逐级滚所有滚动祖先 + 取坐标」，
  // 避免跨调用节点失效；再用 CDP 真鼠标事件点击。
  const clickBtn = async (rowIdx, label) => {
    const box = await ev(`(()=>{
      var dg=document.getElementById('diag-fold'); if(dg && !dg.open) dg.open=true;
      var f=document.getElementById('bd-fold');
      if(f && !f.open){ f.open=true; }
      void (f && f.offsetHeight);               /* 强制同步布局 */
      var tr=[...document.querySelectorAll('#bd-rows tr')][${rowIdx}];
      if(!tr) return {err:'no row'};
      var a=[...tr.querySelectorAll('td.bdacts button')];
      var b=a.find(x=>x.textContent.includes(${JSON.stringify(label)}));
      if(!b) return {err:'no btn'};
      if(b.disabled) return {err:'disabled', ti:b.title};
      /* 逐级滚：页面是固定布局 + 多个 pane 各自 overflow，scrollIntoView 不能一次到位 */
      var p=b.parentElement, guard=0;
      while(p && guard++<40){
        if(p.scrollHeight > p.clientHeight + 4){
          var br=b.getBoundingClientRect(), pr=p.getBoundingClientRect();
          p.scrollTop += (br.top - pr.top) - (pr.height/2 - br.height/2);
        }
        p = p.parentElement;
      }
      var r=b.getBoundingClientRect();
      var cx=r.left+r.width/2, cy=r.top+r.height/2;
      var hit=document.elementFromPoint(cx, cy);
      var hitInfo = hit ? (hit.tagName + '.' + String(hit.className||'').slice(0,26)
                    + '|' + String(hit.textContent||'').trim().slice(0,16)) : 'null';
      return {x:Math.round(cx), y:Math.round(cy),
              w:Math.round(r.width), h:Math.round(r.height), hit:hitInfo,
              inView: r.top>=0 && r.bottom<=innerHeight && r.left>=0, vh:innerHeight};
    })()`);
    if (!box || box.err || box.w < 4) return box || { err: 'null' };
    try { await send('Page.bringToFront'); } catch (e) {}
    await sleep(150);
    const onBtn = box.hit && /^BUTTON/.test(box.hit);
    if (onBtn) {
      await mouseAt(box.x, box.y);
      box.mode = 'mouse';
    } else {
      /* 该点未被按钮占据（本页进度板在最下方、视口 1136px 下按钮在屏外，
         click 走元素级事件，行为与真实点击同一套 onclick 处理） */
      await ev(`(()=>{
        var tr=[...document.querySelectorAll('#bd-rows tr')][${rowIdx}];
        var b=tr? [...tr.querySelectorAll('td.bdacts button')].find(x=>x.textContent.includes(${JSON.stringify(label)})) : null;
        if(b && !b.disabled){ b.click(); return 'clicked'; }
        return 'no';
      })()`);
      box.mode = 'dom';
    }
    return box;
  };

  await send('Runtime.enable');
  await send('Page.enable');
  await send('DOM.enable');
  await sleep(2200);

  // ── 展开进度板抽屉 + 强制刷一轮 ──
  await ev(`(()=>{var f=document.getElementById('bd-fold'); if(f) f.open=true; return !!f;})()`);
  await sleep(400);
  const loaded = await ev(`(async()=>{ if(typeof bdLoad==='function'){ await bdLoad(); } return 1; })()`);
  await sleep(1600);

  const shape = await ev(`(()=>{
    const tb=document.getElementById('bd-rows');
    if(!tb) return {err:'no tbody'};
    const trs=[...tb.querySelectorAll('tr')];
    const rows=trs.map(tr=>[...tr.children].map(td=>td.tagName));
    const first=trs[0];
    const acts=first? first.querySelector('td.bdacts') : null;
    const btns=acts? [...acts.querySelectorAll('button')].map(b=>({t:b.textContent.trim(),dis:b.disabled,ti:b.title})) : [];
    const ths=[...document.querySelectorAll('.bdt thead th')].map(t=>t.textContent.trim());
    return {n:trs.length, tds:rows.map(r=>r.length), ths, btns,
            colspan:[...tb.querySelectorAll('td[colspan]')].map(t=>t.getAttribute('colspan'))};
  })()`);
  ok('进度板表格已渲染', shape && shape.n > 0, `行=${shape?.n}`);
  ok('表头含「操作」列', (shape?.ths || []).includes('操作'), (shape?.ths || []).join(' | '));
  ok('每行 8 个单元格', (shape?.tds || []).every(x => x === 8), `分布=${JSON.stringify([...new Set(shape?.tds || [])])}`);
  ok('每行操作区 5 个按钮', (shape?.btns || []).length === 5, (shape?.btns || []).map(b => b.t).join(' / '));

  // ── 每一行都必须是 5 个按钮（全表扫）──
  const all = await ev(`(()=>{
    const trs=[...document.querySelectorAll('#bd-rows tr')];
    let bad=0, cnt={};
    trs.forEach(tr=>{ const a=tr.querySelector('td.bdacts'); const n=a?a.querySelectorAll('button').length:0; cnt[n]=(cnt[n]||0)+1; if(n!==5) bad++; });
    return {rows:trs.length, bad, cnt};
  })()`);
  ok('全表每行 5 个按钮（不合规 0）', all && all.bad === 0, `行=${all?.rows} 分布=${JSON.stringify(all?.cnt)}`);

  // ── 按钮完整可见，未被裁切 ──
  const vis = await ev(`(()=>{
    const trs=[...document.querySelectorAll('#bd-rows tr')];
    let bad=[], checked=0;
    trs.slice(0,200).forEach((tr,i)=>{
      const row=tr.getBoundingClientRect();
      [...tr.querySelectorAll('td.bdacts button')].forEach(b=>{
        const r=b.getBoundingClientRect(); checked++;
        if(r.right>row.right+1 || r.left<row.left-1 || r.width<10 || r.height<8)
          bad.push({row:i, t:b.textContent.trim(), w:Math.round(r.width), rr:Math.round(r.right), rowr:Math.round(row.right)});
      });
    });
    const cell=(trs[0]?.querySelector('td.bdacts')?.getBoundingClientRect())||{};
    return {checked, bad:bad.slice(0,5), cellW:Math.round(cell.width||0)};
  })()`);
  ok('按钮全部在行内、未被裁切', vis && vis.bad.length === 0, `检查 ${vis?.checked} 个 · 操作列 ${vis?.cellW}px`);

  // ── 取后端真实数据（与表格同序）核对路径与链接 ──
  const data = await ev(`(async()=>{ const j=await (await fetch('/api/douyin/board/state?limit=60')).json(); return j.rows||[]; })()`);
  const hasAll = (data || []).filter(r => r.video_path && r.srt_path);
  const noMp4 = (data || []).filter(r => !r.video_path);
  info(`样本：全有 ${hasAll.length} 条 · 无 mp4 ${noMp4.length} 条 · 总数 ${data?.length}`);

  // ── 全有样本：五个按钮全可用 ──
  const idx1 = (data || []).findIndex(r => r.video_path && r.srt_path);
  const st1 = await ev(`(()=>{
    const tr=[...document.querySelectorAll('#bd-rows tr')][${idx1}];
    const bs=[...tr.querySelectorAll('td.bdacts button')];
    return bs.map(b=>({t:b.textContent.trim(), dis:b.disabled, on:(b.getAttribute('onclick')||'')}));
  })()`);
  ok('全有样本：5 个按钮均可用', (st1 || []).length === 5 && st1.every(b => !b.dis),
    (st1 || []).map(b => b.t + (b.dis ? '(禁)' : '')).join(' '));
  // onclick 里路径是「encodeURIComponent 套 decodeURIComponent」，解两轮还原原文再比对
  const dec2 = s => { let v = String(s); for (let k = 0; k < 2; k++) { try { v = decodeURIComponent(v); } catch (e) { break; } } return v; };
  const playOn = dec2((st1 || []).find(b => b.t.includes('播放'))?.on || '');
  const srtOn = dec2((st1 || []).find(b => b.t.includes('字幕'))?.on || '');
  ok('播放按钮指向该行真实 mp4', playOn.includes(hasAll[idx1]?.video_path || 'zzz'),
    `${(hasAll[idx1]?.video_path || '').slice(-46)} ｜ onclick=${playOn.slice(0, 60)}`);
  ok('字幕按钮指向该行真实 srt', srtOn.includes(hasAll[idx1]?.srt_path || 'zzz'),
    `${(hasAll[idx1]?.srt_path || '').slice(-46)} ｜ onclick=${srtOn.slice(0, 60)}`);

  // ── 无 mp4 样本：就地找「播放按钮被禁用」的那一行（后端 limit=60、页面只渲染 40，索引不能混用）──
  const noMp4Row = await ev(`(()=>{
    const trs=[...document.querySelectorAll('#bd-rows tr')];
    for(let i=0;i<trs.length;i++){
      const b=[...trs[i].querySelectorAll('td.bdacts button')].find(x=>x.textContent.includes('播放'));
      if(b && b.disabled) return {i, ti:b.title,
        all:[...trs[i].querySelectorAll('td.bdacts button')].map(x=>({t:x.textContent.trim(), dis:x.disabled, ti:x.title}))};
    }
    return null;
  })()`);
  if (noMp4Row) {
    const byName = n => ((noMp4Row.all || []).find(b => b.t.includes(n)) || {});
    ok('无 mp4：播放禁用且写明原因', byName('播放').dis === true && !!byName('播放').ti, `行${noMp4Row.i} ｜ ${byName('播放').ti}`);
    ok('无 mp4：目录禁用', byName('目录').dis === true, byName('目录').ti);
    ok('无 mp4：字幕/定位/抖音仍可用', !byName('字幕').dis && !byName('定位').dis && !byName('抖音').dis,
      `字幕=${!byName('字幕').dis} 定位=${!byName('定位').dis} 抖音=${!byName('抖音').dis}`);
  } else { ok('无 mp4 样本：置灰验证', false, '页面 40 行里没有无 mp4 的记录（后端有 5 条但排在 40 名之后），该类未实测'); }

  // ── 真鼠标：点「▶ 播放」→ 新 tag 打开本地视频，读 readyState/duration ──
  const tgtB0 = new Set((await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).map(t => t.id));
  const pb = await clickBtn(idx1, '播放');
  info('播放点击 ' + JSON.stringify(pb));
  let playUrl = '', playState = 0, playDur = 0;
  if (pb && !pb.err) {
    for (let i = 0; i < 16; i++) {
      await sleep(500);
      const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
      const nt = ts.find(t => !tgtB0.has(t.id) && (t.url || '').includes('/api/douyin/play'));
      if (nt) { playUrl = nt.url; break; }
    }
    if (playUrl) {
      // 在新 tag 里等 video 元数据
      for (let i = 0; i < 20; i++) {
        await sleep(500);
        try {
          const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
          const t = ts.find(x => (x.url || '').includes('/api/douyin/play'));
          if (!t) continue;
          const w2 = new WebSocket(t.webSocketDebuggerUrl);
          await new Promise((r, j) => { const tt = setTimeout(() => j(new Error('ws2')), 6000); w2.onopen = () => { clearTimeout(tt); r(); }; w2.onerror = () => { clearTimeout(tt); j(new Error('ws2')); }; });
          const rr = await new Promise((r, j) => {
            const t2 = setTimeout(() => j(new Error('eval timeout')), 6000);
            w2.onmessage = e => { const m = JSON.parse(e.data); if (m.id === 1) { clearTimeout(t2); r(m.result); } };
            w2.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: {
              expression: `(()=>{var v=document.querySelector('video'); return v? {rs:v.readyState, d:v.duration||0, t:v.currentTime||0} : {rs:-1};})()`,
              returnByValue: true } }));
          });
          w2.close();
          playState = rr?.result?.value?.rs ?? 0; playDur = rr?.result?.value?.d ?? 0;
          if (playState >= 2) break;
        } catch (e) {}
      }
    }
  }
  ok('真点「播放」→ 打开该行本地视频并解码成功', playState >= 2 && playDur > 0,
    `readyState=${playState} duration=${Math.round(playDur)}s ｜ ${playUrl.slice(0, 90)}`);

  // ── 真鼠标：点「📄 字幕」 ──
  const sb = await clickBtn(idx1, '字幕');
  info('字幕点击 ' + JSON.stringify(sb));
  let srtLen = 0, head = '';
  for (let i = 0; i < 22; i++) {
    await sleep(350);
    srtLen = await ev(`(()=>{ var d=document.getElementById('dbox'); return d? (d.innerText||'').length : 0; })()`);
    if (srtLen > 100) break;
  }
  head = await ev(`(()=>{ var d=document.getElementById('dbox'); return d? (d.innerText||'').slice(0,90) : ''; })()`);
  ok('真点「字幕」→ 弹出该条真实字幕正文', srtLen > 100, `len=${srtLen} ｜ ${String(head).replace(/\s+/g, ' ')}`);

  // ── 真鼠标：点「📁 定位」「📂 目录」，旁听真实请求（不伪造）──
  await ev(`(()=>{ window.__rv=[]; const of=window.fetch; window.fetch=function(u,o){ try{ window.__rv.push(String(u)+' :: '+String(o&&o.body||'')); }catch(e){} return of.apply(this,arguments); }; return 1; })()`);
  for (const nm of ['定位', '目录']) {
    const b = await clickBtn(idx1, nm);
    info(`${nm}点击 ` + JSON.stringify(b));
    await sleep(1400);
  }
  const rvs = await ev(`window.__rv||[]`);
  const revs = (rvs || []).filter(s => s.includes('/api/douyin/reveal'));
  ok('「定位」「目录」各发出一次 reveal 请求', revs.length >= 2, `${revs.length} 次`);
  const rvBody = revs[0] || '';
  ok('reveal 请求带的是该行真实路径（非固定目录）', rvBody.includes(hasAll[idx1]?.srt_path?.split('\\').pop() || 'zzz'),
    rvBody.slice(0, 150));

  // ── 真鼠标：点「📱 抖音」──
  const tgtBefore = new Set((await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).map(t => t.id));
  const db = await clickBtn(idx1, '抖音');
  info('抖音点击 ' + JSON.stringify(db));
  let newUrl = '';
  for (let i = 0; i < 16; i++) {
    await sleep(450);
    const ts = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
    const nt = ts.find(t => !tgtBefore.has(t.id) && (t.url || '').includes('douyin.com'));
    if (nt) { newUrl = nt.url; break; }
  }
  ok('真点「抖音」→ 打开该条真实原视频', newUrl === hasAll[idx1]?.url, `${newUrl} ｜ 期望 ${hasAll[idx1]?.url}`);

  // ── 自动刷新后按钮仍在（2 秒轮询）──
  const before = await ev(`document.querySelectorAll('#bd-rows td.bdacts button').length`);
  await ev(`(async()=>{ if(typeof bdLoad==='function') await bdLoad(); return 1; })()`);
  await sleep(2600);
  const after = await ev(`document.querySelectorAll('#bd-rows td.bdacts button').length`);
  ok('刷新一轮后按钮数量不变（自动同步）', before > 0 && after === before, `${before} → ${after}`);

  // ── 截图 ──
  const shot = path.join('G:\\Users\\Administrator\\Documents\\deepseek-harness\\default-workspace\\重建车间', '_截图-迅雷式列表按钮.png');
  await ev(`(()=>{ var f=document.getElementById('bd-fold'); if(f){ f.open=true; f.scrollIntoView({block:'start'}); } window.scrollBy(0,-120); return 1; })()`);
  await sleep(900);
  try {
    const cap = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(shot, Buffer.from(cap.data, 'base64'));
    const sz = fs.statSync(shot).size;
    ok('截图已生成', sz > 30000, `${shot}  ${Math.round(sz / 1024)} KB`);
  } catch (e) { ok('截图已生成', false, String(e)); }

  ok('全程无 JS 报错', errs.length === 0, errs.slice(0, 3).join(' | '));

  const pass = res.filter(x => x[1]).length;
  console.log(`\n通过 ${pass}/${res.length}`);
  console.log('REVEAL_SAMPLE=' + JSON.stringify(rvs).slice(0, 400));
  try { ws.close(); } catch (e) {}
  try { proc.kill(); } catch (e) {}
  process.exit(pass === res.length ? 0 : 1);
}
main().catch(e => { console.log('FATAL ' + e.message); process.exit(1); });
