// _验_V2图文.mjs —— V2 海报墙（原型.html）图文验收：默认播视频带配乐、可切图集
//
// 上一版失败的原因记在这：我用 `[id^=mx-]` 选容器，而实际 id 是 mx / mxMask /
// mxMedia / mxSide / mxVideo —— 没有连字符，所以一直判「容器不存在」。
// 本版按真实 id 取值，并且用 CDP 派发真鼠标事件点缩略图（合成 click 会被忽略）。
const A = globalThis.__EGO_ARGS || {};
const AID = String(A.aid || "7697831058788621489");
const URL = A.url || "http://127.0.0.1:9123/douyin";

function _findRect() {
  var aid = window.__AID;
  var el = document.querySelector('[data-id="' + aid + '"]') ||
           document.querySelector('[data-aid="' + aid + '"]');
  if (!el) return { found: false };
  var t = el.querySelector('.thumb') || el.querySelector('img') || el;
  var r = t.getBoundingClientRect();
  return { found: true, x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
           w: Math.round(r.width), h: Math.round(r.height) };
}

function _state() {
  var mx = document.getElementById("mx");
  var v = document.getElementById("mxVideo");
  var im = document.getElementById("mxImg");
  var hint = document.getElementById("mxHint");
  var n = document.getElementById("mxN");
  var names = [];
  document.querySelectorAll("#mxSide .dbtn").forEach(function (b) {
    names.push((b.textContent || "").trim());
  });
  return {
    modalOn: !!(mx && mx.classList.contains("on")),
    hasVideo: !!v, hasImg: !!im,
    vW: v ? v.videoWidth : 0, vH: v ? v.videoHeight : 0,
    paused: v ? v.paused : null, muted: v ? v.muted : null,
    dur: v ? Math.round((v.duration || 0) * 10) / 10 : 0,
    audio: v ? (v.webkitAudioDecodedByteCount || 0) : 0,
    ready: v ? v.readyState : -1,
    imgW: im ? im.naturalWidth : 0, imgH: im ? im.naturalHeight : 0,
    imgN: n ? n.textContent : "",
    hint: hint ? hint.textContent : "",
    btns: names,
  };
}

function _clickBtn() {
  var T = window.__BTN || "";
  var bs = document.querySelectorAll("#mxSide .dbtn, #mxSide button");
  for (var i = 0; i < bs.length; i++) {
    if ((bs[i].textContent || "").indexOf(T) >= 0) {
      bs[i].click();
      return { clicked: true, text: (bs[i].textContent || "").trim() };
    }
  }
  var all = [];
  bs.forEach(function (b) { all.push((b.textContent || "").trim()); });
  return { clicked: false, have: all };
}

const out = { aid: AID };
const task = await taskSpace("douyin verify v2");
const page = task.page("p1");
await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 60000 });
await page.evaluate("window.__AID=" + JSON.stringify(AID));
await new Promise((r) => setTimeout(r, 8000));

out.rect = await page.evaluate("(" + _findRect.toString() + ")()");
if (out.rect.found) {
  const { x, y } = out.rect;
  try {
    await page.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none" });
    await page.cdp("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
    await page.cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
    out.clicked = "cdp";
  } catch (e) {
    out.clicked = String(e).slice(0, 100);
  }
}
await new Promise((r) => setTimeout(r, 5000));
out.videoMode = await page.evaluate("(" + _state.toString() + ")()");

await page.evaluate("window.__BTN='图集'");
out.switch = await page.evaluate("(" + _clickBtn.toString() + ")()");
await new Promise((r) => setTimeout(r, 3000));
out.imageMode = await page.evaluate("(" + _state.toString() + ")()");

await page.evaluate("window.__BTN='播放'");
out.back = await page.evaluate("(" + _clickBtn.toString() + ")()");
await new Promise((r) => setTimeout(r, 3000));
out.backState = await page.evaluate("(" + _state.toString() + ")()");

console.log("RESULT_JSON_BEGIN" + JSON.stringify(out) + "RESULT_JSON_END");
