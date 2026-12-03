// 量 V2 布局：找"左侧大面积空白"的真实来源
const task = await taskSpace("measure v2 layout gaps");
const page = await task.newPage();
await page.goto("http://127.0.0.1:9123/douyin/v2");
await page.waitForTimeout(5000);

const out = await page.evaluate(() => {
  const W = window.innerWidth;
  const info = (el, name) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {
      name,
      x: Math.round(r.x), w: Math.round(r.width), h: Math.round(r.height),
      display: cs.display, flex: cs.flex, width: cs.width,
      padding: cs.padding, overflow: cs.overflow,
      text: (el.textContent || "").trim().slice(0, 40),
    };
  };
  const res = { innerWidth: W, scrollW: document.documentElement.scrollWidth };
  // 顶层骨架
  res.main = info(document.querySelector("main"), "main");
  res.panes = [...document.querySelectorAll(".pane")].map(p => ({
    id: p.id, on: p.classList.contains("on"),
    ...info(p, p.id),
  }));
  // Tab1 内部
  const lib = document.getElementById("pane-lib");
  if (lib) {
    res.libChildren = [...lib.children].map((c, i) => info(c, "lib-child-" + i + "-" + c.className));
  }
  res.gridLib = info(document.getElementById("gLib"), "gLib");
  res.scrollLib = info(document.getElementById("gridLib"), "gridLib");
  // Tab2 内部
  res.favside = info(document.getElementById("favList"), "favList");
  res.favsideItems = document.querySelectorAll("#favList .favitem").length;
  // 卡片实测
  const c0 = document.querySelector("#gLib .card");
  res.firstCard = info(c0, "firstCard");
  if (c0) {
    res.cardCount = document.querySelectorAll("#gLib .card").length;
    const g = getComputedStyle(document.getElementById("gLib"));
    res.gridCols = g.gridTemplateColumns;
    res.gridColsCount = g.gridTemplateColumns.split(" ").filter(Boolean).length;
  }
  // 悬浮操作按钮
  const acts = document.querySelector(".acts");
  res.acts = info(acts, "acts");
  if (acts) {
    const b = acts.querySelector("b");
    res.actsBtn = info(b, "actsBtn");
    res.actsCS = {
      opacity: getComputedStyle(acts).opacity,
      pointerEvents: getComputedStyle(acts).pointerEvents,
      transform: getComputedStyle(acts).transform,
    };
  }
  return res;
});
console.log("RESULT=" + JSON.stringify(out, null, 1));
