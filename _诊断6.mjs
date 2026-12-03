import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9417;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const udd = mkdtempSync(path.join(tmpdir(), 'edgeD6-'));
const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${udd}`, '--no-first-run','--no-default-browser-check','--disable-gpu','--window-size=1600,1000','about:blank'], { stdio: 'ignore' });
let ver=null; for(let i=0;i<40;i++){try{ver=await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();break;}catch{await sleep(300);}}
const t = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, {method:'PUT'})).json();
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={};
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
await send('Page.navigate', {url:'http://127.0.0.1:9123/douyin/v21'});
await sleep(7000);
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); if(r.result?.exceptionDetails) return 'ERR:'+JSON.stringify(r.result.exceptionDetails).slice(0,300); return r.result?.result?.value; };
console.log('LIB.length      :', await ev(`LIB.length`));
console.log('state.lib       :', await ev(`JSON.stringify(state.lib)`));
console.log('state.q         :', await ev(`JSON.stringify(state.q)`));
console.log('state 全部键     :', await ev(`JSON.stringify(Object.keys(state))`));
console.log('逐条件漏斗       :', await ev(`(()=>{
  let a = LIB.slice(); const s = state.lib; const r = {start:a.length};
  if(s.folder){a=a.filter(x=>x.folder===s.folder); r.afterFolder=a.length; r.folderVal=s.folder;}
  if(s.type){a=a.filter(x=>x.type===s.type); r.afterType=a.length; r.typeVal=s.type;}
  if(s.srt){a=a.filter(x=>String(x.has_srt?1:0)===s.srt); r.afterSrt=a.length;}
  if(s.vlm){a=a.filter(x=>String(x.has_vlm?1:0)===s.vlm); r.afterVlm=a.length;}
  if(state.q){const q=state.q.toLowerCase(); a=a.filter(x=>(x.title||'').toLowerCase().includes(q)||(x.author||'').toLowerCase().includes(q)||x.id.includes(q)); r.afterQ=a.length;}
  r.final=a.length; return JSON.stringify(r);
})()`));
console.log('LIB[0] 关键字段   :', await ev(`JSON.stringify({id:LIB[0]&&LIB[0].id,folder:LIB[0]&&LIB[0].folder,type:LIB[0]&&LIB[0].type,title:(LIB[0]&&LIB[0].title||'').slice(0,30)})`));
ws.close(); proc.kill();
