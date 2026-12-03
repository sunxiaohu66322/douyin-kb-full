// 验证 V2「一键流水」条的等待显示（2026-10-24 收尾）
// 目标：state=running 时，flowNote 必须出现「第 3/20 条 · 已跑 X 分 Y 秒 · 单条上限 90 秒」
const task = await taskSpace("verify v2 flow wait label");
const page = await task.newPage();
await page.goto("http://127.0.0.1:9123/douyin/v21");
await page.waitForTimeout(4500);

const out = await page.evaluate(() => {
  const g = (id) => {
    const el = document.getElementById(id);
    if (!el) return null;
    return {
      text: (el.textContent || "").trim(),
      display: getComputedStyle(el).display,
    };
  };
  return {
    barClass: (document.getElementById("flowBar") || {}).className || "",
    flowLbl: g("flowLbl"),
    flowNote: g("flowNote"),
    fPause: g("fPause"),
    fCancel: g("fCancel"),
    fResume: g("fResume"),
  };
});
console.log("RESULT=" + JSON.stringify(out));
