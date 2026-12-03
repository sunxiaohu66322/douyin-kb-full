// _probe_平台字幕.mjs —— 探测抖音详情接口里到底有没有「平台自带字幕」
//
// 为什么要探（2026-10-28 主人要求）：
//   「如果网站有这个 STT 文件可以下载，就不要切换这个千问。」
//   ⇒ 判据必须先确定：抖音 web 详情接口有没有可直接下载的字幕（srt/vtt/webvtt/json）。
//   库里 has_builtin_subtitle 全库 0 —— 那是「从没记录过」，不是「不存在」。
//
// 做法：打开作品页（带登录态）→ 页面内 fetch 详情接口 → 递归搜 key 含
//   caption / subtitle / cla / asr / srt 的节点，原样打印路径与值片段。
//
// 参数：globalThis.__EGO_ARGS = { aids: [...] }
// 输出：RESULT_JSON_BEGIN{...}RESULT_JSON_END

const A = globalThis.__EGO_ARGS || {};
const aids = Array.isArray(A.aids) ? A.aids.map(String) : [];

// ★ 会被 toString 送进浏览器，不能引用外部变量，只用 ES5
function _probe(aid) {
  return fetch(
    "/aweme/v1/web/aweme/detail/?device_platform=webapp&aid=6383&channel=channel_pc_web&aweme_id=" + aid,
    { headers: { accept: "application/json" }, credentials: "include" }
  )
    .then(function (r) { return r.text(); })
    .then(function (t) {
      var out = { aid: aid, len: t.length, topKeys: [], videoKeys: [], hits: [], sub: {} };
      var j = null;
      try { j = JSON.parse(t); } catch (e) {
        out.err = "not json";
        out.head = t.slice(0, 300);
        return out;
      }
      var d = (j && j.aweme_detail) || {};
      out.topKeys = Object.keys(d);
      out.videoKeys = Object.keys(d.video || {});
      var HIT = /caption|subtitle|cla_info|sub_info|asr|srt|vtt|text_extra/i;
      function walk(o, path, depth) {
        if (depth > 7 || o === null || typeof o !== "object") return;
        if (Object.prototype.toString.call(o) === "[object Array]") {
          for (var i = 0; i < Math.min(o.length, 3); i++) walk(o[i], path + "[" + i + "]", depth + 1);
          return;
        }
        var ks = Object.keys(o);
        for (var n = 0; n < ks.length; n++) {
          var k = ks[n];
          if (HIT.test(k)) {
            var v;
            try { v = JSON.stringify(o[k]); } catch (e) { v = String(o[k]); }
            out.hits.push(path + "." + k + " = " + String(v).slice(0, 300));
          }
          walk(o[k], path + "." + k, depth + 1);
        }
      }
      walk(j, "", 0);
      out.hits = out.hits.slice(0, 60);
      return out;
    })
    .catch(function (e) { return { aid: aid, err: String(e).slice(0, 200) }; });
}

const results = [];
if (aids.length) {
  const task = await taskSpace("douyin subtitle probe");
  const page = task.page("p1");
  for (const aid of aids) {
    try {
      await page.goto("https://www.douyin.com/video/" + aid, {
        waitUntil: "domcontentloaded",
        timeout: 45000,
      });
      const r = await page.evaluate(
        "(" + _probe.toString() + ")(" + JSON.stringify(aid) + ")"
      );
      results.push(r);
    } catch (e) {
      results.push({ aid: aid, err: String(e).slice(0, 200) });
    }
  }
}
console.log(
  "RESULT_JSON_BEGIN" + JSON.stringify({ results: results }) + "RESULT_JSON_END"
);
