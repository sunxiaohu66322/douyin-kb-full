# -*- coding: utf-8 -*-
"""拼进 /douyin/stt 页的「单视频转字幕」指挥卡片（纯 HTML+JS，绝对路径 API）。

与页面里原有的「全量重跑进度台」并存：那条是 Qwen 全库 1580 条、被总闸停着；
这块是主人要的「指定某一条视频就地转、看得到进度」。两者互不干扰。
"""
CARD = r"""
<style>
#oneStt{margin-top:22px;background:#161c26;border:1px solid #2b3646;border-radius:12px;
 padding:18px 20px}
#oneStt h2{font-size:16px;margin:0 0 2px;font-weight:600;color:#e6edf3}
#oneStt .desc{color:#8b949e;font-size:12.5px;margin-bottom:14px;line-height:1.8}
#oneStt .inrow{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}
#oneStt input{flex:1 1 320px;min-width:220px;background:#0d1117;border:1px solid #30363d;
 border-radius:8px;padding:9px 12px;color:#e6edf3;font-size:13px;font-family:inherit}
#oneStt input::placeholder{color:#6e7681}
#oneStt button{cursor:pointer;border:none;border-radius:8px;padding:9px 16px;font-size:13px;
 font-weight:600;color:#fff;background:#1f6feb}
#oneStt button.gh{background:#238636}
#oneStt button.gy{background:#30363d}
#oneStt button:disabled{opacity:.45;cursor:not-allowed}
#oneStt .barwrap2{background:#0d1117;border-radius:8px;height:22px;position:relative;
 overflow:hidden;border:1px solid #30363d;margin-top:12px}
#oneStt .barfill2{height:100%;background:linear-gradient(90deg,#1f6feb,#2ea043);width:0;
 transition:width .5s}
#oneStt .bartext2{position:absolute;inset:0;display:flex;align-items:center;
 justify-content:center;font-size:12px;font-weight:600;text-shadow:0 1px 2px #000}
#oneStt .kv{display:flex;gap:16px;flex-wrap:wrap;margin-top:12px;font-size:13px;color:#c9d1d9}
#oneStt .kv b{color:#58a6ff}
#oneStt .msg{margin-top:8px;font-size:12.5px;color:#d29922;min-height:18px;word-break:break-all}
#oneStt .log{margin-top:12px;background:#0d1117;border:1px solid #21262d;border-radius:8px;
 padding:10px 12px;font-size:12px;color:#8b949e;max-height:150px;overflow:auto;line-height:1.8}
#oneStt .log div{border-bottom:1px dashed #21262d;padding:2px 0}
#oneStt .tip{margin-top:12px;font-size:12px;color:#6e7681;line-height:1.9}
</style>
<div id="oneStt">
 <h2>🎯 单视频转字幕 · 指定哪条就转哪条</h2>
 <div class="desc">
  这一块专管「下载好了、字幕没出」：不依赖 9977 服务、不占显卡、不动全量重跑的总闸。<br>
  用 <b>本地 CPU 识别</b>，一条约几分钟；转完自动回填到快速处理的任务里，页面直接能看字幕。
 </div>
 <div class="inrow">
  <input id="os-video" placeholder="视频完整路径，例如 J:\抖音视频\9123\xxx.mp4">
  <button onclick="osRun('video')">转这一条</button>
 </div>
 <div class="inrow">
  <input id="os-task" placeholder="或填任务号，例如 q61 / q62（从批次逐条表里看）">
  <button class="gh" onclick="osRun('task')">按任务号转</button>
  <button class="gy" onclick="osMissing()">一键补齐所有缺字幕</button>
 </div>
 <div class="barwrap2"><div class="barfill2" id="os-fill"></div>
  <div class="bartext2" id="os-btxt">空闲</div></div>
 <div class="kv">
  <span>状态 <b id="os-st">—</b></span>
  <span>已完成 <b id="os-done">0</b></span>
  <span>待转 <b id="os-pend">0</b></span>
  <span>当前 <b id="os-cur">—</b></span>
  <span>步骤 <b id="os-step">—</b></span>
 </div>
 <div class="msg" id="os-msg"></div>
 <div class="log" id="os-log"><div>等待…</div></div>
 <div class="tip">
  进度每 3 秒自刷；关掉页面后台照转。<br>
  「一键补齐」会把快速处理里所有「有视频、没字幕」的任务一次性排进队列，逐条转、不重复。
 </div>
</div>
<script>
async function osPost(u,b){const r=await fetch(u,{method:'POST',
 headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});return r.json()}
function osEsc(s){return String(s==null?'':s).replace(/[&<>"]/g,
 c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function osRun(kind){
 const msg=document.getElementById('os-msg');msg.textContent='提交中…';
 let body={};
 if(kind==='video')body={video:document.getElementById('os-video').value.trim()};
 else body={task:document.getElementById('os-task').value.trim()};
 try{const r=await osPost('/api/douyin/one_stt/run',body);
  msg.textContent=r.ok?('已排入队列：新增 '+(r.added||0)+' 条，待转 '+(r.pending||0)+' 条'
    +(r.skipped?('，重复忽略 '+r.skipped+' 条'):'')):('❌ '+(r.error||'没排上'));
 }catch(e){msg.textContent='请求失败：'+e.message}
 setTimeout(osTick,700);
}
async function osMissing(){
 const msg=document.getElementById('os-msg');msg.textContent='扫描缺字幕任务中…';
 try{const r=await osPost('/api/douyin/one_stt/missing',{});
  msg.textContent=r.ok?('已排入队列：新增 '+(r.added||0)+' 条，待转 '+(r.pending||0)+' 条')
    :('❌ '+(r.error||'没排上'));
 }catch(e){msg.textContent='请求失败：'+e.message}
 setTimeout(osTick,700);
}
async function osTick(){
 let d;try{const r=await fetch('/api/douyin/one_stt/state');d=await r.json()}
 catch(e){document.getElementById('os-btxt').textContent='状态接口连不上';return}
 const done=d.done||0,pend=d.pending||0,total=d.total||0,pct=d.pct||0;
 document.getElementById('os-fill').style.width=pct+'%';
 document.getElementById('os-btxt').textContent=total?(done+' / '+total+'　'+pct+'%'):'空闲';
 document.getElementById('os-st').textContent=d.alive?'● 正在转':'■ 空闲';
 document.getElementById('os-st').style.color=d.alive?'#3fb950':'#8b949e';
 document.getElementById('os-done').textContent=done;
 document.getElementById('os-pend').textContent=pend;
 document.getElementById('os-cur').textContent=d.cur||'—';
 document.getElementById('os-step').textContent=d.step||'—';
 const lg=document.getElementById('os-log');
 lg.innerHTML=(d.recent&&d.recent.length)
  ?d.recent.slice().reverse().map(x=>'<div>'+osEsc(x.ts)+'　'+osEsc(x.msg)+'</div>').join('')
  :'<div>还没有记录</div>';
}
osTick();setInterval(osTick,3000);
</script>
"""
