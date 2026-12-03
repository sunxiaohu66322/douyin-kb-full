// _诊断_note数据.mjs —— 图文作品的图片到底藏在哪儿
// 上一版靠 <img src> 只抓到页面自己的图标（byteimg weboff），说明图不是普通 img。
// 这里把四个可能的位置一次全查：CSS 背景图 / script 里的 JSON / RENDER_DATA / SSR 状态
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);

function _where() {
  var out = {
    title: (document.title || "").slice(0, 90),
    bgLines: 0,
    bgImgs: [],
    imgDouyinpic: 0,
    imgSamples: [],
    scripts: [],
    renderDataLen: 0,
    stateKeys: [],
    htmlHasImagePost: 0,
  };
  // ① CSS 背景图
  try {
    var seen = {};
    var all = document.querySelectorAll("*");
    for (var i = 0; i < all.length; i++) {
      var bg = getComputedStyle(all[i]).backgroundImage || "";
      if (!bg || bg === "none") continue;
      var m = bg.match(/url\(["']?(http[^"')]+)["']?\)/g);
      if (!m) continue;
      for (var j = 0; j < m.length; j++) {
        var u = m[j].replace(/^url\(["']?/, "").replace(/["']?\)$/, "");
        if (!/douyinpic|tos-cn/i.test(u)) continue;
        if (/avatar|emoji/i.test(u)) continue;
        out.bgLines++;
        if (!seen[u]) {
          seen[u] = 1;
          if (out.bgImgs.length < 6) out.bgImgs.push(u.slice(0, 130));
        }
      }
    }
  } catch (e) {}
  // ② 普通 img 里的抖音图床图
  try {
    var ims = document.querySelectorAll("img");
    for (var k = 0; k < ims.length; k++) {
      var u2 = ims[k].currentSrc || ims[k].src || "";
      if (!/douyinpic/i.test(u2)) continue;
      out.imgDouyinpic++;
      if (out.imgSamples.length < 4) out.imgSamples.push(u2.slice(0, 130));
    }
  } catch (e) {}
  // ③ script 标签（RENDER_DATA / 内联 JSON）
  try {
    var ss = document.querySelectorAll("script");
    for (var s = 0; s < ss.length; s++) {
      var t = ss[s];
      var txt = t.textContent || "";
      if (t.id === "RENDER_DATA") out.renderDataLen = txt.length;
      if (txt.length > 2000) {
        out.scripts.push({
          id: t.id || "",
          type: t.type || "",
          len: txt.length,
          hasImgPost: txt.indexOf("image_post_info") >= 0 ? 1 : 0,
          hasUrlList: txt.indexOf("url_list") >= 0 ? 1 : 0,
        });
      }
    }
  } catch (e) {}
  // ④ window 上的状态对象
  try {
    for (var kk in window) {
      if (/STATE|RENDER|DATA|SSR/i.test(kk) && typeof window[kk] === "object" && window[kk]) {
        out.stateKeys.push(kk + ":" + Object.keys(window[kk]).length);
        if (out.stateKeys.length > 8) break;
      }
    }
  } catch (e) {}
  try {
    out.htmlHasImagePost = (document.documentElement.innerHTML.indexOf("image_post_info") >= 0) ? 1 : 0;
  } catch (e) {}
  return out;
}
const P = "(" + _where.toString() + ")()";

const task = await taskSpace("note diag");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid };
  try {
    await page.goto("https://www.douyin.com/note/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    await new Promise((x) => setTimeout(x, 7000));
    Object.assign(r, (await page.evaluate(P)) || {});
  } catch (e) {
    r.err = String(e).slice(0, 160);
  }
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
