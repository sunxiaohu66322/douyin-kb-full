import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9418;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeD7-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${udd}`, '--no-first-run','--no-default-browser-check','--disable-gpu','--window-size=1600,1000','about:blank'], { stdio: 'ignore' });
let ver=null; for(let i=0;i<40;i++){try{ver=await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();break;}catch{await sleep(300);}}
const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, {method:'PUT'})).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={};
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
// 关键：在页面脚本执行前打桩，记录 LIB 何时被写、写了多少
await send('Page.enable');
await send('Page.addScriptToEvaluateOnNewDocument', { source: `
  window.__trace = [];
  const _push = Array.prototype.push;
  Array.prototype.push = function(...a){
    if (this && this.__tag === 'LIB') window.__trace.push('push:'+a.length+' -> len='+(this.length+a.length));
    return _push.apply(this, a);
  };
  Object.defineProperty(window, '__markLib', { value: function(arr){ try{ arr.__tag='LIB'; }catch(e){} } });
` });
await send('Page.navigate', {url:'http://127.0.0.1:9123/douyin/v21'});
await sleep(8000);
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); if(r.result?.exceptionDetails) return 'ERR:'+JSON.stringify(r.result.exceptionDetails).slice(0,300); return r.result?.result?.value; };
console.log('LIB.length        :', await ev(`LIB.length`));
console.log('D.lib.length      :', await ev(`D.lib.length`));
console.log('LIB===D.lib       :', await ev(`LIB === D.lib`));
console.log('D 是否 DATA      :', await ev(`typeof window.DATA`));
console.log('LIB 是否冻结     :', await ev(`Object.isFrozen(LIB)`));
console.log('LIB 描述符       :', await ev(`JSON.stringify((()=>{try{return Object.getOwnPropertyDescriptor(D,'lib')||{noproto:true}}catch(e){return {err:String(e)}}})())`));
console.log('cLib 显示        :', await ev(`(document.querySelector('#cLib')||{}).textContent`));
console.log('gridLib 子节点   :', await ev(`(document.querySelector('#gLib')||{children:{length:-1}}).children.length`));
console.log('--- 试推 1 个看生效否 ---');
console.log(await ev(`(()=>{const b=LIB.length; LIB.push({id:'__t'}); const a=LIB.length; LIB.pop(); return 'before='+b+' after='+a;})()`));
ws.close(); proc.kill();
