// 决定性验证：这几条在抖音上到底是视频还是图文/纯音频
const AIDS = [
  "7503240612075490623", // 20分钟9860字外贸术语（本地 26.98MB 只有音频）
  "7612978870253585843", // 30岁以上不要做跨境电商（本地 4.14MB 只有音频）
  "7489668639981866276", // 1688运营店铺透视（本地 6.24MB 只有音频）
];
const task = await taskSpace("audchk");
const page = await task.page("p1");

for (const aid of AIDS) {
  const url = "https://www.douyin.com/video/" + aid;
  console.log("\n════════ " + aid + " ════════");
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await new Promise((r) => setTimeout(r, 5000));

  const info = await page.evaluate(`(() => {
    const out = { url: location.href };
    const vs = document.querySelectorAll('video');
    out.videoCount = vs.length;
    out.videos = [];
    for (let i = 0; i < Math.min(vs.length, 3); i++) {
      const v = vs[i];
      out.videos.push({
        src: (v.currentSrc || v.src || '').slice(0, 90),
        videoWidth: v.videoWidth,
        videoHeight: v.videoHeight,
        duration: v.duration,
        readyState: v.readyState,
        hasSource: v.querySelectorAll('source').length
      });
    }
    // 图文轮播特征
    const imgs = document.querySelectorAll('img');
    out.imgCount = imgs.length;
    out.bigImgs = Array.from(imgs).filter(function(im){
      return im.naturalWidth >= 500 && im.naturalHeight >= 500;
    }).length;
    // 标题
    const t = document.querySelector('h1') || document.querySelector('[data-e2e="detail-video-title"]');
    out.title = t ? (t.textContent || '').trim().slice(0, 50) : null;
    // 页面上的"图文"字样
    out.bodyHasTuWen = /图文/.test((document.body.innerText || '').slice(0, 4000));
    return out;
  })()`);
  console.log(JSON.stringify(info, null, 1));
}

console.log("\n===== DONE =====");
