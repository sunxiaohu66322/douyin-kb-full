// 补测：main 的直接子元素 —— 找出那个占 331px 的左侧块
const task = await taskSpace("measure v2 layout gaps");
const page = await task.page();
const out = await page.evaluate(() => {
  const m = document.querySelector("main");
  const kids = [...m.children].map((c, i) => {
    const r = c.getBoundingClientRect();
    const cs = getComputedStyle(c);
    return {
      i, tag: c.tagName, id: c.id, cls: c.className,
      x: Math.round(r.x), w: Math.round(r.width), h: Math.round(r.height),
      display: cs.display, width: cs.width, flex: cs.flex,
      minWidth: cs.minWidth, overflow: cs.overflow,
      textHead: (c.textContent || "").replace(/\s+/g, " ").trim().slice(0, 120),
      childCount: c.children.length,
      innerHead: [...c.children].slice(0, 6).map(k =>
        k.tagName + (k.id ? "#" + k.id : "") + (k.className ? "." + String(k.className).split(" ")[0] : "")
        + ":" + Math.round(k.getBoundingClientRect().width)),
    };
  });
  return { innerWidth: window.innerWidth, mainChildren: kids };
});
console.log("RESULT=" + JSON.stringify(out, null, 1));
