// 验证版本入口统一（2026-10-24）
// 1) 进根路径 9123 是否落到 V2 媒体库
// 2) V2 顶部是否有 V2 标识 + 采集工具入口 + 返回旧版
// 3) V1 是否有去新版按钮
const task = await taskSpace("verify version entry routing");
const page = await task.newPage();

// ── 1. 根路径 / 应跟随 302 落到 /douyin/v2 ──
await page.goto("http://127.0.0.1:9123/");
await page.waitForTimeout(4000);
const root = await page.evaluate(() => {
  const bar = document.getElementById("oldbar");
  const links = bar ? Array.from(bar.querySelectorAll("a")) : [];
  return {
    url: location.pathname,
    title: document.title,
    hasV2Badge: /V2\s*媒体库/.test(document.body.innerText || ""),
    oldbarText: bar ? (bar.textContent || "").trim().slice(0, 160) : null,
    toolLinks: links.filter((a) => (a.getAttribute("href") || "").indexOf("/douyin?tab=") === 0).length,
    backLink: links.some((a) => (a.textContent || "").indexOf("返回旧版") >= 0),
    cards: document.querySelectorAll(".card").length,
  };
});
console.log("ROOT=" + JSON.stringify(root));

// ── 2. V1 /douyin 应有去新版按钮 ──
await page.goto("http://127.0.0.1:9123/douyin");
await page.waitForTimeout(2500);
const v1 = await page.evaluate(() => {
  const a = Array.from(document.querySelectorAll("a")).filter(
    (x) => (x.getAttribute("href") || "") === "/douyin/v2"
  );
  return {
    url: location.pathname,
    title: document.title,
    toV2Buttons: a.length,
    toV2Text: a.length ? (a[0].textContent || "").trim() : null,
  };
});
console.log("V1=" + JSON.stringify(v1));

// ── 3. 老地址 /douyin/v21 应 302 到 /douyin/v2 ──
await page.goto("http://127.0.0.1:9123/douyin/v21");
await page.waitForTimeout(3000);
const legacy = await page.evaluate(() => ({
  url: location.pathname,
  title: document.title,
}));
console.log("LEGACY=" + JSON.stringify(legacy));
