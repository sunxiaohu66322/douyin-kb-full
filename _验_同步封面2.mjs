// _验_同步封面2.mjs —— 真浏览器验收：未下载作品显示真封面 + 原作品跳转
const task = await taskSpace("douyin cover verify");
const page = task.page("p1");
const errs = [];

await page.goto("http://127.0.0.1:9123/douyin/v2", { waitUntil: "domcontentloaded" });
await page.waitForTimeout(11000);
/* 冷启动 favlist 全量约 5.5 秒 + 前端 3 轮重试；取样过早会读到 LIB=0。
   主动补一次直到真有数据，最多再等 3 轮。 */
for (let i = 0; i < 3; i++) {
  const n = await page.evaluate(`(() => (window.LIB || []).length)()`);
  if (n > 100) break;
  await page.evaluate(`(() => { try { loadLive(); } catch(e) {} return 1; })()`);
  await page.waitForTimeout(7000);
}

const r = await page.evaluate(`(() => {
  const cards = Array.from(document.querySelectorAll('.card[data-kind="lib"]'));
  let imgCards = 0, textCards = 0;
  const samples = [];
  for (const c of cards.slice(0, 60)) {
    const th = c.querySelector('.thumb');
    const im = th ? th.querySelector('img') : null;
    const tx = th ? th.querySelector('.txcov') : null;
    if (im) imgCards++;
    if (tx) textCards++;
    if (samples.length < 6) samples.push({
      id: c.getAttribute('data-aid'),
      hasImg: !!im, hasText: !!tx,
      imgSrc: im ? (im.getAttribute('src') || '').slice(0, 100) : '',
      title: ((c.querySelector('.cap .t') || {}).textContent || '').slice(0, 20)
    });
  }
  const cLib = document.querySelector('#cLib');
  const it = (window.LIB || []).find(function(x){ return x && !x.has_local; });
  return {
    url: location.href,
    LIB: (window.LIB || []).length,
    cLib: cLib ? cLib.textContent : '',
    cards: cards.length,
    imgCards: imgCards,
    textCards: textCards,
    firstImgs: samples,
    undownloaded: it ? {
      aid: it.aweme_id || it.id,
      url: it.url || '',
      cover: (it.covers && it.covers[0]) || '',
      hasLocal: !!it.has_local
    } : null
  };
})()`);

console.log("RESULT_JSON_BEGIN");
console.log(JSON.stringify({ page: r, errs: errs }, null, 2));
console.log("RESULT_JSON_END");
