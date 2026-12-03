// _验_图文播放.mjs —— 真浏览器验收：图文卡片能显示、点开能播（带音轨）、能翻页看图
//
// 验收点（全部取页面自身状态，不看后端日志）：
//   ① 列表里的封面缩略图真的解码出来（naturalWidth>0，且不同条目宽度/字节不同）
//   ② 点开图文 = 播放器自动起播、有画面（videoWidth>0）、有音轨（webkitAudioDecodedByteCount>0）
//   ③ 右侧「🖼 看图集」能切回图集，图片解码成功、张数对得上
// 说明：点击走页面自己的 mxOpenRow（列表点击调用的就是它），不是另写一套渲染。
const A = globalThis.__EGO_ARGS || {};
const AID = String(A.aid || "7697831058788621489");
const URL = A.url || "http://127.0.0.1:9123/douyin";

function _open() {
  return fetch("/api/douyin/outlist", { cache: "no-store" })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      var it = (d.items || []).filter(function (x) {
        return String(x.aweme_id || x.video_id) === AID_PLACE;
      })[0];
      if (!it) return { ok: false, why: "列表里没有这条" };
      var r2 = mxOpenRow(it);
      return {
        ok: true, media_type: it.media_type, image_total: it.image_total,
        cover: it.cover, video_path: it.video_path, ret: String(r2)
      };
    });
}

function _videoState() {
  var v = document.getElementById("mx-video");
  if (!v) return { has: false };
  return {
    has: true,
    src: (v.currentSrc || v.src || "").slice(-60),
    paused: v.paused,
    muted: v.muted,
    videoWidth: v.videoWidth,
    videoHeight: v.videoHeight,
    duration: Math.round((v.duration || 0) * 10) / 10,
    readyState: v.readyState,
    audioBytes: v.webkitAudioDecodedByteCount || 0,
    err: v.error ? v.error.code : 0,
  };
}

function _thumbStat() {
  var ims = document.querySelectorAll('img[src*="_%E5%B0%81%E9%9D%A2"], img[src*="_封面"]');
  var okN = 0, sample = [];
  for (var i = 0; i < ims.length; i++) {
    if (ims[i].naturalWidth > 0) okN++;
    if (sample.length < 3 && ims[i].naturalWidth > 0) {
      sample.push(ims[i].naturalWidth + "x" + ims[i].naturalHeight);
    }
  }
  return { total: ims.length, decoded: okN, sample: sample };
}

function _switchToImages() {
  var btns = document.querySelectorAll("#mx-side button, #mx-side a");
  for (var i = 0; i < btns.length; i++) {
    if ((btns[i].textContent || "").indexOf("看图集") >= 0) {
      btns[i].click();
      return { clicked: true, text: btns[i].textContent.trim() };
    }
  }
  return { clicked: false };
}

function _imgState() {
  var img = document.getElementById("mx-img");
  var lbl = document.getElementById("mx-imgidx");
  return {
    has: !!img,
    naturalWidth: img ? img.naturalWidth : 0,
    naturalHeight: img ? img.naturalHeight : 0,
    src: img ? (img.src || "").slice(-48) : "",
    label: lbl ? lbl.textContent : "",
    navButtons: document.querySelectorAll("#mx-side button").length,
  };
}

const P_OPEN = "(" + _open.toString().replace("AID_PLACE", JSON.stringify(AID)) + ")()";
const P_VID = "(" + _videoState.toString() + ")()";
const P_THUMB = "(" + _thumbStat.toString() + ")()";
const P_SW = "(" + _switchToImages.toString() + ")()";
const P_IMG = "(" + _imgState.toString() + ")()";

const out = { aid: AID, url: URL };
const task = await taskSpace("douyin verify tuwen");
const page = task.page("p1");
await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 60000 });
await new Promise((r) => setTimeout(r, 6000));

out.thumb = await page.evaluate(P_THUMB);
out.opened = await page.evaluate(P_OPEN);
await new Promise((r) => setTimeout(r, 3500));
out.video = await page.evaluate(P_VID);
out.switch = await page.evaluate(P_SW);
await new Promise((r) => setTimeout(r, 2500));
out.image = await page.evaluate(P_IMG);

console.log("RESULT_JSON_BEGIN" + JSON.stringify(out) + "RESULT_JSON_END");
