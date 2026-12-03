import http from 'node:http';
const jget = u => new Promise((res,rej)=>{http.get(u,r=>{let b='';r.on('data',d=>b+=d);r.on('end',()=>{try{res(JSON.parse(b))}catch(e){res({raw:b.slice(0,300)})}})}).on('error',rej)});
let targets=null, port=null;
for(const p of [9222,9333,9334]){ try{ targets = await jget(`http://127.0.0.1:${p}/json`); port=p; break; }catch(e){} }
if(!targets){ console.log('NO_BROWSER(9222/9333/9334 都没开调试口)'); process.exit(0); }
const arr = Array.isArray(targets)?targets:[];
const t = arr.find(x=>(x.url||'').includes('/douyin/v21'));
console.log('browser port', port, '| v21 标签:', t? '有' : '无');
if(!t){ console.log('请在浏览器里打开 http://127.0.0.1:9123/douyin/v21 再跑本脚本'); process.exit(0); }
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id=0; const pend={}; const cons=[];
ws.addEventListener('message', ev=>{const d=JSON.parse(ev.data); if(d.id&&pend[d.id]){pend[d.id](d);delete pend[d.id];}
  if(d.method==='Runtime.consoleAPICalled') cons.push(d.params.type+' | '+d.params.args.map(a=>String(a.value===undefined?a.description:a.value)).join(' ').slice(0,200));});
const send=(m,p)=>new Promise(r=>{const i=++id;pend[i]=r;ws.send(JSON.stringify({id:i,method:m,params:p}));});
await new Promise(r=>ws.addEventListener('open',r));
await send('Runtime.enable');
const ev = async e => { const r = await send('Runtime.evaluate',{expression:e,returnByValue:true,awaitPromise:true}); if(r.result?.exceptionDetails) return 'ERR:'+JSON.stringify(r.result.exceptionDetails).slice(0,200); return r.result?.result?.value; };
console.log('刷新前 LIB.length =', await ev(`typeof LIB!=='undefined'?LIB.length:'no LIB'`));
await ev(`location.reload()`);
await new Promise(r=>setTimeout(r, 16000));
console.log('刷新后 LIB.length =', await ev(`typeof LIB!=='undefined'?LIB.length:'no LIB'`));
console.log('cards =', await ev(`document.querySelectorAll('.card').length`));
console.log('cLib  =', await ev(`(document.querySelector('#cLib')||{}).textContent`));
console.log('gLib  =', String(await ev(`(document.querySelector('#gLib')||{innerHTML:''}).innerHTML.slice(0,200)`)));
console.log('--- console ---');
cons.slice(-10).forEach(c=>console.log('  '+c));
ws.close();
