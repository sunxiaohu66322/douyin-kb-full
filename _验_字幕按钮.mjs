import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE='C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT=9353; const URL='http://127.0.0.1:9123/douyin';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const res=[]; const ok=(n,p,note='')=>{res.push([n,!!p]);console.log((p?'OK  ':'FAIL')+'  '+n+(note?'  — '+note:''));};
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'dyd-'));
const proc=spawn(EDGE,[`--remote-debugging-port=${PORT}`,`--user-data-dir=${tmp}`,'--headless=new','--disable-gpu','--no-first-run','--hide-scrollbars','--window-size=1560,1200',URL],{stdio:'ignore'});
let page=null;
for(let i=0;i<40;i++){await sleep(700);try{const ts=await(await fetch(`http://127.0.0.1:${PORT}/json`)).json();page=ts.find(t=>(t.url||'').includes('/douyin'));if(page)break;}catch(e){}}
const ws=new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r,j)=>{const t=setTimeout(()=>j(new Error('ws')),8000);ws.onopen=()=>{clearTimeout(t);r();};ws.onerror=()=>{clearTimeout(t);j(new Error('ws'));};});
let id=0;const pend=new Map();const errs=[];
ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.method==='Runtime.exceptionThrown')errs.push((m.params.exceptionDetails?.text||'')+(m.params.exceptionDetails?.exception?.description||'').slice(0,140));if(m.id&&pend.has(m.id)){pend.get(m.id)(m);pend.delete(m.id);}};
const send=(m,p={})=>new Promise(r=>{const i=++id;pend.set(i,r);ws.send(JSON.stringify({id:i,method:m,params:p}));});
const ev=async x=>{const r=await send('Runtime.evaluate',{expression:x,returnByValue:true,awaitPromise:true});if(r.result?.exceptionDetails)return '__ERR__ '+(r.result.exceptionDetails.exception?.description||'').slice(0,200);return r.result?.result?.value;};
await send('Runtime.enable');
for(let i=0;i<40;i++){await sleep(800);if((await ev("document.querySelectorAll('#fl-items .flrow').length"))>0)break;}
await ev("(function(){var b=[...document.querySelectorAll('#fl-chips button')].find(function(x){return x.textContent.indexOf('采集完成')>=0});if(b)b.click();return 1})()");
await sleep(3000);
const before=await ev("document.querySelectorAll('#fl-items .flrow').length");
ok('采集完成档已就绪',before>0,'行数='+before);
// 真点第一行的「字幕」按钮
const clickRes=await ev(`(function(){
  var r=document.querySelector('#fl-items .flrow');
  var b=[...r.querySelectorAll('.flacts button')].find(function(x){return x.textContent.indexOf('字幕')>=0});
  if(!b) return 'no-btn';
  b.click(); return b.textContent.trim();
})()`);
ok('点中「字幕」按钮',clickRes!=='no-btn','返回='+clickRes);
await sleep(2200);
const drawer=await ev(`(function(){
  var cands=['#dbox','#drawer','.drawer','#srtbox','#fl-drawer'];
  for(var i=0;i<cands.length;i++){var e=document.querySelector(cands[i]);if(e&&e.offsetParent!==null&&e.innerText.trim().length>20)return {sel:cands[i],len:e.innerText.trim().length,head:e.innerText.trim().slice(0,90)};}
  var all=[...document.querySelectorAll('div')].filter(function(e){return e.offsetParent!==null&&/字幕全文/.test(e.innerText)&&e.innerText.length<20000;});
  if(all.length){var e=all[all.length-1];return {sel:'auto',len:e.innerText.trim().length,head:e.innerText.trim().slice(0,90)};}
  return {none:true, bodyLen:document.body.innerText.length};
})()`);
console.log('抽屉:',JSON.stringify(drawer));
ok('字幕抽屉有正文',!!(drawer&&drawer.len>50),drawer&&drawer.len?('长度='+drawer.len+' | '+drawer.head.slice(0,50)):'未弹出');
ok('无 JS 报错',errs.length===0,errs.slice(0,2).join(' / '));
const pass=res.filter(r=>r[1]).length;
console.log('\n通过 '+pass+'/'+res.length);
proc.kill();process.exit(pass===res.length?0:2);
