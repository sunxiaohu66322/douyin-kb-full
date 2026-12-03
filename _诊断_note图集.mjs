// _诊断_note图集.mjs —— 量清「这一条到底有几张图、藏在哪」
//
// 背景（2026-10-28）：9 条图文只拿到 1 张；/note/ 页 swiper 只渲染 1 帧、
//   也没有「下一张」箭头（候选里只有 xgplayer 播放器控件）。
// 要判断是「作品本来只有 1 张」还是「第 2 张没渲染出来」，必须看页面自带数据。
//
// 输出：
//   slides        : .dySwiperSlide 数量（DOM 里真实存在的帧）
//   swiperTotal   : Swiper 实例的 slides.length（渲染了几帧）
//   imgs          : 页面里所有 <img>（前 12 条：尺寸 + URL 前缀）
//   ssr           : 是否存在 RENDER_DATA / _ROUTER_DATA，各自长度
//   postImages    : 从 SSR 数据里数出的图集张数 + 前 3 条 url_list 摘要
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);

function _diag() {
  var out = {
    href: location.href,
    title: (document.title || "").slice(0, 80),
    slides: document.querySelectorAll('[class*="dySwiperSlide"]').length,
    swiperTotal: -1,
    activeIdx: -1,
    imgs: [],
    ssr: [],
    postImages: -1,
    uris: [],
    urls: [],
    err: "",
  };
  try {
    // Swiper 实例（抖音用 v8/v9，实例挂在 el.swiper 上）
    var el = document.querySelector('[class*="dySwiperSlide"]');
    if (el) {
      var box = el.closest("[class*=swiper]") || el.parentElement;
      if (box && box.swiper) {
        out.swiperTotal = (box.swiper.slides || []).length;
        out.activeIdx = typeof box.swiper.activeIndex === "number" ? box.swiper.activeIndex : -1;
      }
    }
  } catch (e) {}
  try {
    var all = document.querySelectorAll("img");
    for (var i = 0; i < all.length && out.imgs.length < 12; i++) {
      var im = all[i];
      var u = im.currentSrc || im.src || "";
      if (!u || u.indexOf("http") !== 0) continue;
      out.imgs.push({
        w: im.naturalWidth,
        h: im.naturalHeight,
        u: u.split("?")[0].slice(0, 120),
      });
    }
  } catch (e) {}
  function tryJSON(obj, tag) {
    out.ssr.push({ tag: tag, len: 0 });
    if (!obj) return;
    try {
      var s = JSON.stringify(obj);
      out.ssr[out.ssr.length - 1].len = s.length;
      // 深搜 image_post_info
      var seen = 0;
      var walk = function (o, d) {
        if (!o || d > 12 || seen > 2) return;
        if (typeof o === "object") {
          if (o.image_post_info && o.image_post_info.images) {
            var arr = o.image_post_info.images;
            out.postImages = arr.length;
            for (var k = 0; k < arr.length && k < 3; k++) {
              var one = arr[k] || {};
              out.uris.push(String(one.uri || "").slice(0, 80));
              var ul = one.url_list || [];
              out.urls.push(ul.length ? String(ul[0]).slice(0, 120) : "");
            }
            seen++;
          }
          for (var key in o) {
            try {
              walk(o[key], d + 1);
            } catch (e) {}
          }
        }
      };
      walk(obj, 0);
    } catch (e) {
      out.err += " walk:" + String(e).slice(0, 60);
    }
  }
  try {
    var rd = document.getElementById("RENDER_DATA");
    if (rd) {
      var txt = rd.textContent || "";
      out.ssr.push({ tag: "RENDER_DATA_raw", len: txt.length });
      try {
        tryJSON(JSON.parse(decodeURIComponent(txt)), "RENDER_DATA");
      } catch (e) {
        out.err += " rd:" + String(e).slice(0, 60);
      }
    }
  } catch (e) {}
  try {
    if (window._ROUTER_DATA) tryJSON(window._ROUTER_DATA, "_ROUTER_DATA");
    if (window.__INITIAL_STATE__) tryJSON(window.__INITIAL_STATE__, "__INITIAL_STATE__");
  } catch (e) {}
  return out;
}
const DIAG = "(" + _diag.toString() + ")()";

const task = await taskSpace("diag note gallery");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid };
  try {
    await page.goto("https://www.douyin.com/note/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    await new Promise((x) => setTimeout(x, 2500));
    const d = await page.evaluate(DIAG);
    Object.assign(r, d || {}, { ok: true });
  } catch (e) {
    r.err = String(e).slice(0, 200);
  }
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
