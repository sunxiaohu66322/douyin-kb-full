// 真鼠标验证：悬停 1 秒出操作层 → 从图片移到按钮不消失 → 点 ↑ 置顶并持久化
const task = await taskSpace("verify v2 hover");
const page = await task.newPage();
await page.goto("http://127.0.0.1:9123/douyin/v2");
await page.waitForTimeout(5500);

const c0 = await page.evaluate(() => {
  const c = document.querySelector("#gLib .card");
  if (!c) return null;
  const r = c.getBoundingClientRect();
  return {
    id: c.dataset.id || c.getAttribute("data-id") || "",
    x: Math.round(r.x), y: Math.round(r.y),
    w: Math.round(r.width), h: Math.round(r.height),
    cx: Math.round(r.x + r.width / 2), cy: Math.round(r.y + r.height / 2),
  };
});
if (!c0) { console.log("RESULT={\"error\":\"no card\"}"); }
else {
  // ① 移到卡片中心，等 1.2 秒（JS 是 1 秒后加 .on）
  await page.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: c0.cx, y: c0.cy });
  await page.waitForTimeout(1300);
  const s1 = await page.evaluate(() => {
    const a = document.querySelector("#gLib .acts");
    if (!a) return null;
    const cs = getComputedStyle(a);
    const b = a.querySelector("b");
    const br = b ? b.getBoundingClientRect() : null;
    return {
      opacity: cs.opacity,
      pointerEvents: cs.pointerEvents,
      hasOn: a.classList.contains("on"),
      btn: br ? { x: Math.round(br.x), y: Math.round(br.y), w: Math.round(br.width) } : null,
      upText: b ? b.textContent.trim() : "",
      title: b ? (b.getAttribute("title") || "") : "",
    };
  });

  // ② 从卡片中心移到 ↑ 按钮中心（模拟真实鼠标路径），检查是否仍然可见
  let s2 = null;
  if (s1 && s1.btn) {
    const bx = s1.btn.x + Math.round(s1.btn.w / 2);
    const by = s1.btn.y + Math.round(s1.btn.w / 2);
    // 分几步移动，模拟真人
    for (let k = 1; k <= 4; k++) {
      const ix = Math.round(c0.cx + (bx - c0.cx) * k / 4);
      const iy = Math.round(c0.cy + (by - c0.cy) * k / 4);
      await page.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: ix, y: iy });
      await page.waitForTimeout(90);
    }
    await page.waitForTimeout(320);
    s2 = await page.evaluate(() => {
      const a = document.querySelector("#gLib .acts");
      const cs = a ? getComputedStyle(a) : null;
      return cs ? { opacity: cs.opacity, pointerEvents: cs.pointerEvents,
                    hasOn: a.classList.contains("on") } : null;
    });
  }
  console.log("RESULT=" + JSON.stringify({ card: c0, afterHover: s1, afterMoveToBtn: s2 }));
}
