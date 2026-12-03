// _验_缩略图.mjs —— 列表里图文卡片的缩略图是不是真图（而不是同一个图标）
const URL = "http://127.0.0.1:9123/douyin";

function _stats() {
  var out = { cards: 0, decoded: 0, tiny: 0, sizes: {}, sample: [] };
  var cs = document.querySelectorAll('[data-type="image"]');
  out.cards = cs.length;
  for (var i = 0; i < cs.length; i++) {
    var im = cs[i].querySelector("img");
    if (!im || !(im.naturalWidth > 0)) continue;
    out.decoded++;
    var k = im.naturalWidth + "x" + im.naturalHeight;
    out.sizes[k] = (out.sizes[k] || 0) + 1;
    if (im.naturalWidth <= 120 && im.naturalHeight <= 120) out.tiny++;
    if (out.sample.length < 4) {
      out.sample.push((cs[i].getAttribute("data-id") || "").slice(-6) + " " + k +
        " " + (im.currentSrc || "").slice(-24));
    }
  }
  return out;
}

const task = await taskSpace("douyin thumbs");
const page = task.page("p1");
await page.goto(URL, { waitUntil: "domcontentloaded", timeout: 60000 });
await new Promise((r) => setTimeout(r, 9000));
const s = await page.evaluate("(" + _stats.toString() + ")()");
console.log("RESULT_JSON_BEGIN" + JSON.stringify(s) + "RESULT_JSON_END");
