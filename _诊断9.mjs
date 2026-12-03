import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9420;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeD9-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${udd}`, '--no-first-run','--no-default-browser-check','--disable-gpu','--window-size=1600,1000','about:blank'], { stdio: 'ignore' });
let ver=null; for(let i=0;i<40;i++){try{ver=await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();break;}catch{await sleep(300);}}
const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, {method:'PUT'})).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={}; const warns=[];
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}
  if(d.method==='Runtime.consoleAPICalled' && (d.params.type==='warning'||d.params.type==='error'))
    warns.push(d.params.type+': '+JSON.stringify(d.params.args.map(a=>a.value||a.description)).slice(0,220));});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
await send('Page.navigate', {url:'http://127.0.0.1:9123/douyin/v21'});
await sleep(9000);
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); if(r.result?.exceptionDetails) return 'ERR:'+JSON.stringify(r.result.exceptionDetails).slice(0,300); return r.result?.result?.value; };
console.log('location.href :', await ev(`location.href`));
console.log('API 常量      :', await ev(`API`));
console.log('--- _get("/api/douyin/outlist") 实测 ---');
console.log(await ev(`(async()=>{const t0=Date.now(); const o=await _get('/api/douyin/outlist'); return JSON.stringify({ms:Date.now()-t0, ok:o&&o.ok, n:(o&&o.items||[]).length, error:o&&o.error&&String(o.error).slice(0,200)});})()`));
console.log('--- 裸 fetch 同 URL ---');
console.log(await ev(`(async()=>{const t0=Date.now(); try{const r=await fetch('/api/douyin/outlist'); const d=await r.json(); return JSON.stringify({ms:Date.now()-t0,status:r.status,ok:d.ok,n:(d.items||[]).length});}catch(e){return 'THROW '+e.message;}})()`));
console.log('--- console warn/error ---');
warns.slice(0,10).forEach(w=>console.log('  ',w));
ws.close(); proc.kill();
