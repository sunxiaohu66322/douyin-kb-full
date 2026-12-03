// _翻轮播补图.mjs —— 让浏览器自己翻轮播，把懒加载的第 2..N 张图逼出来
//
// 为什么需要（2026-10-28）：
//   _取图文集5.mjs 只读 DOM 里已有的 img，而抖音图集是 Swiper 懒加载 ——
//   只有当前那一帧的 <img> 有真实 src，其余帧还没渲染。
//   结果：9 条只拿到 1 张。SSR JSON 里的 URL 直连带不出来（403，初始签名），
//   唯一可靠的办法就是【让浏览器自己翻页】——它翻过的那一帧，URL 才是带对的。
//
// 做法：goto /note/<aid> → 等 dySwiperSlide → 反复点「下一张」→ 每翻一次收一遍图
//   点不到箭头时退化为横向拖拽（page.mouse）。
//
// 判据（沿用已验证的）：
//   · 只收 URL 含 dy-aweme-ima 的（作品图集模板）；image-cut-tos-priv 是推荐位封面
//   · 按 URL 路径去重（p3/p9/p26 是同一张的不同 CDN）
//   · 短边 ≤340 视为封面/缩略图，丢弃
const A = globalThis.__EGO_ARGS || {};
const aids = (A.aids || []).map(String);
const maxFlip = Number(A.maxFlip || 8);

function _grab() {
  try {
    performance.setResourceTimingBufferSize(5000);
  } catch (e) {}
  var out = { imgs: [], swiper: 0, nexts: [], idx: -1, _seen: {} };
  function pathOf(u) {
    try {
      return u.split("?")[0];
    } catch (e) {
      return u;
    }
  }
  function push(u, w, h, via) {
    if (!u || u.indexOf("http") !== 0) return;
    if (u.indexOf("dy-aweme-ima") < 0) return;
    var p = pathOf(u);
    if (out._seen[p]) return;
    out._seen[p] = 1;
    out.imgs.push({ u: u, w: w || 0, h: h || 0, via: via });
  }
  var slides = document.querySelectorAll('[class*="dySwiperSlide"]');
  out.swiper = slides.length;
  for (var i = 0; i < slides.length; i++) {
    var sl = slides[i];
    var ims = sl.querySelectorAll("img");
    for (var j = 0; j < ims.length; j++) {
      push(ims[j].currentSrc || ims[j].src, ims[j].naturalWidth, ims[j].naturalHeight, "swiper");
      push(ims[j].getAttribute("data-src") || "", 0, 0, "data-src");
    }
  }
  // 当前是第几帧（Swiper 会写 .swiper-slide-active 或 aria-hidden）
  for (var k = 0; k < slides.length; k++) {
    if (/swiper-slide-active|active/i.test(slides[k].className || "")) {
      out.idx = k;
      break;
    }
  }
  // 候选「下一张」控件：抖音桌面版图集右侧是箭头热区
  var cands = document.querySelectorAll(
    '[class*="arrow"], [class*="next"], [data-e2e*="arrow"], [aria-label*="下一"], [aria-label*="next"], button'
  );
  for (var m = 0; m < cands.length && out.nexts.length < 6; m++) {
    var c = cands[m];
    var cls = String(c.className || "").slice(0, 60);
    var al = c.getAttribute("aria-label") || "";
    var txt = (c.textContent || "").trim().slice(0, 12);
    var r = c.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) continue;
    // 只收右侧/右侧偏中、形状像箭头的
    if (!/arrow|next|下一/i.test(cls + al + txt)) continue;
    out.nexts.push({ cls: cls, al: al, txt: txt, x: Math.round(r.x), y: Math.round(r.y) });
  }
  delete out._seen;
  return out;
}
const GRAB = "(" + _grab.toString() + ")()";

// 点下一张：优先真实控件 click，退化为横向拖拽
function _clickNext() {
  var cands = document.querySelectorAll(
    '[class*="arrow"], [class*="next"], [data-e2e*="arrow"], [aria-label*="下一"], [aria-label*="next"], button'
  );
  for (var i = 0; i < cands.length; i++) {
    var c = cands[i];
    var tag = String(c.className || "") + (c.getAttribute("aria-label") || "") + (c.textContent || "");
    if (!/arrow|next|下一/i.test(tag)) continue;
    var r = c.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) continue;
    c.click();
    return { clicked: 1, how: "click", cls: String(c.className || "").slice(0, 50) };
  }
  return { clicked: 0 };
}
const CLICK = "(" + _clickNext.toString() + ")()";

const task = await taskSpace("flip note gallery");
const page = task.page("p1");
const results = [];

for (const aid of aids) {
  const r = { aid, ok: false, imgs: [], flips: 0, nexts: [], err: "" };
  try {
    await page.goto("https://www.douyin.com/note/" + aid, {
      waitUntil: "domcontentloaded",
      timeout: 45000,
    });
    try {
      await page.evaluate("performance.setResourceTimingBufferSize(5000)");
    } catch (e) {}

    const seen = new Map(); // path -> {u,w,h}
    const collect = (p) => {
      if (!p) return 0;
      if (Array.isArray(p.nexts) && !r.nexts.length) r.nexts = p.nexts;
      let add = 0;
      for (const im of p.imgs || []) {
        const key = String(im.u).split("?")[0];
        if (seen.has(key)) continue;
        if (im.w && im.h && Math.min(im.w, im.h) <= 340) continue;
        seen.set(key, im);
        add++;
      }
      return add;
    };

    // 首帧：等 swiper 出现
    let first = null;
    for (let i = 0; i < 20; i++) {
      await new Promise((x) => setTimeout(x, 500));
      first = await page.evaluate(GRAB);
      if (first && first.swiper > 0 && (first.imgs || []).length > 0) break;
    }
    collect(first);

    // 反复翻页
    for (let f = 0; f < maxFlip; f++) {
      const before = seen.size;
      let clicked = null;
      try {
        clicked = await page.evaluate(CLICK);
      } catch (e) {
        clicked = null;
      }
      if (!clicked || !clicked.clicked) {
        // 退化：横向拖拽 300px
        try {
          await page.mouse.move(700, 500);
          await page.mouse.down();
          await page.mouse.move(320, 500, { steps: 8 });
          await page.mouse.up();
        } catch (e) {}
      }
      await new Promise((x) => setTimeout(x, 700));
      const p = await page.evaluate(GRAB);
      collect(p);
      r.flips = f + 1;
      if (seen.size === before) {
        // 连续两次没新增就收工
        await new Promise((x) => setTimeout(x, 500));
        const p2 = await page.evaluate(GRAB);
        collect(p2);
        if (seen.size === before) break;
      }
    }

    r.imgs = [...seen.values()];
    r.ok = r.imgs.length > 0;
  } catch (e) {
    r.err = String(e).slice(0, 200);
  }
  results.push(r);
}

console.log("RESULT_JSON_BEGIN" + JSON.stringify({ results }) + "RESULT_JSON_END");
