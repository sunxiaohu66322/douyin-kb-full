// 用 ego 官方页面系统（TaskSpace）打开抖音 —— 不碰用户的标签页
const task = await taskSpace("douyin-collect");
const page = task.page("p1");
await page.goto("https://www.douyin.com/");
await page.waitForTimeout(6000);

const info = {
  spaceId: task.spaceId,
  label: page.label,
  url: await page.url(),
  title: await page.title(),
  openedBy: page.openedBy,
  targetId: page.targetId,
};
console.log("RESULT=" + JSON.stringify(info, null, 2));

// 顺便看看这个空间里都有什么标签（用于确认没有占用用户的）
try {
  const tabs = await task.tabs();
  console.log("TABS=" + JSON.stringify(tabs.map(t => ({
    label: t.label || null, title: (t.title || "").slice(0, 30),
    url: (t.url || "").slice(0, 60), active: t.active, openedBy: t.openedBy,
  }))));
} catch (e) {
  console.log("TABS_ERR=" + e.message);
}
