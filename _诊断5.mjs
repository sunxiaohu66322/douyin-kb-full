import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9416;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeD5-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${udd}`, '--no-first-run','--no-default-browser-check','--disable-gpu','--window-size=1600,1000','about:blank'], { stdio: 'ignore' });
let ver=null; for(let i=0;i<40;i++){try{ver=await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();break;}catch{await sleep(300);}}
const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, {method:'PUT'})).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={}; const logs=[];
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}
  if(d.method==='Runtime.consoleAPICalled') logs.push(d.params.type+': '+JSON.stringify(d.params.args.map(a=>a.value||a.description)).slice(0,160));
  if(d.method==='Runtime.exceptionThrown') logs.push('EXC: '+JSON.stringify(d.params.exceptionDetails).slice(0,200));});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
await send('Page.navigate', {url:'http://127.0.0.1:9123/douyin/v21'});
await sleep(7000);
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); if(r.result?.exceptionDetails) return 'ERR:'+JSON.stringify(r.result.exceptionDetails).slice(0,300); return r.result?.result?.value; };
console.log('libData().length (初始):', await ev(`libData().length`));
console.log('手动 await loadLive():', await ev(`(async()=>{try{const r=await loadLive();return 'ret='+r+' LIB='+LIB.length+' libData='+libData().length;}catch(e){return 'THROW: '+e.message+'\\n'+(e.stack||'').split('\\n').slice(0,3).join(' | ');}})()`));
console.log('之后 cards:', await ev(`document.querySelectorAll('.card').length`));
console.log('--- console 日志 ---');
logs.slice(0,15).forEach(l=>console.log('  ',l));
ws.close(); proc.kill();
