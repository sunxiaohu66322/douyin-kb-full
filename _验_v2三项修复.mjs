// 验证三项修复：左侧空白消失 / 同步主按钮可见 / 悬浮按钮放大
const task = await taskSpace("verify v2 fixes");
const page = await task.newPage();
await page.goto("http://127.0.0.1:9123/douyin/v2");
await page.waitForTimeout(5000);

const out = await page.evaluate(() => {
  const W = window.innerWidth;
  const box = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { x: Math.round(r.x), w: Math.round(r.width), h: Math.round(r.height) };
  };
  const res = { innerWidth: W };

  // ① 左侧空白：pane-lib 应从 x=0 开始且占满宽度
  res.paneLib = box(document.getElementById("pane-lib"));
  res.flowBar = box(document.getElementById("flowBar"));
  const main = document.querySelector("main");
  res.mainDirection = getComputedStyle(main).flexDirection;
  res.gridLib = box(document.getElementById("gLib"));
  const g = getComputedStyle(document.getElementById("gLib"));
  res.cols = g.gridTemplateColumns.split(" ").filter(Boolean).length;
  res.cardCount = document.querySelectorAll("#gLib .card").length;

  // ② 同步主按钮
  const sb = document.getElementById("syncMain");
  res.syncMain = sb ? {
    text: sb.textContent.trim(),
    ...box(sb),
    bg: getComputedStyle(sb).backgroundColor,
    visible: getComputedStyle(sb).display !== "none",
  } : null;
  res.syncMainMsg = !!document.getElementById("syncMainMsg");
  res.tab2MiniBtn = !!document.getElementById("favSync");

  // ③ 悬浮按钮尺寸
  const acts = document.querySelector("#gLib .acts");
  const ab = acts && acts.querySelector("b");
  res.actBtn = ab ? box(ab) : null;
  res.actsTransition = acts ? getComputedStyle(acts).transition : null;
  const card = document.querySelector("#gLib .card");
  res.cardHoverTransform = card ? "n/a(test)" : null;

  // ④ 卡片是否真的从左边开始（第一行第一张）
  const c0 = document.querySelector("#gLib .card");
  res.firstCard = box(c0);
  return res;
});
console.log("RESULT=" + JSON.stringify(out, null, 1));
