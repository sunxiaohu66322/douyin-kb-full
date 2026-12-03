// ego_收藏夹.mjs —— 用 ego 读抖音收藏夹（DOM 路线，绕开 API 签名）
//
// 为什么要走 DOM：抖音 API 在页面内直接 fetch 会被
//   "Blocked by ArgusSecurityPlugin Sign Invalid"（403）挡掉，
//   因为缺 a_bogus 签名。DOM 读取不受这个限制。
//
// 用法（由 ego_收藏夹.py 调用）：
//   环境变量 DOUYIN_MODE = list  → 列出所有收藏夹
//                        = collect → 进指定夹拿作品（配合 DOUYIN_FOLDER）
//   环境变量 DOUYIN_FOLDER = 夹名（collect 模式）
//   环境变量 DOUYIN_OUT    = 输出 JSON 路径
//
// 输出结构见文件末尾的 JSON。

// ★参数注入（2026-10-26 修）：
//   实测 ego-browser 的 nodejs 运行时 **读不到父进程设的环境变量** ——
//   在 pwsh 里 $env:DOUYIN_MODE='collect' 之后跑，JS 里 process.env.DOUYIN_MODE
//   仍然是 undefined（process.env 有 74 个键、PATH 也在，但自设的键没进来）。
//   所以不能再靠环境变量传参，改由 -e 里先写 globalThis.__EGO_ARGS 再 import。
//   环境变量保留作兼容（手动跑 mjs 时仍可用）。
const ARGS = globalThis.__EGO_ARGS || {};
const MODE = ARGS.mode || process.env.DOUYIN_MODE || "list";
const FOLDER = ARGS.folder || process.env.DOUYIN_FOLDER || "";
const FID = ARGS.folder_id || process.env.DOUYIN_FOLDER_ID || "";
const OUT = ARGS.out || process.env.DOUYIN_OUT || "";
/* 滚动轮次上限：正式同步不传 = 80（原行为不变）；验收/小夹可传小值快跑。 */
const MAXR = Math.max(1, parseInt(ARGS.max_rounds || "80", 10) || 80);
/* ★2026-11-09 修「大夹 600 秒硬超时 → 整轮同步判 failed」：
   ai 夹声明 3359 条，虚拟滚动下可抓条目 < 声明数，WANT 永远收敛不了，
   stall 也不触发 → 硬滚满 80 轮（实测单轮约 10s，共 800s+），
   Python subprocess.run(timeout=600) 把进程杀掉 → 无 RESULT 标记 →
   最外层判 failed，前面已入账的夹全部白跑（20:11 那轮 411 条白扫）。
   改成 ego 内部软截止：到时间 / 到条数就带着「已抓到的最新 N 条」正常
   emit，绝不硬扛到被杀。默认 240s，远小于 600s 硬超时，留足返回余量。
   抖音夹页自上而下 = 收藏时间从新到旧，截取的正是主人要的最近收藏。 */
const SOFT_MS = Math.max(20000,
  parseInt(ARGS.soft_ms || "240000", 10) || 240000);
const MAX_ITEMS = Math.max(50,
  parseInt(ARGS.max_items || "4000", 10) || 4000);
const URL_FAV =
  "https://www.douyin.com/user/self?showSubTab=favorite_folder&showTab=favorite_collection";

const fs = await import("node:fs");

const SPACE = String(ARGS.space || "douyin collect sync");
const task = await taskSpace(SPACE);
const page = task.page("p1");

// ★2026-11-09：ego 的 CDP 通道会瞬时抖一下（Failed to send CDP message）。
//   等待本身抛错不该让整个 nodejs 进程 exit=1，包一层继续读 DOM。
async function safeWait(ms) {
  try { await page.waitForTimeout(ms); }
  catch (e) { console.log("WAIT_WARN " + String((e && e.message) || e)); }
}

function emit(obj) {
  const s = JSON.stringify(obj, null, 2);
  if (OUT) {
    try {
      fs.writeFileSync(OUT, s, "utf8");
      console.log("WROTE " + OUT + " (" + s.length + " bytes)");
    } catch (e) {
      console.log("WRITE_FAIL " + String(e));
    }
  }
  console.log("RESULT_JSON_BEGIN");
  console.log(s);
  console.log("RESULT_JSON_END");
}

// ── 打开收藏夹页 ──────────────────────────────────────────────
// ★2026-11-09 修「同步必失败」根因：抖音 SPA 的 document.readyState 长期停在
//   interactive，domcontentloaded 在 ego 默认 15s 内不触发 → page.goto 抛
//   PageNavigationTimeoutError → 脚本 exit=1、RESULT 标记从未输出 → 上层判
//   「ego 没有返回结果标记 / 拉不到收藏夹列表 / 禁止回落 CDP」整轮 failed。
//   ego 报错原文自带 "navigation committed … Continue on this Page"：导航其实
//   已经成功，只是不该死等生命周期事件。改成 commit（收到响应即返回）+ try/catch，
//   后面本来就有 waitForTimeout + DOM 读取，页面会自己渲染出来。
async function gotoFav(url) {
  try {
    await page.goto(url, { waitUntil: "commit", timeout: 30000 });
  } catch (e) {
    console.log("GOTO_WARN " + String((e && e.name) || e) + " (继续读 DOM)");
  }
}
await gotoFav(URL_FAV);
await safeWait(8000);

// 登录检查
let who = { url: "", len: 0, hint: null };
try {
  who = await page.evaluate(`(() => {
    const t = (document.body.innerText || "");
    const m = t.match(/已登录|登录后|扫码登录/);
    return { url: location.href, len: t.length, hint: m ? m[0] : null };
  })()`);
} catch (e) { console.log("CDP_WARN who " + String((e && e.message) || e)); }
console.log("PAGE:", JSON.stringify(who));

// ── 读所有收藏夹卡片 ──────────────────────────────────────────
let folders = { url: "", n: 0, items: [] };
try {
folders = await page.evaluate(`(() => {
  const out = [];
  const re = /^(.+?)\\s*共\\s*(\\d+)\\s*作品$/;
  const nodes = Array.from(document.querySelectorAll('div,li,a,span'));
  for (const e of nodes) {
    if (e.offsetParent === null) continue;
    const t = (e.innerText || "").replace(/\\s+/g, " ").trim();
    if (!t || t.length > 60) continue;
    const m = t.match(re);
    if (!m) continue;
    // 只保留最内层（避免父子重复）
    let childHit = false;
    for (const c of e.children) {
      const ct = (c.innerText || "").replace(/\\s+/g, " ").trim();
      if (re.test(ct)) { childHit = true; break; }
    }
    if (childHit) continue;
    const r = e.getBoundingClientRect();
    out.push({
      name: m[1].trim(),
      count: parseInt(m[2], 10),
      x: Math.round(r.x + r.width / 2),
      y: Math.round(r.y + r.height / 2),
      visible: r.width > 0 && r.height > 0
    });
  }
  // 去重（同名同数只留一个）
  const seen = new Set();
  const uniq = [];
  for (const f of out) {
    const k = f.name + "|" + f.count;
    if (seen.has(k)) continue;
    seen.add(k);
    uniq.push(f);
  }
  return { url: location.href, n: uniq.length, items: uniq };
})()`);
} catch (e) { console.log("CDP_WARN folders " + String((e && e.message) || e)); }

if (MODE === "list") {
  emit({
    mode: "list",
    captured_at: new Date().toISOString(),
    page: who,
    folder_count: folders.n,
    folders: folders.items,
    note: "DOM 路线；坐标为页面当前可视区坐标，滚动后需重算"
  });
} else {
  // ── 进指定夹拿作品 ─────────────────────────────────────────
  // ★2026-11-10 根治「串夹」（探针 _probe_enter / _probe2_enter 实测）：
  //   FID-URL 直进夹页抓到的是别的夹/混合流（hostN=18、页面无夹名、首条非本夹），
  //   补 showSubTab 参数反而退回 8 个推荐位（hostN=0）——这正是把「明星同款」
  //   写进「网络运营技术」的元凶。可靠进夹只有一种：留在列夹页（本脚本开头已
  //   goto URL_FAV），按夹名找到卡片 → 坐标点击 → SPA 局部换成夹内作品列表
  //   （URL 不变；实测点击后 hostN=19、首条=7680176587497057088 抖店商品卡）。
  //   因此禁用一切 FID-URL 直进，统一走下面的点击分支；FID 仅供上层对账。
  const viaFid = false;
  const named = folders.items.find((f) => f.name === FOLDER);
  // ID 直进时不强求按名字命中（夹名可能含空格/emoji 与 DOM 不一致）；
  // 命中真名就用平台声明的夹数当滚动上限，没命中则靠「连续 3 屏无增长」收敛。
  // 夹名首尾空格/emoji 与 DOM 不一致时 named 可能为 null；点击用的是 FOLDER
  // 文本前缀，不依赖 target，故始终给一个可见 target（不报 folder_not_found）。
  const target = named || { name: FOLDER || "(collect)", count: 0, visible: true };
  if (!target) {
    emit({
      mode: "collect",
      error: "folder_not_found",
      want: FOLDER,
      available: folders.items.map((f) => f.name + "(" + f.count + ")")
    });
  } else if (!target.visible) {
    emit({ mode: "collect", error: "folder_not_visible", target });
  } else {
    // FID-URL 直进已按 2026-11-10 结论彻底停用（会串夹），此处不再导航。
    if (!viaFid) {
    // ★进夹方式（2026-10-26 第三轮修正，这次是根因）：
    //   探测到收藏夹列表的真实结构：
    //     UL[data-e2e="scroll-list"]  ← 可滚列表，190,362 尺寸 1421×1408
    //       └ LI  ← 每个夹一张卡
    //           └ DIV.OUwG8uvr  ← 卡片本体
    //   「宠物」卡 y=988~1128，而视口只有 924 高 —— **卡片在视口外**，
    //   所以坐标点击永远落空（点到了视口下方）。DOM click 也不生效。
    //   正解：把这个 scroll-list 滚到目标卡居中，**然后重新取坐标**再点。
    const pos = await page.evaluate(`(() => {
      const want = ${JSON.stringify(FOLDER)};
      const list = document.querySelector('ul[data-e2e="scroll-list"]');
      if (!list) return { ok: false, why: "no_scroll_list" };
      const lis = Array.from(list.querySelectorAll("li"));
      let li = null;
      for (const x of lis) {
        if ((x.innerText || "").trim().startsWith(want)) { li = x; break; }
      }
      if (!li) return { ok: false, why: "no_li", li_count: lis.length };
      // 滚到卡在列表可视区中央（先滚，再量）
      list.scrollTop = Math.max(
        0,
        li.offsetTop - list.clientHeight / 2 + li.offsetHeight / 2
      );
      const r = li.getBoundingClientRect();
      return {
        ok: true,
        x: Math.round(r.x + r.width / 2),
        y: Math.round(r.y + r.height / 2),
        w: Math.round(r.width), h: Math.round(r.height),
        scroll_top: Math.round(list.scrollTop),
        li_count: lis.length
      };
    })()`);

    if (!pos || !pos.ok) {
      emit({ mode: "collect", error: "folder_card_not_found",
             folder: FOLDER, detail: pos, target: target });
      throw new Error("folder_card_not_found");
    }

    await safeWait(400);   // 等滚动落定再点
    await page.mouse.click(pos.x, pos.y, { label: "打开 " + FOLDER });
    await safeWait(7000);
    const clickedAt = { pos: pos };

    // ── 进夹校验（2026-11-10 重写）─────────────────────────────────
    // 进夹是 SPA 局部换内容：URL 不变、外框 scrollH==clientH（滚动在内部 UL）。
    // 旧判据用 href/scrollH 必然误判「没进夹」→ 抛 click_did_not_enter，
    // 正是 11-04 弃用点击、改走 FID 直进（串夹）的原因。
    // 正确判据：页面出现「作品卡片 UL」（单个 UL 内 >=3 个 video/note 链接）
    // = 已进夹；列夹页只有 8 个推荐位、无此 UL（hostN=0）。
    async function inFolder() {
      return await page.evaluate(`(() => {
        const uls = Array.from(document.querySelectorAll('ul'));
        let hostN = 0;
        for (const u of uls) {
          const n = u.querySelectorAll('a[href*="/video/"],a[href*="/note/"]').length;
          if (n > hostN) hostN = n;
        }
        return { entered: hostN >= 3, hostN: hostN, href: location.href };
      })()`);
    }

    let st = await inFolder();
    if (!st.entered) {
      // 坐标点击没生效 —— 用 DOM 找同名元素再点一次
      const r = await page.evaluate(`(() => {
        const want = ${JSON.stringify(FOLDER)};
        const cands = Array.from(document.querySelectorAll('div,span,a,li,p'));
        for (const el of cands) {
          const t = (el.innerText || '').trim();
          if (!t) continue;
          if (t !== want && !t.startsWith(want + '\\n') && !t.startsWith(want + ' ')) continue;
          let node = el;
          for (let k = 0; k < 5 && node && node !== document.body; k++) {
            if (node.tagName === 'A' || node.getAttribute('role') === 'button' ||
                String(node.className || '').indexOf('folder') >= 0 ||
                String(node.className || '').indexOf('card') >= 0) break;
            node = node.parentElement;
          }
          const hit = node || el;
          hit.click();
          return { ok: true, tag: hit.tagName,
                   cls: String(hit.className || '').slice(0, 60) };
        }
        return { ok: false };
      })()`);
      await safeWait(6000);
      st = await inFolder();
      if (!st.entered) {
        // 还不行 —— 记下来，不再空转
        emit({
          mode: "collect",
          error: "click_did_not_enter",
          folder: FOLDER,
          dom_click: r,
          state: st,
          hint: "坐标点击与 DOM 点击都没进夹，需要重新定位入口元素"
        });
        // 继续往下没意义，直接结束
        throw new Error("click_did_not_enter");
      }
    }
    }   /* ← 闭合 if(!viaFid)：ID 直进分支不走坐标点击 */

    // ── 滚动加载：边滚边攒，不是滚完再抓（2026-10-26 修）─────────────
    // 原来只滚 6 次、最后统一抓 DOM —— 实测「宠物」29 条只拿到 8 条（28%）。
    // 原因是网格是虚拟滚动：滚过去的卡片会被回收，只抓最后一次 = 只拿到末屏。
    // 改成每一屏都把已渲染的 <a> 收集进来、按 id 去重累积。
    const seen = new Set();
    const acc = [];
    /* ★2026-11-09：WANT 不能再等于平台声明数。声明数含已删除/不可见条目，
       虚拟滚动永远抓不满 → 循环只能靠 MAXR 硬跑满 → 600s 被杀。
       现在 WANT 只作「抓够了就早收」的软目标，真正收尾靠 SOFT_MS / stall /
       MAX_ITEMS 三条，任一满足即带着已抓到的部分正常返回。 */
    const WANT = target.count > 0
      ? Math.min(target.count, MAX_ITEMS) : MAX_ITEMS;
    const t0 = Date.now();
    let stopped_by = "end";

    const grab = `(() => {
      // 只认「卡片数最多的那个 UL」—— 那才是夹内列表。
      // 实测「宠物」夹页（URL 直进）里有两组链接：
      //   UL.cPDrcaOY…  19 张 —— 真夹内作品
      //   另一组         8 张 —— 页面推荐位（内容完全无关）
      // class 是哈希值（cPDrcaOY 这类）会随版本变，不能硬编码；
      // 用「哪个容器卡片最多」当判据。
      const uls = Array.from(document.querySelectorAll('ul'));
      let host = null, bestN = 0;
      for (const u of uls) {
        const n = u.querySelectorAll('a[href*="/video/"], a[href*="/note/"]').length;
        if (n > bestN) { bestN = n; host = u; }
      }
      const scope = (bestN >= 3) ? host : document;
      const links = Array.from(scope.querySelectorAll('a[href*="/video/"], a[href*="/note/"]'))
        .map(a => {
          const m = (a.getAttribute('href') || '').match(/\\/(video|note)\\/(\\d+)/);
          if (!m) return null;
          return {
            id: m[2],
            kind: m[1],
            /* ★2026-11-09 主人：「同步的时候就要把商品首图下载下来，视频不需要马上下」。
               探针实测（ego AI 空间，ai 夹前 6 条 6/6 命中）：每个作品 <a> 内都有
               平台首图 <img src="https://p3-pc-sign.douyinpic.com/...~tplv-dy-cropcenter:323:430.jpeg">。
               只认 http(s) 真图，过滤 data: 占位 / 懒加载空串。 */
            cover: (function(){
              var im = a.querySelector('img');
              var s = im ? (im.getAttribute('src') || im.getAttribute('data-src') || '') : '';
              return /^https?:/.test(s) ? s : '';
            })(),
            title: (function(){
              var t = (a.innerText || '').replace(/\\s+/g, ' ').trim();
              /* ★2026-11-09：老写法 .slice(0,80) 会把 emoji 切成半个代理项，
                 JSON.stringify 输出 某个高代理项（示例省略），Python json.loads 还原成孤立代理字符，
                 写清单时 utf-8 编码抛 "surrogates not allowed"（18:01 那轮
                 「网络运营技术」整轮就是被它炸掉的）。按码点切再丢孤立代理项。 */
              return Array.from(t).slice(0, 80).filter(function(ch){
                var v = ch.codePointAt(0);
                return !(v >= 0xD800 && v <= 0xDFFF);
              }).join('');
            })(),
          };
        })
        .filter(Boolean);
      return {
        url: location.href,
        items: links,
        hostN: bestN,
        hostTag: host ? (host.tagName + '.' + String(host.className || '').slice(0, 40)) : '',
        ulCount: uls.length
      };
    })()`;

    let hostInfo = { hostN: 0, hostTag: "", ulCount: 0 };

    let stall = 0;
    let round = 0;
    /* 连续 CDP 发送失败计数：>=3 就带着已抓到的部分正常收尾，
       绝不让一次抖动把整个进程带走（22:02 那轮就是这么归零的）。 */
    let cdpFail = 0;
    for (let i = 0; i < MAXR; i++) {
      round = i + 1;
      const elapsed = Date.now() - t0;
      // ★软截止：到点就停，带着已抓到的最新 N 条正常返回，绝不硬滚到被杀。
      if (elapsed >= SOFT_MS) { stopped_by = "soft_timeout"; break; }
      // 真实滚动心跳（Python _run 流式读 stdout，转成面板「已滚动 Ns / N 条」）
      if (i % 3 === 0) {
        console.log("EGO_PROGRESS " + JSON.stringify({
          elapsed_ms: elapsed, round: round, got: acc.length, want: WANT
        }));
      }
      let b;
      try {
        b = await page.evaluate(grab);
        cdpFail = 0;
      } catch (e) {
        cdpFail++;
        console.log("CDP_WARN grab " + String((e && e.message) || e));
        // ★2026-11-09 22:39：CDP 抖动是间歇的。复现实测「grab 连续 3 次抛错、
        //   但循环外的轻量 evaluate 又成功、diag.aVideo=31」——页面活着，只是
        //   运气差。阈值 3 太紧，一次抖动就带着空 acc 收尾（got=0、整轮白跑）。
        //   改成：页面还活着就多等重试（靠 SOFT_MS 软截止兜底），只有轻量探测
        //   都失败（真死）才放弃。
        let alive = false;
        try { await page.evaluate("1"); alive = true; } catch (e2) {}
        if (!alive || cdpFail >= 8) { stopped_by = "cdp_error"; break; }
        await safeWait(2500);
        continue;
      }
      hostInfo = { hostN: b.hostN, hostTag: b.hostTag, ulCount: b.ulCount };
      let added = 0;
      for (const x of b.items) {
        if (seen.has(x.id)) {
          /* 虚拟滚动会回收再渲染同一张卡：首屏可能还是懒加载空 src，
             后面某一屏才挂上真图。按 id 回填封面，不新增重复条目。 */
          if (x.cover) {
            const old = acc.find(function(y){ return y.id === x.id; });
            if (old && !old.cover) old.cover = x.cover;
          }
          continue;
        }
        seen.add(x.id);
        acc.push(x);
        added++;
      }
      if (acc.length >= WANT) { stopped_by = "reached_want"; break; }

      // 抓不到新东西就多试两屏，连续 3 次没有增长就认定到底了
      if (added === 0) {
        stall++;
        if (stall >= 3) { stopped_by = "no_growth"; break; }
      } else {
        stall = 0;
      }

      // ── 滚动（2026-10-26 修）────────────────────────────────────
      // 实测：window.scrollBy 完全无效；页面外框 scrollH == clientH（不可滚）。
      // 真正的滚动发生在内部容器上，所以要①鼠标移到列表区再滚轮，
      // ②滚不动就直接改可滚容器的 scrollTop。
      let scrolled = false;
      try {
        await page.mouse.move(640, 500);
        await page.mouse.wheel(0, 1200);
        scrolled = true;
      } catch (e) {
        scrolled = false;
      }
      if (!scrolled) {
       try {
        const r = await page.evaluate(`(() => {
          // 优先滚「卡片最多的那个 UL」的可滚祖先
          const uls = Array.from(document.querySelectorAll('ul'));
          let host = null, bestN = 0;
          for (const u of uls) {
            const n = u.querySelectorAll('a[href*="/video/"], a[href*="/note/"]').length;
            if (n > bestN) { bestN = n; host = u; }
          }
          const cands = [];
          let n = host;
          for (let k = 0; k < 10 && n; k++) { cands.push(n); n = n.parentElement; }
          cands.push(document.scrollingElement, document.documentElement, document.body);
          for (const el of cands) {
            if (!el || typeof el.scrollTop !== 'number') continue;
            if (el.scrollHeight - el.clientHeight < 100) continue;
            const before = el.scrollTop;
            el.scrollTop = before + 1200;
            if (el.scrollTop !== before) {
              return { ok: true, cls: String(el.className || el.tagName).slice(0, 40) };
            }
          }
          return { ok: false };
        })()`);
        scrolled = r && r.ok;
       } catch (e) {
         console.log("CDP_WARN scroll " + String((e && e.message) || e));
       }
      }

      await safeWait(1200);
    }
    if (stopped_by === "end") stopped_by = "max_rounds";
    console.log("EGO_PROGRESS " + JSON.stringify({
      elapsed_ms: Date.now() - t0, round: round, got: acc.length,
      want: WANT, stopped_by: stopped_by
    }));

    const items = { url: page.url(), n: acc.length, items: acc };

    // ── 诊断（2026-10-26）：只拿到一屏时用来判断到底落在了什么页面 ──
    let diag = {};
    try {
    diag = await page.evaluate(`(() => {
      const cnt = (sel) => document.querySelectorAll(sel).length;
      return {
        href: location.href,
        title: document.title,
        bodyLen: (document.body.innerText || '').length,
        aVideo: cnt('a[href*="/video/"]'),
        aNote: cnt('a[href*="/note/"]'),
        img: cnt('img'),
        scrollH: (document.scrollingElement || document.body).scrollHeight,
        clientH: (document.scrollingElement || document.body).clientHeight,
        winH: window.innerHeight,
        winY: window.scrollY,
        hasMoreBtn: cnt('button'),
        btnTexts: Array.from(document.querySelectorAll('button'))
          .map(b => (b.innerText || '').replace(/\\s+/g, ' ').trim()).filter(Boolean).slice(0, 12)
      };
    })()`);
    } catch (e) { diag = { cdp_error: String((e && e.message) || e) }; }

    emit({
      mode: "collect",
      captured_at: new Date().toISOString(),
      folder: FOLDER,
      expect_count: target.count,
      got: items.n,
      coverage: target.count > 0 ? Math.round((items.n / target.count) * 100) + "%" : "-",
      page_url: items.url,
      diag: diag,
      host: hostInfo,
      stopped_by: stopped_by,
      elapsed_ms: Date.now() - t0,
      rounds: round,
      items: items.items
    });
  }
}
