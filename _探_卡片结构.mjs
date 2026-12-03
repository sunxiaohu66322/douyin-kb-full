// _探_卡片结构.mjs —— 看图文卡片的 DOM 结构与弹窗容器是否存在
// 目的：搞清「真实点击为什么没弹窗」——是容器缺失，还是触发点在别的元素上。
const A = globalThis.__EGO_ARGS || {};
const KEY = String(A.key || "GitHub 搞钱");

function _info() {
  var K = window.__K || "";
  var ids = [];
  document.querySelectorAll("[id^=mx-]").forEach(function (e) { ids.push(e.id); });
  var card = null;
  var all = document.querySelectorAll("div.card, .card, li");
  for (var i = 0; i < all.length; i++) {
    var t = all[i].innerText || "";
    if (t.indexOf(K) >= 0 && t.length < 1200) { card = all[i]; break; }
  }
  var out = { mxIds: ids, hasCard: !!card, html: "", kids: [], fn: {} };
  if (card) {
    out.html = (card.outerHTML || "").slice(0, 900);
    card.querySelectorAll("*").forEach(function (e) {
      if (out.kids.length < 16) {
        out.kids.push(e.tagName + "." + String(e.className || "").slice(0, 24) +
                      " | " + String(e.textContent || "").trim().slice(0, 16));
      }
    });
  }
  ["mxOpenRow", "mxOpen", "mxEl", "mxOpenMedia", "openItem"].forEach(function (n) {
    try { out.fn[n] = typeof window[n]; } catch (e) { out.fn[n] = "err"; }
  });
  return out;
}

const task = await taskSpace("douyin probe card");
const page = task.page("p1");
await page.goto(A.url || "http://127.0.0.1:9123/douyin",
  { waitUntil: "domcontentloaded", timeout: 60000 });
await page.evaluate("window.__K=" + JSON.stringify(KEY));
await new Promise((r) => setTimeout(r, 7000));
const info = await page.evaluate("(" + _info.toString() + ")()");
console.log("RESULT_JSON_BEGIN" + JSON.stringify(info) + "RESULT_JSON_END");
