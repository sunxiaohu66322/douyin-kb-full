// _诊断_图集选择器.mjs —— 摸清抖音图文页「作品图集」到底挂在哪个容器里
//
// 为什么要摸（2026-10-28 铁证）：13 条图集里 9–10 张是 440x330（别人视频的卡片封面），
//   只有 1 张真图 ⇒ 上一版取图把「推荐位封面」当成了作品图集。
//   数量恰好也是 11~12 张，所以「数量对不对」根本不能当判据。
//
// 输出每条 img 的：natural 尺寸、渲染尺寸、是否在轮播容器内、祖先链（带 data-e2e/class）
// 用法：__EGO_ARGS={aids:[...], wait:14}
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const waitS = Number(A.wait || 14);

function _dump() {
  var out = { href: location.href, title: (document.title || "").slice(0, 120), imgs: [] };
  function chain(el) {
    var arr = [];
    var n = 0;
    while (el && n < 6) {
      var tag = (el.tagName || "").toLowerCase();
      var s = tag;
      var e2e = el.getAttribute && el.getAttribute("data-e2e");
      if (e2e) s += "[e2e=" + e2e + "]";
      var cls = (el.className && typeof el.className === "string") ? el.className.trim() : "";
      if (cls) s += "." + cls.split(/\s+/).slice(0, 2).join(".");
      var id = el.id ? "#" + el.id : "";
      arr.push(s + id);
      el = el.parentElement;
      n++;
    }
    return arr.join(" < ");
  }
  var all = document.querySelectorAll("img");
  for (var i = 0; i < all.length && out.imgs.length < 40; i++) {
    var im = all[i];
    var src = im.currentSrc || im.src || "";
    if (!src || src.indexOf("http") !== 0) continue;
    if (/avatar|emoji|sprite|\/img\/icon/i.test(src)) continue;
    var r = im.getBoundingClientRect();
    out.imgs.push({
      w: im.naturalWidth || 0,
      h: im.naturalHeight || 0,
      rw: Math.round(r.width),
      rh: Math.round(r.height),
      src: src.slice(0, 110),
      name: (im.getAttribute("alt") || im.className || "").slice(0, 40),
      where: chain(im),
    });
  }
  out.wrappers = {
    swiper: document.querySelectorAll(".swiper, .swiper-slide, [class*='swiper']").length,
    e2e_note: document.querySelectorAll("[data-e2e*='note'], [data-e2e*='slide'], [data-e2e*='image']").length,
    ul_li: document.querySelectorAll("ul li img").length,
  };
  return out;
}
const DUMP = "(" + _dump.toString() + ")()";

const task = await taskSpace("diag note gallery");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid: aid };
  try {
    await page.goto("https://www.douyin.com/video/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    for (let i = 0; i < waitS; i++) await new Promise((x) => setTimeout(x, 1000));
    Object.assign(r, (await page.evaluate(DUMP)) || {}, { ok: true });
  } catch (e) {
    r.err = String(e).slice(0, 200);
  }
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
