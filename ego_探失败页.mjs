// 探一条"拿不到直链"的作品页，看它到底是什么
// 用法：ego-browser nodejs -e "await import('file:///G:/.../重建车间/ego_探失败页.mjs')"
// aid 从 globalThis.__AID 读，缺省用第一条失败的

const AID = globalThis.__AID || '7696695674527698191';
const URL = 'https://www.douyin.com/video/' + AID;

function out(o) {
  console.log('===PROBE===');
  console.log(JSON.stringify(o, null, 1));
}

// ★ taskSpace 的名字只许字母数字下划线中划线，中文会被拒
const task = await taskSpace('probe-fail');
let page;
try {
  // ★ task.page() 必须给 label（字母开头，只许字母数字 _ -）
  page = await task.newPage();
  await page.goto(URL, { waitUntil: 'domcontentloaded', timeout: 60000 });
  // 等 12 秒，让播放器尽量起来
  await new Promise(r => setTimeout(r, 12000));

  const info = await page.evaluate(`(async () => {
    const vs = Array.from(document.querySelectorAll('video'));
    const imgs = Array.from(document.querySelectorAll('img'))
      .filter(i => (i.naturalWidth || 0) >= 200);
    const txt = (document.body.innerText || '').slice(0, 600);
    const _base = {
      title: document.title,
      url: location.href,
      videoCount: vs.length,
      videos: vs.map(v => ({
        src: (v.src || '').slice(0, 120),
        currentSrc: (v.currentSrc || '').slice(0, 120),
        readyState: v.readyState,
        networkState: v.networkState,
        duration: v.duration,
        paused: v.paused,
        error: v.error ? (v.error.code + ':' + v.error.message) : null,
        poster: (v.poster || '').slice(0, 100)
      })),
      imgCount: imgs.length,
      imgSamples: imgs.slice(0, 4).map(i => (i.src || '').slice(0, 100)),

      // ★关键：MSE 播放时 video.src 是 blob:，真地址只能从 performance 里找
      perfTotal: performance.getEntriesByType('resource').length,
      perfVod: (() => {
        const r = performance.getEntriesByType('resource');
        const hit = r.filter(e => /douyinvod|\\/tos\\/cn\\/|mime_type=video|aweme\\/v1\\/play/i.test(e.name));
        const vids = hit.filter(e => /media-video/i.test(e.name));
        return {
          count: hit.length,
          videoCount: vids.length,
          // ★不截断：要看完整 URL 才能验证它能不能下
          fullVideoUrl: vids.length ? vids[vids.length - 1].name : '',
          videoBytes: vids.length ? vids[vids.length - 1].transferSize : 0,
          hasMp4InName: hit.some(e => /\\.mp4|mime_type=video_mp4/i.test(e.name))
        };
      })(),
      // video 的父链里有没有 MSE 痕迹
      mseHint: (() => {
        const v = document.querySelector('video');
        if (!v) return null;
        return {
          srcObject: v.srcObject ? String(v.srcObject) : null,
          webkitMediaSource: !!(window.MediaSource || window.WebKitMediaSource),
          buffered: (() => { try { return v.buffered.length; } catch (e) { return -1; } })()
        };
      })(),
      bodyHead: txt.replace(/\\s+/g, ' ').slice(0, 400),
      hasLoginWall: /登录后查看|打开抖音|扫码登录/.test(txt),
      hasGone: /作品不存在|已删除|无法查看/.test(txt)
    };

    // ★决定性验证：这条 MSE 分片 URL 到底能不能直接下？
    //   带页面自身的 cookie 发 Range 请求，看 status / content-type / 头部字节。
    //   若能下（200 或 206 + video/mp4 + ftyp 头）→ 直链就是它，
    //   修法 = 从 perf 里挑 media-video 那条，而不是只看 video.currentSrc。
    try {
      const u = _base.perfVod && _base.perfVod.fullVideoUrl;
      if (u) {
        const h = await fetch(u, { headers: { Range: 'bytes=0-1023' } });
        _base.fetchTest = {
          status: h.status,
          contentType: h.headers.get('content-type'),
          contentLength: h.headers.get('content-length'),
          contentRange: h.headers.get('content-range')
        };
        const b = await h.arrayBuffer();
        const u8 = new Uint8Array(b).slice(0, 16);
        _base.fetchTest.gotBytes = b.byteLength;
        _base.fetchTest.headHex = Array.from(u8)
          .map(x => x.toString(16).padStart(2, '0')).join('');
        _base.fetchTest.isFtyp = b.byteLength >= 8 &&
          String.fromCharCode(...new Uint8Array(b).slice(4, 8)) === 'ftyp';
      } else {
        _base.fetchTest = { error: 'perf 里没有 media-video 条目' };
      }
    } catch (e) {
      _base.fetchTest = { error: String(e).slice(0, 200) };
    }
    return _base;
  })()`);

  out(info);
} catch (e) {
  out({ error: String(e).slice(0, 300) });
} finally {
  try { if (page) await page.close(); } catch (e) {}
}


