import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9419;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeD8-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${udd}`, '--no-first-run','--no-default-browser-check','--disable-gpu','--window-size=1600,1000','about:blank'], { stdio: 'ignore' });
let ver=null; for(let i=0;i<40;i++){try{ver=await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();break;}catch{await sleep(300);}}
const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, {method:'PUT'})).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={};
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
await send('Page.enable');
// 在任何页面脚本之前注册全局错误捕获
await send('Page.addScriptToEvaluateOnNewDocument', { source: `
  window.__errs = [];
  window.addEventListener('error', e => window.__errs.push('ERROR: ' + (e.message||'') + ' @' + (e.filename||'').split('/').pop() + ':' + e.lineno));
  window.addEventListener('unhandledrejection', e => {
    const r = e.reason;
    window.__errs.push('REJECT: ' + (r && (r.message || String(r))) + ' | ' + (r && r.stack ? String(r.stack).split('\\n').slice(0,3).join(' <- ') : ''));
  });
` });
await send('Page.navigate', {url:'http://127.0.0.1:9123/douyin/v21'});
await sleep(9000);
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); if(r.result?.exceptionDetails) return 'ERR:'+JSON.stringify(r.result.exceptionDetails).slice(0,300); return r.result?.result?.value; };
console.log('LIB.length   :', await ev(`LIB.length`));
console.log('捕获到的错误 :');
console.log(await ev(`JSON.stringify(window.__errs, null, 1)`));
console.log('--- 检查关键 DOM 是否早就存在 ---');
console.log(await ev(`JSON.stringify({cLib: !!document.querySelector('#cLib'), gLib: !!document.querySelector('#gLib'), chipsLib: !!document.querySelector('#chipsLib'), cVlm: !!document.querySelector('#cVlm'), moreLib: !!document.querySelector('#moreLib')})`));
console.log('--- 手动跑一次并抓错 ---');
console.log(await ev(`(async()=>{try{const r=await loadLive(); return 'ok ret='+r+' LIB='+LIB.length;}catch(e){return 'THROW: '+e.message+' STACK: '+(e.stack||'').split('\\n').slice(0,4).join(' <- ');}})()`));
ws.close(); proc.kill();
