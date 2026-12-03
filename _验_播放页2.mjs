import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE='C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT=9363; const URL='http://127.0.0.1:9123/douyin';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'dyv5-'));
const proc=spawn(EDGE,[`--remote-debugging-port=${PORT}`,`--user-data-dir=${tmp}`,'--no-first-run','--window-position=0,0','--window-size=1560,1250',URL],{stdio:'ignore'});
let page=null;
for(let i=0;i<50;i++){await sleep(600);try{const ts=await(await fetch(`http://127.0.0.1:${PORT}/json`)).json();page=ts.find(t=>(t.url||'').includes('/douyin'));if(page)break;}catch(e){}}
const ws=new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r,j)=>{const t=setTimeout(()=>j(new Error('ws')),9000);ws.onopen=()=>{clearTimeout(t);r();};ws.onerror=()=>{clearTimeout(t);j(new Error('ws'));};});
let id=0;const pend=new Map();
ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&pend.has(m.id)){pend.get(m.id)(m);pend.delete(m.id);}};
const send=(m,p={})=>new Promise(r=>{const i=++id;pend.set(i,r);ws.send(JSON.stringify({id:i,method:m,params:p}));});
const ev=async x=>{const r=await send('Runtime.evaluate',{expression:x,returnByValue:true,awaitPromise:true});return r.result?.result?.value;};
await send('Runtime.enable');await send('Page.enable');
let rows=0;for(let i=0;i<40;i++){rows=await ev(`document.querySelectorAll('#fl-items .flrow').length`);if(rows>0)break;await sleep(500);}
await ev(`(function(){const b=[...document.querySelectorAll("#fl-chips button")].find(x=>x.textContent.includes("采集完成"));if(b)b.click();return 1;})()`); await sleep(1500);
// 取出第一行「▶ 播放」按钮 onclick 里真正会打开的 URL（就是功能本身）
const u=await ev(`(function(){
  const b=document.querySelector('#fl-items .flrow .flacts button');
  if(!b) return null;
  const oc=b.getAttribute('onclick')||'';
  const m=oc.match(/window\\.open\\(\\s*decodeURIComponent\\('([^']+)'\\)/);
  return m?decodeURIComponent(m[1]):('NO_MATCH:'+oc.slice(0,120));
})()`);
console.log('播放目标:',String(u).slice(0,120));
if(!u||String(u).startsWith('NO_MATCH')){console.log('FAIL 取不到播放URL');process.exit(1);}
await send('Page.navigate',{url:'http://127.0.0.1:9123'+u.replace('http://127.0.0.1:9123','')});
await sleep(4000);
let a=null;
for(let i=0;i<15;i++){a=await ev(`(function(){const v=document.querySelector('video');return v?{rs:v.readyState,p:v.paused,dur:v.duration,cur:v.currentTime,w:v.videoWidth,h:v.videoHeight}:null;})()`);if(a&&a.rs>=2)break;await sleep(800);}
console.log('加载:',JSON.stringify(a));
await ev(`(function(){const v=document.querySelector('video');if(v){v.muted=true;v.play&&v.play();}return 1;})()`);
await sleep(3000);
const b2=await ev(`(function(){const v=document.querySelector('video');return v?{rs:v.readyState,p:v.paused,dur:v.duration,cur:v.currentTime,w:v.videoWidth,h:v.videoHeight}:null;})()`);
console.log('起播:',JSON.stringify(b2));
const good=a&&b2&&a.rs>=2&&b2.cur>a.cur+0.3;
console.log(good?`PASS 播放页真在播 ${a.cur.toFixed(2)}→${b2.cur.toFixed(2)} / 时长 ${(a.dur||0).toFixed(1)}s`:'FAIL');
try{ws.close();}catch(e){}try{proc.kill();}catch(e){}
process.exit(good?0:1);

