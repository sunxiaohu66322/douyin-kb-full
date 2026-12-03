// ego_博主取流.mjs —— 【只在 ego AI 任务空间里】拿博主前 N 条作品各自的真实播放地址
//
// 为什么必须走 TaskSpace：主人 2026-11-11 明确「不要抢我的主浏览器界面」。
//   绝不连 9224 主浏览器 CDP、绝不在主人标签页上开新页；本脚本的每一页都是
//   task.newPage() 创建的隔离页，用完 p.close()，与主人窗口互不干扰。
//
// 原理：作品页自己会发 /aweme/v1/web/aweme/detail/（页面自带签名 + 登录态），
//   用 Page.addScriptToEvaluateOnNewDocument 在每个新文档开头钩住 fetch/XHR，
//   把 aweme_detail.video.play_addr / bit_rate[].play_addr 的真实 CDN 直链存进
//   window.__DY_URLS。DOM 的 <video src> 作双保险（首屏常是直链而非 blob）。
//
// 调用：globalThis.__EGO_ARGS = {aids:[...], space:"...", wait_ms:9000}
// 输出：RESULT_JSON_BEGIN/END 包 {items:[{aid, urls:[...], desc, dom_src, via}]}
const A = globalThis.__EGO_ARGS || {};
const AIDS = A.aids || [];
const SPACE = String(A.space || "dy blog stream");
const WAIT = Math.max(4000, parseInt(String(A.wait_ms || "9000"), 10) || 9000);
// ★2026-12-03：博主 sec_uid（主页用户ID）。有它才能走「主页带 vid」入口。
const SEC = String(A.sec || "");
// cookie 走文件（ego nodejs 可读本地文件），args 里只传一个短路径，避免超长命令行
if (A.cookie_file && !A.cookies) {
  try {
    const fs = await import("node:fs");
    A.cookies = JSON.parse(fs.readFileSync(A.cookie_file, "utf8"));
  } catch (e) { console.log("COOKIE_FILE_WARN " + String((e && e.message) || e)); }
}

const task = await taskSpace(SPACE);
async function safeWait(ms) { try { await page_wait(ms); } catch (e) {} }
async function page_wait(ms) {
  // 占位：实际等待用当前 page 的 waitForTimeout，见下方循环内独立 try
  return Promise.resolve();
}
function emit(o) {
  console.log("RESULT_JSON_BEGIN");
  console.log(JSON.stringify(o, null, 2));
  console.log("RESULT_JSON_END");
}

// 注入到每个新 document 最开头的钩子（字符串，不能有外层反引号嵌套）
const HOOK = [
  "(function(){",
  "  window.__DY_URLS = [];",
  "  window.__DY_DESC = '';",
  "  function pick(t){",
  "    try{ var d = JSON.parse(t); var a = d && d.aweme_detail; if(!a) return;",
  "      if(a.desc) window.__DY_DESC = String(a.desc).slice(0,120);",
  "      var v = a.video || {};",
  "      var pa = v.play_addr && v.play_addr.url_list || [];",
  "      for(var i=0;i<pa.length;i++) if(/^https?:/.test(pa[i])) window.__DY_URLS.push(pa[i]);",
  "      var br = v.bit_rate || [];",
  "      for(var j=0;j<br.length;j++){ var u=(br[j].play_addr&&br[j].play_addr.url_list)||[];",
  "        for(var k=0;k<u.length;k++) if(/^https?:/.test(u[k])) window.__DY_URLS.push(u[k]); }",
  "    }catch(e){}",
  "  }",
  "  var of = window.fetch;",
  "  window.fetch = function(){",
  "    var pr = of.apply(this, arguments);",
  "    try{ var u = String((arguments[0] && arguments[0].url) || arguments[0] || '');",
  "      if(u.indexOf('aweme/detail') >= 0){ pr.then(function(r){ r.clone().text().then(pick).catch(function(){}); }).catch(function(){}); }",
  "    }catch(e){}",
  "    return pr;",
  "  };",
  "  var oo = XMLHttpRequest.prototype.open;",
  "  XMLHttpRequest.prototype.open = function(m,u){ try{ this.__du = String(u||''); }catch(e){} return oo.apply(this,arguments); };",
  "  var os = XMLHttpRequest.prototype.send;",
  "  XMLHttpRequest.prototype.send = function(){",
  "    try{ var self=this; if(String(self.__du||'').indexOf('aweme/detail')>=0){",
  "      self.addEventListener('load', function(){ pick(self.responseText||''); }); } }catch(e){}",
  "    return os.apply(this,arguments);",
  "  };",
  "})();"
].join("\n");

// ★2026-12-02：cookie 改在 AI 空间隔离页内自取，**不再连主人主浏览器（9224）**。
//   主人要求「所有动作必须在 ego AI 空间里，不能抢占主浏览器界面」。
//   旧做法是 Python 侧连 9224、读主浏览器里的抖音页 cookie —— 即使不导航，
//   也是在占用用户的浏览器，而且用户没开抖音页就取不到，导致下载 403。
//   现在：建一个临时隔离页，在页内 Network.getCookies，取到的是 AI 空间自己的
//   登录态（独立 cookie 罐），拿到就关闭。全程不碰主人任何标签页。
let cookieHeader = "";
try {
  const cp = await task.newPage();
  try {
    const r = await cp.cdp("Network.getCookies",
      { urls: ["https://www.douyin.com/"] });
    const cks = (r && r.result && r.result.cookies) || [];
    cookieHeader = cks
      .filter(c => /douyin\.com/.test(String(c.domain || "")) && c.name)
      .map(c => c.name + "=" + String(c.value))
      .join("; ");
    console.log("COOKIE " + cookieHeader.length + " chars from AI space");
  } catch (e) { console.log("COOKIE_WARN " + String((e && e.message) || e)); }
  finally { try { await cp.close(); } catch (e) {} }
} catch (e) { console.log("COOKIEPAGE_WARN " + String((e && e.message) || e)); }

const items = [];
for (const aid of AIDS) {
  const rec = { aid: String(aid), urls: [], desc: "", dom_src: "", via: "", err: "" };
  let p = null;
  try {
    p = await task.newPage();
    // 登录态兜底：若 AI 空间页是访客态，把已导出的真 cookie 灌进本页（page 级，
    // 只作用于这个隔离页，不写系统 cookie 库，更不碰主人标签页）。
    if (A.cookies && A.cookies.length) {
      try { await p.cdp("Network.setCookies", { cookies: A.cookies }); rec.via = "+ck"; }
      catch (e) { console.log("CK_WARN " + String((e && e.message) || e)); }
    }
    try {
      await p.cdp("Page.addScriptToEvaluateOnNewDocument", { source: HOOK });
      rec.via += "hook+dom";
    } catch (e) {
      rec.via += "dom_only";
      console.log("HOOK_WARN " + String((e && e.message) || e));
    }
    // ★2026-12-03 入口修正：优先走「主页带 vid 参数」进入作品。
    //   主人实测：直接拼 /video/<aid> 有 20~30% 提示「视频不存在」，
    //   但在博主主页里点进去是能看的 —— 说明那条片子只在主页上下文里可见，
    //   入口必须带 sec（用户ID），单独一个 aid 打不开。
    const _url1 = SEC
      ? ("https://www.douyin.com/user/" + SEC + "?from_tab_name=main&vid=" + aid)
      : ("https://www.douyin.com/video/" + aid);
    try {
      await p.goto(_url1, { waitUntil: "commit", timeout: 30000 });
    } catch (e) {
      console.log("GOTO_WARN " + String((e && e.name) || e));
    }
    try { await p.waitForTimeout(WAIT); } catch (e) {}
    // 钩子结果
    try {
      const g = await p.evaluate("JSON.stringify({u:window.__DY_URLS||[],d:window.__DY_DESC||''})");
      const o = JSON.parse(g || "{}");
      const seen = new Set();
      for (const u of (o.u || [])) {
        if (/^https?:/.test(u) && !seen.has(u)) { seen.add(u); rec.urls.push(u); }
      }
      rec.desc = o.d || "";
    } catch (e) { console.log("CAP_WARN " + String((e && e.message) || e)); }
    // DOM <video src> 兜底
    try {
      const d = await p.evaluate("(function(){var v=document.querySelector('video');return JSON.stringify({src:v?(v.currentSrc||v.src||''):'',t:document.title});})()");
      const o = JSON.parse(d || "{}");
      rec.dom_src = o.src || "";
      if (/^https?:/.test(rec.dom_src) && rec.dom_src.indexOf("douyinvod") >= 0
          && !rec.urls.includes(rec.dom_src)) rec.urls.unshift(rec.dom_src);
    } catch (e) { console.log("DOM_WARN " + String((e && e.message) || e)); }
    // ★2026-12-03 回退：主页入口没拦到直链 → 再用 /video/<aid> 试一次。
    //   两条入口互为兜底，哪条先出直链就用哪条，把「20~30% 取不到」压下去。
    if (rec.urls.length === 0) {
      try {
        console.log("RETRY_VIDEO " + aid);
        await p.goto("https://www.douyin.com/video/" + aid,
                     { waitUntil: "commit", timeout: 30000 });
        await p.waitForTimeout(Math.min(WAIT, 6000));
        const g2 = await p.evaluate("JSON.stringify({u:window.__DY_URLS||[],d:window.__DY_DESC||''})");
        const o2 = JSON.parse(g2 || "{}");
        const seen2 = new Set(rec.urls);
        for (const u of (o2.u || [])) {
          if (/^https?:/.test(u) && !seen2.has(u)) { seen2.add(u); rec.urls.push(u); }
        }
        if (!rec.desc && o2.d) rec.desc = o2.d;
        const d2 = await p.evaluate("(function(){var v=document.querySelector('video');return JSON.stringify({src:v?(v.currentSrc||v.src||''):''});})()");
        const od2 = JSON.parse(d2 || "{}");
        if (/^https?:/.test(od2.src || "") && od2.src.indexOf("douyinvod") >= 0
            && !rec.urls.includes(od2.src)) rec.urls.unshift(od2.src);
        if (rec.urls.length) rec.via += "+retry";
      } catch (e) { console.log("RETRY_WARN " + String((e && e.message) || e)); }
    }
  } catch (e) {
    rec.err = String((e && e.message) || e);
  } finally {
    if (p) { try { await p.close(); } catch (e) {} }
  }
  console.log("ITEM " + JSON.stringify({ aid: rec.aid, urls: rec.urls.length,
    desc: rec.desc.slice(0, 30), dom: rec.dom_src.slice(0, 60), via: rec.via, err: rec.err }));
  items.push(rec);
}
const fs = await import("node:fs");
const OUT = String(A.out || "");
emit({ ok: items.some(x => x.urls.length > 0), space: SPACE,
      items: items, cookie_header: cookieHeader });
if (OUT) {
  try {
    // 落盘精简版：只留每条「第一个 CDN 直链」+ 备用，避免几万字节刷屏
    const slim = items.map(x => ({
      aid: x.aid, desc: x.desc, dom_src: x.dom_src,
      urls: x.urls.filter(u => u.indexOf("douyinvod.com") >= 0).slice(0, 4)
    }));
    fs.writeFileSync(OUT, JSON.stringify(slim, null, 1), "utf8");
    console.log("WROTE " + OUT + " items=" + slim.length);
  } catch (e) { console.log("WRITE_FAIL " + String((e && e.message) || e)); }
}
