import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE='C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT=9359; const URL='http://127.0.0.1:9123/douyin';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'dyv4-'));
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
console.log('行数:',rows);
await sleep(800);
await ev(`(function(){const e=document.querySelector("#fl-items .flrow .flacts button");if(e)e.scrollIntoView({block:"center"});return 1;})()`); await sleep(1200); const box=await ev(`(function(){const e=document.querySelector("#fl-items .flrow .flacts button");if(!e)return null;const r=e.getBoundingClientRect();return {x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2),t:e.textContent.trim(),
          vis: r.top>=0 && r.bottom<=innerHeight, ih:innerHeight};
})()`);
console.log('按钮:',JSON.stringify(box));
if(!box||!box.vis){console.log('FAIL 按钮不在视口');process.exit(1);}
const before=new Set((await(await fetch(`http://127.0.0.1:${PORT}/json`)).json()).map(t=>t.id));
await send('Input.dispatchMouseEvent',{type:'mouseMoved',x:box.x,y:box.y});
await send('Input.dispatchMouseEvent',{type:'mousePressed',x:box.x,y:box.y,button:'left',clickCount:1});
await send('Input.dispatchMouseEvent',{type:'mouseReleased',x:box.x,y:box.y,button:'left',clickCount:1});
await sleep(3500);
let tab=null;
for(let i=0;i<15;i++){const ts=await(await fetch(`http://127.0.0.1:${PORT}/json`)).json();tab=ts.find(t=>!before.has(t.id)&&t.type==='page');if(tab)break;await sleep(500);}
if(!tab){console.log('FAIL 没新tab');process.exit(1);}
console.log('播放页:',tab.url.slice(0,110));
const ws2=new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((r,j)=>{const t=setTimeout(()=>j(new Error('ws2')),7000);ws2.onopen=()=>{clearTimeout(t);r();};ws2.onerror=()=>{clearTimeout(t);j(new Error('ws2'));};});
let i2=0;const p2=new Map();
ws2.onmessage=e=>{const m=JSON.parse(e.data);if(m.id&&p2.has(m.id)){p2.get(m.id)(m);p2.delete(m.id);}};
const s2=(m,p={})=>new Promise(r=>{const i=++i2;p2.set(i,r);ws2.send(JSON.stringify({id:i,method:m,params:p}));});
const e2=async x=>{const r=await s2('Runtime.evaluate',{expression:x,returnByValue:true,awaitPromise:true});return r.result?.result?.value;};
await s2('Runtime.enable');await s2('Page.bringToFront');
let a=null;
for(let i=0;i<12;i++){a=await e2(`(function(){const v=document.querySelector('video');return v?{rs:v.readyState,p:v.paused,dur:v.duration,cur:v.currentTime,w:v.videoWidth,h:v.videoHeight}:null;})()`);if(a&&a.rs>=2)break;await sleep(700);}
console.log('加载后:',JSON.stringify(a));
await e2(`(function(){const v=document.querySelector('video');v.muted=true;v.play&&v.play();return 1;})()`);
await sleep(3000);
const b2=await e2(`(function(){const v=document.querySelector('video');return v?{rs:v.readyState,p:v.paused,dur:v.duration,cur:v.currentTime,w:v.videoWidth,h:v.videoHeight}:null;})()`);
console.log('起播后:',JSON.stringify(b2));
const good=a&&b2&&a.rs>=2&&b2.cur>a.cur+0.3;
console.log(good?`PASS 真在播 ${a.cur.toFixed(2)}→${b2.cur.toFixed(2)} / 时长 ${(a.dur||0).toFixed(1)}s / ${a.w}x${a.h}`:'FAIL 未推进');
try{await s2('Page.close');}catch(e){}try{ws2.close();}catch(e){}try{ws.close();}catch(e){}try{proc.kill();}catch(e){}
process.exit(good?0:1);

