// V3 对账 · round-01：验证通道 + 拿 35 个收藏夹清单
// 通过 ego-browser TaskSpace 连用户正在运行的 ego，不启动任何新浏览器实例。
import { writeFile } from 'node:fs/promises';

const OUT_DIR = 'G:/Users/Administrator/Documents/deepseek-harness/default-workspace/重建车间/数据/ego';

const before = await listTaskSpaces();
console.log('[before] spaces=' + before.length + ' ids=' + before.map(s => s.id).join(','));

const task = await taskSpace('douyin-collect-v3');
console.log('[space] id=' + task.spaceId + ' name=' + task.name + ' ownership=' + task.ownership);

const p1 = task.page('p1');
const cur = await p1.url();
console.log('[page] url=' + cur);

if (!cur || !cur.includes('douyin.com')) {
  await p1.goto('https://www.douyin.com/user/self?showTab=favorite_collection');
  for (let i = 0; i < 40; i++) {
    const st = await p1.evaluate(() => document.readyState);
    if (st === 'complete') break;
    await new Promise(r => setTimeout(r, 500));
  }
}
console.log('[page] title=' + (await p1.title()));

// 拿收藏夹清单（含 total_number），复用页面登录态
const res = await p1.evaluate(async () => {
  const url = 'https://www.douyin.com/aweme/v1/web/collects/list/'
    + '?device_platform=webapp&aid=6383&channel=channel_pc_web'
    + '&update_version_code=170400&cursor=0&count=50';
  const r = await fetch(url, { credentials: 'include' });
  const j = await r.json();
  return {
    ok: r.ok,
    status: r.status,
    has_more: j.has_more,
    total: j.total,
    list: (j.collects_list || []).map(x => ({
      id: String(x.collects_id),
      name: x.collects_name,
      total: x.total_number,
      type: x.type,
    })),
  };
});

console.log('[api] ok=' + res.ok + ' status=' + res.status
  + ' has_more=' + res.has_more + ' total=' + res.total + ' folders=' + res.list.length);

if (!res.ok || !res.list.length) {
  console.log('[FATAL] 收藏夹接口没返回数据 —— 可能是登录态失效');
  process.exit(2);
}

const sum = res.list.reduce((a, b) => a + (b.total || 0), 0);
console.log('[sum] total_number 之和 = ' + sum);

for (const f of res.list.slice(0, 8)) {
  console.log('  ' + f.id + '  ' + f.name + '  ' + f.total);
}
if (res.list.length > 8) console.log('  … 其余 ' + (res.list.length - 8) + ' 个');

const tabs = await task.tabs();
console.log('[tabs] count=' + tabs.length
  + ' ' + tabs.map(t => (t.label || '-') + ':' + t.openedBy).join(' '));

await writeFile(OUT_DIR + '/folders.json',
  JSON.stringify({ at: new Date().toISOString(), sum, folders: res.list }, null, 1),
  'utf8');
console.log('[out] ' + OUT_DIR + '/folders.json');
