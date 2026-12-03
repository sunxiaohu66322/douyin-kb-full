import { spawn } from 'node:child_process';
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const EDGE='C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT=9352; const URL='http://127.0.0.1:9123/douyin';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const res=[]; const ok=(n,p,note='')=>{res.push([n,!!p]);console.log((p?'OK  ':'FAIL')+'  '+n+(note?'  — '+note:''));};
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'dyc-'));
const proc=spawn(EDGE,[`--remote-debugging-port=${PORT}`,`--user-data-dir=${tmp}`,'--headless=new','--disable-gpu','--no-first-run','--hide-scrollbars','--window-size=1560,1200',URL],{stdio:'ignore'});
let page=null;
for(let i=0;i<40;i++){await sleep(700);try{const ts=await(await fetch(`http://127.0.0.1:${PORT}/json`)).json();page=ts.find(t=>(t.url||'').includes('/douyin'));if(page)break;}catch(e){}}
if(!page){console.log('FAIL CDP');proc.kill();process.exit(1);}
const ws=new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r,j)=>{const t=setTimeout(()=>j(new Error('ws')),8000);ws.onopen=()=>{clearTimeout(t);r();};ws.onerror=()=>{clearTimeout(t);j(new Error('ws'));};});
let id=0;const pend=new Map();const errs=[];
ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.method==='Runtime.exceptionThrown')errs.push((m.params.exceptionDetails?.text||'')+(m.params.exceptionDetails?.exception?.description||'').slice(0,120));if(m.id&&pend.has(m.id)){pend.get(m.id)(m);pend.delete(m.id);}};
const send=(method,params={})=>new Promise(r=>{const i=++id;pend.set(i,r);ws.send(JSON.stringify({id:i,method,params}));});
const ev=async x=>{const r=await send('Runtime.evaluate',{expression:x,returnByValue:true,awaitPromise:true});if(r.result?.exceptionDetails)return '__ERR__ '+(r.result.exceptionDetails.exception?.description||r.result.exceptionDetails.text);return r.result?.result?.value;};
await send('Runtime.enable');
let rows=0;
for(let i=0;i<40;i++){await sleep(800);rows=await ev("document.querySelectorAll('#fl-items .flrow').length")||0;if(rows>0)break;}
ok('列表已渲染',rows>0,'行数='+rows);

const chips=await ev("JSON.stringify([...document.querySelectorAll('#fl-chips button')].map(function(b){return b.textContent.trim()}))");
console.log('筛选档:',chips);
const clicked=await ev("(function(){var b=[...document.querySelectorAll('#fl-chips button')].find(function(x){return x.textContent.indexOf('采集完成')>=0});if(!b)return 'no-chip';b.click();return b.textContent.trim();})()");
ok('点中「已完成」筛选',clicked!=='no-chip','实际点击='+clicked);
await sleep(3000);

const geo=await ev(`(function(){
  var rs=[...document.querySelectorAll('#fl-items .flrow')];
  if(!rs.length) return {err:'no rows', filter:FL.filter};
  function dump(r){
    var a=r.querySelector('.flacts');
    if(!a) return {err:'no flacts'};
    var ab=a.getBoundingClientRect(); var rb=r.getBoundingClientRect();
    return {colW:Math.round(ab.width), rowRight:Math.round(rb.right),
      btns:[...a.querySelectorAll('button')].map(function(b){var q=b.getBoundingClientRect();
        return {t:b.textContent.trim(),w:Math.round(q.width),right:Math.round(q.right),visible:(q.width>0&&q.height>0)};})};
  }
  var out={filter:FL.filter, rowCount:rs.length, first:dump(rs[0]), second:rs[1]?dump(rs[1]):null, title:rs[0].innerText.slice(0,40)};
  var dl=document.querySelector('#dl-items .dl-item,#dl-items > div');
  if(dl){out.dlFirstBtn=[...dl.querySelectorAll('button')].map(function(b){return b.textContent.trim()});}
  return out;
})()`);
console.log('几何:',JSON.stringify(geo,null,1));
const b1=(geo.first&&geo.first.btns)||[];
ok('已完成首行按钮 ≥5',b1.length>=5,'实际='+b1.length+' ['+b1.map(b=>b.t).join(' | ')+']');
['播放','字幕','定位','目录','抖音'].forEach(function(L){const f=b1.find(b=>b.t.indexOf(L)>=0);ok('有「'+L+'」',!!f&&f.visible,f?('宽'+f.w+'px'):'缺失');});
const b2=(geo.second&&geo.second.btns)||[];
ok('第二行按钮也 ≥5',b2.length>=5,'实际='+b2.length);
const clipped=b1.filter(b=>b.right>geo.first.rowRight+1);
ok('无按钮被裁切',clipped.length===0,clipped.length?('被裁:'+clipped.map(b=>b.t).join(',')):'全部在行内');
ok('无 JS 报错',errs.length===0,errs.slice(0,2).join(' / '));
const pass=res.filter(r=>r[1]).length;
console.log('\n通过 '+pass+'/'+res.length);
proc.kill();process.exit(pass===res.length?0:2);

