// _验_13条是什么.mjs —— 判定「拿不到视频轨」的那批作品到底是什么形态
//
// 背景：13 条下载拿到的全是音乐文件（obj/ies-music / M4A / audio/mpeg），
//   不是视频轨。处理方式取决于它到底是什么：
//     ① 图文作品（图集 + 配乐）→ 该走图文下载，mp4 不是它的产物
//     ② 音乐/播客作品          → 该标「真纯音频」，不再重试
//
// ★ 两条踩过的坑，这版都躲开了：
//   坑1 用 imgN>=2 当收工信号 → 页面 logo/图标 一秒内就有 6 张，直接 break，
//       报出来的全是垃圾数据（上一版就是这么错的）。
//   坑2 抖音图文作品的路径是 /note/<id>，不是 /video/<id>。
//       所以本版先看 /video/ 有没有真的起播，再看 /note/ 有没有图集。
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);

function _dump() {
  try {
    performance.setResourceTimingBufferSize(5000);
  } catch (e) {}
  var out = {
    title: (document.title || "").slice(0, 100),
    href: (location.href || "").slice(0, 120),
    hasVideo: false,
    vDur: 0,
    图集容器: 0,
    图集图: 0,
    firstImgs: [],
    music: 0,
    videoTracks: 0,
    正文: (document.body ? document.body.innerText.length : 0),
  };
  var v = document.querySelector("video");
  if (v) {
    out.hasVideo = true;
    out.vDur = Math.round((v.duration || 0) * 10) / 10;
  }
  // 抖音图集容器（多个版本类名都收）
  try {
    out.图集容器 = document.querySelectorAll(
      '[data-e2e="feed-image"], .swiper, [class*="image-container"], [class*="note"]'
    ).length;
    var ims = document.querySelectorAll(
      '[data-e2e="feed-image"] img, .swiper img, [class*="image-container"] img'
    );
    out.图集图 = ims.length;
    for (var i = 0; i < ims.length && out.firstImgs.length < 3; i++) {
      var u = ims[i].currentSrc || ims[i].src || "";
      if (u && u.indexOf("http") === 0) out.firstImgs.push(u.slice(0, 110));
    }
  } catch (e) {}
  try {
    var res = performance.getEntriesByType("resource");
    for (var j = 0; j < res.length; j++) {
      var n = res[j].name || "";
      if (/ies-music|obj\/ies-music/i.test(n)) out.music++;
      if (/media-video/i.test(n)) out.videoTracks++;
    }
  } catch (e) {}
  return out;
}
const DUMP = "(" + _dump.toString() + ")()";

const task = await taskSpace("verify 13");
const page = task.page("p1");
const results = [];

async function visit(url, seconds) {
  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
  } catch (e) {
    return { err: String(e).slice(0, 120) };
  }
  try {
    await page.evaluate("performance.setResourceTimingBufferSize(5000)");
  } catch (e) {}
  let last = null;
  for (let i = 0; i < seconds; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    const p = await page.evaluate(DUMP);
    if (p) last = p;
    // 只有「真起播」或「图集真的出了图」才提前收工
    if (p && (p.videoTracks > 0 || p.图集图 >= 1)) break;
  }
  return last || { err: "探针无返回" };
}

for (const aid of aids) {
  const r = { aid };
  r.video页 = await visit("https://www.douyin.com/video/" + aid, 10);
  r.note页 = await visit("https://www.douyin.com/note/" + aid, 8);
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
