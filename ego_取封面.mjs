// _采封面探针.mjs —— 批量取「抖音官方封面」URL（video.origin_cover / cover）
// 参数：globalThis.__EGO_ARGS = { aids: [...], gapMs: 1500 }
// 输出：RESULT_JSON_BEGIN{results:[{aid, ok, cover, src, media_type, aweme_type}]}RESULT_JSON_END
//
// 为什么要它（2026-11-02 实测）：
//   本机 4042 个 mp4 里只有 1543 张封面，且全是 ffmpeg 抽首帧生成的（_封面/<stem>.jpg）。
//   抖音自己在详情接口里给了真封面 video.origin_cover（实测 1080x1440 / image/jpeg / 202 KB），
//   比首帧准（首帧常是黑场或过渡帧，纯音频作品更是抽不出任何帧）。
//   字段可能变，所以 cover / origin_cover / cover_original_scale / dynamic_cover 四路兜底。

const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const gapMs = Number(A.gapMs || 1500);
const BEGIN = "RESULT_JSON_BEGIN";
const END = "RESULT_JSON_END";

function _d(x) {
  return fetch(
    "/aweme/v1/web/aweme/detail/?device_platform=webapp&aid=6383&channel=channel_pc_web&aweme_id=" + x,
    { credentials: "include", headers: { referer: "https://www.douyin.com/video/" + x } }
  )
    .then(function (r) { return r.text(); })
    .then(function (t) {
      var out = { ok: false, len: t.length };
      if (t.charAt(0) !== "{") { out.err = t.slice(0, 80); return out; }
      var j; try { j = JSON.parse(t); } catch (e) { out.err = "json"; return out; }
      var d = (j && j.aweme_detail) || {};
      var v = d.video || {};
      out.aweme_type = d.aweme_type;
      out.media_type = d.media_type;
      out.is_image = !!(d.images && d.images.length);
      var order = ["origin_cover", "cover_original_scale", "cover", "dynamic_cover"];
      for (var i = 0; i < order.length; i++) {
        var o = v[order[i]];
        if (o && o.url_list && o.url_list.length) {
          out.cover = o.url_list[0];
          out.via = order[i];
          break;
        }
      }
      // 图集作品：用第一张图当封面
      if (!out.cover && d.images && d.images.length) {
        var ul = d.images[0].url_list || [];
        if (ul[0]) { out.cover = ul[0]; out.via = "images[0]"; }
      }
      out.ok = !!out.cover;
      return out;
    })
    .catch(function (e) { return { ok: false, err: String(e).slice(0, 120) }; });
}

const results = [];
if (!aids.length) {
  console.log(BEGIN + JSON.stringify({ results: [], err: "aids 为空" }) + END);
} else {
  const task = await taskSpace("douyin covers");
  const page = task.page("p1");
  await page.goto("https://www.douyin.com/video/" + aids[0], {
    waitUntil: "domcontentloaded",
    timeout: 45000,
  });
  for (const aid of aids) {
    var r;
    try {
      r = await page.evaluate("(" + _d.toString() + ")(" + JSON.stringify(aid) + ")");
    } catch (e) {
      r = { ok: false, err: String(e).slice(0, 150) };
    }
    r.aid = aid;
    results.push(r);
    if (gapMs > 0) await new Promise((res) => setTimeout(res, gapMs));
  }
  console.log(BEGIN + JSON.stringify({ results: results }) + END);
}
