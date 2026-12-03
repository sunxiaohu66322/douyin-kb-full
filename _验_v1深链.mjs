// 验证 V1 的 tab 深链仍可用（V2 顶部 8 个采集工具入口全靠它）
// V1 页面 256KB，等 load 会超时，故 domcontentloaded + try/catch 继续
const task = await taskSpace("verify v1 tab deep links");
const page = await task.newPage();

const cases = ["lib", "kb", "quick", "mon"];
const out = [];
for (const t of cases) {
  let navErr = "";
  try {
    await page.goto("http://127.0.0.1:9123/douyin?tab=" + t, { waitUntil: "domcontentloaded" });
  } catch (e) {
    navErr = String(e).slice(0, 40);
  }
  await page.waitForTimeout(2600);
  const r = await page.evaluate(() => {
    const panels = Array.from(document.querySelectorAll('[id^="p-"]'))
      .filter((el) => el.offsetParent !== null && (el.textContent || "").trim().length > 20)
      .map((el) => el.id);
    const active = Array.from(
      document.querySelectorAll(".tab.on,.tab.active,[aria-selected='true']")
    )
      .map((x) => (x.textContent || "").trim())
      .filter(Boolean);
    return {
      search: location.search,
      readyState: document.readyState,
      visiblePanels: panels.slice(0, 4),
      activeTab: active.slice(0, 2),
      hasNewBtn: !!document.querySelector('a[href="/douyin/v2"]'),
    };
  });
  out.push({ tab: t, navErr, ...r });
}
console.log("TABS=" + JSON.stringify(out));
