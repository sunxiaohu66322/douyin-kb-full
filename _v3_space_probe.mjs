// V3 阶段三验证（修正）：TaskSpace 隔离 + tabs 归属
const before = await listTaskSpaces();
console.log('BEFORE count=' + before.length + ' ids=' + before.map(s => s.id).join(','));

const task = await taskSpace('douyin-collect-v3');
console.log('SPACE spaceId=' + task.spaceId + ' name=' + task.name + ' ownership=' + task.ownership);

const p1 = task.page('p1');
await p1.goto('https://www.douyin.com/user/self?showTab=favorite_collection');

// 轮询 readyState 代替不存在的 waitForLoad
for (let i = 0; i < 40; i++) {
  const st = await p1.evaluate(() => document.readyState);
  if (st === 'complete') { console.log('load complete after ' + (i * 0.5) + 's'); break; }
  await new Promise(r => setTimeout(r, 500));
}

console.log('P1 url=' + (await p1.url()));
console.log('P1 title=' + (await p1.title()));

const tabs = await task.tabs();
console.log('TABS count=' + tabs.length);
for (const t of tabs) {
  console.log('  label=' + (t.label || '-') + ' openedBy=' + t.openedBy + ' active=' + t.active);
  console.log('       url=' + (t.url || '').slice(0, 70));
}

const pages = await task.pages();
console.log('PAGES count=' + pages.length + ' labels=' + pages.map(p => p.label).join(','));

// 验证：能不能读到收藏夹（复用登录态）
const probe = await p1.evaluate(async () => {
  const r = await fetch('https://www.douyin.com/aweme/v1/web/collects/list/?device_platform=webapp&aid=6383&channel=channel_pc_web&update_version_code=170400&cursor=0&count=20', { credentials: 'include' });
  const j = await r.json();
  return { ok: r.ok, status: r.status, n: (j.collects_list || []).length, first: (j.collects_list || [])[0] || null };
});
console.log('FAV_API ok=' + probe.ok + ' status=' + probe.status + ' folders=' + probe.n);
if (probe.first) console.log('  first=' + JSON.stringify(probe.first).slice(0, 120));

const after = await listTaskSpaces();
console.log('AFTER count=' + after.length + ' ids=' + after.map(s => s.id).join(','));
