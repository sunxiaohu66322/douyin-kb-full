// _取图文集2.mjs —— 取「作品图集」的正确判据版（替换旧的全页抓图）
//
// 破案依据（2026-10-28，用 _诊断_图集选择器.mjs 实测）：
//   真图集：祖先链含 div._huFFrGs.dySwiperSlide，竖屏 1242x1660 / 1206x1843，
//           URL 含 ~tplv-dy-aweme-ima…
//   假图　：祖先链含 li.ouQFEMY3.related-list-item-in-small-card（右侧推荐列表），
//           440x330 横图，URL 含 ~tplv-dy-resize-origshort-…
//   ⇒ 旧版按「页面所有 img」抓 → 每条抓到 10 张别人的封面 + 1 张真图，
//     数量恰好也是 11，所以「张数对不对」根本不是判据。
//
// 判据（三条，缺一不可）：
//   ① 必须在 [class*="dySwiperSlide"] 内
//   ② 祖先链不得含 related-list-item / footer / comment
//   ③ 按 URL 去重（同一张图在幻灯片里会出现两次）
// 取不到 swiper 时回退全页过滤，但标 fallback=true，调用方必须当作低置信处理。
//
// 输出：RESULT_JSON_BEGIN{results:[{aid,title,count,fallback,imgs:[{u,w,h}]}]}RESULT_JSON_END
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const waitS = Number(A.wait || 12);

function _grab() {
  var out = { href: location.href, title: (document.title || "").slice(0, 140), imgs: [], fallback: false, slides: 0 };
  function inBad(el) {
    var n = 0;
    while (el && n < 12) {
      var cls = (el.className && typeof el.className === "string") ? el.className : "";
      var e2e = el.getAttribute && (el.getAttribute("data-e2e") || "");
      if (/related-list|relatedlist|footer|comment|avatar/i.test(cls + " " + e2e)) return true;
      el = el.parentElement;
      n++;
    }
    return false;
  }
  var seen = {};
  function push(im) {
    var u = im.currentSrc || im.src || "";
    if (!u || u.indexOf("http") !== 0) return;
    if (/avatar|emoji|sprite|\/img\/icon|\.svg(\?|$)|\.gif(\?|$)/i.test(u)) return;
    var key = u.split("?")[0];
    if (seen[key]) return;
    seen[key] = 1;
    out.imgs.push({ u: u, w: im.naturalWidth || 0, h: im.naturalHeight || 0 });
  }
  var slides = document.querySelectorAll('[class*="dySwiperSlide"]');
  out.slides = slides.length;
  if (slides.length) {
    for (var i = 0; i < slides.length; i++) {
      if (inBad(slides[i])) continue;
      var ims = slides[i].querySelectorAll("img");
      for (var j = 0; j < ims.length; j++) push(ims[j]);
    }
  }
  if (!out.imgs.length) {
    // 回退：全页过滤（只在拿不到 swiper 时走，标 fallback）
    out.fallback = true;
    var all = document.querySelectorAll("img");
    for (var k = 0; k < all.length; k++) {
      if (inBad(all[k])) continue;
      push(all[k]);
    }
  }
  return out;
}
const GRAB = "(" + _grab.toString() + ")()";

const task = await taskSpace("grab note gallery");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid: aid };
  try {
    // 直接用 /note/ 页（图文的正式地址，省一次 302）
    await page.goto("https://www.douyin.com/note/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    let last = null;
    for (let i = 0; i < waitS; i++) {
      await new Promise((x) => setTimeout(x, 700));
      const p = await page.evaluate(GRAB);
      if (p) last = p;
      // 等到「有幻灯片且张数稳定」再收工：同一张图会在两张幻灯片里各出现一次，
      // 所以老实等满时间，只拿最后一次的快照。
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
