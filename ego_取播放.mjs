// ego_取播放.mjs —— 用 ego 读抖音作品页的播放直链 / 图文图片（暴露给 ego_取播放.py 调用）
//
// 为什么需要（2026-10-26）：
//   pipeline() 的 Step 2 取详情走两条路，两条都断了：
//     ① API（fetch_single_aweme）→ 风控常态返回空
//     ② Playwright（douyin_pw_api）→ connect_over_cdp("http://127.0.0.1:9222")
//        而 9222 是 Trae CN IDE，不支持 Target.createTarget：
//            Protocol error (Target.createTarget): Not supported
//   唯一稳定通道是 ego TaskSpace（自开独立空间，不碰主人的标签页）。
//
// ★ 2026-10-26 第二轮加固（第一版单条失败后）：
//   第一版只有一条取法（video.currentSrc）+ 16 秒等待，实测：
//      7696151474631380278  OK  srcLen=583
//      7699085787450658091  FAIL "页面里没拿到 video.src"
//   失败三因未能区分：图文作品无 <video> / 懒加载未触发 / 作品不可播。
//   所以本版做三件事：
//     ① 等待 16s → 40s（40 次 × 1000ms），慢网/大会员视频也够
//     ② 取法从 1 条扩到 4 条（见 _probe），逐条降级
//     ③ **先判图文再判失败**：无 <video> 但抓到 ≥2 张真图 → kind="image"
//        （图文作品永远没有 <video>，把它当"失败"是判据错，不是能力差）
//
// 参数：globalThis.__EGO_ARGS = { aids: ["7696...", ...], waitMs: 1000, tries: 40 }
// 输出：stdout 里 RESULT_JSON_BEGIN{...}RESULT_JSON_END
//   { results: [ {aid, ok, kind, src, srcVia, dur, title, imgs, err?} ], took_ms }
//     kind   : "video"（有直链）/ "image"（图文）/ ""（未判定）
//     srcVia : video / source / sources[i] / perf / state
//
// 设计约束（踩过才写的）：
//   · ego 的 page.evaluate **只收字符串** —— 所以用 _probe.toString() 拼，不写裸 JS 串。
//   · _probe 被 toString 后是独立作用域，**不许引用外部变量**。

const A = globalThis.__EGO_ARGS || {};
const aids = Array.isArray(A.aids) ? A.aids.map(String) : [];
const waitMs = Number(A.waitMs || 1000);
const tries = Number(A.tries || 40);
const t0 = Date.now();

// ── 页面内探针（四路降级 + 图文判定）──────────────────────────────────
// 注意：此函数会被 toString() 送进浏览器执行，所以
//   ① 不能引用外部变量  ② 只用 ES5 语法比较稳
function _probe() {
  // ★★2026-10-26 第四轮（自证计数 dbg 抓出来的）：
  //   performance 资源缓冲默认只留 250 条，实测 res=250 就是打满了；
  //   抖音一条视频页会加载几十个脚本/图片，media-video 条目会被挤掉
  //   ⇒ 探针报「等待 Ns 仍未拿到直链（hasVideo=1 img=0）」，时好时坏。
  //   调大上限是幂等的，反复调用无副作用。
  try {
    performance.setResourceTimingBufferSize(5000);
  } catch (e) {}
  var out = {
    src: "",
    via: "",
    dur: 0,
    kind: "",
    imgs: [],
    title: document.title || "",
    hasVideo: false,
    imgCount: 0,
  };

  // ★2026-11-04 修：原来是 querySelector("video") 只取第一个。
  //   实测同页有 2–3 个 <video>，第一个常年是空壳（currentSrc="")，播放器真正挂地址的
  //   是另一个。改为遍历全部，优先取已有 http 地址的那个；都没有再退回第一个。
  var _vs = Array.prototype.slice.call(document.querySelectorAll("video"));
  var v = null;
  for (var _k = 0; _k < _vs.length; _k++) {
    var _c0 = _vs[_k].currentSrc || _vs[_k].src || "";
    if (_c0 && _c0.indexOf("http") === 0) { v = _vs[_k]; break; }
  }
  if (!v && _vs.length) v = _vs[0];
  if (v) {
    out.hasVideo = true;
    try {
      out.dur = v.duration || 0;
    } catch (e) {
      out.dur = 0;
    }

    // ★★2026-11-03 修「hasVideo=1 却永远拿不到直链」：
    //   实测 7572045324476755377 / 7573292413772810406 —— 详情接口返回
    //   len=23749「无直链」（风控真的不给），只能靠播放器的资源计时拿 media-video。
    //   而抖音播放器**不点不播**：页面有 <video>、进度条在，但从不请求视频流，
    //   于是 performance 里一条 media-video 都没有 → 探针永远等空。
    //   处置：静音 + 主动 play()（静音才不被浏览器自动播放策略拦），
    //   一旦真开始缓冲，media-video 条目就出现，下面的资源计时兜底才生效。
    //   失败一律吞掉：这一步只是"催一下"，绝不能因此让探针抛异常。
    try {
      // ★2026-11-04：对所有 video 都催一下（不再只催第一个空壳）
      for (var _p2 = 0; _p2 < _vs.length; _p2++) {
        try {
          _vs[_p2].muted = true;
          if (_vs[_p2].paused) {
            var _pp = _vs[_p2].play();
            if (_pp && _pp.catch) _pp.catch(function () {});
          }
        } catch (e2) {}
      }
      v.muted = true;
      if (v.paused) {
        var _p = v.play();
        if (_p && _p.catch) _p.catch(function () {});
      }
    } catch (e) {}

    // ① currentSrc / src
    var cs = v.currentSrc || v.src || "";
    if (cs && cs.indexOf("http") === 0) {
      out.src = cs;
      out.via = "video";
    }

    // ② <source> 单条
    if (!out.src) {
      var s = v.querySelector("source");
      var su = s ? (s.src || s.getAttribute("src") || "") : "";
      if (su && su.indexOf("http") === 0) {
        out.src = su;
        out.via = "source";
      }
    }

    // ③ <source> 多条
    if (!out.src) {
      var ss = v.querySelectorAll("source");
      for (var i = 0; i < ss.length; i++) {
        var u = ss[i].src || ss[i].getAttribute("src") || "";
        if (u && u.indexOf("http") === 0) {
          out.src = u;
          out.via = "sources[" + i + "]";
          break;
        }
      }
    }
  }

  // ④ performance 资源条目
  // ★2026-10-26 关键修复（探失败页实测得出）：
  //   抖音用 MSE 播放，video.src 是 blob:，真地址只在 performance 里。
  //   而且必须【挑 media-video】，因为资源里同时有：
  //       media-video-hvc1     ← 视频轨（要这个）
  //       media-audio-und-mp4a ← 音轨（不要）
  //   拿"最后一条匹配"可能拿到音轨，这是之前失败的原因之一。
  //   实测 7696695674527698191 那条 media-video URL：
  //       Range 请求 → 206 + video/mp4 + content-range bytes 0-1023/13776669
  //       + 头部 ftyp isom ⇒ 这是【完整 mp4 直链 13.1 MB】，不是分片。
  //   ⚠️ performance 缓冲区上限 250 条，页面 JS/图片会挤掉媒体条目，
  //      所以越早拿到越好（本函数在轮询里被反复调用）。
  //
  // ★★2026-10-26 第二轮修复 —— 「网络运营技术」整夹下成全音频的真凶就在下面：
  //   实测 7612978870253585843（抖音页 576x1024 有画面，本地却只有 audio）：
  //     [0] media-video  mime=video_mp4 br=200  content-length 13,786,683  ← 视频轨
  //     [2] media-audio  mime=video_mp4 br=63   content-length  4,340,586  ← 音轨
  //     本地文件 4.14MB = 4,340,586 字节，★一分不差对上音轨。
  //   ⚠️ 三个陷阱，缺一个就会继续下音频：
  //     ① mime_type=video_mp4 ★音频轨也标这个 —— 不能拿它当判据
  //     ② tos-cn-vd-XXXX ★两条都是这个前缀 —— 也不能当判据
  //     ③ 音频轨往往比视频轨先加载 → 旧代码 any 一命中就返回 ⇒ 恒拿音轨
  //   ⇒ 判据只有一个：URL 里有没有 media-video / media-audio。
  //     音频轨单独存到 audSrc，不污染 src；等满时间仍只有音频才降级接受。
  if (!out.src) {
    try {
      var res = performance.getEntriesByType("resource");
      var vidAvc = ""; // media-video + avc1 ← 首选（H.264，任何播放器都认）
      var vidHvc = ""; // media-video + hvc1 ← 次选（H.265，部分播放器不认）
      var vidAny = ""; // media-video 但看不出编码
      var aud = ""; // media-audio ← 只有它时绝不填 src
      var any = ""; // 其他（老页面可能没有 media- 前缀）
      // ★ 自证用：探针到底看见了多少条资源 / 多少条视频轨。
      //   没有它就只能靠猜（实测吃过大亏：明明 media-video 在第 3 秒就在
      //   performance 里，探针却报「没拿到直链」，无从判断是漏规则还是没跑）。
      var dbg = { res: res.length, cand: 0, vid: 0, aud: 0 };
      for (var j = 0; j < res.length; j++) {
        var n = res[j].name || "";
        if (n.indexOf("http") !== 0) continue;
        if (!/douyinvod|aweme\/v1\/play|\/tos\/cn\/|mime_type=video/i.test(n)) continue;
        if (/\.jpg|\.jpeg|\.webp|\.png|\.heic/i.test(n)) continue;
        dbg.cand++;
        if (/media-audio/i.test(n)) {
          aud = n; // ★音轨：只记下来，绝不进 src
          dbg.aud++;
          continue;
        }
        any = n;
        if (/media-video/i.test(n)) {
          dbg.vid++;
          // ★ 2026-10-26 第三轮：同一条视频抖音常同时给 avc1 与 hvc1 两条轨。
          //   hvc1 = H.265，Windows 自带播放器与部分老播放器打不开（会表现为
          //   "文件能点开但黑屏"），所以有 avc1 时优先 avc1。
          if (/hvc1|hevc/i.test(n)) {
            if (!vidHvc) vidHvc = n;
          } else if (/avc1|h264/i.test(n)) {
            if (!vidAvc) vidAvc = n;
          } else if (!vidAny) {
            vidAny = n;
          }
          if (!vidAny) vidAny = n;
        }
      }
      if (vidAvc) {
        out.src = vidAvc;
        out.via = "perf-video-avc";
      } else if (vidHvc) {
        out.src = vidHvc;
        out.via = "perf-video-hvc";
      } else if (vidAny) {
        out.src = vidAny;
        out.via = "perf-video";
      } else if (any) {
        out.src = any;
        out.via = "perf-any";
      } else if (aud) {
        out.audSrc = aud; // ★只交候选，不当作成功
        out.via = "perf-audio-only";
      }
      out.dbg = dbg;
    } catch (e) {
      out.dbg = { err: String(e) };
    }
  }

  // ⑤ __INITIAL_STATE__ / _SSR_DATA 深搜
  if (!out.src) {
    try {
      var roots = [window.__INITIAL_STATE__];
      if (window._SSR_DATA && window._SSR_DATA.data) roots.push(window._SSR_DATA.data);
      var hits = [];
      var walk = function (o, d) {
        if (!o || d > 9 || hits.length >= 3) return;
        if (typeof o === "string") {
          if (
            o.indexOf("http") === 0 &&
            /douyinvod|\/tos\/cn\/|\.mp4/i.test(o) &&
            !/\.jpg|\.jpeg|\.webp|\.png/i.test(o) &&
            hits.indexOf(o) < 0
          ) {
            hits.push(o);
          }
          return;
        }
        if (typeof o !== "object") return;
        for (var k in o) {
          try {
            walk(o[k], d + 1);
          } catch (e) {}
        }
      };
      for (var r = 0; r < roots.length; r++) {
        try {
          walk(roots[r], 0);
        } catch (e) {}
      }
      if (hits.length) {
        out.src = hits[0];
        out.via = "state";
      }
    } catch (e) {}
  }

  // ⑥ 图文判定（★两条硬约束，2026-10-26 实测踩出来的）
  //    a) **必须 hasVideo === false** —— 抖音视频页里也有一堆 <img>
  //       （推荐栏缩略图、评论头像），只看"有几张图"会把视频全判成图文。
  //       第一版就是这么错的：7696151474631380278 明明有 <video>（上轮拿到
  //       583 字节直链），却因为页面里有 7 张 media 图被判成 image。
  //    b) 必须**等到 src 彻底拿不到**才判 —— 不能因为"先看到图"就收工。
  if (!out.src && !out.hasVideo) {
    try {
      var seen = {};
      var arr = [];
      var all = document.querySelectorAll("img");
      for (var m = 0; m < all.length; m++) {
        var iu = all[m].currentSrc || all[m].src || "";
        if (!iu || iu.indexOf("http") !== 0) continue;
        if (/avatar|emoji|sprite|\/img\/icon|\.gif(\?|$)/i.test(iu)) continue;
        if (seen[iu]) continue;
        seen[iu] = 1;
        arr.push(iu);
      }
      out.imgCount = arr.length;
      out.imgs = arr.slice(0, 20);
      if (arr.length >= 2) out.kind = "image";
    } catch (e) {}
  }

  if (out.src) out.kind = "video";
  return out;
}

const PROBE = "(" + _probe.toString() + ")()";

// ── 页面内详情接口探针（★★2026-10-28 第五轮）─────────────────────────────
// 为什么必须加这一步（实测证据，不是推测）：
//   7669086409391760497 在 ego 里：currentSrc = ies-music-hj/*.mp3，
//   canPlayType('video/mp4; codecs="hvc1"') 返回空 ⇒ **ego 的 Chromium 不支持 H.265**。
//   抖音这条作品只发 hvc1 视频轨，浏览器解不了就只剩音频可播，
//   于是"选轨逻辑"再正确也只能拿到 mp3（这正是 2652 条差点全下成音频的原因）。
//   出路：直链由接口给，不经过浏览器解码。
//   实测 3 条不同作品：2 条 200（110405 / 62573 字节），1 条 403
//   "Blocked by ArgusSecurityPlugin Uifid Not Found"（短时间内重复请求同一作品会被限流）。
//   ⇒ 每条只请求一次；失败就让调用方回落播放器探测。
// 字段名未在文档里公开，所以做四路兜底 + 正则兜底，禁止硬编码单一字段。
// ★★2026-10-28 总闸：**任何音频地址都不许当直链**。
//   实测两处泄漏会产出 .mp3 并记成"已下载"（= 把失败伪装成成功）：
//     ① _probe 的兜底 `out.src = any`（任意资源，含音频）
//     ② 详情接口某些作品的 play_addr 本身就是音频
//   判据用特征串，不靠字段名：media-audio / ies-music / sf-music / .mp3。
function _isAudioUrl(u) {
  return /media-audio|ies-music|sf-music|music-hj|\.mp3(\?|$)/i.test(String(u || ""));
}

function _detail(x) {
  return fetch(
    "/aweme/v1/web/aweme/detail/?device_platform=webapp&aid=6383&channel=channel_pc_web&aweme_id=" + x,
    { credentials: "include", headers: { referer: "https://www.douyin.com/video/" + x } }
  )
    .then(function (r) { return r.text(); })
    .then(function (t) {
      var out = { ok: false, src: "", via: "", title: "", dur: 0, imgs: [], len: t.length };
      if (t.charAt(0) !== "{") { out.err = t.slice(0, 90); return out; }
      var j = null;
      try { j = JSON.parse(t); } catch (e) { out.err = "json"; return out; }
      var d = (j && j.aweme_detail) || {};
      out.title = (d.desc || "").slice(0, 200);
      var v = d.video || {};
      out.dur = (v.duration || 0) / 1000;
      var cand = [
        ["play_addr_h264", v.play_addr_h264],
        ["play_addr", v.play_addr],
        ["play_addr_265", v.play_addr_265],
        ["download_addr", v.download_addr],
      ];
      for (var i = 0; i < cand.length; i++) {
        var a = cand[i][1];
        if (a && a.url_list && a.url_list.length) {
          out.src = a.url_list[0];
          out.via = "api:" + cand[i][0];
          break;
        }
      }
      if (!out.src && v.bit_rate && v.bit_rate.length) {
        for (var k = 0; k < v.bit_rate.length; k++) {
          var pa = v.bit_rate[k] && v.bit_rate[k].play_addr;
          if (pa && pa.url_list && pa.url_list.length) {
            out.src = pa.url_list[0];
            out.via = "api:bit_rate[" + k + "]";
            break;
          }
        }
      }
      if (!out.src) {
        var m = t.match(/https:\/\/[^"\\]*?tos-cn[^"\\]*/g) || [];
        for (var q = 0; q < m.length; q++) {
          if (/media-video|video\/tos|\.mp4|vc\/tos|v\d+-web/i.test(m[q])) {
            out.src = m[q];
            out.via = "api:regex";
            break;
          }
        }
        if (!out.src && m.length) { out.src = m[0]; out.via = "api:regex-any"; }
      }
      if (d.images && d.images.length) {
        for (var z = 0; z < d.images.length; z++) {
          var il = d.images[z].url_list || [];
          if (il[0]) out.imgs.push(il[0]);
        }
      }
      out.ok = !!out.src;
      return out;
    })
    .catch(function (e) { return { ok: false, err: String(e).slice(0, 120) }; });
}

const results = [];
if (aids.length === 0) {
  console.log(
    "RESULT_JSON_BEGIN" +
      JSON.stringify({ results: [], err: "aids 为空" }) +
      "RESULT_JSON_END"
  );
} else {
  const task = await taskSpace("douyin play urls");
  const page = task.page("p1");

  for (const aid of aids) {
    const r = {
      aid: aid,
      ok: false,
      kind: "",
      src: "",
      srcVia: "",
      dur: 0,
      title: "",
      imgs: [],
      waited_ms: 0,
    };
    const tAid = Date.now();
    try {
      await page.goto("https://www.douyin.com/video/" + aid, {
        waitUntil: "domcontentloaded",
        timeout: 45000,
      });

      // ★★2026-10-28：接口优先。原因见 _detail 上的注释（H.265 在 ego 里解不了）。
      //   拿到直链就收工，绝不再等播放器；拿不到才走下面的资源计时探测。
      let dj = null;
      try {
        dj = await page.evaluate(
          "(" + _detail.toString() + ")(" + JSON.stringify(aid) + ")"
        );
      } catch (e) {
        dj = null;
      }
      if (dj && dj.src && !_isAudioUrl(dj.src)) {
        r.src = dj.src;
        r.srcVia = dj.via || "api-detail";
        r.kind = "video";
        r.ok = true;
        r.title = (dj.title || "").slice(0, 200);
        r.dur = dj.dur || 0;
        r.imgs = dj.imgs || [];
        r.apiLen = dj.len || 0;
        r.waited_ms = Date.now() - tAid;
        results.push(r);
        continue;
      }
      r.apiErr = (dj && (dj.err || (dj.len ? "len=" + dj.len + " 无直链" : ""))) || "";

      // 一落地就把资源计时缓冲调大，避免 media-video 条目在被轮询到之前就被挤掉
      try {
        await page.evaluate("performance.setResourceTimingBufferSize(5000)");
      } catch (e) {}

      let p = null;
      // ★★2026-11-03 修「等待 5 秒就判失败」：整段等待搬进页面里。
      //   根因（实测）：ego 的 nodejs 环境里 `await new Promise(r=>setTimeout(r,waitMs))`
      //   **不稳定/几乎不等待** —— 传 tries=20 却只等了 5.9s 就退出循环，
      //   等于每轮 1 秒的等待根本没发生。而页面里的 setTimeout 是真的
      //   （实测页面内 await 300ms 得到 waited=397ms）。
      //   处置：一次 evaluate 带着 deadline 在页面内轮询，找到 src 立刻返回，
      //   等满 deadline 才罢休；网络往返也从 N 次降到 1 次。
      //   硬地板 15 秒：调用方（抖音挂机下载.py）实际传 waitMs=1000 / tries=1，
      //   pollMs 只有 3 秒，而详情页 302→/note/ 后播放器挂地址实测要 4~6 秒，
      //   于是每条都在拿到地址前就早退 → 全批判失败。与 py 侧 _cdp_raw 的地板同口径。
      const pollMs = Math.max(15000, Number(tries) * Number(waitMs));
      const POLL =
        "(async function(ms){var t0=Date.now();var last=null;" +
        "while(true){try{last=(" + _probe.toString() + ")();}catch(e){last=null;}" +
        "if(last&&last.src)return last;" +
        "if(Date.now()-t0>ms)return last;" +
        "await new Promise(function(r){setTimeout(r,400)});}})(" + pollMs + ")";
      try {
        p = await page.evaluate(POLL);
      } catch (e) {
        p = null;
        r.pollErr = String(e).slice(0, 300);
      }
      if (!p) {
        try {
          p = await page.evaluate(PROBE);
        } catch (e) {
          p = null;
        }
        // 页面在等待期间跳走（实测 pollErr = "Inspected target navigated or closed"）
        // ⇒ 单次探针兜底再补几轮，别让一次跳转把这条直接判死。
        for (let i = 0; i < 5 && !(p && p.src); i++) {
          try {
            p = await page.evaluate(PROBE);
          } catch (e) {
            p = null;
          }
          if (p && p.src) break;
          await new Promise((res) => setTimeout(res, waitMs));
        }
      }

      r.waited_ms = Date.now() - tAid;

      // ★★2026-10-26 兜底：等满 tries 次仍没拿到视频轨，但页面上确实有音频轨
      //   ⇒ 这是真·纯音频作品（抖音图文/播客类），接受它并诚实标注。
      //   ⚠️ 这个分支只在"确实没有视频轨"时走；有视频轨时上面的 break 已经收工。
      // ★★2026-10-28 第五轮修正：**删除音频降级**。
      //   原逻辑（10-26 加的）在"拿不到视频轨但有音轨"时把 audSrc 当 src 交差，
      //   实测后果：批量跑起来会静默产出大量 .mp3（2652 条差点全变成音频垃圾），
      //   而台账里它们还被标成"已下载"，等于把失败伪装成成功（违反铁律 18）。
      //   现在的处置：**宁可判失败**——失败会在下一轮重试，
      //   而"下了个 mp3 还记成功"是不可恢复的污染。
      //   音频轨只作为诊断信息留在 audSrc 里，绝不填进 src。
      if (p && !p.src && p.audSrc) {
        r.audSrc = String(p.audSrc).slice(0, 200);
      }

      if (p) {
        r.title = (p.title || "").slice(0, 200);
        r.dur = p.dur || 0;
        r.dbg = p.dbg || null; // ★探针自证：res/cand/vid/aud 计数
        // ★音频一律作废（见 _isAudioUrl）：宁可判失败等下一轮重试，
        //   也不许把 mp3 当视频落盘、还记成"已下载"。
        if (p.src && _isAudioUrl(p.src)) {
          r.audioBlocked = String(p.src).slice(0, 140);
          p.src = "";
        }
        if (p.src) {
          r.src = p.src;
          r.srcVia = p.via || "";
          r.kind = "video";
          r.ok = true;
          r.audioOnly = !!p.audioOnly; // ★true = 这条作品本身只有音轨
        } else if (p.kind === "image") {
          r.kind = "image";
          r.imgs = p.imgs || [];
          // 图文不算失败 —— 它本来就没有 <video>
          r.ok = true;
        } else {
          // ★2026-11-04 补：图文作品（302 → /note/）不会给播放地址，图片要 4~6 秒
          //   才从 96px 缩略渲染成 1082px 大图（实测）。原来这里只读一次就判失败，
          //   于是「图文全判失败 → 连撞 5 条熔断」。现在按同一个 deadline 再等一轮图。
          const IMGPOLL =
            "(async function(ms){var t0=Date.now();var out=[];while(true){" +
            "try{out=[].slice.call(document.querySelectorAll('img')).map(function(i){" +
            "return i.currentSrc||i.src||'';}).filter(function(u){" +
            "return u&&u.indexOf('douyinpic')>=0&&!/avatar|100x100|twemoji|logo/.test(u);" +
            "}).filter(function(u,k,a){return a.indexOf(u)===k;});}catch(e){out=[];}" +
            "if(out&&out.length)return out;if(Date.now()-t0>ms)return out;" +
            "await new Promise(function(r){setTimeout(r,400)});}})(" + pollMs + ")";
          let imgs = [];
          try {
            imgs = (await page.evaluate(IMGPOLL)) || [];
          } catch (e) {
            imgs = [];
          }
          if (imgs && imgs.length) {
            r.kind = "image";
            r.imgs = imgs;
            r.imgCount = imgs.length;
            r.ok = true;                       // 图文不算失败 —— 它本来就没有 <video>
            r.waited_ms = Date.now() - tAid;
          } else {
            r.err =
              "等待 " +
              Math.round(r.waited_ms / 100) / 10 +
              "s 仍未拿到直链（hasVideo=" +
              (p.hasVideo ? 1 : 0) +
              " img=" +
              (p.imgCount || 0) +
              "）";
          }
        }
      } else {
        r.err = "页面探针连续失败（evaluate 抛异常）";
      }
    } catch (e) {
      r.waited_ms = Date.now() - tAid;
      r.err = String(e).slice(0, 220);
    }
    results.push(r);
  }
  console.log(
    "RESULT_JSON_BEGIN" +
      JSON.stringify({ results: results, took_ms: Date.now() - t0 }) +
      "RESULT_JSON_END"
  );
}
