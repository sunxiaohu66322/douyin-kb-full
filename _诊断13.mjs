import http from 'node:http';
const jget = u => new Promise((res,rej)=>{http.get(u,r=>{let b='';r.on('data',d=>b+=d);r.on('end',()=>{try{res(JSON.parse(b))}catch(e){res({raw:b.slice(0,200)})}})}).on('error',rej)});
let targets=null;
for(const p of [9222,9333,9334]){ try{ targets = await jget(`http://127.0.0.1:${p}/json`); break; }catch(e){} }
const t = (Array.isArray(targets)?targets:[]).find(x=>(x.url||'').includes('/douyin/v21'));
if(!t){ console.log('没有 v21 标签'); process.exit(0); }
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={};
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); if(r.result?.exceptionDetails) return 'ERR'; return r.result?.result?.value; };
for(let i=1;i<=4;i++){
  await new Promise(r=>setTimeout(r, 10000));
  const L = await ev(`typeof LIB!=='undefined'?LIB.length:-1`);
  const C = await ev(`document.querySelectorAll('.card').length`);
  const G = String(await ev(`(document.querySelector('#gLib')||{innerHTML:''}).innerHTML.slice(0,90)`)).replace(/\s+/g,' ');
  console.log(`+${i*10}s  LIB=${L}  cards=${C}  grid="${G}"`);
  if(L>0) break;
}
ws.close();
