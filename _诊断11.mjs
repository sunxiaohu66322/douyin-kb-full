import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9422;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeDB-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${udd}`, '--no-first-run','--no-default-browser-check','--disable-gpu','--window-size=1600,1000','about:blank'], { stdio: 'ignore' });
let ver=null; for(let i=0;i<60;i++){try{ver=await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();break;}catch{await sleep(250);}}
if(!ver){console.log('EDGE_FAIL');proc.kill();process.exit(0);}
const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, {method:'PUT'})).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={}; const cons=[];
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}
  if(d.method==='Runtime.consoleAPICalled') cons.push(d.params.type+' | '+d.params.args.map(a=>String(a.value===undefined?a.description:a.value)).join(' ').slice(0,220));});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
await send('Page.navigate', {url:'http://127.0.0.1:9123/douyin/v21'});
await sleep(9000);
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true}); return r.result?.result?.value; };
console.log('LIB.length =', await ev(`LIB.length`));
console.log('cards =', await ev(`document.querySelectorAll('.card').length`));
console.log('gLib =', String(await ev(`(document.querySelector('#gLib')||{innerHTML:''}).innerHTML.slice(0,160)`)));
console.log('--- console ---');
cons.forEach(c=>console.log('  '+c));
ws.close(); proc.kill();
