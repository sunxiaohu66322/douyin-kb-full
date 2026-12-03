// ego_博主.mjs —— 用 ego 任务空间读「某个博主主页」的作品清单（DOM 路线）
//
// 为什么是 DOM：页面内 fetch /aweme/v1/web/aweme/post/ 会被
//   Blocked by ArgusSecurityPlugin Sign Invalid (403) 挡（缺 a_bogus 签名）。
//   抖音博主主页自己把作品卡渲染在 ul[data-e2e="scroll-list"] 里，
//   读 DOM 不受签名限制，且自动带登录态（ego 任务空间）。
//
// 由 博主批量.py 的 _ego_fetch_posts() 调用：
//   globalThis.__EGO_ARGS = {url, limit, space, out}
//   输出用 RESULT_JSON_BEGIN / RESULT_JSON_END 包裹（ego 沙箱不保证能写文件）。
//
// 输出：{ok, nickname, declared, got, stopped_by, rounds, items:[
//          {id, kind, url, title, cover, top}]}
//   items 已按 aid 去重、顺序 = 页面顺序（置顶在最前），最多 limit 条。

const A = globalThis.__EGO_ARGS || {};
const URL = String(A.url || "https://www.douyin.com/");
const LIMIT = Math.max(1, parseInt(String(A.limit || "30"), 10) || 30);
const SPACE = String(A.space || "douyin blog collect");
const MAXR = Math.max(1, parseInt(String(A.max_rounds || "40"), 10) || 40);
const SOFT_MS = Math.max(20000, parseInt(String(A.soft_ms || "150000"), 10) || 150000);

const task = await taskSpace(SPACE);
const page = task.page("p1");

// ★2026-12-03【核心修复】钩住页面自己发的作品列表响应，直接拿每条视频的真实播放地址。
//
// 为什么这才是正解：
//   主人实测「逐条打开 /video/<aid> 有 20~30% 提示视频不存在，但在博主主页里点进去能看」。
//   根因——那条片子只在主页上下文里可见，单独一个 aid 打不开。
//   而博主主页自己在滚屏时会请求 /aweme/v1/web/aweme/post/（**页面自带 a_bogus 签名**），
//   响应里的 aweme_list[].video.play_addr 就是真·CDN 直链。
//   我们不去伪造签名（那会被 403），只在页面拿到响应后**读一份**。
//   一次滚屏就能把整页作品的直链全部收齐，不用再逐条开视频页。
const PLAY_HOOK = `(function(){
  if (window.__BLOG_PLAY_INSTALLED) return;
  window.__BLOG_PLAY_INSTALLED = 1;
  window.__BLOG_PLAY = {};
  function absorb(txt){
    try{
      var j = JSON.parse(txt);
      var list = j.aweme_list || (j.aweme_detail ? [j.aweme_detail] : null);
      if (!list) return;
      for (var i=0;i<list.length;i++){
        var a = list[i] || {};
        var id = String(a.aweme_id || "");
        if (!id) continue;
        var v = a.video || {};
        var urls = [];
        function push(p){
          if (!p) return;
          var u = p.url_list || p.urlList || [];
          for (var k=0;k<u.length;k++){ if (typeof u[k] === 'string') urls.push(u[k]); }
        }
        push(v.play_addr);
        if (v.play_addr_h264) push(v.play_addr_h264);
        if (v.play_addr_265) push(v.play_addr_265);
        if (v.bit_rate) for (var b=0;b<v.bit_rate.length;b++) push(v.bit_rate[b].play_addr);
        if (urls.length){
          var cur = window.__BLOG_PLAY[id] || [];
          for (var q=0;q<urls.length;q++){ if (cur.indexOf(urls[q]) < 0) cur.push(urls[q]); }
          window.__BLOG_PLAY[id] = cur;
        }
      }
    }catch(e){}
  }
  try{
    var _f = window.fetch;
    window.fetch = function(){
      var p = _f.apply(this, arguments);
      try{
        p.then(function(r){
          try{
            var u = String((r && r.url) || '');
            if (u.indexOf('/aweme/v1/web/aweme/') >= 0){
              r.clone().text().then(absorb).catch(function(){});
            }
          }catch(e){}
        }).catch(function(){});
      }catch(e){}
      return p;
    };
  }catch(e){}
  try{
    var _o = XMLHttpRequest.prototype.open;
    var _s = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(m, u){ this.__u = u; return _o.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function(){
      var self = this;
      try{
        self.addEventListener('load', function(){
          try{
            if (String(self.__u || '').indexOf('/aweme/v1/web/aweme/') >= 0){
              absorb(self.responseText);
            }
          }catch(e){}
        });
      }catch(e){}
      return _s.apply(this, arguments);
    };
  }catch(e){}
})();`;

try {
  await page.cdp("Page.addScriptToEvaluateOnNewDocument", { source: PLAY_HOOK });
  console.log("PLAY_HOOK_INSTALLED");
} catch (e) {
  console.log("PLAY_HOOK_WARN " + String((e && e.message) || e));
}

async function safeWait(ms) {
  try { await page.waitForTimeout(ms); }
  catch (e) { console.log("WAIT_WARN " + String((e && e.message) || e)); }
}
function emit(obj) {
  const s = JSON.stringify(obj, null, 2);
  console.log("RESULT_JSON_BEGIN");
  console.log(s);
  console.log("RESULT_JSON_END");
}
function cleanTitle(t) {
  // 卡片 innerText = 「置顶  7.1万  标题  正文…」或「900 刚刚看过 标题 正文…」
  // 去掉开头的置顶标记 / 点赞数 / 「刚刚看过」，只留可读标题。
  let s = String(t || "").replace(/\s+/g, " ").trim();
  s = s.replace(/^置顶\s*/, "");
  s = s.replace(/^\d+(?:\.\d+)?[万wW]?\s*/, "");
  s = s.replace(/^刚刚看过\s*/, "");
  s = s.replace(/^\d+(?:\.\d+)?[万wW]?\s*/, "");
  return Array.from(s).slice(0, 160).filter(function (ch) {
    const v = ch.codePointAt(0);
    return !(v >= 0xD800 && v <= 0xDFFF);   // 丢孤立代理项，防 utf-8 写盘炸
  }).join("");
}

try {
  await page.goto(URL, { waitUntil: "commit", timeout: 30000 });
} catch (e) {
  console.log("GOTO_WARN " + String((e && e.name) || e) + " (继续读 DOM)");
}
await safeWait(8000);

// ── 昵称 / 平台声明作品数 ────────────────────────────────────
let meta = { nickname: "", declared: 0, url: "", bodyLen: 0 };
try {
  meta = await page.evaluate(`(() => {
    const h = Array.from(document.querySelectorAll('h1,h2,h3'))
      .map(e => (e.innerText || '').trim()).filter(Boolean);
    let nickname = h[0] || (document.title || '').split(' - ')[0] || '';
    let declared = 0;
    for (const x of h) {
      const m = x.match(/作品\s*(\d+)/);
      if (m) { declared = parseInt(m[1], 10); break; }
    }
    return { nickname: nickname, declared: declared,
             url: location.href, bodyLen: (document.body.innerText || '').length };
  })()`);
} catch (e) { console.log("CDP_WARN meta " + String((e && e.message) || e)); }

// ── 每屏抓：只认「卡片最多的那个 UL」＝ 博主自己的作品列表 ──
// 探针实测：真作品 UL 有 19 个链接，另 8 个是页面推荐位（别人的视频）。
// 全量 querySelectorAll 会把推荐位混进清单 —— 这正是「串到别的博主」的来源。
const grab = `(() => {
  const sel = 'a[href*="/video/"],a[href*="/note/"]';
  const uls = Array.from(document.querySelectorAll('ul'));
  let host = null, bestN = 0;
  for (const u of uls) {
    const n = u.querySelectorAll(sel).length;
    if (n > bestN) { bestN = n; host = u; }
  }
  const scope = bestN >= 3 ? host : document;
  const items = Array.from(scope.querySelectorAll(sel)).map(a => {
    const m = (a.getAttribute('href') || '').match(/\\/(video|note)\\/(\\d+)/);
    if (!m) return null;
    const im = a.querySelector('img');
    const s = im ? (im.getAttribute('src') || im.getAttribute('data-src') || '') : '';
    const t = Array.from((a.innerText || '').replace(/\\s+/g, ' ').trim())
      .slice(0, 200).filter(function(ch){
        const v = ch.codePointAt(0);
        return !(v >= 0xD800 && v <= 0xDFFF);
      }).join('');
    return { id: m[2], kind: m[1], raw_title: t,
             cover: /^https?:/.test(s) ? s : '' };
  }).filter(Boolean);
  return { hostN: bestN, e2e: host ? (host.getAttribute('data-e2e') || '') : '',
           items: items };
})()`;

const seen = new Set();
const acc = [];
let stall = 0, round = 0, stopped_by = "end", cdpFail = 0, hostN = 0;
const t0 = Date.now();

for (let i = 0; i < MAXR; i++) {
  round = i + 1;
  const elapsed = Date.now() - t0;
  if (elapsed >= SOFT_MS) { stopped_by = "soft_timeout"; break; }
  if (i % 3 === 0) {
    console.log("EGO_PROGRESS " + JSON.stringify({
      elapsed_ms: elapsed, round: round, got: acc.length, want: LIMIT
    }));
  }
  let b;
  try {
    b = await page.evaluate(grab);
    cdpFail = 0;
  } catch (e) {
    cdpFail++;
    console.log("CDP_WARN grab " + String((e && e.message) || e));
    let alive = false;
    try { await page.evaluate("1"); alive = true; } catch (e2) {}
    if (!alive || cdpFail >= 8) { stopped_by = "cdp_error"; break; }
    await safeWait(2500);
    continue;
  }
  hostN = b.hostN || 0;
  let added = 0;
  for (const x of b.items) {
    if (seen.has(x.id)) {
      if (x.cover) {
        const old = acc.find(function (y) { return y.id === x.id; });
        if (old && !old.cover) old.cover = x.cover;
      }
      continue;
    }
    seen.add(x.id);
    x.top = /^置顶/.test(x.raw_title) ? 1 : 0;
    x.title = cleanTitle(x.raw_title);
    x.url = "https://www.douyin.com/" + x.kind + "/" + x.id;
    delete x.raw_title;
    acc.push(x);
    added++;
    if (acc.length >= LIMIT) break;
  }
  if (acc.length >= LIMIT) { stopped_by = "reached_limit"; break; }
  if (added === 0) {
    stall++;
    if (stall >= 3) { stopped_by = "no_growth"; break; }
  } else stall = 0;

  // 滚动：先鼠标滚轮，不行就直接改可滚容器的 scrollTop（与 ego_收藏夹.mjs 同款）
  let scrolled = false;
  try { await page.mouse.move(640, 500); await page.mouse.wheel(0, 1200); scrolled = true; }
  catch (e) { scrolled = false; }
  if (!scrolled) {
    try {
      const r = await page.evaluate(`(() => {
        const sel = 'a[href*="/video/"],a[href*="/note/"]';
        const uls = Array.from(document.querySelectorAll('ul'));
        let host = null, bestN = 0;
        for (const u of uls) {
          const n = u.querySelectorAll(sel).length;
          if (n > bestN) { bestN = n; host = u; }
        }
        const cands = [];
        let n = host;
        for (let k = 0; k < 10 && n; k++) { cands.push(n); n = n.parentElement; }
        cands.push(document.scrollingElement, document.documentElement, document.body);
        for (const el of cands) {
          if (!el || typeof el.scrollTop !== 'number') continue;
          if (el.scrollHeight - el.clientHeight < 100) continue;
          const before = el.scrollTop;
          el.scrollTop = before + 1200;
          if (el.scrollTop !== before) return { ok: true };
        }
        return { ok: false };
      })()`);
      scrolled = r && r.ok;
    } catch (e) { console.log("CDP_WARN scroll " + String((e && e.message) || e)); }
  }
  await safeWait(1200);
}
if (stopped_by === "end") stopped_by = "max_rounds";

console.log("EGO_PROGRESS " + JSON.stringify({
  elapsed_ms: Date.now() - t0, round: round, got: acc.length,
  want: LIMIT, stopped_by: stopped_by
}));

// ★2026-12-03：把钩子收上来的「aid → 真实播放地址」一起带回去。
let plays = {};
try {
  const ps = await page.evaluate("JSON.stringify(window.__BLOG_PLAY||{})");
  plays = JSON.parse(ps || "{}");
} catch (e) { console.log("PLAY_READ_WARN " + String((e && e.message) || e)); }
const playN = Object.keys(plays).length;
console.log("PLAY_GOT " + playN);

emit({
  ok: acc.length > 0,
  nickname: meta.nickname || "",
  declared: meta.declared || 0,
  page_url: meta.url || "",
  body_len: meta.bodyLen || 0,
  hostN: hostN,
  got: acc.length,
  stopped_by: stopped_by,
  rounds: round,
  elapsed_ms: Date.now() - t0,
  plays: plays,
  plays_n: playN,
  items: acc.slice(0, LIMIT)
});
