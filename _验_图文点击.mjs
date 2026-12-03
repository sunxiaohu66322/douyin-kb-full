// _验_图文点击.mjs —— 真点击验收图文（不依赖页面内部函数名，也不靠字符串替换）
//
// 教训：上一版用 `_probe.toString().replace("KEY_PLACE", ...)` 注入参数，
//   实测没替换成功 → 页面里 ReferenceError: KEY_PLACE is not defined。
//   改成：先 page.evaluate 设 window.__K / window.__BTN，页面函数只读这两个全局。
const A = globalThis.__EGO_ARGS || {};
const KEY = String(A.key || "GitHub 搞钱");
const URL = A.url || "http://127.0.0.1:9123/douyin";

function _probe() {
  var K = window.__K || "";
  var inputs = [];
  document.querySelectorAll("input").forEach(function (i) {
    inputs.push({ id: i.id, ph: i.placeholder || "", type: i.type });
  });
  var body = !!document.body && (document.body.innerText || "").indexOf(K) >= 0;
  var hit = null;
  var all = document.querySelectorAll("div,li,tr,section");
  for (var i = 0; i < all.length; i++) {
    var t = all[i].innerText || "";
    if (t.indexOf(K) < 0 || t.length > 1200) continue;
    hit = all[i];
    break;
  }
  var chain = [];
  var el = hit;
  for (var d = 0; d < 5 && el; d++) {
    chain.push({ tag: el.tagName, cls: (el.className || "").toString().slice(0, 50),
                 onclick: !!el.getAttribute("onclick") });
    el = el.parentElement;
  }
  return { inputs: inputs, titleInDom: body, hit: !!hit, chain: chain,
           clickables: document.querySelectorAll("[onclick]").length };
}

function _clickCard() {
  var K = window.__K || "";
  var all = document.querySelectorAll("div.card, .card, li");
  var target = null;
  for (var i = 0; i < all.length; i++) {
    var t = all[i].innerText || "";
    if (t.indexOf(K) < 0 || t.length > 1200) continue;
    target = all[i];
    break;
  }
  if (!target) return { clicked: false, why: "没找到目标卡片" };

  // 卡片用的是 addEventListener，没有 onclick 属性 ⇒ 找卡片内 cursor:pointer
  // 且面积最大的那个元素当点击目标（缩略图/标题行通常就是它）
  var cands = [];
  var ds = target.querySelectorAll("*");
  for (var j = 0; j < ds.length; j++) {
    var e = ds[j];
    var cur = "";
    try { cur = window.getComputedStyle(e).cursor; } catch (x) { cur = ""; }
    if (cur !== "pointer") continue;
    var r = e.getBoundingClientRect();
    if (r.width < 20 || r.height < 12) continue;
    cands.push({ el: e, area: r.width * r.height,
                 tag: e.tagName, cls: (e.className || "").toString().slice(0, 40) });
  }
  cands.sort(function (a, b) { return b.area - a.area; });
  if (cands.length) {
    cands[0].el.click();
    return { clicked: true, via: "pointer:" + cands[0].tag + "." + cands[0].cls,
             n: cands.length };
  }
  // 兜底：直接点缩略图 / 第一张 img / 卡片本身
  var im = target.querySelector("img");
  if (im) { im.click(); return { clicked: true, via: "img" }; }
  target.click();
  return { clicked: true, via: "card" };
}

function _vid() {
  var v = document.getElementById("mx-video");
  if (!v) return { has: false, modal: !!document.getElementById("mx-side") };
  return {
    has: true, paused: v.paused, muted: v.muted, w: v.videoWidth, h: v.videoHeight,
    dur: Math.round((v.duration || 0) * 10) / 10, ready: v.readyState,
    audio: v.webkitAudioDecodedByteCount || 0, err: v.error ? v.error.code : 0,
    src: (v.currentSrc || "").slice(-40),
  };
}

function _btn() {
  var T = window.__BTN || "";
  var bs = document.querySelectorAll("#mx-side button, #mx-side a");
  for (var i = 0; i < bs.length; i++) {
    if ((bs[i].textContent || "").indexOf(T) >= 0) { bs[i].click(); return { clicked: true, text: bs[i].textContent.trim() }; }
  }
  return { clicked: false, n: bs.length };
}

function _img() {
  var im = document.getElementById("mx-img");
  var lb = document.getElementById("mx-imgidx");
  return { has: !!im, w: im ? im.naturalWidth : 0, h: im ? im.naturalHeight : 0,
           label: lb ? lb.textContent : "", src: im ? (im.src || "").slice(-34) : "" };
}

function _rect() {
  var K = window.__K || "";
  var all = document.querySelectorAll("div.card, .card, li");
  for (var i = 0; i < all.length; i++) {
    var t = all[i].innerText || "";
    if (t.indexOf(K) < 0 || t.length > 1200) continue;
    var card = all[i];
    var best = null, bestArea = 0;
    var ds = card.querySelectorAll("div,img,button,a");
    for (var j = 0; j < ds.length; j++) {
      var e = ds[j];
      var cur = "";
      try { cur = window.getComputedStyle(e).cursor; } catch (x) {}
      if (cur !== "pointer") continue;
      var r = e.getBoundingClientRect();
      if (r.width < 20 || r.height < 12 || r.bottom < 0 || r.top > window.innerHeight) continue;
      var area = r.width * r.height;
      if (area > bestArea) { bestArea = area; best = r; }
    }
    var rr = (best || card.getBoundingClientRect());
    return { x: Math.round(rr.left + rr.width / 2), y: Math.round(rr.top + rr.height / 2),
             w: Math.round(rr.width), h: Math.round(rr.height), found: true };
  }
  return { found: false };
}

function _state() {
  return {
    modal: !!document.getElementById("mx-side"),
    video: !!document.getElementById("mx-video"),
  };
}

function _vid2() {
  var v = document.getElementById("mx-video");
  if (!v) return { has: false, modal: !!document.getElementById("mx-side") };
  return {
    has: true, paused: v.paused, muted: v.muted, w: v.videoWidth, h: v.videoHeight,
    dur: Math.round((v.duration || 0) * 10) / 10, ready: v.readyState,
    audio: v.webkitAudioDecodedByteCount || 0, err: v.error ? v.error.code : 0,
    src: (v.currentSrc || "").slice(-40),
  };
}

const out = { key: KEY };
const task = await taskSpace("douyin verify click");
const page = task.page("p1");
await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 60000 });
await page.evaluate("window.__K=" + JSON.stringify(KEY));
await new Promise((r) => setTimeout(r, 7000));

out.probe = await page.evaluate("(" + _probe.toString() + ")()");

const inp = (out.probe.inputs || []).find((x) => /搜索|search|筛选/i.test(x.ph || "") || /搜索/.test(x.id || ""));
if (inp && inp.id) {
  await page.evaluate(
    "(function(){var i=document.getElementById(" + JSON.stringify(inp.id) + ");" +
    "if(!i)return 'no';i.value=" + JSON.stringify(KEY) + ";" +
    "i.dispatchEvent(new Event('input',{bubbles:true}));i.dispatchEvent(new Event('change',{bubbles:true}));return 'ok';})()"
  );
  out.filteredID = inp.id;
  await new Promise((r) => setTimeout(r, 2500));
}

out.rect = await page.evaluate("(" + _rect.toString() + ")()");
if (out.rect.found) {
  const x = out.rect.x, y = out.rect.y;
  // ★ 关键：合成 click 被页面忽略（isTrusted 检查）。走 CDP 派发真鼠标事件。
  try {
    await page.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none" });
    await page.cdp("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
    await page.cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
    out.cdpClick = "ok";
  } catch (e) {
    out.cdpClick = String(e).slice(0, 120);
  }
}
await new Promise((r) => setTimeout(r, 4500));
out.state = await page.evaluate("(" + _state.toString() + ")()");
out.video = await page.evaluate("(" + _vid2.toString() + ")()");
await page.evaluate("window.__BTN='看图集'");
out.switch = await page.evaluate("(" + _btn.toString() + ")()");
await new Promise((r) => setTimeout(r, 2500));
out.image = await page.evaluate("(" + _img.toString() + ")()");
console.log("RESULT_JSON_BEGIN" + JSON.stringify(out) + "RESULT_JSON_END");
