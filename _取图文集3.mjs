// _取图文集3.mjs —— 从页面数据里取「完整图集」（DOM 只作兜底）
//
// 为什么要换（2026-10-28 实测）：swiper 懒加载，只渲染当前帧 ⇒ 13 条里 9 条
//   只拿到 1 张，全被判「图集不足」跳过。DOM 数量本来就是假象
//   （旧版全页抓图还抓进了 10 张推荐位封面 440x330）。
//
// 真源：抖音图文页把整组图放在页面数据里
//   window._ROUTER_DATA / __INITIAL_STATE__ / _SSR_DATA 里的
//   image_post_info.images[i].display_image.url_list[0]（或 origin_image）
// 判据：① 该结构里张数就是作品真实张数 ② 带宽高，可直接按尺寸过滤 ③ 不受懒加载影响
//
// 输出：RESULT_JSON_BEGIN{results:[{aid,title,via,count,fallback,imgs:[{u,w,h}]}]}RESULT_JSON_END
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const waitS = Number(A.wait || 8);

function _grab() {
  var out = { href: location.href, title: (document.title || "").slice(0, 140), imgs: [], via: "", fallback: false };

  function fromImages(arr) {
    var res = [];
    for (var i = 0; i < arr.length; i++) {
      var it = arr[i] || {};
      var cands = [];
      var nodes = [it.display_image, it.origin_image, it.owner_watermark_image, it.download_url];
      for (var j = 0; j < nodes.length; j++) {
        var n = nodes[j];
        if (!n) continue;
        if (typeof n === "string") cands.push({ u: n, w: 0, h: 0 });
        else if (n.url_list && n.url_list.length)
          cands.push({ u: n.url_list[0], w: n.width || 0, h: n.height || 0 });
      }
      if (cands.length) res.push(cands[0]);
    }
    return res;
  }

  // ① 页面数据深搜 image_post_info
  var roots = [window._ROUTER_DATA, window.__INITIAL_STATE__, window._SSR_DATA, window.RENDER_DATA];
  var found = null;
  function walk(o, d) {
    if (found || !o || d > 16) return;
    if (typeof o !== "object") return;
    if (o.image_post_info && o.image_post_info.images && o.image_post_info.images.length) {
      found = o.image_post_info.images;
      return;
    }
    if (Array.isArray(o)) {
      for (var i = 0; i < o.length && !found; i++) {
        try { walk(o[i], d + 1); } catch (e) {}
      }
      return;
    }
    for (var k in o) {
      try { walk(o[k], d + 1); } catch (e) {}
      if (found) return;
    }
  }
  for (var r = 0; r < roots.length && !found; r++) {
    try { walk(roots[r], 0); } catch (e) {}
  }
  if (found) {
    out.imgs = fromImages(found);
    out.via = "page-data";
  }

  // ② 兜底：swiper 里的 img
  if (!out.imgs.length) {
    out.fallback = true;
    out.via = "dom-swiper";
    var seen = {};
    function bad(el) {
      var n = 0;
      while (el && n < 12) {
        var cls = (el.className && typeof el.className === "string") ? el.className : "";
        if (/related-list|relatedlist|footer|comment|avatar/i.test(cls)) return true;
        el = el.parentElement; n++;
      }
      return false;
    }
    var slides = document.querySelectorAll('[class*="dySwiperSlide"]');
    for (var s = 0; s < slides.length; s++) {
      if (bad(slides[s])) continue;
      var ims = slides[s].querySelectorAll("img");
      for (var m = 0; m < ims.length; m++) {
        var u = ims[m].currentSrc || ims[m].src || "";
        if (!u || u.indexOf("http") !== 0) continue;
        var key = u.split("?")[0];
        if (seen[key]) continue;
        seen[key] = 1;
        out.imgs.push({ u: u, w: ims[m].naturalWidth || 0, h: ims[m].naturalHeight || 0 });
      }
    }
  }
  return out;
}
const GRAB = "(" + _grab.toString() + ")()";

const task = await taskSpace("grab note gallery v3");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid: aid };
  try {
    await page.goto("https://www.douyin.com/note/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    let last = null;
    for (let i = 0; i < waitS; i++) {
      await new Promise((x) => setTimeout(x, 800));
      const p = await page.evaluate(GRAB);
      if (p) last = p;
      if (p && p.via === "page-data" && p.imgs && p.imgs.length >= 2) break;
    }
    Object.assign(r, last || {}, { ok: true });
    r.count = (last && last.imgs) ? last.imgs.length : 0;
  } catch (e) {
    r.err = String(e).slice(0, 200);
    r.count = 0;
  }
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
