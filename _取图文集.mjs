// _取图文集.mjs —— 从抖音【笔记页】取真正的图集 + 配乐地址
//
// 为什么重写（2026-10-27）：
//   上一版从 /video/<aid> 页扫 <img>，抓到的是页面装饰图 —— 实测 13 条笔记的
//   01.jpeg 全是 1.8KB 头像、02.jpeg 2.5KB 图标、03/04.jpeg 74.6KB 推荐位，
//   三条完全不同的笔记图片字节数一模一样。主人看到的就是"一个软件图标"。
//
// 正确来源：笔记页 SSR 里嵌的 RENDER_DATA（URI 编码的 JSON），
//   里面有 awemeDetail.images[].url_list —— 那是作品图集本体，顺序也对。
//   取不到才退到 DOM 轮播容器（不是全页 <img>）。
//
// 用法：globalThis.__EGO_ARGS={aids:[...], waitMs:800, tries:20}
// 输出：RESULT_JSON_BEGIN{results:[{aid,ok,title,imgs:[...],music,dur,via}]}RESULT_JSON_END
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const waitMs = Number(A.waitMs || 800);
const tries = Number(A.tries || 20);

function _grab() {
  var out = { title: (document.title || "").slice(0, 160), imgs: [], music: "", dur: 0, via: "", raw: 0 };

  // ── ① RENDER_DATA / _ROUTER_DATA 深搜 ──────────────────────────────
  var data = null;
  try {
    var el = document.getElementById("RENDER_DATA");
    if (el && el.textContent) {
      out.raw = el.textContent.length;
      try {
        data = JSON.parse(decodeURIComponent(el.textContent));
      } catch (e1) {
        try { data = JSON.parse(el.textContent); } catch (e2) { data = null; }
      }
    }
  } catch (e) {}
  if (!data && window._ROUTER_DATA) data = window._ROUTER_DATA;

  var foundImgs = [];
  var foundMusic = "";
  var foundDur = 0;
  var imgsLists = 0;

  function pushUrl(u) {
    if (!u || typeof u !== "string" || u.indexOf("http") !== 0) return;
    if (/avatar|\/aweme\/100x100|emoji|sprite|\.gif(\?|$)/i.test(u)) return;
    if (foundImgs.indexOf(u) >= 0) return;
    foundImgs.push(u);
  }

  function walk(o, d) {
    if (!o || d > 12) return;
    if (typeof o === "string") return;
    if (typeof o !== "object") return;
    // 图集：{ images: [ {url_list:[...]} , ... ] }
    if (Object.prototype.toString.call(o) === "[object Array]") {
      for (var i = 0; i < o.length; i++) walk(o[i], d + 1);
      return;
    }
    for (var k in o) {
      var v;
      try { v = o[k]; } catch (e) { continue; }
      if (k === "images" && Object.prototype.toString.call(v) === "[object Array]" && v.length > 0) {
        imgsLists++;
        for (var j = 0; j < v.length; j++) {
          var it = v[j] || {};
          var ul = it.url_list || it.urlList || it.download_url_list || [];
          if (ul && ul.length) {
            // 优先原图：url_list 里通常末位是没加模板的
            pushUrl(ul[ul.length - 1] || ul[0]);
          } else if (typeof it === "string") {
            pushUrl(it);
          }
        }
      }
      if ((k === "music" || k === "musicInfo") && v && typeof v === "object" && !foundMusic) {
        var pu = v.play_url || v.playUrl || {};
        var pu2 = pu.url_list || pu.urlList || [];
        if (pu2 && pu2.length) foundMusic = pu2[0];
        else if (pu && pu.uri) foundMusic = String(pu.uri);
      }
      if ((k === "duration" || k === "video_duration") && !foundDur && typeof v === "number") {
        foundDur = v > 1000 ? v / 1000 : v;
      }
      walk(v, d + 1);
    }
  }
  if (data) {
    try { walk(data, 0); } catch (e) {}
  }
  if (foundImgs.length >= 2) {
    out.via = "render_data";
    out.imgs = foundImgs.slice(0, 40);
    out.music = foundMusic;
    out.dur = foundDur;
    return out;
  }

  // ── ② DOM 轮播容器（只认容器内的图，绝不扫全页 <img>）──────────────
  try {
    var box = document.querySelector(
      '[data-e2e="note-slider"], [data-e2e*="slide"], .swiper-wrapper, [class*="image-carousel"], [class*="noteSlider"]'
    );
    if (box) {
      var ims = box.querySelectorAll("img");
      for (var m = 0; m < ims.length; m++) {
        var u2 = ims[m].currentSrc || ims[m].src || "";
        pushUrl(u2);
      }
    }
  } catch (e) {}
  // 背景图兜底（抖音图集是用 background-image 铺的）
  if (foundImgs.length < 2) {
    try {
      var cands = document.querySelectorAll('[style*="background-image"]');
      for (var n = 0; n < cands.length; n++) {
        var st = cands[n].getAttribute("style") || "";
        var mm = st.match(/url\(["']?(https?:[^"')]+)["']?\)/);
        if (mm) pushUrl(mm[1]);
      }
    } catch (e) {}
  }
  out.imgs = foundImgs.slice(0, 40);
  out.music = foundMusic;
  out.dur = foundDur;
  if (out.imgs.length) out.via = "dom";
  return out;
}
const PROBE = "(" + _grab.toString() + ")()";

const results = [];
if (!aids.length) {
  console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results: [], err: "aids 为空" }) + "RESULT_JSON_END");
} else {
  const task = await taskSpace("douyin note album");
  const page = task.page("p1");
  for (const aid of aids) {
    const r = { aid, ok: false, title: "", imgs: [], music: "", dur: 0, via: "", err: "" };
    try {
      // 笔记页；不是 /video/（那条会 302，且图集不在里面）
      await page.goto("https://www.douyin.com/note/" + aid, {
        waitUntil: "domcontentloaded",
        timeout: 45000,
      });
      try {
        await page.evaluate("performance.setResourceTimingBufferSize(5000)");
      } catch (e) {}
      let p = null;
      for (let i = 0; i < tries; i++) {
        try {
          p = await page.evaluate(PROBE);
        } catch (e) {
          p = null;
        }
        if (p && p.imgs && p.imgs.length >= 2) break;
        await new Promise((x) => setTimeout(x, waitMs));
      }
      if (p) {
        r.title = p.title;
        r.imgs = p.imgs || [];
        r.music = p.music || "";
        r.dur = p.dur || 0;
        r.via = p.via || "";
        r.ok = (r.imgs.length >= 1);
        if (!r.ok) {
          r.err = "没取到图集（raw=" + (p.raw || 0) + " via=" + (p.via || "none") + "）";
        }
      } else {
        r.err = "页面探针连续失败";
      }
    } catch (e) {
      r.err = String(e).slice(0, 220);
    }
    results.push(r);
  }
  console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
}
