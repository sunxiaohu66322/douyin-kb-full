// _取图文集5.mjs —— DOM 多源取图集（可下载版）
//
// 迭代史（每条都是实测结论，别退回）：
//   v1 全页 img         → 混进 10 张推荐位封面 440x330（主人看到的"图跟作品不一样"）
//   v2 swiper currentSrc → 懒加载只渲染当前帧，13 条里 9 条只 1 张
//   v3 深搜页面对象      → 十几 MB 对象树把 evaluate 拖死，全 null
//   v4 序列化抠 URL      → 张数变多（4 张）但**全部 403**：那是 SSR 初始签名，
//                          不是浏览器实跑那份，签名不可用
//   v5（本版）DOM 多源：currentSrc / src / data-src / srcset / style.background-image
//            —— 签名来自浏览器实际用过的地址，可下载；懒加载帧靠 data-src 与
//               background-image 兜住。按 URL 路径去重（忽略 p3/p9 host 差异）。
//
// 判据：只收含 `dy-aweme-ima` 的（作品图集模板），推荐位含 image-cut-tos-priv 天然排除。
// 输出：{results:[{aid,title,via,count,imgs:[{u,w,h}]}]}
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const waitS = Number(A.wait || 8);

function _grab() {
  var out = { href: location.href, title: (document.title || "").slice(0, 140), imgs: [], via: "dom5", swiper: 0 };

  function push(u, w, h) {
    if (!u || u.indexOf("http") !== 0) return;
    if (u.indexOf("dy-aweme-ima") < 0) return;
    var p0 = u.split("?")[0];
    var key = p0.substring(p0.indexOf("/", 8) + 1);
    if (out._seen === undefined) out._seen = {};
    if (out._seen[key]) return;
    out._seen[key] = 1;
    out.imgs.push({ u: u, w: w || 0, h: h || 0 });
  }

  function bgUrl(s) {
    if (!s) return "";
    var m = /url\(["']?(.*?)["']?\)/.exec(s);
    return m ? m[1] : "";
  }

  var slides = document.querySelectorAll('[class*="dySwiperSlide"]');
  out.swiper = slides.length;
  for (var i = 0; i < slides.length; i++) {
    var sl = slides[i];
    var ims = sl.querySelectorAll("img");
    for (var j = 0; j < ims.length; j++) {
      var im = ims[j];
      push(im.currentSrc || im.src, im.naturalWidth, im.naturalHeight);
      push(im.getAttribute("data-src") || "", im.naturalWidth, im.naturalHeight);
      var ss = im.getAttribute("srcset") || "";
      if (ss) {
        var first = ss.split(",")[0].trim().split(" ")[0];
        push(first, im.naturalWidth, im.naturalHeight);
      }
    }
    push(bgUrl(sl.style && sl.style.backgroundImage), 0, 0);
    var inner = sl.querySelector("div[style*='background-image']");
    if (inner) push(bgUrl(inner.style.backgroundImage), 0, 0);
  }

  // 再兜一层：整页里任何 dy-aweme-ima 的 DOM 属性（不含 SSR JSON）
  if (!out.imgs.length) {
    var all = document.querySelectorAll("img, [style*='background-image']");
    for (var k = 0; k < all.length; k++) {
      var e = all[k];
      if (e.tagName === "IMG") {
        push(e.currentSrc || e.src, e.naturalWidth, e.naturalHeight);
        push(e.getAttribute("data-src") || "", 0, 0);
      } else {
        push(bgUrl(e.style && e.style.backgroundImage), 0, 0);
      }
    }
  }
  delete out._seen;
  return out;
}
const GRAB = "(" + _grab.toString() + ")()";

const task = await taskSpace("grab note gallery v5");
const page = task.page("p1");
const results = [];
for (const aid of aids) {
  const r = { aid: aid };
  try {
    await page.goto("https://www.douyin.com/note/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    let last = null;
    let prevN = -1;
    for (let i = 0; i < waitS; i++) {
      await new Promise((x) => setTimeout(x, 700));
      const p = await page.evaluate(GRAB);
      if (p) last = p;
      // 连续两次张数相同且 >0 才认为渲染稳定（懒加载会一张张冒出来）
      if (p && p.imgs && p.imgs.length === prevN && prevN > 0) break;
      prevN = p && p.imgs ? p.imgs.length : -1;
    }
    Object.assign(r, last || {}, { ok: true });
    r.count = (last && last.imgs) ? last.imgs.length : 0;
  } catch (e) {
    r.err = String(e).slice(0, 200);
    r.count = 0;
  }
  results.push(r);
}
console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
