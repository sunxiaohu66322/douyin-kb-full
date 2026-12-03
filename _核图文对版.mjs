// _核图文对版.mjs —— 把 13 条图文回抖音原页取「真值」，用于和本地图集/音频对版
//
// 为什么要它（2026-10-28 主人反馈）：个别图文打开后「声音、图片、标题」与收藏那件不一致，
//   怀疑它们被错配（图片或配乐来自另一条作品）。本地无判据，只能回原页取：
//     · 页面标题（= 作品真名）
//     · 实际打开后的 URL（/video/ 会被 302 到 /note/，这就是图文）
//     · 图集数量与首图地址（和本地 图文\<aid>\ 的图片数、首图字节比）
//     · 配乐文件地址（URL 里的 music id，和本地 mp3 的来源比）
// 输出：RESULT_JSON_BEGIN{...}RESULT_JSON_END
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);

function _probe() {
  try {
    performance.setResourceTimingBufferSize(6000);
  } catch (e) {}
  var out = {
    title: "",
    href: "",
    imgs: 0,
    firstImg: "",
    music: "",
    hasVideo: false,
    vdur: 0,
  };
  out.title = (document.title || "").slice(0, 160);
  out.href = location.href;
  try {
    var seen = {}, n = 0, first = "";
    var all = document.querySelectorAll("img");
    for (var i = 0; i < all.length; i++) {
      var u = all[i].currentSrc || all[i].src || "";
      if (!u || u.indexOf("http") !== 0) continue;
      if (/avatar|emoji|sprite|\/img\/icon|\.gif(\?|$)/i.test(u)) continue;
      if (seen[u]) continue;
      seen[u] = 1;
      n++;
      if (!first) first = u;
    }
    out.imgs = n;
    out.firstImg = (first || "").slice(0, 200);
  } catch (e) {}
  try {
    var v = document.querySelector("video");
    if (v) {
      out.hasVideo = true;
      out.vdur = Math.round(v.duration || 0);
    }
  } catch (e) {}
  try {
    var res = performance.getEntriesByType("resource");
    for (var j = 0; j < res.length; j++) {
      var nm = res[j].name || "";
      if (/ies-music|music|audio/i.test(nm) && /http/.test(nm)) {
        out.music = nm.slice(0, 220);
        break;
      }
    }
  } catch (e) {}
  return out;
}
const PROBE = "(" + _probe.toString() + ")()";

const task = await taskSpace("check 13 notes");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid: aid };
  try {
    await page.goto("https://www.douyin.com/video/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    try {
      await page.evaluate("performance.setResourceTimingBufferSize(6000)");
    } catch (e) {}
    let last = null;
    // ★ 不许提前 break（2026-10-28 实测教训）：推荐位小图先出现，
    //   一看到 imgs>=1 就收工 ⇒ 标题还空、图集还没渲染、href 还没跳到 /note/，
    //   13 条全被误判成 video+1 张图。图文页要等满时间才是真态。
    for (let i = 0; i < 16; i++) {
      await new Promise((x) => setTimeout(x, 1000));
      const p = await page.evaluate(PROBE);
      if (p) last = p;
    }
    Object.assign(r, last || {}, { ok: true });
  } catch (e) {
    r.err = String(e).slice(0, 180);
  }
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
