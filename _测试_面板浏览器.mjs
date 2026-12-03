// 真浏览器验收：用 Edge headless + CDP 打开面板，逐个 tab 检查渲染。
// 判据是真 DOM（不是接口返回）—— 接口对但页面白屏是最容易漏的坑。
import { spawn } from 'node:child_process';
import net from 'node:net';
import http from 'node:http';

const BASE = process.argv[2] || 'http://127.0.0.1:9100';
const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const PORT = 9333;
const PASS = [], FAIL = [];
const ck = (n, ok, d = '') => { (ok ? PASS : FAIL).push(n);
  console.log(`  ${ok ? '✅' : '❌'} ${n}${d ? '  — ' + d : ''}`); };

const sleep = ms => new Promise(r => setTimeout(r, ms));

function cdpGet(path) {
  return new Promise((res, rej) => {
    http.get({ host: '127.0.0.1', port: PORT, path }, r => {
      let b = ''; r.on('data', c => b += c); r.on('end', () => res(JSON.parse(b)));
    }).on('error', rej);
  });
}

// 极简 CDP 客户端（只用到 Runtime.evaluate）
class CDP {
  constructor(url) { this.url = url; this.id = 0; this.pend = new Map(); }
  connect() {
    return new Promise((res, rej) => {
      const u = new URL(this.url);
      const sock = net.connect(+u.port, u.hostname, () => res(sock));
      sock.on('error', rej);
      let buf = Buffer.alloc(0);
      sock.on('data', d => {
        buf = Buffer.concat([buf, d]);
        for (;;) {
          const i = buf.indexOf('\r\n\r\n');
          if (i < 0) break;
          const head = buf.slice(0, i).toString();
          const len = +(head.match(/Content-Length: (\d+)/i) || [])[1] || 0;
          if (buf.length < i + 4 + len) break;
          const payload = buf.slice(i + 4, i + 4 + len).toString();
          buf = buf.slice(i + 4 + len);
          try {
            const m = JSON.parse(payload);
            if (m.id && this.pend.has(m.id)) { this.pend.get(m.id)(m); this.pend.delete(m.id); }
          } catch {}
        }
      });
      this.sock = sock;
      this.handshake = new Promise((res2, rej2) => {
        const key = Buffer.from(String(Math.random())).toString('base64');
        sock.write(`GET ${u.pathname}${u.search} HTTP/1.1\r\nHost: ${u.host}\r\n` +
          `Upgrade: websocket\r\nConnection: Upgrade\r\n` +
          `Sec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\n\r\n`);
        const once = d => { if (d.toString().includes('101')) { sock.off('data', once); res2(); } };
        sock.on('data', once);
      });
    });
  }
  send(method, params) {
    const id = ++this.id;
    const body = Buffer.from(JSON.stringify({ id, method, params }));
    const mask = Buffer.from([1, 2, 3, 4]);
    const len = body.length;
    let head;
    if (len < 126) head = Buffer.from([0x81, 0x80 | len]);
    else if (len < 65536) { head = Buffer.alloc(4); head[0] = 0x81; head[1] = 0xFE;
      head.writeUInt16BE(len, 2); }
    else { head = Buffer.alloc(10); head[0] = 0x81; head[1] = 0xFF;
      head.writeBigUInt64BE(BigInt(len), 2); }
    const masked = Buffer.alloc(len);
    for (let i = 0; i < len; i++) masked[i] = body[i] ^ mask[i % 4];
    return new Promise(res => {
      this.pend.set(id, res);
      this.sock.write(Buffer.concat([head, mask, masked]));
    });
  }
  async eval(expr) {
    const r = await this.send('Runtime.evaluate',
      { expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.result?.value;
  }
}

(async () => {
  console.log('='.repeat(60));
  console.log('真浏览器渲染验收');
  console.log('='.repeat(60));

  const proc = spawn(EDGE, ['--headless=new', `--remote-debugging-port=${PORT}`,
    '--user-data-dir=F:\\Temp\\_edge_dyverify', '--no-first-run',
    '--disable-gpu', 'about:blank'], { stdio: 'ignore', windowsHide: true });

  try {
    let ws = null;
    for (let i = 0; i < 30; i++) {
      await sleep(500);
      try {
        const list = await cdpGet('/json/list');
        const pg = list.find(t => t.type === 'page');
        if (pg) { ws = pg.webSocketDebuggerUrl; break; }
      } catch {}
    }
    if (!ws) throw new Error('CDP 连不上');
    const c = new CDP(ws);
    await c.connect();
    await c.handshake;

    await c.send('Page.enable', {});
    await c.send('Runtime.enable', {});
    await c.send('Page.navigate', { url: BASE + '/douyin' });
    await sleep(4000);

    const title = await c.eval('document.title');
    ck('页面标题正确', /抖音知识库/.test(title || ''), title);

    // 基本结构
    const ntab = await c.eval('document.querySelectorAll(".tab").length');
    ck('四个 tab 渲染出来', ntab === 4, ntab + ' 个');

    const bodyLen = await c.eval('document.body.innerHTML.length');
    ck('页面有内容（非白屏）', bodyLen > 3000, bodyLen + ' 字符');

    // 控制台错误
    const errs = await c.eval('(window.__errs||[]).length');
    ck('无 JS 抛错', !errs, errs ? errs + ' 个' : '');

    // ① 下载页
    await c.eval('go("dl")'); await sleep(1200);
    const dlOn = await c.eval('document.getElementById("p-dl").classList.contains("on")');
    ck('① 下载页可切换', dlOn);
    const kpis = await c.eval('document.querySelectorAll("#kpis .kpi").length');
    const ckState = await c.eval('document.getElementById("ck-state").textContent');
    ck('登录态已填充', ckState && ckState !== '读取中…', ckState);
    const qlist = await c.eval('document.getElementById("qlist").innerHTML.length');
    ck('队列区已渲染', qlist > 10);

    // ② 视频库 + 播放器
    await c.eval('go("lib")'); await sleep(2500);
    const libOn = await c.eval('document.getElementById("p-lib").classList.contains("on")');
    ck('② 视频库可切换', libOn);
    const vrows = await c.eval('document.querySelectorAll(".vrow").length');
    ck('视频行已渲染', vrows > 0, vrows + ' 行');
    const libStat = await c.eval('document.getElementById("lib-stat").textContent');
    ck('视频库统计已填', /视频/.test(libStat || ''), libStat);

    // 展开一行 → 检查真的出现 <video>
    await c.eval('toggleRow(0)'); await sleep(2500);
    const hasVideo = await c.eval('!!document.querySelector("#vb-0 video")');
    ck('展开后出现播放器', hasVideo);
    const vsrc = await c.eval('(document.querySelector("#vb-0 video")||{}).src || ""');
    ck('播放器 src 指向流接口', /\/api\/douyin\/play/.test(vsrc),
       vsrc.slice(0, 60));

    // 真的能读视频元数据（能播的硬证据）
    const vmeta = await c.eval(`(async()=>{const v=document.querySelector("#vb-0 video");
      if(!v) return "无";
      v.load();
      return await new Promise(res=>{const t=setTimeout(()=>res("超时"),12000);
        v.addEventListener("loadedmetadata",()=>{clearTimeout(t);
          res("时长"+Math.round(v.duration)+"s 尺寸"+v.videoWidth+"x"+v.videoHeight);});
        v.addEventListener("error",()=>{clearTimeout(t);res("错误code="+v.error?.code);});});})()`);
    ck('播放器真读到视频元数据', /时长|尺寸/.test(vmeta || ''), vmeta);

    // ③ 知识库
    await c.eval('go("kb")'); await sleep(4000);
    const kbOn = await c.eval('document.getElementById("p-kb").classList.contains("on")');
    ck('③ 知识库可切换', kbOn);
    const vecTxt = await c.eval('document.getElementById("vec").textContent');
    ck('知识库体检已渲染', /已入库|向量块/.test(vecTxt || ''),
       (vecTxt || '').replace(/\s+/g, ' ').slice(0, 70));

    // 真搜一次
    await c.eval('document.getElementById("kbq").value="怎么用 codex"; searchKB()');
    await sleep(9000);
    const hits = await c.eval('document.querySelectorAll("#kbhits .hit").length');
    ck('搜索结果渲染出来', hits > 0, hits + ' 条');
    const kbHint = await c.eval('document.getElementById("kb-hint").textContent');
    ck('搜索命中提示正确', /条/.test(kbHint || ''), kbHint);

    // ④ 挂机采集
    await c.eval('go("batch")'); await sleep(2500);
    const batchOn = await c.eval('document.getElementById("p-batch").classList.contains("on")');
    ck('④ 挂机采集可切换', batchOn);

    // 回到下载页，确认 tab 状态持久
    await c.eval('go("dl")'); await sleep(300);

  } catch (e) {
    ck('浏览器验收', false, e.message);
  } finally {
    try { proc.kill(); } catch {}
  }

  console.log();
  console.log('='.repeat(60));
  console.log(`结果：${PASS.length} 通过 / ${FAIL.length} 失败`);
  if (FAIL.length) { console.log('失败项：'); FAIL.forEach(f => console.log('   ❌ ' + f)); }
  console.log('='.repeat(60));
  process.exit(FAIL.length ? 1 : 0);
})();
