// 把 performance 里所有媒体候选 URL 全列出来，分类：视频轨 / 音频轨 / 完整mp4
const AID = "7612978870253585843"; // 抖音原页确认有 576x1024 画面，但本地只下到音频
const task = await taskSpace("audcls");
const page = await task.page("p1");

await page.goto("https://www.douyin.com/video/" + AID, { waitUntil: "domcontentloaded" });

// 轮询到有 media 资源为止（最多 40 秒）
let all = [];
for (let t = 0; t < 20; t++) {
  await new Promise((r) => setTimeout(r, 1500));
  all = await page.evaluate(`(() => {
    const res = performance.getEntriesByType("resource");
    const out = [];
    for (const e of res) {
      const n = e.name || "";
      if (n.indexOf("http") !== 0) continue;
      if (!/douyinvod|aweme\\/v1\\/play|\\/tos\\/cn\\/|mime_type=/i.test(n)) continue;
      if (/\\.jpg|\\.jpeg|\\.webp|\\.png|\\.heic/i.test(n)) continue;
      out.push(n);
    }
    return out;
  })()`);
  if (all.length >= 2) break;
}

console.log("候选媒体 URL 数量: " + all.length + "\n");

function classify(u) {
  const tags = [];
  if (/media-video/i.test(u)) tags.push("media-video");
  if (/media-audio/i.test(u)) tags.push("media-audio");
  if (/mime_type=video/i.test(u)) tags.push("mime=video");
  if (/mime_type=audio/i.test(u)) tags.push("mime=audio");
  if (/tos-cn-vd-/i.test(u)) tags.push("tos-cn-vd");
  if (/tos-cn-ve-/i.test(u)) tags.push("tos-cn-ve");
  if (/hvc1|bytevc1|avc1/i.test(u)) tags.push("codec-tag");
  // 从 URL 里抠出 mime_type 与 br
  const m = u.match(/mime_type=([a-z0-9_%]+)/i);
  const br = u.match(/(?:^|[&?])br=([0-9]+)/i);
  return {
    tags: tags.join(","),
    mime: m ? decodeURIComponent(m[1]) : null,
    br: br ? br[1] : null,
    len: u.length,
    head: u.slice(0, 120)
  };
}

all.forEach((u, i) => {
  const c = classify(u);
  console.log("[" + i + "] tags=" + (c.tags || "-") + "  mime=" + c.mime + "  br=" + c.br + "  len=" + c.len);
  console.log("     " + c.head);
});

// 只看 codec-tag + mime 的分布
const withMime = all.map((u) => (u.match(/mime_type=([a-z0-9_%]+)/i) || [])[1]).filter(Boolean);
console.log("\nmime_type 分布: " + JSON.stringify(
  withMime.reduce((a, x) => { a[x] = (a[x] || 0) + 1; return a; }, {})));

// 用 Range 试探头两个候选的真实类型
for (let i = 0; i < Math.min(all.length, 3); i++) {
  try {
    const r = await page.evaluate(`(async () => {
      const u = ${JSON.stringify(all[i])};
      try {
        const x = await fetch(u, { headers: { Range: "bytes=0-1023" } });
        const b = await x.arrayBuffer();
        const by = new Uint8Array(b).slice(0, 24);
        const hex = Array.from(by).map(v => v.toString(16).padStart(2, "0")).join("");
        const ascii = Array.from(by).map(v => (v >= 32 && v < 127) ? String.fromCharCode(v) : ".").join("");
        return { status: x.status, ct: x.headers.get("content-type"),
                 cr: x.headers.get("content-range"), cl: x.headers.get("content-length"),
                 hex: hex, ascii: ascii };
      } catch (e) { return { err: String(e).slice(0, 100) }; }
    })()`);
    console.log("\n[Range 试探 #" + i + "] " + JSON.stringify(r));
  } catch (e) {
    console.log("\n[Range 试探 #" + i + "] 失败 " + e);
  }
}

console.log("\n===== DONE =====");
