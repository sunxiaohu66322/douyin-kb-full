// _probe_字幕资源.mjs —— 第二路探测：不从接口要，从页面实跑里找字幕
//
// 第一路（_probe_平台字幕.mjs）实测：详情接口只回 342 字节（风控/需 a_bogus），
// topKeys 为空 ⇒ 靠接口判断「平台有没有字幕」这条路不通。
//
// 本探针改为看「浏览器实跑时到底请求过什么」：
//   ① <track> 标签（原生字幕轨）
//   ② performance 资源里含 vtt / srt / cc / subtitle / caption 的 URL
//   ③ 页面全局状态里 caption / subtitle 字样（RENDER_DATA / __INITIAL_STATE__）
// 另外把接口那 342 字节原文带出来，好判断是风控还是参数错。

const A = globalThis.__EGO_ARGS || {};
const aids = Array.isArray(A.aids) ? A.aids.map(String) : [];
const waitMs = Number(A.waitMs || 6000);

function _probe(aid) {
  return new Promise(function (resolve) {
    var out = { aid: aid, tracks: [], res: [], state: [], api: {} };
    function collect() {
      try { performance.setResourceTimingBufferSize(5000); } catch (e) {}
      var tks = document.querySelectorAll("track");
      for (var i = 0; i < tks.length; i++) {
        out.tracks.push({ src: tks[i].src || tks[i].getAttribute("src") || "", kind: tks[i].kind || "", label: tks[i].label || "" });
      }
      var rs = performance.getEntriesByType("resource");
      var HIT = /\.(vtt|srt|ass|ssa)(\?|$)|subtitle|caption|\/cc[\/?_]|webvtt/i;
      for (var n = 0; n < rs.length; n++) {
        var u = rs[n].name || "";
        if (HIT.test(u)) out.res.push(u.slice(0, 300));
      }
      out.res = out.res.slice(0, 20);
      // 全局状态里搜 caption / subtitle
      var names = ["__INITIAL_STATE__", "RENDER_DATA", "_ROUTER_DATA", "__NUXT__"];
      for (var k = 0; k < names.length; k++) {
        var o;
        try { o = window[names[k]]; } catch (e) { o = null; }
        if (!o) continue;
        var s;
        try { s = JSON.stringify(o); } catch (e) { continue; }
        var idx = s.search(/caption|subtitle|cla_info/i);
        out.state.push(names[k] + " len=" + s.length + " hit=" + (idx >= 0 ? s.slice(Math.max(0, idx - 80), idx + 200) : "-"));
      }
      resolve(out);
    }
    // 先看一眼接口原样返回（判断风控）
    fetch("/aweme/v1/web/aweme/detail/?device_platform=webapp&aid=6383&channel=channel_pc_web&aweme_id=" + aid,
      { headers: { accept: "application/json" }, credentials: "include" })
      .then(function (r) { return r.text(); })
      .then(function (t) { out.api = { len: t.length, head: t.slice(0, 400) }; })
      .catch(function (e) { out.api = { err: String(e).slice(0, 120) }; })
      .then(function () {
        // 让播放器把字幕轨请求发出来
        var v = document.querySelector("video");
        if (v) { try { v.muted = true; v.play(); } catch (e) {} }
        setTimeout(collect, 6000);
      });
  });
}

const results = [];
if (aids.length) {
  const task = await taskSpace("douyin subtitle res");
  const page = task.page("p1");
  for (const aid of aids) {
    try {
      await page.goto("https://www.douyin.com/video/" + aid, { waitUntil: "domcontentloaded", timeout: 45000 });
      await new Promise((r) => setTimeout(r, waitMs));
      results.push(await page.evaluate("(" + _probe.toString() + ")(" + JSON.stringify(aid) + ")"));
    } catch (e) {
      results.push({ aid: aid, err: String(e).slice(0, 200) });
    }
  }
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results: results }) + "RESULT_JSON_END");
