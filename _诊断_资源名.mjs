// _诊断_资源名.mjs —— 实测抖音页 performance 里到底有哪些媒体资源名
// 用途：ego_取播放.mjs 的 URL 白名单漏了某些 CDN 时，用它看真名再补规则。
// 运行：ego-browser nodejs -e "await import('file:///G:/.../_诊断_资源名.mjs')"
const A = globalThis.__EGO_ARGS || {};
const aids = A.aids && A.aids.length ? A.aids : ["7465252822590754059"];

function _dump() {
  var out = { title: document.title, href: location.href, v: {}, all: [], err: "" };
  var v = document.querySelector("video");
  if (v) {
    out.v = {
      currentSrc: (v.currentSrc || "").slice(0, 300),
      src: (v.src || "").slice(0, 300),
      dur: v.duration || 0,
      paused: v.paused,
      readyState: v.readyState,
      srcObj: String(v.srcObject || "").slice(0, 60),
    };
  }
  try {
    var res = performance.getEntriesByType("resource");
    for (var i = 0; i < res.length; i++) {
      var n = res[i].name || "";
      if (!/video|mp4|m3u8|flv|media|tos|vod|cdn/i.test(n)) continue;
      out.all.push({
        n: n.slice(0, 260),
        sz: res[i].transferSize || res[i].encodedBodySize || 0,
        init: res[i].initiatorType || "",
      });
    }
  } catch (e) {
    out.err = String(e);
  }
  return out;
}
const DUMP = "(" + _dump.toString() + ")()";

const task = await taskSpace("diag resource names");
// ★ ego 的 task.page(label) 只认已存在的页；首个页固定叫 p1（踩过：写 d1 直接报
//   "page label not found"）。要新页得 await task.newPage()。
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  await page.goto("https://www.douyin.com/video/" + aid, {
    waitUntil: "domcontentloaded",
    timeout: 45000,
  });
  // ★ 必须等到「真的出现媒体条目」才收工。
  //   第一版只要 all.length>0 就 break ⇒ 1 秒时只抓到 css/js，结论是错的。
  let last = null;
  for (let i = 0; i < 30; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    const p = await page.evaluate(DUMP);
    if (p) last = p;
    const media = (p && p.all ? p.all : []).filter(
      (x) => /media-video|media-audio|mime_type=video|\/upic\/|\.m3u8|\/video\/tos\//i.test(x.n)
    );
    if (media.length > 0) {
      results.push({ aid, t: i + 1, ...p, mediaN: media.length });
      break;
    }
    if (i === 29) results.push({ aid, t: 30, ...(last || {}), mediaN: 0 });
  }
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
