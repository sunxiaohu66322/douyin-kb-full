import http from 'node:http';
const jget = u => new Promise((res,rej)=>{http.get(u,r=>{let b='';r.on('data',d=>b+=d);r.on('end',()=>{try{res(JSON.parse(b))}catch(e){res({raw:b.slice(0,200)})}})}).on('error',rej)});
const put = u => new Promise((res,rej)=>{const q=http.request(u,{method:'PUT'},r=>{let b='';r.on('data',d=>b+=d);r.on('end',()=>{try{res(JSON.parse(b))}catch(e){res({})}})});q.on('error',rej);q.end();});
let port=null; for(const p of [9222,9333]){ try{ await jget(`http://127.0.0.1:${p}/json`); port=p; break; }catch(e){} }
if(!port){ console.log('NO_BROWSER'); process.exit(0); }
const t = await put(`http://127.0.0.1:${port}/json/new?` + encodeURIComponent('http://127.0.0.1:9123/douyin/v21?v=' + Date.now()));
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={};
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); return r.result?.result?.value; };
for(let i=1;i<=6;i++){
  await new Promise(r=>setTimeout(r, 5000));
  const L = await ev(`typeof LIB!=='undefined'?LIB.length:-1`);
  const C = await ev(`document.querySelectorAll('.card').length`);
  console.log(`+${i*5}s LIB=${L} cards=${C}`);
  if(L>0 && C>0) break;
}
console.log('最终 gLib 前80:', String(await ev(`(document.querySelector('#gLib')||{innerHTML:''}).innerHTML.slice(0,80)`)).replace(/\s+/g,' '));
const id2 = t.id;
await send('Page.close').catch(()=>{});
ws.close();
