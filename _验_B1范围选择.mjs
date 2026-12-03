// B1 验收：指定收藏夹选择器（真浏览器 + 真点击）
const task = await taskSpace("verify b1 fav scope");
const page = await task.newPage();
await page.goto("http://127.0.0.1:9123/douyin/v2");
await page.waitForTimeout(4500);

const base = await page.evaluate(() => ({
  title: document.title,
  cards: document.querySelectorAll(".card").length,
  syncMain: !!document.getElementById("syncMain"),
  syncMore: !!document.getElementById("syncMore"),
  flowLbl: (document.getElementById("flowLbl") || {}).textContent || "",
  jsErr: window.__errs || null,
}));
console.log("BASE=" + JSON.stringify(base));

// 点「▾」打开选择器
await page.evaluate(() => {
  const b = document.getElementById("syncMore");
  if (b) b.click();
});
await page.waitForTimeout(2500);

const box = await page.evaluate(() => {
  const bx = document.getElementById("scopeBox");
  if (!bx) return { open: false };
  const rows = bx.querySelectorAll(".sb-row");
  const first = rows[0];
  return {
    open: true,
    rows: rows.length,
    firstText: first ? first.textContent.trim().slice(0, 40) : "",
    firstId: first ? (first.querySelector("input") || {}).value : "",
    sbN: (document.getElementById("sbN") || {}).textContent || "",
    goDisabled: (document.getElementById("sbGo") || {}).disabled,
    goText: (document.getElementById("sbGo") || {}).textContent || "",
    rect: bx.getBoundingClientRect().toJSON(),
  };
});
console.log("BOX=" + JSON.stringify(box));

// 勾第一个 → 按钮应启用
const after = await page.evaluate(() => {
  const cb = document.querySelector("#scopeBox .sb-row input[type=checkbox]");
  if (!cb) return { err: "no checkbox" };
  cb.checked = true;
  cb.dispatchEvent(new Event("change", { bubbles: true }));
  return {
    sbN: (document.getElementById("sbN") || {}).textContent || "",
    goDisabled: (document.getElementById("sbGo") || {}).disabled,
    goText: (document.getElementById("sbGo") || {}).textContent || "",
  };
});
console.log("AFTER_CHECK=" + JSON.stringify(after));
