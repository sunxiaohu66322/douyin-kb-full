// 真浏览器验收：重启按钮 / 日志抽屉 / 工具就地内嵌
// 跑法：ego-browser nodejs -e "await import('file:///G:/.../_验_v2交互.mjs')"
const URL = "http://127.0.0.1:9123/douyin/v2";
const out = { url: URL, steps: [] };
const T = (k, v) => { out.steps.push({ k, v }); console.log("  " + k + " = " + JSON.stringify(v)); };

const task = await taskSpace("v2ui");
const page = await task.page("p1");
await page.goto(URL, { waitUntil: "domcontentloaded" });
await new Promise((r) => setTimeout(r, 2500));

// 1) 顶栏在不在
let bar = await page.evaluate(`(() => {
  const b = document.getElementById('oldbar');
  if (!b) return { found: false };
  return {
    found: true,
    links: b.querySelectorAll('a[data-tool]').length,
    hasRestart: !!document.getElementById('dy-restart'),
    hasLogs: !!document.getElementById('dy-logs'),
    hasMore: !!document.getElementById('dy-more'),
    texts: Array.from(b.querySelectorAll('a[data-tool]')).map(a => a.textContent.trim())
  };
})()`);
T("顶栏", bar);

// 2) 点「快速处理」→ 应就地内嵌，不跳页
const before = await page.evaluate("location.href");
await page.evaluate(`(() => {
  const a = document.querySelector('#oldbar a[data-tool="quick"]');
  if (a) a.click();
  return !!a;
})()`);
await new Promise((r) => setTimeout(r, 4000));
const after = await page.evaluate("location.href");
let ov = await page.evaluate(`(() => {
  const o = document.getElementById('dyov-tool');
  if (!o) return { found: false };
  const f = o.querySelector('iframe');
  return {
    found: true,
    visible: getComputedStyle(o).display !== 'none',
    ifrSrc: f ? f.getAttribute('src') : null,
    ifrW: f ? f.clientWidth : 0,
    ifrH: f ? f.clientHeight : 0,
    title: (o.querySelector('.t') || {}).textContent || ''
  };
})()`);
T("点快速处理后 URL 未变", before === after);
T("内嵌层", ov);

// 3) iframe 里真的加载出旧面板了吗
let inner = { ok: false };
try {
  const fr = page.frames ? page.frames() : null;
  inner.note = "frames API: " + (fr ? fr.length : "n/a");
} catch (e) { inner.note = String(e).slice(0, 80); }
T("iframe 探测", inner);

// 4) 关掉内嵌层
await page.evaluate(`(() => {
  const o = document.getElementById('dyov-tool');
  const c = o && o.querySelector('[data-close]');
  if (c) c.click();
  return !!c;
})()`);
await new Promise((r) => setTimeout(r, 800));
const closed = await page.evaluate(`(() => {
  const o = document.getElementById('dyov-tool');
  return o ? getComputedStyle(o).display === 'none' : true;
})()`);
T("关闭后内嵌层隐藏", closed);

// 5) 点「日志」→ 列表真的有东西
await page.evaluate(`(() => { const b = document.getElementById('dy-logs'); if (b) b.click(); return !!b; })()`);
await new Promise((r) => setTimeout(r, 3000));
const lg = await page.evaluate(`(() => {
  const o = document.getElementById('dyov-logs');
  if (!o) return { found: false };
  const items = o.querySelectorAll('.lg-i');
  const first = items[0];
  return {
    found: true,
    visible: getComputedStyle(o).display !== 'none',
    itemCount: items.length,
    firstName: first ? (first.querySelector('.n') || {}).textContent : null,
    firstAge: first ? (first.querySelector('.m') || {}).textContent : null,
    firstSrc: first ? (first.querySelector('.s') || {}).textContent : null,
    staleCount: o.querySelectorAll('.m.stale').length
  };
})()`);
T("日志抽屉", lg);

// 6) 点第一条日志 → 正文应是真的多行文本，不是数字
if (lg.itemCount > 0) {
  await page.evaluate(`(() => { const it = document.querySelector('#dyov-logs .lg-i'); if (it) it.click(); return !!it; })()`);
  await new Promise((r) => setTimeout(r, 2500));
  const body = await page.evaluate(`(() => {
    const b = document.getElementById('lg-body');
    if (!b) return { found: false };
    const t = b.textContent || '';
    return {
      len: t.length,
      lineCount: t.split('\\n').length,
      head: t.slice(0, 140),
      ttl: (document.getElementById('lg-ttl') || {}).textContent || ''
    };
  })()`);
  T("日志正文", body);
}

console.log("\n===== RESULT =====");
console.log(JSON.stringify(out, null, 1));
