// _取图文集4.mjs —— 从页面数据里取完整图集（不宽搜大对象）
//
// 迭代史（都是实测踩出来的，别退回旧写法）：
//   v1 全页 img        → 抓进 10 张推荐位封面(440x330)，主人看到「图跟作品不是一样」
//   v2 swiper DOM      → 懒加载只渲染当前帧，13 条里 9 条只拿到 1 张
//   v3 深搜原对象       → 十几 MB 的对象树把 evaluate 拖死，全部返回 null
//   v4（本版）先 stringify 再按特征抠 URL —— 一次字符串化，不做递归遍历
//
// 判据：作品图集 URL 含 `dy-aweme-ima`（诊断实测：真图 1242x1660 全是这个模板）；
//      推荐位封面含 `image-cut-tos-priv`，天然被排除。
// 输出：{results:[{aid,title,via,count,imgs:[{u,w,h}]}]}
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const waitS = Number(A.wait || 6);

function _grab() {
  var out = { href: location.href, title: (document.title || "").slice(0, 140), imgs: [], via: "", fallback: false };

  var blob = "";
  var roots = ["_ROUTER_DATA", "__INITIAL_STATE__", "_SSR_DATA", "RENDER_DATA", "__NEXT_DATA__"];
  for (var i = 0; i < roots.length; i++) {
    try {
      var v = window[roots[i]];
      if (v) blob += JSON.stringify(v);
    } catch (e) {}
  }
  // 兜底：整页 HTML 里的 SSR 片段
  if (blob.length < 200) {
    try { blob += document.documentElement.outerHTML; } catch (e) {}
  }

  var re = /https?:\/\/[^"'\s<>]+/g;
  var seen = {}, arr = [];
  var m;
  while ((m = re.exec(blob))) {
    var u = m[0];
    if (u.indexOf("dy-aweme-ima") < 0) continue;   // 只认作品图集模板
    // ★ 去重必须忽略 host：同一张图在 url_list 里给了 p3/p9/p3-pc 等多个 CDN 备选，
    //   按整串去重会把 1 张当成 3 张（实测 7554081… 就这么来的）。
    var p0 = u.split("?")[0];
    var key = p0.substring(p0.indexOf("/", 8) + 1);
    if (seen[key]) continue;
    seen[key] = 1;
    arr.push({ u: u, w: 0, h: 0 });
  }
  if (arr.length) {
    out.imgs = arr;
    out.via = "page-json";
  } else {
    out.fallback = true;
    out.via = "dom";
    var seen2 = {};
    var all = document.querySelectorAll('[class*="dySwiperSlide"] img');
    for (var k = 0; k < all.length; k++) {
      var su = all[k].currentSrc || all[k].src || "";
      if (!su || su.indexOf("http") !== 0) continue;
      var kk = su.split("?")[0];
      if (seen2[kk]) continue;
      seen2[kk] = 1;
      out.imgs.push({ u: su, w: all[k].naturalWidth || 0, h: all[k].naturalHeight || 0 });
    }
  }
  return out;
}
const GRAB = "(" + _grab.toString() + ")()";

const task = await taskSpace("grab note gallery v4");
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
      if (p && p.via === "page-json" && p.imgs && p.imgs.length >= 2) break;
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
