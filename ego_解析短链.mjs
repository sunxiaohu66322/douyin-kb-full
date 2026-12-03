// ego_解析短链.mjs —— 在 ego 的 AI 任务空间里解析抖音短链，**不碰主人主浏览器**。
//
// 为什么需要它：
//   旧的 parse_user 兜底走 `/json/new` 在主人浏览器里开标签页、导航、再 Page.close ——
//   主人明确要求「所有浏览器动作必须在 ego AI 空间里，不要抢主界面」。
//   这里改成 TaskSpace 开一个隔离页，跳完读 location.href，然后关闭。
//
// 调用：globalThis.__EGO_ARGS = {url, space}
// 输出：RESULT_JSON_BEGIN/END 包 {ok, url, err}

const A = globalThis.__EGO_ARGS || {};
const URL0 = String(A.url || "");
const SPACE = String(A.space || ("dy resolve " + Date.now()));

function emit(o) {
  console.log("RESULT_JSON_BEGIN");
  console.log(JSON.stringify(o));
  console.log("RESULT_JSON_END");
}

let here = "", err = "";
try {
  const task = await taskSpace(SPACE);
  const page = task.page("p1");
  try {
    await page.goto(URL0, { waitUntil: "commit", timeout: 30000 });
  } catch (e) { err = String((e && e.name) || e); }
  try { await page.waitForTimeout(6000); } catch (e) {}
  try { here = String(await page.evaluate("String(location.href)") || ""); } catch (e) {}
  if (!here) { try { here = String(await page.url() || ""); } catch (e) {} }
  try { await page.close(); } catch (e) {}
} catch (e) {
  err = String((e && e.message) || e);
}

emit({ ok: !!here, url: here, err: err });
