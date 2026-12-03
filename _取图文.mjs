// _取图文.mjs —— 从抖音图文作品页取全部图片地址（给 _下_图文13.py 用）
//
// 实测（2026-10-26）：
//   · 图文的图片不是普通 <img src>，主要是 CSS background-image
//   · 整份图集数据在 <script id="RENDER_DATA"> 里（URL 编码的 JSON，含 url_list）
//   · 图片真实地址形如
//       https://p3-pc-sign.douyinpic.com/image-cut-tos/<hash>~tplv-dy-resize-origshort-autoq-75:330.jpeg
//     去掉 ~tplv-... 段 = 原图：.../image-cut-tos/<hash>.jpeg
//   ★ 归一化不在这里做，交给 Python（保持本文件只负责「找到地址」）
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);

function _grab() {
  var out = { title: (document.title || "").slice(0, 100), urls: [], via: [], n: 0 };
  var seen = {};
  function add(u, tag) {
    if (!u || typeof u !== "string" || u.indexOf("http") !== 0) return;
    if (!/douyinpic|image-cut-tos/i.test(u)) return;
    if (/avatar|emoji|100x100|\.gif(\?|$)|weboff/i.test(u)) return;
    if (seen[u]) return;
    seen[u] = 1;
    out.urls.push(u);
    if (out.via.indexOf(tag) < 0) out.via.push(tag);
  }

  // ① RENDER_DATA（首选：一次拿全）
  try {
    var el = document.getElementById("RENDER_DATA");
    if (el && el.textContent) {
      var txt = el.textContent;
      var obj = null;
      try {
        obj = JSON.parse(decodeURIComponent(txt));
      } catch (e) {
        try {
          obj = JSON.parse(txt);
        } catch (e2) {}
      }
      var walk = function (o, d) {
        if (!o || d > 14 || out.urls.length > 80) return;
        if (typeof o !== "object") return;
        var cand = o.url_list || o.urls || null;
        if (cand && cand.length) {
          for (var i = 0; i < cand.length; i++) add(cand[i], "render");
        }
        for (var k in o) {
          try {
            walk(o[k], d + 1);
          } catch (e) {}
        }
      };
      if (obj) walk(obj, 0);
    }
  } catch (e) {}

  // ② CSS 背景图（兜底，也能补到 RENDER_DATA 没挂上的头部图）
  try {
    var all = document.querySelectorAll("*");
    for (var j = 0; j < all.length && j < 4000; j++) {
      var bg = getComputedStyle(all[j]).backgroundImage || "";
      if (!bg || bg === "none") continue;
      var m = bg.match(/url\(["']?(http[^"')]+)["']?\)/g);
      if (!m) continue;
      for (var k2 = 0; k2 < m.length; k2++) {
        add(m[k2].replace(/^url\(["']?/, "").replace(/["']?\)$/, ""), "bg");
      }
    }
  } catch (e) {}

  // ③ 普通 img（最后兜底）
  try {
    var ims = document.querySelectorAll("img");
    for (var k3 = 0; k3 < ims.length; k3++) {
      add(ims[k3].currentSrc || ims[k3].src || "", "img");
      add(ims[k3].getAttribute("data-src") || "", "img");
    }
  } catch (e) {}

  out.n = out.urls.length;
  return out;
}
const GRAB = "(" + _grab.toString() + ")()";

const task = await taskSpace("douyin note images");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid };
  try {
    await page.goto("https://www.douyin.com/note/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    let last = null;
    for (let i = 0; i < 8; i++) {
      await new Promise((x) => setTimeout(x, 1200));
      const p = await page.evaluate(GRAB);
      if (p) last = p;
      if (p && p.n >= 2) break;
    }
    Object.assign(r, last || {});
    r.ok = (r.n || 0) > 0;
  } catch (e) {
    r.err = String(e).slice(0, 200);
  }
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
