// _验_单图图集按钮2.mjs —— 精确验证 1097 行那个条件
//
// 为什么换做法（2026-10-28）：
//   第 1 版想从页面全局数组里取真实条目，结果 /douyin 的数据是 fetch 后闭包内渲染的，
//   window 上没有带 img_count 的数组 → 探针报「没找到」。
//   改成【构造两条真实形状的 it 对象】直接喂 window.mxOpen ——
//   渲染走的是页面真实函数，只是数据来源换成受控样本，能精确证明条件生效。
const A = globalThis.__EGO_ARGS || {};
const url = A.url || "http://127.0.0.1:9123/douyin";

const COVER = "http://127.0.0.1:9123/static/_probe.jpg";

function _openFake(it) {
  var out = { btns: [], imgs: "", err: "", opened: false };
  try {
    if (window.mxClose) window.mxClose();
    window.mxOpen(it);
    var d = document.querySelector(".dacts");
    if (d) {
      var bs = d.querySelectorAll("button, a");
      for (var i = 0; i < bs.length; i++) {
        out.btns.push((bs[i].textContent || "").trim().slice(0, 20));
      }
    }
    out.opened = !!document.querySelector("#mx.on") || !!d;
    if (window.mxClose) window.mxClose();
  } catch (e) {
    out.err = String(e).slice(0, 160);
  }
  return out;
}

function _openFakeImg(it) {
  var out = { btns: [], cnt: "", err: "", opened: false };
  try {
    if (window.mxClose) window.mxClose();
    window.mxOpen(it, "image");
    var d = document.querySelector(".dacts");
    if (d) {
      var bs = d.querySelectorAll("button, a");
      for (var i = 0; i < bs.length; i++) {
        out.btns.push((bs[i].textContent || "").trim().slice(0, 20));
      }
    }
    var c = document.getElementById("mxCnt");
    out.cnt = c ? (c.textContent || "").trim() : "";
    out.opened = true;
    if (window.mxClose) window.mxClose();
  } catch (e) {
    out.err = String(e).slice(0, 160);
  }
  return out;
}

const base = {
  id: "probe0001",
  title: "自检样本",
  type: "image",
  at: "2026-10-28 01:00",
  folder: "自检",
  has_srt: 0,
  has_vlm: 0,
  url: "https://www.douyin.com/note/probe0001",
  video: "",
  srt: "",
  path: "",
};

const single = Object.assign({}, base, { video: "/static/_probe.mp4", img_count: 1, covers: [COVER] });
const multi = Object.assign({}, base, {
  video: "/static/_probe.mp4",
  img_count: 4,
  covers: [COVER, COVER + "?2", COVER + "?3", COVER + "?4"],
});

const task = await taskSpace("verify single-image gallery button v2");
const page = task.page("p1");
await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
await new Promise((r) => setTimeout(r, 6000));

const r1 = await page.evaluate("(" + _openFake.toString() + ")(" + JSON.stringify(single) + ")");
await new Promise((r) => setTimeout(r, 200));
// ★ 多图必须用【默认模式】验证：'image' 模式下按设计就只剩「播放」按钮，
//   拿 image 模式去找图集按钮必然找不到（第一版就是这么误判的）。
const r2 = await page.evaluate("(" + _openFake.toString() + ")(" + JSON.stringify(multi) + ")");

console.log("RESULT_JSON_BEGIN" + JSON.stringify({ single: r1, multi: r2 }) + "RESULT_JSON_END");
