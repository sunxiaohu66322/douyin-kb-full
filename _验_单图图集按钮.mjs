// _验_单图图集按钮.mjs —— 验证「单图图文不再显示『图集（1 张）』、多图仍有图集按钮」
//
// 背景（2026-10-28）：1097 行条件加了 (img_count||covers.length)>1。
//   要证明真的生效，必须在真页面里让 mxOpen 拿两条真实数据各开一次窗：
//     单图（img_count=1） → .dacts 里不应出现「图集」
//     多图（img_count>1） → 应有「图集（n 张）」且点进去能翻页
//
// 自适应取数据：不写死全局变量名 —— 遍历 window，找元素带 img_count 的数组。
const A = globalThis.__EGO_ARGS || {};
const url = A.url || "http://127.0.0.1:9123/douyin";

function _probe() {
  var found = { srcName: "", total: 0, singles: 0, multis: 0 };
  var keys = Object.keys(window);
  for (var i = 0; i < keys.length; i++) {
    var k = keys[i];
    var v;
    try {
      v = window[k];
    } catch (e) {
      continue;
    }
    if (!Array.isArray(v) || v.length < 3) continue;
    var withCount = 0;
    for (var j = 0; j < v.length && j < 400; j++) {
      if (v[j] && typeof v[j] === "object" && "img_count" in v[j]) withCount++;
    }
    if (withCount >= 3) {
      found.srcName = k;
      found.total = v.length;
      for (var m = 0; m < v.length; m++) {
        var it = v[m] || {};
        if (it.type !== "image") continue;
        var n = it.img_count || (it.covers ? it.covers.length : 0);
        if (n === 1) found.singles++;
        else if (n > 1) found.multis++;
      }
      break;
    }
  }
  return found;
}
const PROBE = "(" + _probe.toString() + ")()";

// 用某类数据开窗，读 dacts 按钮文本与图集状态，然后闭窗
function _openCheck(wantSingle) {
  var out = { opened: false, btns: [], n: 0, imgs: 0, err: "" };
  try {
    var arr = null,
      name = "";
    var keys = Object.keys(window);
    for (var i = 0; i < keys.length; i++) {
      var v;
      try {
        v = window[keys[i]];
      } catch (e) {
        continue;
      }
      if (!Array.isArray(v) || v.length < 3) continue;
      var ok = 0;
      for (var j = 0; j < v.length && j < 400; j++) {
        if (v[j] && typeof v[j] === "object" && "img_count" in v[j]) ok++;
      }
      if (ok >= 3) {
        arr = v;
        name = keys[i];
        break;
      }
    }
    if (!arr) {
      out.err = "没找到带 img_count 的数组";
      return out;
    }
    var pick = null;
    for (var k = 0; k < arr.length; k++) {
      var it = arr[k] || {};
      if (it.type !== "image") continue;
      var n = it.img_count || (it.covers ? it.covers.length : 0);
      if (wantSingle ? n === 1 : n > 1) {
        pick = it;
        break;
      }
    }
    if (!pick) {
      out.err = wantSingle ? "没有单图条目" : "没有多图条目";
      return out;
    }
    out.n = pick.img_count || (pick.covers ? pick.covers.length : 0);
    window.mxOpen(pick);
    var d = document.querySelector(".dacts");
    if (d) {
      var btns = d.querySelectorAll("button, a");
      for (var b = 0; b < btns.length; b++) {
        out.btns.push((btns[b].textContent || "").trim().slice(0, 24));
      }
    }
    // 切到图集模式看能不能翻
    if (!wantSingle && pick.covers && pick.covers.length > 1) {
      window.mxOpen(pick, "image");
      var cnt = document.getElementById("mxCnt");
      out.imgs = cnt ? (cnt.textContent || "").trim() : "";
    }
    out.opened = true;
    if (window.mxClose) window.mxClose();
  } catch (e) {
    out.err = String(e).slice(0, 160);
  }
  return out;
}
const OPEN_SINGLE = "(" + _openCheck.toString() + ")(true)";
const OPEN_MULTI = "(" + _openCheck.toString() + ")(false)";

const task = await taskSpace("verify single-image gallery button");
const page = task.page("p1");
await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
await new Promise((r) => setTimeout(r, 6000));

const probe = await page.evaluate(PROBE);
const single = await page.evaluate(OPEN_SINGLE);
await new Promise((r) => setTimeout(r, 300));
const multi = await page.evaluate(OPEN_MULTI);

console.log(
  "RESULT_JSON_BEGIN" +
    JSON.stringify({ probe, single, multi }) +
    "RESULT_JSON_END"
);
