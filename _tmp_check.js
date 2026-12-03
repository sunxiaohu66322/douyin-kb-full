
    /* 收藏夹视频清单 · 全量索引 —— 自带脚本，独立于上面任何一段 */
    /* 2026-10-19 任务书第三节：主工作区默认只显「待处理」——
       已经下载 + 有字幕 + 已进知识库的不再占版面（隐藏≠删除，切「全部」随时能查）。 */
    var FL = {items: [], counts: {}, folders: [], folder: 'ai', filter: 'todo', q: '',
              rows: [], sel: {}};
    var FL_K = {dl: '下载', srt: '字幕', kb: '知识库', vd: '理解'};
    var FL_SEG = [['mp4', '下载'], ['srt', '字幕'], ['kb', '知识库'], ['vd', '理解']];
    /* 阶段状态标签：做了=绿（on）、有视频没做完=黄（half）、没做=灰 */
    function flTags(h) {
      return '<div class="fltags">' + FL_SEG.map(function (s) {
        var on = !!h[s[0]];
        var half = !on && (s[0] !== 'mp4') && h.mp4;
        return '<span class="fltag ' + (on ? 'on' : (half ? 'half' : ''))
          + '" title="' + s[1] + (on ? '：已完成' : (half ? '：视频在、这一步还没做' : '：还没做'))
          + '">' + s[1] + '</span>';
      }).join('') + '</div>';
    }
    /* 四个开关：勾了 = 这一条进「按勾选下载」的队列 */
    function flSw(vid, k, on) {
      return '<label class="' + (on ? 'on' : '') + '" title="勾上「' + FL_K[k] + '」= 这条要'
        + FL_K[k] + '"><input type="checkbox" ' + (on ? 'checked' : '')
        + ' onchange="flSet(\'' + vid + '\',\'' + k + '\',this.checked)" />'
        + FL_K[k] + '</label>';
    }
    /* 全选/全不选：只对当前渲染出来的这些行生效 */
    function flAll(on) {
      var ids = FL.rows.map(function (x) { return x.video_id; });
      FL.rows.forEach(function (x) { FL.sel[x.video_id] = !!on; });
      flRender();
      if (ids.length) flBulkIds(ids, 'dl', on);
    }
    function flToggle(vid, on) { FL.sel[vid] = !!on; flRender(); }
    function flClearSel() { FL.sel = {}; flRender(); }

    /* ── 2026-10-18 新批量选择器 ──────────────────────────────
       所有选择函数只改 FL.sel（行的勾选状态 + 高亮），批量操作只吃 FL.sel。
       「选择」和「处理开关」（flSet 的 dl/srt/kb/vd）是两回事：
         · 选择（FL.sel）= 这次批量操作的对象 —— 一目了然
         · 处理开关（pick）= 这条视频「要不要跑哪个阶段」的持久设置    */
    function _selOf(list) {
      list.forEach(function (x) { FL.sel[x.video_id] = true; });
      flRender();
    }
    function flSelPage() {
      var n = FL.rows.length;
      _selOf(FL.rows);
      toast('已选本页 ' + n + ' 条');
    }
    function flSelFiltered() {
      var rows = _flFiltered();
      _selOf(rows);
      toast('已选筛选结果全部 ' + rows.length + ' 条'
        + (rows.length > 500 ? '（渲染仍只显前 500 行，操作不受影响）' : ''));
    }
    function flSelTopN() {
      var n = parseInt($('fl-n4').value || '0', 10);
      if (!(n > 0)) { toast('前几条要填正数'); return; }
      var rows = _flFiltered();
      var take = Math.min(n, rows.length);
      _selOf(rows.slice(0, take));
      toast('已选前 ' + take + ' 条' + (take < n ? '（筛出来的不够 ' + n + ' 条，按实际 ' + take + ' 条选）' : ''));
    }
    function flSelCond(kind) {
      var rows = _flFiltered().filter(function (x) {
        var h = x.has || {};
        if (kind === 'nodl')   return !h.mp4;
        if (kind === 'nosrt')  return h.mp4 && !h.srt;
        if (kind === 'novd')   return h.mp4 && !h.vd;
        if (kind === 'failed') return (x.st || {}) && [x.st.dl, x.st.srt, x.st.vd, x.st.kb].indexOf(3) >= 0;
        return false;
      });
      if (!rows.length) { toast('没有符合「' + kind + '」的条目'); return; }
      _selOf(rows);
      toast('已按「' + kind + '」选 ' + rows.length + ' 条');
    }
    /* 筛选后的完整行集（与 flRender 用同一套条件 —— 不会选错对象） */
    function _flFiltered() {
      var f = FL.filter;
      return FL.items.filter(function (x) {
        var st = x.st || {}, h = x.has || {};
        if (f === 'nodl')   return !h.mp4;
        if (f === 'picked') return x.pick.dl && !h.mp4;
        if (f === 'nosrt')  return h.mp4 && !h.srt;
        if (f === 'nokb')   return h.mp4 && !h.kb;
        if (f === 'novd')   return h.mp4 && !h.vd;
        /* 2026-10-19 补三条：默认筛选改成「待处理」之后，缺 todo 会让
           「选择全部筛选结果」把全量都选上（列表 500 行、实际选中 2896 条）。 */
        if (f === 'failed') return [st.dl, st.srt, st.vd, st.kb].indexOf(3) >= 0;
        if (f === 'doing')  return [st.dl, st.srt, st.vd, st.kb].indexOf(1) >= 0;
        /* 2026-10-23 主人定调：采集完成 = 视频在 + 有可用字幕。
           知识入库已交给 Wiki（字幕落地时自动写笔记），不再参与完成判定 —— 否则
           「下载转写都好了、只是没再灌一次库」会被永远显示成未完成。 */
        if (f === 'todo')   return !(h.mp4 && h.srt)
          && [st.dl, st.srt, st.vd, st.kb].indexOf(3) < 0
          && [st.dl, st.srt, st.vd, st.kb].indexOf(1) < 0;
        if (f === 'full')   return h.mp4 && h.srt;
        return true;
      });
    }
    /* 批量操作：逐条判阶段条件，跳过的给数量 + 原因（不许悄悄做错对象） */
    async function flBulkDo(kind) {
      var ids = Object.keys(FL.sel).filter(function (k) { return FL.sel[k]; });
      if (!ids.length) { toast('还没选任何条目'); return; }
      var idset = {}; ids.forEach(function (i) { idset[i] = 1; });
      var rows = _flFiltered().filter(function (x) { return idset[x.video_id]; });
      var act = 0, skip = 0, why = '';
      if (kind === 'download') {
        rows.forEach(function (x) { if (x.has.mp4) { skip++; why = '已下载过'; } else act++; });
        if (act) await flBulkIds(rows.filter(function (x) { return !x.has.mp4; }).map(function (x) { return x.video_id; }), 'dl', 1);
        if (act) flRunIds(rows.filter(function (x) { return !x.has.mp4; }).map(function (x) { return x.video_id; }));
      } else if (kind === 'srt') {
        rows.forEach(function (x) { if (!x.has.mp4) { skip++; why = '视频还没下载'; } else if (x.has.srt) { skip++; why = '字幕已有'; } else act++; });
        if (act) {
          var spaths = rows.filter(function (x) { return x.has.mp4 && !x.has.srt; }).map(function (x) { return x.video_path; }).filter(Boolean);
          await flBulkIds(rows.filter(function (x) { return x.has.mp4 && !x.has.srt; }).map(function (x) { return x.video_id; }), 'srt', 1);
          /* 只补选中这几条（2026-10-19）：以前不传参数，后端扫整个产物目录 —— 勾 4 条跑 400 条 */
          var dsrt = await post('/api/douyin/stt_retry', {paths: spaths});
          $('fl-bulkmsg').textContent = dsrt.ok ? ('补字幕已开跑 ' + spaths.length + ' 条（其余 ' + skip + ' 条跳过）')
                                               : ('补字幕没开跑：' + (dsrt.error || ''));
          return;
        }
      } else if (kind === 'kb' || kind === 'kbpush') {
        rows.forEach(function (x) { if (!x.has.mp4) { skip++; why = '视频还没下载'; } else if (!x.has.srt) { skip++; why = '没字幕没法入知识库'; } else if (x.has.kb) { skip++; why = '已在知识库'; } else act++; });
        if (act) {
          /* 只灌选中这几条（2026-10-19）：以前不传参数，后端扫整个目录 */
          var ksp = rows.filter(function (x) { return x.has.mp4 && x.has.srt && !x.has.kb; }).map(function (x) { return x.srt; }).filter(Boolean);
          var d2 = await post('/api/douyin/kb/build', {paths: ksp});
          $('fl-bulkmsg').textContent = d2.ok ? ('灌库完成：新增 ' + (d2.indexed || 0) + ' / 跳过 ' + (d2.skipped || 0) + '（选中 ' + ksp.length + ' 条）') : ('灌库失败：' + (d2.error || ''));
          flLoad();
          return;
        }
      } else if (kind === 'retry') {
        rows.forEach(function (x) {
          var st = x.st || {};
          if ([st.dl, st.srt, st.vd, st.kb].indexOf(3) >= 0) act++;
          else { skip++; why = '没有失败阶段'; }
        });
        if (act) {
          /* 阶段重试：失败在哪个阶段就重跑哪个 —— 下载失败走下载器，
             字幕/理解失败走处理台队列（带 no_stt/no_vlm 精确补齐），全成不重跑 */
          var posts = [];
          rows.forEach(function (x) {
            var st = x.st || {};
            if (st.dl === 3) posts.push({t: 'dl', vid: x.video_id});
            else if (st.srt === 3 || st.vd === 3) posts.push({t: 'solo', vid: x.video_id, no_stt: st.srt !== 3, no_vlm: st.vd !== 3});
          });
          var msg = [];
          var dlIds = posts.filter(function (p) { return p.t === 'dl'; }).map(function (p) { return p.vid; });
          if (dlIds.length) { await flBulkIds(dlIds, 'dl', 1); flRunIds(dlIds); msg.push('下载重试 ' + dlIds.length + ' 条'); }
          var solo = posts.filter(function (p) { return p.t === 'solo'; });
          if (solo.length) {
            var d3 = await post('/api/douyin/batch/retry', {items: solo});
            msg.push(d3.ok ? ('阶段重试已入处理台 ' + (d3.queued || solo.length) + ' 条') : ('阶段重试失败：' + (d3.error || '')));
          }
          $('fl-bulkmsg').textContent = msg.join(' ｜ ') || '没有可重试的失败阶段';
          monTick(); flLoad();
          return;
        }
      }
      $('fl-bulkmsg').textContent = '操作 ' + act + ' 条'
        + (skip ? (' ｜ 跳过 ' + skip + ' 条（' + why + '）') : '');
      if (kind === 'download') flLoad();
    }
    /* ── 下载画质（2026-10-23）──────────────────────────────
       三个动作：读当前档 / 存到 localStorage / 取出上次选择。
       值只有 max|1080|720 —— 后端 _norm_quality 会再兜一次，认不出的一律回落 max。
       「画质」只影响**新下载**；已有 mp4 的条目走复用分支，不会因为改档重下。 */
    function flQuality() {
      var e = $('fl-quality');
      return e ? (e.value || 'max') : 'max';
    }
    function flQualitySave() {
      try { localStorage.setItem('douyin_quality', flQuality()); } catch (e) {}
      var m = $('fl-flowmsg');
      if (m) m.textContent = '画质已设为 ' + (flQuality() === 'max' ? '最高可用'
        : flQuality() + 'p（目标档；平台没有该档时退回最高可用，结果里会写实际分辨率）')
        + ' —— 只影响之后的下载，已有视频不会重下';
    }
    function flQualityRestore() {
      try {
        var v = localStorage.getItem('douyin_quality') || 'max';
        var e = $('fl-quality');
        if (e && ['max', '1080', '720'].indexOf(v) >= 0) e.value = v;
      } catch (e) {}
    }
    async function flRunIds(ids) {
      if (!ids.length) return;
      var r = await post('/api/douyin/favlist/run',
                         {folder: FL.folder, ids: ids, quality: flQuality()});
      $('fl-bulkmsg').textContent = r.ok ? ('下载已开跑 ' + (r.ids || ids.length) + ' 条 · 画质 '
                                            + (r.quality === 'max' ? '最高可用' : r.quality + 'p'))
                                          : ('下载没开跑：' + (r.error || ''));
    }
    /* ── 一键流水（2026-10-20）：勾选步骤 × 选中条目，后端按序连跑 ──
       幂等：后端每步先核对台账，已做过的跳过只补缺的；关页面不断（状态在服务器） */
    var FLOW_TIMER = null;
    var FLOW_STEP = {download: '下载视频', srt: '生成转写', kb: '知识入库', vlm: '视频理解'};
    async function flFlowStart() {
      var steps = [];
      ['fl-st-dl:download', 'fl-st-srt:srt', 'fl-st-kb:kb']
        .forEach(function (p) { var a = p.split(':'); if ($(a[0]) && $(a[0]).checked) steps.push(a[1]); });
      var ids = Object.keys(FL.sel).filter(function (k) { return FL.sel[k]; });
      if (!steps.length) { toast('先勾至少一个要跑的步骤'); return; }
      if (!ids.length) { toast('先在列表里勾选要处理的条目'); return; }
      var d = await post('/api/douyin/flow/start',
                         {ids: ids, steps: steps, quality: flQuality()});
      if (!d.ok) { toast('一键没开跑：' + (d.error || '')); return; }
      $('fl-flowmsg').textContent = '一键流水已开跑：' + d.total_steps + ' 步 · ' + d.ids
        + ' 条 · 画质 ' + (flQuality() === 'max' ? '最高可用' : flQuality() + 'p');
      if (!FLOW_TIMER) FLOW_TIMER = setInterval(flFlowTick, 4000);
    }
    async function flFlowTick() {
      try {
        var r = await (await fetch('/api/douyin/flow/state')).json();
        var st = (r.state && r.state.state) ? r.state : null;
        if (!st || st.state !== 'running') {
          if (FLOW_TIMER) { clearInterval(FLOW_TIMER); FLOW_TIMER = null; }
          if (st && (st.state === 'done' || st.state === 'failed')) {
            var seg = (st.results || []).map(function (x) {
              return x.label + ' 做' + x.todo + '·跳' + x.skip
                + (x.still_missing ? ('·仍缺' + x.still_missing) : '');
            }).join(' ｜ ');
            $('fl-flowmsg').textContent = st.state === 'done'
              ? ('一键流水完成：' + seg)
              : ('一键流水中断：' + (st.note || ''));
          }
          if (st && st.state === 'done') flLoad();
          return;
        }
        if (!FLOW_TIMER) FLOW_TIMER = setInterval(flFlowTick, 4000);
        $('fl-flowmsg').textContent = '第' + ((st.step_idx || 0) + 1) + '/'
          + (st.total_steps || (st.steps || []).length) + '步 '
          + (st.step_label || FLOW_STEP[st.current_step] || '')
          + '｜' + String(st.note || '执行中…').slice(0, 90);
      } catch (e) { /* 状态读不到不刷 */ }
    }
    async function flLoad() {
      try {
        var r = await fetch('/api/douyin/favlist?folder=' + encodeURIComponent(FL.folder)
          + '&limit=8000&q=' + encodeURIComponent(FL.q));
        var d = await r.json();
        if (!d.ok) { $('fl-items').innerHTML = '<div class="empty">读取失败：' + esc(d.error || '') + '</div>'; return; }
        FL.items = d.items || []; FL.counts = d.counts || {}; FL.folders = d.folders || [];
        FL.led = d.ledger || {};
        $('fl-dir').innerHTML = '<i class="dot"></i>' + (d.dir || '');
        if ($('fl-db')) $('fl-db').textContent = FL.led.db ? FL.led.db.split('\\').pop() : '—';
        if ($('fl-scan')) $('fl-scan').textContent = '上次校正：'
          + (FL.led.last_scan || '从未，点右边跑一次');
        $('fl-note').textContent = '库内共 ' + (d.db_total || 0) + ' 条｜本档列出 ' + (d.matched || 0)
          + ' 条｜状态来自台账（数据库），磁盘是证据 ｜ 勾选存 ' + (d.picks_file || '')
          + ' ｜「理解」产物在 ' + (d.understand_dir || '') + '。'
          + (FL.led.need_scan ? ' ⚠ 台账还是空的 —— 点「校正状态」先建一次。' : '');
        flRender();
        jqRender();
        flVlmState();
      } catch (e) {
        $('fl-items').innerHTML = '<div class="empty">读取异常：' + esc(String(e)) + '</div>';
      }
    }
    /* 校正：磁盘 → 数据库。这是修「显示没下载但文件明明在」的入口 */
    async function flScan() {
      var b = $('fl-scanbtn'); if (b) { b.disabled = true; b.textContent = '校正中…'; }
      try {
        var r = await fetch('/api/douyin/ledger/scan', {method: 'POST',
          headers: {'Content-Type': 'application/json'}, body: '{}'});
        var d = await r.json();
        if (!d.ok) { alert('校正失败：' + (d.error || '')); }
        else {
          var f = d.fixed || {};
          alert('校正完成\n入库 ' + d.rows + ' 条（新增 ' + (d.added || 0) + '）\n'
            + '根据磁盘修正：下载 ' + (f.download || 0) + ' · 字幕 ' + (f.subtitle || 0)
            + ' · 理解 ' + (f.vlm || 0) + ' · 知识库 ' + (f.knowledge || 0));
        }
      } catch (e) { alert('校正异常：' + e); }
      if (b) { b.disabled = false; b.textContent = '↻ 校正状态（读磁盘）'; }
      flLoad();
    }
    /* 视频理解：状态可见 + 手动触发 */
    async function flVlmState() {
      try {
        var r = await fetch('/api/douyin/vlm/state');
        var d = await r.json();
        if (!d.ok) return;
        var el = $('fl-vlm');
        if (el) el.innerHTML = '理解：已完成 <b>' + d.done + '</b> / 可做 ' + d.need_download
          + '｜模型 ' + (d.model ? esc(d.model) : '<span style="color:#b91c1c">本机没有视觉模型</span>');
        var b = $('fl-vlmbtn');
        if (b) {
          var j = d.job || {};
          if (j.running) { b.disabled = true; b.textContent = '理解中 ' + (j.done || 0) + '/' + (j.total || 0); }
          else { b.disabled = false; b.textContent = '▶ 跑视频理解'; }
        }
      } catch (e) { /* 状态读不到不影响主表 */ }
    }
    async function flVlm() {
      if (!confirm('对「' + FL.folder + '」里还没理解过的前 5 条视频跑画面理解？\n'
        + '（会用本机视觉模型，8GB 卡一次只能装一个模型）')) return;
      try {
        var r = await fetch('/api/douyin/vlm/start', {method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({folder: FL.folder, limit: 5})});
        var d = await r.json();
        if (!d.ok) alert('启动失败：' + (d.error || ''));
        else { alert('已排队 ' + d.queued + ' 条，模型 ' + (d.model || '')
                     + '\n正在打开监视台…'); vlmOpen(); }
      } catch (e) { alert('异常：' + e); }
      flLoad();
    }
    /* 打开独立的视频理解监视台（新标签页，不抢当前页） */
    function vlmOpen() { window.open('/douyin/vlm', '_blank'); }
    function flQ(v) { FL.q = v; flLoad(); }
    function flSwitch(n) { FL.folder = n; FL.filter = 'all'; flLoad(); }
    function flCnt(f) {
      var it = FL.items;
      if (f === 'nodl')   return it.filter(function(x){ return !x.has.mp4; }).length;
      if (f === 'picked') return it.filter(function(x){ return x.pick.dl && !x.has.mp4; }).length;
      if (f === 'nosrt')  return it.filter(function(x){ return x.has.mp4 && !x.has.srt; }).length;
      if (f === 'novd')   return it.filter(function(x){ return x.has.mp4 && !x.has.vd; }).length;
      /* 2026-10-23：'nokb'（没进知识库）这档撤除 —— 入库不归本页管了 */
      if (f === 'failed') return it.filter(function(x){ var st=x.st||{};
        return [st.dl,st.srt,st.vd,st.kb].indexOf(3)>=0; }).length;
      if (f === 'doing')  return it.filter(function(x){ var st=x.st||{};
        return [st.dl,st.srt,st.vd,st.kb].indexOf(1)>=0; }).length;
      /* 与 _flFiltered 同一套判据：采集完成 = 视频 + 字幕（不含知识入库） */
      if (f === 'todo')   return it.filter(function(x){ var st=x.st||{};
        var done = x.has.mp4 && x.has.srt;
        return !done && [st.dl,st.srt,st.vd,st.kb].indexOf(3)<0
                    && [st.dl,st.srt,st.vd,st.kb].indexOf(1)<0; }).length;
      if (f === 'full')   return it.filter(function(x){ return x.has.mp4&&x.has.srt; }).length;
      return it.length;
    }
    /* 总览五个指标：全部来自 FL 数据（台账 + 磁盘索引），与筛选同一口径 */
    function flKpi() {
      var it = FL.items || [], n = it.length;
      var pick = function (v) { return it.filter(function (x) { var s = x.st || {};
        return [s.dl, s.srt, s.vd, s.kb].indexOf(v) >= 0; }).length; };
      var doing = pick(1), fail = pick(3);
      var done = it.filter(function (x) { return x.has.mp4 && x.has.srt && x.has.kb; }).length;
      var todo = n - done - fail - doing; if (todo < 0) todo = 0;
      var g = function (id, v) { var e = document.getElementById(id); if (e) e.textContent = v; };
      g('fl-kpi-total', n); g('fl-kpi-todo', todo); g('fl-kpi-doing', doing);
      g('fl-kpi-fail', fail); g('fl-kpi-done', done);
      var sub = document.getElementById('fl-kpi-sub');
      if (sub) sub.textContent = '当前档 ' + (FL.folder === 'all' ? '全部' : FL.folder)
        + ' · ' + n + ' 条';
    }
    window.flKpi = flKpi;
    function flPick(f) { FL.filter = f; flRender(); }
    /* ── 归并进度条（主人：「不同颜色叠加，带透明度的底色，填满整条」）──
       四段共享一条轨道，不是四个独立方格；底色灰=没做，彩色盖上去=做到了哪一步。
       v: 0=未做 1=处理中 2=已完成 3=失败 */
    var GO_ST = [['dl','下载','s-dl'],['srt','字幕','s-srt'],
                 ['vd','理解','s-vd'],['kb','知识库','s-kb']];
    function goBar(st, tip) {
      var n = 0, done = 0, doing = '', fail = '';
      var segs = GO_ST.map(function (d) {
        var v = (st && st[d[0]]) || 0;
        if (v === 2) { n++; done++; }
        if (v === 1 && !doing) doing = d[1];
        if (v === 3 && !fail) fail = d[1];
        return '<span class="gs ' + d[2]
          + (v === 1 ? ' doing' : '') + (v === 3 ? ' fail' : '') + '" title="'
          + d[1] + '：' + (v === 2 ? '已完成' : v === 1 ? '处理中'
            : v === 3 ? '失败' : '未做') + '"></span>';
      }).join('');
      // 段内小刻度：每条已有状态就是一段，让「填满」看得出来
      var lbl = done + '/4';
      return '<div class="gobar">'
        + '<span class="glabel"><span>' + lbl + '</span><span>'
        + (doing ? '▶' + doing : (fail ? '✕' + fail : '')) + '</span></span>'
        + '<span class="gl">' + segs + '</span></div>'
        + '<div class="gokey"><span><b style="background:rgba(59,130,246,.62)"></b>下载</span>'
        + '<span><b style="background:rgba(245,158,11,.68)"></b>字幕</span>'
        + '<span><b style="background:rgba(139,92,246,.62)"></b>理解</span>'
        + '<span><b style="background:rgba(34,197,94,.72)"></b>知识库</span></div>';
    }
    /* 兼容旧调用点 */
    function flBar(st) { return goBar(st); }
    /* ── 作业队列（迅雷式） ─────────────────────────────────────────
       主人 2026-10-22：「迅雷是一个滚动的条目，它下载了百分之几、转写了多少。
       你只是一个完成没完成的条目，根本不是进度条。」
       数据源 = FL.items（同一份全量表，不额外请求接口）。
       默认视图只列「没做完的」—— 做完的自动从这里消失。 */
    var JQ = {tab: 'doing'};
    var JQ_TABS = [
      ['doing', '进行中'], ['dl', '待下载'], ['srt', '待转写'],
      ['kb', '待入库'], ['done', '已完成'], ['all', '全部']
    ];
    /* 四步 → 百分比。下载 25 / 转写 50 / 入库 75 / 理解 100 */
    function jqStage(h) {
      if (!h.mp4) return ['dl', '下载', 25];
      if (!h.srt) return ['srt', '转写', 50];
      if (!h.kb) return ['kb', '入库', 75];
      return ['ok', '完成', 100];
    }
    function jqTab(k) { JQ.tab = k; jqRender(); }
    function jqRender() {
      var body = $('jobq-body');
      if (!body) return;
      var rows = (FL.items || []).map(function (x) {
        var h = x.has || {}, st = jqStage(h);
        return {x: x, h: h, key: st[0], lbl: st[1], pct: st[2]};
      });
      var c = {doing: 0, dl: 0, srt: 0, kb: 0, done: 0, all: rows.length};
      rows.forEach(function (r) {
        if (r.key === 'dl') c.dl++;
        else if (r.key === 'srt') c.srt++;
        else if (r.key === 'kb') c.kb++;
        else c.done++;
        if (r.pct < 100) c.doing++;
      });
      $('jobq-tabs').innerHTML = JQ_TABS.map(function (t) {
        var on = (JQ.tab === t[0]);
        return '<button class="btn btn-sm" style="'
          + (on ? 'font-weight:700;border-color:#3b82f6' : 'opacity:.72')
          + '" onclick="jqTab(\'' + t[0] + '\')">' + t[1] + ' '
          + (c[t[0]] || 0) + '</button>';
      }).join('');
      var show = rows.filter(function (r) {
        if (JQ.tab === 'all') return true;
        if (JQ.tab === 'doing') return r.pct < 100;
        if (JQ.tab === 'done') return r.pct >= 100;
        return r.key === JQ.tab;
      });
      /* 最近动过的排前面（mtime_s 形如 "10-22 15:50"，同年内可直接字符串比较） */
      show.sort(function (a, b) {
        return String(b.x.mtime_s || '').localeCompare(String(a.x.mtime_s || ''));
      });
      var LIM = 300, cut = show.length > LIM;
      if (cut) show = show.slice(0, LIM);
      if (!show.length) {
        body.innerHTML = '<div class="empty" style="padding:18px">'
          + (JQ.tab === 'doing' ? '✅ 没有未完成的条目'
            : (JQ.tab === 'done' ? '（还没有全部完成的）' : '（这一类是空的）'))
          + '</div>';
      } else {
        body.innerHTML = show.map(function (r) {
          var t = String(r.x.title || '').replace(/\s+/g, ' ').slice(0, 90);
          var cls = (r.key === 'ok') ? 'ok' : r.key;
          return '<div class="jqrow">'
            + '<div class="jq-t" title="' + esc(r.x.title || '') + '">' + esc(t) + '</div>'
            + '<div class="jq-b"><i style="width:' + r.pct + '%"></i><em>'
            + r.pct + '%</em></div>'
            + '<div class="jq-s ' + cls + '">' + r.lbl + '</div>'
            + '<div class="jq-m">' + esc(r.x.mtime_s || '—') + '</div>'
            + '</div>';
        }).join('')
        + (cut ? '<div class="empty" style="padding:10px">只显示最近 ' + LIM + ' 条</div>' : '');
      }
      $('jobq-sub').textContent = '共 ' + rows.length + ' 条 ｜ 进行中 '
        + c.doing + ' ｜ 完成 ' + c.done;
      $('jobq-note').textContent = '百分比按「下载 25% · 转写 50% · 入库 75% · 理解 100%」计；'
        + '默认只列没做完的，做完的自动消失。真实下载字节进度看上方任务条的日志。';
    }

    /* ── 行内操作按钮组（唯一实现）2026-10-23 三次根治 ──────────────────────
   主人报「按钮看不到」共四次，前三次我都改在「收藏视频」卡的行模板里，
   而他实际点的是「📥 挂机采集 → 逐条明细(#dl-items)」的筛选档 —— 那是
   **另一套行模板（dlRender）**，只有「📂 文件夹 / 📋 复制路径 / 🌐 原视频」，
   而且被 `x.video ? … : ''` 包着：视频路径为空时整块不渲染 →
   主人看到的正是「只有标题，一个操作都没有」。

   现在两个列表都调这一个函数，恒定 5 个按钮位，缺的置灰 + title 写明原因：
     ① 收藏视频卡  #fl-items（grid 布局，容器 .flacts）
     ② 逐条明细卡  #dl-items（卡片布局，容器 .row）
   参数：{play, srt, video, url}
     play  可直接打开的播放地址（后端给的 /api/douyin/play?p=…）
     srt   字幕绝对路径（.srt / .txt）
     video 视频绝对路径
     url   抖音原始链接
   一律用 encodeURIComponent 传参，彻底避开引号转义问题。 */
function rowActs(o) {
  o = o || {};
  var play = String(o.play || '');
  var video = String(o.video || '');
  var srt = String(o.srt || '');
  var url = String(o.url || '');
  /* 没有现成播放地址但有视频文件 → 现拼一个，行为与收藏视频卡一致 */
  if (!play && video) play = '/api/douyin/play?p=' + encodeURIComponent(video);
  function enc(v) { return "decodeURIComponent('" + encodeURIComponent(v) + "')"; }
  var b = [];
  b.push(play
    ? '<button class="btn btn-sm" title="播放本地视频" onclick="window.open('
        + enc(play) + ',\'_blank\')">▶ 播放</button>'
    : '<button class="btn btn-sm" disabled title="本地没有 mp4，先下载">▶ 播放</button>');
  b.push(srt
    ? '<button class="btn btn-sm" title="查看字幕全文" onclick="flSrt(' + enc(srt) + ')">📄 字幕</button>'
    : '<button class="btn btn-sm" disabled title="还没有字幕文件，先转写">📄 字幕</button>');
  b.push(srt
    ? '<button class="btn btn-sm" title="打开资源管理器并选中该字幕文件" onclick="flReveal(' + enc(srt) + ')">📁 定位</button>'
    : '<button class="btn btn-sm" disabled title="还没有字幕文件，无从定位">📁 定位</button>');
  b.push(video
    ? '<button class="btn btn-sm" title="打开视频所在文件夹" onclick="flReveal(' + enc(video) + ')">📂 目录</button>'
    : '<button class="btn btn-sm" disabled title="本地没有视频文件，无从打开目录">📂 目录</button>');
  b.push(url
    ? '<button class="btn btn-sm" title="打开抖音原视频" onclick="window.open(' + enc(url) + ',\'_blank\')">📱 抖音</button>'
    : '<button class="btn btn-sm" disabled title="这条没有原始链接">📱 抖音</button>');
  return b.join('');
}
function flRender() {
      var tot = FL.folders.reduce(function (a, b) { return a + (b.count || 0); }, 0);
      var tabs = ['<button class="btn btn-sm" style="' + (FL.folder === 'all' ? 'font-weight:700' : 'opacity:.7')
        + '" onclick="flSwitch(\'all\')">全部 ' + tot + '</button>'];
      FL.folders.forEach(function (f) {
        tabs.push('<button class="btn btn-sm" style="' + (FL.folder === f.name ? 'font-weight:700' : 'opacity:.7')
          + '" onclick="flSwitch(decodeURIComponent(\'' + encodeURIComponent(f.name) + '\'))">'
          + esc(f.name || '(未分类)') + ' ' + f.count + '</button>');
      });
      $('fl-tabs').innerHTML = tabs.join('');
      var dfs = $('dl-folder');
      if (dfs && FL.folders.length && dfs.options.length <= 1) {
        dfs.innerHTML = FL.folders.map(function (f) {
          return '<option value="' + esc(f.name) + '">' + esc(f.name) + ' (' + f.count + ')</option>';
        }).join('');
      }
      var c = FL.counts;
      /* 统计只报采集口径：已下载 / 已出字幕 / 已理解。
         知识入库状态归 Wiki 维护，本页不再显示、也不再影响这里的任何数字。 */
      $('fl-stat').innerHTML = [['mp4','已下载'],['srt','已出字幕'],['vd','已理解']]
        .map(function (s) {
          return '<span class="pill" style="margin-right:6px">' + s[1] + ' <b>' + (c[s[0]] || 0) + '</b></span>';
        }).join('');
      var chips = [['all','全部'],['todo','待处理'],['doing','处理中'],['failed','部分失败'],
                   ['full','采集完成'],
                   ['nodl','待下载'],['nosrt','待转写'],['novd','待理解'],
                   ['picked','勾了要下']];
      $('fl-chips').innerHTML = chips.map(function (ch) {
        return '<button class="btn btn-sm' + (FL.filter === ch[0] ? ' on' : '')
          + '" onclick="flPick(\'' + ch[0] + '\')">' + ch[1] + ' ' + flCnt(ch[0]) + '</button>';
      }).join('');
      var _si = $('fl-search');
      if (_si && _si.value !== FL.q) _si.value = FL.q || '';
      var _sh = $('fl-searchhint');
      if (_sh) _sh.textContent = FL.q ? ('搜「' + FL.q + '」命中 ' + FL.items.length + ' 条') : '';
      if (window.flKpi) flKpi();
      /* 筛选只有一处实现（_flFiltered）—— 列表与「选择」永远同一套条件 */
      var rows = _flFiltered().slice(0, 500);
      if (!rows.length) {
        $('fl-items').innerHTML = '<div class="empty" style="padding:16px">这一类现在没有。</div>';
        FL.rows = []; return;
      }
      FL.rows = rows;
      $('fl-items').innerHTML = rows.map(function (x) {
        var sel = !!FL.sel[x.video_id];
        /* 操作按钮组 —— 2026-10-23 二次根治（主人第三次报「看不到按钮」）：
           原来用 if(x.play) / if(x.srt) 条件渲染，缺文件的条目就少按钮甚至只剩「抖音」，
           主人看到的就是「大部分条目只有抖音按钮、部分只有少量」。现在改为
           **恒定 5 个按钮位**：不可用的置灰 + title 写明原因。
           好处：① 任何条目都看得到全部操作，缺什么一眼知道；
                ② 五格宽度恒定，永不换行、永不被行高裁切；
                ③ 不再用「有没有按钮」表达可用性，改用「按钮灰不灰」。 */
        var b = rowActs({ play: x.play, srt: (x.srt_path || x.srt || ''),
                          video: x.video_path, url: x.url });
        var sub = [(x.found_at || '').slice(0, 10),
                   '<span class="tagk">' + esc(x.folder || '未分类') + '</span>',
                   (x.video_id || '')];
        /* 2026-10-20 图文识别：挂机台账含 image 信息的收藏行如实展示，不再只看 mp4 */
        if (x.media_type === 'image' || x.image_zip) {
          sub.splice(1, 0, '<span style="color:var(--ok)">🖼 图文</span>');
          if (x.image_total) sub.push('图 ' + (x.image_ok || 0) + '/' + x.image_total);
          if (x.image_zip) { sub.push('<button class="btn btn-sm" title="打开图文目录" onclick="flReveal(decodeURIComponent(\''
            + encodeURIComponent(x.image_dir || x.image_zip) + '\'))">🖼</button>'); }
        }
        if (x.mb) sub.push(x.mb + 'MB');
        if (x.like_count) sub.push('♥' + x.like_count);
        return '<div class="flrow' + (sel ? ' sel' : '') + '">'
          + '<div class="flpick"><input type="checkbox" ' + (sel ? 'checked' : '')
          + ' onchange="flToggle(\'' + x.video_id + '\',this.checked)" /></div>'
          + '<div class="flinfo">'
          +   '<a class="fltitle" href="#" title="点击播放本地视频（本地没有则打开抖音原视频）"'
          +     ' onclick="return flPlay(event,\'' + esc(x.video_id || '') + '\')">'
          +     esc(x.title || '(无标题)') + '</a>'
          +   '<div class="flsub">' + sub.join(' ｜ ') + '</div>'
          + '</div>'
          + '<div>' + flTags(x.has) + '</div>'
          + '<div>' + flBar(x.st || {}) + '</div>'
          + '<div class="flsw">' + flSw(x.video_id, 'dl', !!x.pick.dl)
          +   flSw(x.video_id, 'srt', !!x.pick.srt) + flSw(x.video_id, 'kb', !!x.pick.kb)
          +   flSw(x.video_id, 'vd', !!x.pick.vd) + '</div>'
          + '<div class="flacts">' + b + '</div>'
          + '</div>';
      }).join('');
      var _n = Object.keys(FL.sel).filter(function (k) { return FL.sel[k]; }).length;
      $('fl-note').textContent = '本页 ' + rows.length + ' 行（当前档共 ' + FL.items.length
        + ' 条）｜ 已选 ' + _n + ' 条';
      var sn = $('fl-seln');
      if (sn) sn.textContent = '已选 ' + _n + ' 条';
      /* 自检条：真的去数渲染出来的按钮，不是写死的文案。
         主人只要看一眼这行字，就能确认「我这台机器上到底有几个按钮」。 */
      try {
        var sc = $('fl-selfcheck');
        if (sc) {
          var _r0 = document.querySelector('#fl-items .flrow');
          var _cnt = _r0 ? _r0.querySelectorAll('.flacts button').length : 0;
          var _dis = _r0 ? _r0.querySelectorAll('.flacts button[disabled]').length : 0;
          sc.textContent = '自检 · 页面版本 v2026-10-23-0230 ｜ 窗口宽 ' + window.innerWidth + 'px'
            + ' ｜ 本表每行按钮 ' + _cnt + ' 个（其中置灰 ' + _dis + ' 个）'
            + ' ｜ 操作列 ' + (function () {
                var a = _r0 && _r0.querySelector('.flacts');
                return a ? Math.round(a.getBoundingClientRect().width) + 'px' : '—';
              })()
            + (_cnt < 5 ? ' ｜ ⚠ 按钮不全，请按 Ctrl+F5 硬刷新' : '');
        }
      } catch (e) {}
    }
    async function flSet(vid, k, on) {
      try {
        var body = {video_id: vid}; body[k] = on ? 1 : 0;
        await fetch('/api/douyin/favlist/pick', {method: 'POST',
          headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
        FL.items.forEach(function (x) { if (x.video_id === vid) x.pick[k] = on ? 1 : 0; });
        flRender();
      } catch (e) { alert('保存勾选失败：' + e); }
    }
    async function flBulkIds(ids, k, on) {
      if (!ids || !ids.length) return;
      var body = {video_ids: ids};
      if (k) { body[k] = on ? 1 : 0; } else { body.clear = 1; }
      try {
        await fetch('/api/douyin/favlist/pick_bulk', {method: 'POST',
          headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
        ids.forEach(function (id) {
          FL.items.forEach(function (x) { if (x.video_id === id) x.pick[k] = on ? 1 : 0; });
        });
      } catch (e) { /* 本页多选失败不该打断渲染 */ }
    }
    async function flBulk(k, on) {
      var ids = FL.items.map(function (x) { return x.video_id; });
      if (!ids.length) { alert('本档没有条目'); return; }
      var body = {video_ids: ids};
      if (k) { body[k] = on ? 1 : 0; } else { body.clear = 1; }
      var r = await fetch('/api/douyin/favlist/pick_bulk', {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      var d = await r.json();
      alert('本档 ' + (d.changed || 0) + ' 条已' + (k ? ('把「' + FL_K[k] + '」勾上') : '清空勾选'));
      flLoad();
    }
    async function flRun() {
      if (!confirm('把本档「勾了下载、又还没下」的条目交给下载器开跑？')) return;
      var r = await fetch('/api/douyin/favlist/run', {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({folder: FL.folder})});
      var d = await r.json();
      alert(d.ok ? ('已开跑 ' + (d.ids || 0) + ' 条\n队列：' + (d.queue_file || ''))
                 : ('没有开跑：' + (d.error || '')));
    }
    function flCopy(t) { navigator.clipboard.writeText(t); }
    async function flReveal(p) {
      await fetch('/api/douyin/reveal', {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path: p})});
    }
    setTimeout(flLoad, 1100);
    setInterval(flLoad, 1800000);
    
;

    /* ── 视频理解库（独立工作区）─────────────────────────────────────────
       数据来自 /api/douyin/vlm/list（后端从台账读，不另建库）。
       选择语义与主表一致：选谁 = 批量操作谁；跳过的给数量 + 原因。 */
    var VL = {items: [], counts: {}, folders: [], folder: 'all', filter: 'todo', q: '', rows: [], sel: {}};
    var VL_TIMER = null;
    var VL_ST = {0: '待理解', 1: '理解中', 2: '已理解', 3: '理解失败'};

    function vlQ(v) { VL.q = v; vlLoad(); }
    function vlSwitch(n) { VL.folder = n; VL.sel = {}; vlLoad(); }
    function vlPick(f) { VL.filter = f; VL.sel = {}; vlLoad(); }
    function vlToggle(id, on) { VL.sel[id] = !!on; vlRender(); }
    function vlClearSel() { VL.sel = {}; vlRender(); }
    function vlAll(on) {
      VL.rows.forEach(function (x) { VL.sel[x.video_id] = !!on; });
      vlRender();
    }
    function _vlSelOf(list) {
      list.forEach(function (x) { VL.sel[x.video_id] = true; });
      vlRender();
    }
    function vlSelPage() {
      var n = VL.rows.length;
      _vlSelOf(VL.rows);
      toast('已选本页 ' + n + ' 条');
    }
    function vlSelFiltered() {
      _vlSelOf(VL.items);
      toast('已选筛选结果全部 ' + VL.items.length + ' 条'
        + (VL.items.length > 500 ? '（渲染只显前 500 行，操作不受影响）' : ''));
    }
    function vlSelTopN() {
      var n = parseInt(($('vl-n4').value || '0'), 10);
      if (!(n > 0)) { toast('前几条要填正数'); return; }
      var take = Math.min(n, VL.items.length);
      _vlSelOf(VL.items.slice(0, take));
      toast('已选前 ' + take + ' 条' + (take < n ? '（筛出来的不够 ' + n + ' 条，按实际 ' + take + ' 条选）' : ''));
    }
    function vlSelCond(kind) {
      var rows = VL.items.filter(function (x) {
        if (kind === 'todo') return x.vlm_st !== 2 && x.vlm_st !== 1 && x.has.mp4;
        if (kind === 'fail') return x.vlm_st === 3;
        return false;
      });
      if (!rows.length) { toast('没有符合这个条件的条目'); return; }
      _vlSelOf(rows);
      toast('已选 ' + rows.length + ' 条');
    }

    function vlChips() {
      var c = VL.counts || {};
      var chips = [['todo', '待理解', c.todo], ['doing', '理解中', c.doing],
                   ['fail', '理解失败', c.fail], ['done', '已理解', c.done],
                   ['all', '全部视频', c.all]];
      $('vl-chips').innerHTML = chips.map(function (ch) {
        return '<button class="btn btn-sm' + (VL.filter === ch[0] ? ' on' : '')
          + '" onclick="vlPick(\'' + ch[0] + '\')">' + ch[1] + ' ' + (ch[2] || 0) + '</button>';
      }).join('');
      var g = function (id, v) { var e = document.getElementById(id); if (e) e.textContent = v; };
      g('vl-k-todo', c.todo || 0); g('vl-k-doing', c.doing || 0);
      g('vl-k-fail', c.fail || 0); g('vl-k-done', c.done || 0); g('vl-k-all', c.all || 0);
      var cv = document.getElementById('c-vlm');
      if (cv) cv.textContent = (c.todo || 0);
    }

    function vlRender() {
      vlChips();
      /* 收藏夹选择器（任务书三：完整表格框架的一部分，与主工作区同语义） */
      var vtabs = ['<button class="btn btn-sm" style="' + (VL.folder === 'all' ? 'font-weight:700' : 'opacity:.7')
        + '" onclick="vlSwitch(\'all\')">全部</button>'];
      (VL.folders || []).forEach(function (f) {
        vtabs.push('<button class="btn btn-sm" style="' + (VL.folder === f.name ? 'font-weight:700' : 'opacity:.7')
          + '" onclick="vlSwitch(decodeURIComponent(\'' + encodeURIComponent(f.name) + '\'))">'
          + esc(f.name || '(未分类)') + ' ' + f.count + '</button>');
      });
      $('vl-tabs').innerHTML = vtabs.join('');
      var _s = $('vl-search');
      if (_s && _s.value !== VL.q) _s.value = VL.q || '';
      var rows = VL.items.slice(0, 500);
      VL.rows = rows;
      if (!rows.length) {
        $('vl-items').innerHTML = '<div class="empty" style="padding:16px">这一类现在没有。</div>';
      } else {
        $('vl-items').innerHTML = rows.map(function (x) {
          var sel = !!VL.sel[x.video_id];
          var st = x.vlm_st || 0;
          var pill = st === 2 ? '<span class="fltag on">已理解</span>'
            : st === 1 ? '<span class="fltag half">理解中</span>'
            : st === 3 ? '<span class="fltag" style="color:#b91c1c;border-color:#fca5a5">理解失败</span>'
            : '<span class="fltag">待理解</span>';
          var fr = x.frames === 2 ? '有' : (x.frames === 1 ? '生成中' : '—');
          var pct = st === 2 ? 100 : (st === 1 ? 50 : (st === 3 ? 100 : 0));
          var bar = '<div class="bar' + (st === 1 ? ' run' : '') + '" style="height:6px">'
            + '<i style="width:' + pct + '%;' + (st === 3 ? 'background:#ef4444' : '') + '"></i></div>';
          var b = [];
          b.push('<button class="btn btn-sm" title="看这条的理解结果" onclick="vlResult(\''
            + x.video_id + '\')"' + (x.vlm_st === 2 ? '' : ' disabled') + '>看结果</button>');
          if (x.play) b.push('<button class="btn btn-sm" title="新窗口播放" onclick="window.open(\''
            + x.play + '\',\'_blank\')">▶</button>');
          if (x.video_path) b.push('<button class="btn btn-sm" title="打开所在文件夹" onclick="flReveal(decodeURIComponent(\''
            + encodeURIComponent(x.video_path) + '\'))">📂</button>');
          var sub = [(x.found_at || '').slice(0, 10), esc(x.folder || '未分类'),
                     x.video_id, x.author || ''];
          var h = x.has || {};
          sub.push(h.mp4 ? '视频在' : '没下载');
          if (h.srt) sub.push('有字幕');
          if (h.kb) sub.push('已进库');
          return '<div class="flrow' + (sel ? ' sel' : '') + '">'
            + '<div class="flpick"><input type="checkbox" ' + (sel ? 'checked' : '')
            + ' onchange="vlToggle(\'' + x.video_id + '\',this.checked)" /></div>'
            + '<div class="flinfo">'
            +   '<a class="fltitle" href="' + x.url + '" target="_blank" title="'
            +     esc((x.title || '').replace(/"/g, '')) + '">' + esc(x.title || '(无标题)') + '</a>'
            +   '<div class="flsub">' + sub.join(' ｜ ') + '</div>'
            + '</div>'
            + '<div>' + pill + '</div>'
            + '<div class="mono">' + fr + '</div>'
            + '<div>' + bar + '</div>'
            + '<div class="flacts">' + b.join('') + '</div>'
            + '</div>';
        }).join('');
      }
      var n = Object.keys(VL.sel).filter(function (k) { return VL.sel[k]; }).length;
      $('vl-seln').textContent = '已选 ' + n + ' 条';
      $('vl-note').textContent = '本页 ' + rows.length + ' 行 ｜ 当前筛选共 ' + VL.items.length
        + ' 条 ｜ 已选 ' + n + ' 条';
      $('vl-sub').textContent = '默认只列「待理解」，已理解的不重复分析';
    }

    async function vlLoad() {
      try {
        var d = await J('/api/douyin/vlm/list?filter=' + encodeURIComponent(VL.filter)
          + '&q=' + encodeURIComponent(VL.q) + '&folder=' + encodeURIComponent(VL.folder)
          + '&limit=500');
        if (!d.ok) {
          $('vl-items').innerHTML = '<div class="empty" style="padding:16px">读取失败：'
            + esc(d.error || '') + '</div>';
          return;
        }
        VL.items = d.items || []; VL.counts = d.counts || {}; VL.folders = d.folders || [];
        vlRender();
      } catch (e) {
        $('vl-items').innerHTML = '<div class="empty" style="padding:16px">读取异常：'
          + esc(e.message) + '</div>';
      }
      vlState();
    }

    /* 后端真实状态：模型在不在、任务跑到哪（离线就如实说，不显示假的「处理中」） */
    async function vlState() {
      try {
        var d = await J('/api/douyin/vlm/state');
        var pill = $('vl-model');
        /* ★ 2026-10-23 修：原来读 d.available —— vlm/state 从来不发这个字段，
           于是这盏灯恒为「未就绪」，不管后端其实死活。主人问「日志都没效果」
           的第一个病灶就在这里：灯假死、也不说原因。
           现在改读真实字段（model_alive / vision.ok），并直接把「哪条腿没起来、
           能不能降级」写在灯上。 */
        var vis = (d && d.vision) || {};
        var ok = !!(d && (d.model_alive || vis.ok));
        if (pill) {
          var why = '';
          if (!ok) {
            var bk0 = vis.default || '';
            var b0 = (vis.backends || {})[bk0] || {};
            var alts = [];
            var bs = vis.backends || {};
            Object.keys(bs).forEach(function (k) {
              if (k !== bk0 && bs[k] && bs[k].alive) alts.push(bs[k].name || k);
            });
            why = '（' + (b0.name || bk0 || '默认腿') + ' 未加载'
              + (alts.length ? '；可降级到 ' + alts.join('/') : '') + '）';
          }
          pill.className = 'pill ' + (ok ? 'ok' : 'bad');
          pill.innerHTML = '<i class="dot"></i>视觉后端 ' + (ok ? '就绪' : '未就绪' + why);
        }
        var j = (d && d.job) || {};
        var t = '任务：' + (j.running
          ? ('在跑 ' + (j.done || 0) + '/' + (j.total || 0) + (j.cur ? ' ｜ ' + j.cur : ''))
          : (j.total ? ('已结束 ' + (j.done || 0) + '/' + (j.total || 0)) : '没有在跑的任务'));
        /* ★ 2026-10-22：命令行直接起的「视频理解.py」不写面板账本 → 这里按进程+日志现算。
           主人问过「为什么端口里看不到任务进度、也没看到日志」，就是这块以前缺。 */
        var ex = (d && d.external) || [];
        if (ex.length) {
          var e0 = ex[0];
          t = '外部任务 PID ' + e0.pid + '：' + e0.cur + '/' + e0.total
            + '（' + e0.pct + '%）· 完成 ' + e0.ok + ' · 失败 ' + e0.fail
            + (e0.stage ? ' · ' + e0.stage : '')
            + (e0.started ? ' · ' + e0.started + ' 起' : '');
          if (ex.length > 1) t += ' （另有 ' + (ex.length - 1) + ' 个进程）';
        }
        var je = $('vl-job'); if (je) je.textContent = t;
        var jb = $('vl-msg');
        if (jb) {
          if (ex.length) {
            var last = (ex[0].log || []).slice(-1)[0] || '';
            jb.textContent = (ex[0].log_file ? ('日志 ' + ex[0].log_file) : '') + ' ｜ ' + last;
          } else if (j.running) {
            jb.textContent = '理解中 ' + (j.done || 0) + '/' + (j.total || 0);
          } else if (d && d.note) {
            /* ★ 2026-10-23：后端 note（阻塞原因）以前在 vlm 页完全不显示 ——
               vl-note 那行被 vlRender 覆盖成「本页 N 行」。这里补上真原因。 */
            jb.textContent = d.note;
          } else if (!ok) {
            jb.textContent = '视觉后端未就绪：点「开始理解」会先自动拉起，'
              + '拉不起来时失败原因会显示在这里（不再静默）。';
          }
        }
      } catch (e) { /* 状态读不到不影响列表 */ }
    }

    async function vlStart(kind) {
      var ids = Object.keys(VL.sel).filter(function (k) { return VL.sel[k]; });
      var pool = VL.items;
      if (kind === 'retry') {
        ids = (ids.length ? ids.filter(function (id) {
          var it = pool.filter(function (x) { return x.video_id === id; })[0];
          return it && it.vlm_st === 3;
        }) : pool.filter(function (x) { return x.vlm_st === 3; }).map(function (x) { return x.video_id; }));
        if (!ids.length) { toast('没有理解失败的条目可重试'); return; }
      }
      if (!ids.length) {
        $('vl-msg').textContent = '还没选任何条目 —— 先在上面「选择」里挑，或点「待理解」全选';
        toast('还没选任何条目');
        return;
      }
      var idset = {}; ids.forEach(function (i) { idset[i] = 1; });
      var picked = pool.filter(function (x) { return idset[x.video_id]; });
      var force = (kind === 'force');
      var run = picked.filter(function (x) { return x.has.mp4 && (force || x.vlm_st !== 2); });
      var skip = picked.length - run.length;
      if (!run.length) {
        $('vl-msg').textContent = '一条都没跑：' + skip + ' 条不符合（没下载'
          + (force ? '' : ' 或 已经理解过') + '）';
        return;
      }
      if (force) {
        var have = run.filter(function (x) { return x.vlm_st === 2; }).length;
        if (!confirm('重新理解选中的 ' + run.length + ' 条？\n'
          + (have ? ('其中 ' + have + ' 条已有理解结果，重跑后**旧结果会被新结果替换**。\n') : '')
          + '（会用本机视觉模型重新跑，8GB 卡一次一个任务）')) return;
      } else if (!confirm('对选中的 ' + run.length + ' 条视频跑画面理解？\n'
        + '（用本机视觉模型；跳过的 ' + skip + ' 条：没下载或已经理解过）')) return;
      try {
        var d = await post('/api/douyin/vlm/start', {
          ids: run.map(function (x) { return x.video_id; }), limit: run.length,
          force: force});
        if (!d.ok) { $('vl-msg').textContent = '启动失败：' + (d.error || ''); return; }
        $('vl-msg').textContent = '已排队 ' + (d.queued || run.length) + ' 条（跳过 ' + skip + ' 条）｜模型 '
          + (d.model || '') ;
        vlState();
        toast('已排队 ' + (d.queued || run.length) + ' 条');
      } catch (e) { $('vl-msg').textContent = '异常：' + e.message; }
    }

    async function vlResult(id) {
      try {
        var d = await J('/api/douyin/vlm/result?id=' + encodeURIComponent(id));
        $('vl-res-title').textContent = '理解结果';
        if (!d.ok) {
          $('vl-res-meta').textContent = '';
          $('vl-res-body').textContent = d.error || '读不到结果';
        } else {
          $('vl-res-meta').textContent = (d.model ? ('模型 ' + d.model + ' ｜ ') : '')
            + '产物 ' + d.path + ' ｜ ' + (d.frames || []).length + ' 帧';
          $('vl-res-body').textContent = (d.frames && d.frames.length)
            ? d.frames.map(function (f) { return '第 ' + f.idx + ' 帧：' + f.desc; }).join('\n\n')
            : (d.text || '（空产物）');
        }
      } catch (e) { $('vl-res-body').textContent = '异常：' + e.message; }
      $('vl-res-ov').style.display = 'flex';
    }
    function vlResClose() { $('vl-res-ov').style.display = 'none'; }

    /* ── 同步电脑里的资源（只读盘点 → 差异预览 → 确认同步）─────────────
       与「同步收藏夹」（去抖音拉）和「刷新列表」（只重读数据库）是三件事。 */
    async function resSync() {
      var box = $('res-card'), body = $('res-body');
      box.style.display = '';
      $('res-at').textContent = '正在扫描…';
      $('res-apply').disabled = true;
      body.textContent = '正在扫磁盘、切帧、理解产物与 Obsidian 笔记，和台账对账…';
      try {
        var d = await post('/api/douyin/resources/scan', {});
        if (!d.ok) { body.textContent = '盘点失败：' + (d.error || ''); $('res-at').textContent = ''; return; }
        resShow(d, false);
      } catch (e) { body.textContent = '盘点异常：' + e.message; }
    }
    function resShow(d, applied) {
      var g = d.disk || {}, p = d.plan || {}, a = d.anomalies || {}, c = d.changed || {};
      var lines = [];
      lines.push('<b>磁盘证据</b>：视频 ' + (g.mp4_files || 0) + ' 个（' + (g.mp4_keys || 0)
        + ' 个唯一）· 字幕 ' + (g.srt_files || 0) + ' 个 · 切帧目录 ' + (g.frames_dirs || 0)
        + ' · 理解产物 ' + (g.vlm_files || 0) + ' 份 · Obsidian 笔记 ' + (g.notes || 0) + ' 篇');
      lines.push('<b>台账</b>：共 ' + ((d.ledger || {}).rows || 0) + ' 条 ｜ 已下载 '
        + ((d.ledger || {}).download || 0) + ' ｜ 有字幕 ' + ((d.ledger || {}).subtitle || 0)
        + ' ｜ 已理解 ' + ((d.ledger || {}).vlm || 0) + ' ｜ 已进库 '
        + ((d.ledger || {}).knowledge || 0));
      if (applied) {
        lines.push('<b>本次已修正</b>：下载 ' + (c.download || 0) + ' · 字幕 ' + (c.subtitle || 0)
          + ' · 理解 ' + (c.vlm || 0) + ' · 知识库 ' + (c.knowledge || 0) + ' · 切帧 '
          + (c.frames || 0) + ' · 补路径 ' + (c.paths || 0));
        if (d.backup) lines.push('<span style="color:var(--muted)">备份：' + esc(d.backup) + '</span>');
      } else {
        lines.push('<b>可修正</b>（磁盘有证据、台账还没标）：下载 ' + (p.download || 0) + ' · 字幕 '
          + (p.subtitle || 0) + ' · 理解 ' + (p.vlm || 0) + ' · 知识库 ' + (p.knowledge || 0)
          + ' · 切帧 ' + (p.frames || 0) + ' · 补路径 ' + (p.path_fix || 0));
      }
      lines.push('<b>异常</b>：台账说完成但文件不在 ' + ((a.missing_mp4 || 0) + (a.missing_srt || 0)
        + (a.missing_vlm || 0) + (a.missing_kb || 0)) + ' 条 · 记录路径失效 '
        + (a.broken_path || 0) + ' 条 · 磁盘有无记录的孤立视频 ' + (g.orphan_mp4 || 0)
        + ' 个 · 待人工确认 ' + ((d.ambiguous || []).length) + ' 条');
      lines.push('<span style="color:var(--muted)">盘点只读；确认同步会先备份数据库，且只把'
        + '「磁盘确实有证据」的状态改成完成，绝不降级、不重下、不触发任何模型任务。</span>');
      $('res-body').innerHTML = lines.join('<br>');
      $('res-at').textContent = (applied ? '已同步 ' : '盘点于 ') + (d.applied_at || d.at || '');
      $('res-apply').disabled = !!applied;
      $('res-apply').textContent = applied ? '已同步' : '确认同步';
    }
    async function resApply() {
      if (!confirm('把「磁盘有证据」的状态写进台账？\n会先备份数据库；只改状态，不下载、不转写、不跑模型。')) return;
      $('res-apply').disabled = true;
      $('res-body').textContent = '正在同步（先备份数据库）…';
      try {
        var d = await post('/api/douyin/resources/apply', {});
        if (!d.ok) { $('res-body').textContent = '同步失败：' + (d.error || ''); return; }
        resShow(d, true);
        if (window.flLoad) flLoad();
      } catch (e) { $('res-body').textContent = '同步异常：' + e.message; }
    }
    
;

const API = '';
let MEDIA = [], ST = {};

function $(id){ return document.getElementById(id); }
function esc(s){ return String(s==null?'':s).replace(/[&<>"]/g,
  c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
function mb(n){ return (n>=1024) ? (n/1024).toFixed(2)+' GB' : n.toFixed(1)+' MB'; }
function fmtDur(ms){
  const s = Math.max(0, Math.round(ms/1000));
  if(s < 60) return s + 's';
  const m = Math.floor(s/60), r = s%60;
  if(m < 60) return m + 'm' + (r ? r + 's' : '');
  return Math.floor(m/60) + 'h' + (m%60) + 'm';
}

/* 同步进度渲染（徽章 + 顶栏消息），fsSyncTick 与验收脚本共用 */
function fsRenderRunning(st){
  const ft = st.folders_total || 0, fd = st.folders_done || 0;
  const b = $('fs-badge');
  b.className = 'pill warn';
  b.innerHTML = '<i class="dot"></i>' + (ft ? ('同步中 ' + fd + '/' + ft) : '同步中…');
  let s = st.note || '正在拉取…';
  const bits = [];
  if(ft) bits.push(fd + '/' + ft + ' 个夹');
  if(st.current) bits.push('当前 ' + esc(st.current)
    + (st.current_total ? '（' + st.current_total + ' 条）' : ''));
  if(st.added != null) bits.push('已入库 ' + st.added);
  if(st.dup != null) bits.push('重复 ' + st.dup);
  if(st.started_at){
    const t0 = new Date(String(st.started_at).replace(/-/g,'/'));
    if(!isNaN(t0)) bits.push('用时 ' + fmtDur(Date.now() - t0.getTime()));
  }
  if(bits.length) s = s + ' ｜ ' + bits.join(' · ');
  $('fs-msg').textContent = s;
}

/* ── 顶栏：同步收藏夹（真后端，经 Tabbit CDP 调抖音 API）── */
let FS_TIMER = null;
async function favSync(){
  const d = await post('/api/douyin/favsync/start', {});
  if(!d.ok){ $('fs-msg').textContent = 'ERROR ' + esc(d.error||'启动失败'); $('fs-card').style.display='block'; return; }
  $('fs-badge').className = 'pill warn';
  $('fs-badge').innerHTML = '<i class="dot"></i>同步中…';
  $('fs-card').style.display = 'block';
  $('fs-msg').textContent = '正在连接 Tabbit 拉取收藏夹（可能要几分钟，新增条目会自动进全量索引表）';
  if(!FS_TIMER) FS_TIMER = setInterval(fsSyncTick, 3000);
}
async function fsSyncTick(){
  try{
    const d = await J('/api/douyin/favsync/state');
    const st = d.state || {};
    const b = $('fs-badge');
    if(st.state === 'running'){
      fsRenderRunning(st);
    } else {
      if(FS_TIMER){ clearInterval(FS_TIMER); FS_TIMER = null; }
      if(st.state === 'done'){
        b.className = 'pill ok';
        b.innerHTML = '<i class="dot"></i>已同步';
        $('fs-msg').innerHTML = 'OK 同步完成：' + (st.folders||0) + ' 个收藏夹，新增 ' + (st.items||0)
          + ' 条，重复跳过 ' + (st.dup||0) + ' 条，库内共 ' + (st.total||0) + ' 条'
          + (st.note ? ' ｜ ' + esc(st.note) : '');
        flLoad();
      } else if(st.state === 'failed'){
        b.className = 'pill bad';
        b.innerHTML = '<i class="dot"></i>同步失败';
        $('fs-msg').innerHTML = 'FAIL ' + esc(st.note || st.err || '失败');
      } else if(st.at){
        b.className = 'pill';
        b.innerHTML = '<i class="dot"></i>上次同步 ' + String(st.at).slice(5,16);
      }
    }
    if(st.at) $('fs-last').textContent = '上次同步 ' + st.at;
  }catch(e){ /* 拉不到保持原样 */ }
}

/* ── 手动添加视频（批量粘贴 → 清理校验 → 确认入采集队列）── */
function manualAdd(){
  $('ma-overlay').style.display = 'flex';
  $('ma-text').value = '';
  $('ma-check').textContent = '还没输入';
  $('ma-text').focus();
}
function maClose(){ $('ma-overlay').style.display = 'none'; }
function maLines(){
  const seen = {};
  const out = {ok: [], dup: [], bad: []};
  ($('ma-text').value || '').split(/\r?\n/).forEach(l=>{
    l = l.trim();
    if(!l) return;
    if(!/(v\.douyin\.com|douyin\.com\/video\/)/i.test(l)){
      out.bad.push(l); return;
    }
    const key = l.replace(/[?#].*$/,'').replace(/\/+$/,'');
    if(seen[key]){ out.dup.push(l); return; }
    seen[key] = 1; out.ok.push(l);
  });
  return out;
}
setInterval(()=>{
  const el = $('ma-check'); if(!el || $('ma-overlay').style.display==='none') return;
  const m = maLines();
  el.textContent = '识别 ' + m.ok.length + ' 条有效'
    + (m.dup.length ? ' ｜ 重复 ' + m.dup.length : '')
    + (m.bad.length ? ' ｜ 无效 ' + m.bad.length + '（不是抖音链接）' : '');
}, 700);
async function maSubmit(){
  const m = maLines();
  if(!m.ok.length){ toast('没有可识别的抖音链接'); return; }
  if(!confirm('把 ' + m.ok.length + ' 条链接加入采集队列？\n'
    + (m.dup.length ? '自动清理重复 ' + m.dup.length + ' 条\n' : '')
    + (m.bad.length ? '忽略无效 ' + m.bad.length + ' 条\n' : ''))) return;
  const d = await post('/api/douyin/queue/add', {text: m.ok.join('\n')});
  if(d.ok){
    maClose();
    toast('已加入 ' + (d.added||0) + ' 条' + (d.skipped ? '，队列里已有的 ' + d.skipped + ' 条跳过' : ''));
    loadQueue(); loadOverview();
  } else {
    $('ma-check').textContent = 'FAIL ' + (d.error||'失败');
  }
}
/* J(网址) / J(网址, init) / J(网址, 'POST', 对象) 三种写法都认。
   ⚠️ 2026-10-12 实测的真 bug：本函数原来只收两个参数，而页面里有四处
   （solo/start · mon/add · mon/worker · mon/act）写的是 `J(网址,'POST',body)`——
   第二个参数把字符串 'POST' 当成 RequestInit 传进 fetch，浏览器直接抛
   「Failed to execute 'fetch' on 'Window': The provided value is not of type 'RequestInit'」。
   三处监控台按钮全点不动，报错还指向 fetch 而不是本函数，极难归因。 */
async function J(u,a,b){
  let o;
  if(typeof a === 'string'){                       /* J(url,'POST',body) */
    o = {method: a};
    if(b !== undefined){ o.headers={'Content-Type':'application/json'};
                         o.body = JSON.stringify(b); }
  }else o = a;                                     /* J(url) 或 J(url, init) */
  const r = await fetch(API+u,o);
  return r.json();
}
function post(u,b){ return J(u,{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify(b||{})}); }

/* ── 更多工具菜单（2026-10-22 改版）──
   页面上只留两个主工作区；另外六个老入口收进这个浮层，功能全在，只是不常驻版面。
   点菜单外任何地方、或切页，都自动收起。 */
function moreToggle(ev){
  if(ev){ ev.stopPropagation(); ev.preventDefault(); }
  var m = $('more-menu'); if(!m) return;
  m.hidden = !m.hidden;
  var b = $('more-btn'); if(b) b.classList.toggle('on', !m.hidden);
}
function moreClose(){
  var m = $('more-menu'); if(m) m.hidden = true;
  var b = $('more-btn'); if(b) b.classList.remove('on');
}
document.addEventListener('click', function(e){
  var m = $('more-menu'); if(!m || m.hidden) return;
  if(m.contains(e.target)) return;
  var b = $('more-btn'); if(b && b.contains(e.target)) return;
  moreClose();
});

/* ── Tab ── */
function go(name){
  if(name!=='pipe'&&name!=='quick'&&name!=='blog'&&name!=='vlm'&&name!=='kb'&&name!=='lib'&&name!=='solo'&&name!=='mon') name='pipe';  /* 老存的 batch/dl 兜底，否则空白页 */
  document.querySelectorAll('.tab,[data-tab]').forEach(t=>
    t.classList.toggle('on', t.dataset.tab===name));
  document.querySelectorAll('.pane-body').forEach(p=>
    p.classList.toggle('on', p.id==='p-'+name));
  try{ moreClose(); }catch(e){}          /* 切页即收起「更多工具」 */
  try{ window.scrollTo(0,0); }catch(e){}
  try{ localStorage.setItem('dy.tab', name); }catch(e){}
  if(name==='lib' && !MEDIA.length) loadMedia();
  if(name==='kb') loadVec();
  if(name==='pipe'){ tbCheck(); wfList(); }
  if(name==='quick'){ qkTick(); if(!QK_TIMER) QK_TIMER = setInterval(qkTick, 2000); }
  if(name==='blog'){ bgTick(); if(!BG_TIMER) BG_TIMER = setInterval(bgTick, 3000); }
  else if(QK_TIMER){ clearInterval(QK_TIMER); QK_TIMER = null; }
  if(name==='vlm'){ vlLoad(); vlState(); if(!VL_TIMER) VL_TIMER = setInterval(vlState, 4000); }
  else if(VL_TIMER){ clearInterval(VL_TIMER); VL_TIMER = null; }
  if(name==='solo'){ soloTick(); if(!SOLO_TIMER) SOLO_TIMER = setInterval(soloTick, 2000); }
  else if(SOLO_TIMER){ clearInterval(SOLO_TIMER); SOLO_TIMER = null; }
  if(name==='mon'){ monTick(); monModels(); }
}

/* ── 总刷新 ── */
async function refreshAll(){
  await Promise.allSettled([loadOverview(), loadQueue(), loadJob()]);
}
async function loadOverview(){
  try{
    const d = await J('/api/douyin/overview');
    $('outdir').textContent = d.out_dir || '—';
    const lk = d.login||{};
    const stt = d.stt_alive;
    $('p-stt').className = 'pill ' + (stt?'ok':'bad');
    $('p-stt').innerHTML = '<i class="dot"></i>STT ' + (stt?'在线':'离线');
    $('p-ck').className = 'pill ' + (lk.expired?'bad':(lk.has_cookie?'ok':'warn'));
    $('p-ck').innerHTML = '<i class="dot"></i>Cookie ' +
      (lk.has_cookie ? (lk.days_left!=null? lk.days_left+' 天':'有效') : '无');

    $('c-dl').textContent = d.no_srt>0 ? (d.videos+' ｜ 缺字 ' + d.no_srt) : d.videos;
    $('c-lib').textContent = d.videos;
    // 页签计数 = 页头徽章 = 向量库条目数。原来这里取 kb_analyzed（collection.db 老账），
    // 与页头 kb_total 不是一个来源 → 页头 38、页签 11。统一取 kb_total。
    $('c-kb').textContent = d.kb_total||0;

    $('ck-state').textContent = lk.has_cookie ?
      ('登录于 ' + (lk.updated||'—')) : '未导入';
    $('p-ck2').className = 'pill ' + (lk.expired?'bad':(lk.has_cookie?'ok':'warn'));
    $('p-ck2').innerHTML = '<i class="dot"></i>' +
      (lk.expired ? '已过期' : (lk.has_cookie ? '有效' : '无凭据'));
    $('ck-meta').textContent = lk.has_cookie ?
      ('到期 ' + (lk.expire||'—') + ' ｜ ' + lk.count + ' 条 ｜ ' + (lk.source||'')) : '';

    const b = $('btn-stt');
    if(b){ b.disabled = !!stt; b.textContent = stt ? 'STT 已在运行' : '启动 STT 服务'; }
    $('pill-kb').className = 'pill ' + (d.kb_total?'ok':'');
    $('pill-kb').innerHTML = '<i class="dot"></i>知识库 ' + (d.kb_total||0);
  }catch(e){ console.warn(e); }
  /* 顶栏理解模型灯（与底下的 vlm/state 同一真源） */
  try{
    const v = await J('/api/douyin/vlm/state');
    const pv = $('p-vlm-pill');   /* 2026-10-22 改名断开重名：原来 pill 与 pane 都叫 p-vlm */
    const model = v.model || '';
    pv.className = 'pill ' + (v.model_alive ? 'ok' : 'bad');
    pv.innerHTML = '<i class="dot"></i>理解 ' + (v.model_alive ? ('在线 · ' + esc(model)) : '离线');
  }catch(e){ /* 不影响主界面 */ }
  /* 同步徽章初值 */
  try{ if(!FS_TIMER) fsSyncTick(); }catch(e){}
}

/* ── 队列 ── */
const STATE_TXT = {wait:'待下载', running:'下载中', done:'已完成', failed:'失败'};
async function loadQueue(){
  try{
    const d = await J('/api/douyin/queue');
    $('q-state').textContent = JSON.stringify(d.counts||{});
    const items = d.items||[];
    if(!items.length){ $('qlist').innerHTML = '<div class="empty">队列是空的</div>'; return; }
    $('qlist').innerHTML = items.slice().reverse().map(i=>{
      const cls = i.state==='done'?'ok':(i.state==='failed'?'bad':(i.state==='running'?'warn':''));
      const v = i.video ? String(i.video).split('\\').pop() : '';
      const doneTxt = (i.state==='done' && i.no_speech) ? '完成·无字幕' : (STATE_TXT[i.state]||i.state||'—');
      const err = i.state==='failed' && i.error
        ? `<span class="n" style="color:var(--bad);max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(i.error)}">${esc(i.error)}</span>` : '';
      return `<div class="li">
        <span class="pill ${cls}"><i class="dot"></i>${doneTxt}</span>
        <span class="t" title="${esc(i.title)}">${esc((i.title||i.url||'').slice(0,90))}</span>
        ${err}
        <span class="n">${esc(i.added_at||'').slice(5,16)}</span>
      </div>`;
    }).join('');
  }catch(e){ console.warn(e); }
}
async function addLinks(){
  const t = $('links').value.trim();
  if(!t) return;
  const d = await post('/api/douyin/queue/add', {text:t});
  $('add-msg').innerHTML = d.ok
    ? `加入 ${d.added} 条` + (d.skipped?` ｜ <b>跳过 ${d.skipped} 条重复</b>`:'')
    : ('<span style="color:var(--bad)">'+(d.error||'失败')+'</span>');
  if(d.ok && d.added) $('links').value = '';
  loadQueue(); loadOverview();
}
async function clearQueue(){
  if(!confirm('清空队列？已下载的文件不受影响。')) return;
  await post('/api/douyin/queue/clear'); loadQueue();
}
function download(mode){
  post('/api/douyin/download',{mode}).then(d=>{
    if(!d.ok) alert(d.error||'启动失败'); else loadJob();
  });
}
function sttRetry(){ post('/api/douyin/stt_retry').then(d=>{
  if(!d.ok) alert(d.error||'启动失败'); else loadJob(); }); }
function sttStart(){ post('/api/douyin/stt_start').then(d=>{
  alert(d.note||d.error||''); loadOverview(); }); }
function stopJob(slot){
  // 带 slot = 只停那一条链路（dl / srt / vlm / kb）；不带 = 全停。
  // 改多槽后必须能分开停 —— 停下载不该顺手把正在跑的视频理解杀掉。
  post('/api/douyin/job/stop', slot?{slot:slot}:{}).then(()=>loadJob());
}

/* ── 登录 ── */
function toggleImport(){ const e=$('ck-import');
  e.style.display = e.style.display==='none'?'block':'none'; }
async function scanLogin(){
  $('ck-msg').textContent = '正在弹扫码窗口…（最多等 25 秒）';
  const d = await post('/api/douyin/login/scan');
  $('ck-msg').innerHTML = d.ok ? ('✅ '+(d.note||'窗口已弹出，请扫码'))
    : ('<span style="color:var(--bad)">'+(d.error||'失败')+'</span>');
}
async function checkLogin(){
  $('ck-msg').textContent = '正在真连抖音验证…';
  const d = await post('/api/douyin/login/check');
  $('ck-msg').innerHTML = d.ok
    ? ('✅ 登录有效' + (d.note?(' ｜ '+d.note):''))
    : ('<span style="color:var(--bad)">'+(d.error||'登录已失效，需要重新扫码')+'</span>');
  loadOverview();
}
async function importCookie(){
  const t = $('ck-json').value.trim();
  if(!t) return;
  $('ck-msg').textContent = '导入中…';
  const d = await post('/api/douyin/login/import',{text:t});
  $('ck-msg').innerHTML = d.ok ? `✅ 导入 ${d.count} 条` : ('<span style="color:var(--bad)">'+(d.error||'失败')+'</span>');
  loadOverview();
}

/* ── 任务 ── */
/* 2026-10-23：下载 / 转写 / 视频理解 各占一个槽位，允许同时跑。
   原来只有一个全局工位，视频理解占着，下载一按就被回一句「已有任务在跑」。
   这块负责把「现在到底有几条链路在跑」列清楚。 */
const SLOT_NAME = {dl:'下载', srt:'转写', vlm:'视频理解', kb:'知识库',
                   flow:'一键流水', other:'其他'};
function renderJobRuns(runs){
  const box = $('jobruns'); if(!box) return;
  if(!runs || runs.length===0){ box.innerHTML=''; return; }
  const head = runs.length>1
    ? `<div style="font-size:12px;color:var(--muted);margin:0 0 4px">
         ⚡ 并行链路 ${runs.length} 条 · 互不影响</div>`
    : '';
  box.innerHTML = head + runs.map(r=>{
    const nm = SLOT_NAME[r.slot] || r.slot;
    const stop = r.src==='flow' ? '' :
      `<button class="btn btn-sm" onclick="stopJob('${esc(r.slot)}')"
               title="只停「${esc(nm)}」这一条，不影响其他链路">停</button>`;
    return `<div style="display:flex;gap:8px;align-items:center;font-size:12.5px;
                        padding:2px 0;border-top:1px solid rgba(0,0,0,.05)">
      <span style="min-width:66px;color:var(--muted)">${esc(nm)}</span>
      <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
            title="${esc(r.label||'')}">${esc(r.label||'')}</span>
      <span style="color:var(--muted);white-space:nowrap">${Math.round(r.elapsed||0)}s</span>
      <span style="color:var(--muted);white-space:nowrap">${r.ok||0}/${r.total||0}</span>
      ${stop}
    </div>`;
  }).join('');
}
function toggleLog(){ const e=$('joblog');
  e.style.display = e.style.display==='none'?'block':'none'; if(e.style.display==='block') loadJob(); }
async function loadJob(){
  try{
    const j = await J('/api/douyin/job');
    const card = $('jobcard');
    if(!j.label){ card.style.display='none'; return; }
    card.style.display='block';
    $('job-label').textContent = j.label;
    $('job-time').textContent = j.running ? ('进行中 · ' + j.elapsed + 's') : '已结束';
    const pct = j.total ? Math.round(j.ok+j.fail)/j.total*100 : 0;
    $('jobbar').className = 'bar' + (j.running?' run':'');
    $('jobbar').firstElementChild.style.width = (j.running ? Math.max(4,pct) : (j.done?100:0)) + '%';
    $('jobmeta').textContent = `成功 ${j.ok} ｜ 失败 ${j.fail} ｜ 共 ${j.total||'?'}` +
      (j.rc!=null? (' ｜ 退出码 '+j.rc):'');
    // 2026-10-23：下载 / 转写 / 理解 现在各占一个槽，可以同时跑。
    // 这里把在跑的链路逐条列出来，每条有自己的「停」——只停自己那一条。
    renderJobRuns(j.jobs||[]);
    const log = (j.log||[]).join('\n');
    $('joblog').innerHTML = esc(log)
      .replace(/^(──.*──)$/gm,'<span class="y">$1</span>')
      .replace(/(✅|✓|完成|success: true)/g,'<span class="g">$1</span>')
      .replace(/(❌|失败|错误|Error|error)/g,'<span class="r">$1</span>');
    $('joblog').scrollTop = $('joblog').scrollHeight;
    if(j.running) setTimeout(loadJob, 1800);
    else { loadQueue(); loadOverview(); loadMedia(); }
  }catch(e){ console.warn(e); }
}

/* ── 视频库 ── */
async function loadMedia(){
  try{
    const d = await J('/api/douyin/outlist');
    MEDIA = d.items||[];
    const c = d.counts||{};
    $('lib-stat').textContent =
      `${c.videos||0} 个视频 ｜ ${c.with_srt||0} 个有字幕 ｜ ${c.dup||0} 个重复副本 ｜ ${mb(d.total_mb||0)}`;
    renderMedia();
  }catch(e){ $('vlist').innerHTML = '<div class="empty">加载失败</div>'; }
}
function renderMedia(){
  const q = ($('libq').value||'').toLowerCase();
  const rows = MEDIA.filter(m=>!q || (m.title||'').toLowerCase().includes(q));
  if(!rows.length){ $('vlist').innerHTML = '<div class="empty">没有匹配的视频</div>'; return; }
  $('vlist').innerHTML = rows.map((m,i)=>{
    const play = m.video_path ? ('/api/douyin/play?p='+encodeURIComponent(m.video_path)) : '';
    return `<div class="vrow" id="vr-${i}">
      <div class="vhead" onclick="toggleRow(${i})">
        <span class="caret">▶</span>
        <span class="vt">
          ${play ? `<a href="javascript:;" onclick="event.stopPropagation();playIn(${i})">${esc(m.title)}</a>`
                 : esc(m.title)}
          ${m.dup_of ? '<span class="tag" style="background:var(--warn-soft);color:var(--warn)">重复副本</span>' : ''}
          ${m.has_srt ? '' : '<span class="tag" style="background:var(--bad-soft);color:var(--bad)">缺字幕</span>'}
        </span>
        <span class="vm">${m.date||''} ｜ ${mb(m.mb)}</span>
      </div>
      <div class="vbody" id="vb-${i}"><div class="meta">展开中…</div></div>
    </div>`;
  }).join('');
}
function playIn(i){
  const m = MEDIA.filter(m=>!($('libq').value) ||
    (m.title||'').toLowerCase().includes($('libq').value.toLowerCase()))[i];
  if(!m) return;
  const el = $('vr-'+i); el.classList.add('open'); loadDetail(i);
  setTimeout(()=>{ const v = el.querySelector('video'); if(v) v.play().catch(()=>{}); }, 120);
}
async function toggleRow(i){
  const el = $('vr-'+i);
  if(el.classList.contains('open')){ el.classList.remove('open'); return; }
  el.classList.add('open'); loadDetail(i);
}
async function loadDetail(i){
  const m = MEDIA.filter(m=>!($('libq').value) ||
    (m.title||'').toLowerCase().includes($('libq').value.toLowerCase()))[i];
  if(!m) return;
  const box = $('vb-'+i);
  if(box.dataset.loaded === '1') return;
  box.innerHTML = '<div class="meta">读取详情…</div>';
  const d = await J('/api/douyin/media?p='+encodeURIComponent(m.video_path));
  if(!d.ok){ box.innerHTML = '<div class="meta">'+esc(d.error||'读取失败')+'</div>'; return; }
  box.dataset.loaded = '1';
  const play = '/api/douyin/play?p='+encodeURIComponent(m.video_path);
  let h = `<video controls preload="metadata" src="${play}"></video>`;
  h += `<div class="acts">
    <button class="btn btn-sm btn-primary" onclick="openFolder('${esc(m.video_path).replace(/\\/g,'\\\\')}')">📂 打开所在文件夹</button>`;
  if(m.srt_path) h += `<button class="btn btn-sm" onclick="copySrt('${esc(m.srt_path).replace(/\\/g,'\\\\')}')">📋 复制字幕路径</button>`;
  if(m.srt_path) h += `<button class="btn btn-sm" onclick="showSrt('${esc(m.srt_path).replace(/\\/g,'\\\\')}')">看字幕全文</button>`;
  h += `<a class="btn btn-sm" href="${play}" target="_blank">新窗口播放</a>`;
  h += `</div>`;
  h += `<div class="meta" style="margin-top:8px">
    文件 ${esc(d.video)} ｜ ${mb(d.mb)} ｜ ${d.srt_lines||0} 段字幕</div>`;
  if(d.kb){
    h += `<div class="okbox">✅ 已进知识库：<b>${esc(d.kb.title||'')}</b>
      ｜ ${d.kb.chunks} 个向量块
      ｜ <code>${esc(d.kb.note_path||'')}</code></div>`;
  } else if(d.srt_lines){
    h += `<div class="meta" style="margin-top:8px">字幕已就绪 —— 知识笔记由转写链自动写入 Obsidian（07-抖音知识库/01-原始采集），Wiki 整理器会自行吸收；本页不再重复入库。</div>`;
  }
  if(d.dups && d.dups.length){
    h += `<div class="warnbox">同内容副本 ${d.dups.length} 份（每个 ${d.dups.map(x=>mb(x.mb)).join(' / ')}）：
      ${d.dups.map(x=>esc(x.name)).join('、')}</div>`;
  }
  if(d.srt_text){
    h += `<div class="meta" style="margin-top:10px">字幕预览</div>
      <div class="srtbox">${esc(d.srt_text.slice(0,3000))}</div>`;
  }
  box.innerHTML = h;
}
async function showSrt(p){
  const d = await J('/api/douyin/srt?p='+encodeURIComponent(p));
  openDrawer('字幕全文', d.ok ? d.text : (d.error||'读取失败'));
}
/* 列表行「查看字幕」：先核实文件在不在，不存在就说清原因，不弹空抽屉。
   复用 showSrt 的读取通道（同一个 /api/douyin/srt），不另造一套。 */
function flSrt(p){
  if(!p){ toast('这条还没有字幕文件'); return; }
  showSrt(p);
}
/* 列表行「点标题」：本地有 mp4 就播放；没有就退到抖音原视频；两样都没有就说清原因。
   主人 2026-10-23：「已完成的条目，点标题要能播放」—— 所以标题不再直接跳抖音。 */
function flPlay(ev, vid){
  if(ev && ev.preventDefault) ev.preventDefault();
  var x = null;
  (FL.rows || []).forEach(function(r){ if(!x && r.video_id === vid) x = r; });
  if(!x){ toast('找不到这一条的数据'); return false; }
  if(x.play){ window.open(x.play, '_blank'); return false; }
  if(x.url){ toast('本地还没有 mp4，已打开抖音原视频'); window.open(x.url, '_blank'); return false; }
  toast('这一条既没有本地视频，也没有原链接');
  return false;
}
function openPath(p){
  navigator.clipboard.writeText(p);
  alert('路径已复制到剪贴板：\n' + p);
}
/* 真打开资源管理器并选中该文件（explorer /select） */
async function openFolder(p){
  const d = await post('/api/douyin/reveal', {p:p});
  if(!d.ok) alert(d.error || '打开失败');
}
/* 点一下就把字幕路径复制走（喂给别的 AI / 编辑器用） */
async function copySrt(p){
  try{ await navigator.clipboard.writeText(p); }
  catch(e){ alert('复制失败，路径：\n'+p); return; }
  toast('已复制字幕路径：' + p.split('\\').pop());
}
/* 轻提示，不弹窗打断 */
function toast(msg){
  let el = document.getElementById('toast');
  if(!el){ el = document.createElement('div'); el.id='toast';
    el.style.cssText = 'position:fixed;bottom:24px;left:50%;transform:translateX(-50%);'
      + 'background:oklch(22% 0.02 240);color:#fff;padding:9px 16px;border-radius:8px;'
      + 'font-size:12.5px;z-index:99;box-shadow:0 6px 22px rgba(0,0,0,.22);'
      + 'max-width:80vw;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
    document.body.appendChild(el); }
  el.textContent = msg;
  el.style.opacity = '1';
  clearTimeout(el._t);
  el._t = setTimeout(()=>{ el.style.transition='opacity .35s'; el.style.opacity='0'; }, 1900);
}

/* ── 知识库检索 ── */
async function searchKB(){
  const q = $('kbq').value.trim();
  if(!q) return;
  $('kbhits').innerHTML = '<div class="empty">搜索中…（首次会冷加载嵌入模型，约 10 秒）</div>';
  const mode = $('kbmode').value;
  const d = await J('/api/douyin/kb/search?q='+encodeURIComponent(q)+
                    '&mode='+mode+'&n=25');
  if(!d.ok){ $('kbhits').innerHTML = '<div class="empty">'+esc(d.error||'搜索失败')+'</div>'; return; }
  $('kb-hint').textContent = d.count + ' 条' + (d.degraded ? ' ｜ ' + d.degraded : '');
  if(!d.items.length){ $('kbhits').innerHTML = '<div class="empty">没找到相关内容</div>'; return; }
  $('kbhits').innerHTML = d.items.map(it=>`
    <div class="hit" onclick="hitDetail(${it.id})">
      <div class="ht">${esc(it.title||'(无标题)')}</div>
      <div class="hs">${esc(it.snippet||'')}</div>
      <div class="hm">相似度 ${it.sim} ｜ 关键词 ${it.kw} ｜ ${esc(it.folder||'')}
        ${it.video_path? ' ｜ 有本地视频':''}</div>
    </div>`).join('');
}
async function hitDetail(id){
  const d = await J('/api/douyin/kb/detail?id='+id);
  if(!d.ok) return;
  const it = d.item||{};
  let h = `<h3>${esc(it.title||'(无标题)')}</h3>
    <div class="meta">${esc(it.author||'—')} ｜ ${esc(it.collected||'')} ｜ ${esc(it.category||'')}</div>`;
  if(it.url) h += `<div style="margin-top:6px"><a href="${esc(it.url)}" target="_blank">原链接</a></div>`;
  if(it.note_path) h += `<div class="meta" style="margin-top:6px">笔记：<code>${esc(it.note_path)}</code></div>`;
  if(it.analysis_summary) h += `<h4>AI 分析</h4><div class="pane">${esc(it.analysis_summary)}</div>`;
  if(it.transcript) h += `<h4>逐字稿</h4><div class="pane">${esc(it.transcript)}</div>`;
  openDrawer('条目详情', h, true);
}
async function loadVec(){
  try{
    const s = await J('/api/douyin/kb/vec');
    if(!s.ok){ $('vec').innerHTML = '<div class="meta">知识库未就绪：'+esc(s.error||'')+'</div>'; return; }
    $('vec').innerHTML = `<div class="kpis">
      <div class="kpi ok"><div class="label">已入库</div><div class="value">${s.docs}</div></div>
      <div class="kpi"><div class="label">向量块</div><div class="value">${s.chunks}</div></div>
      <div class="kpi"><div class="label">Obsidian 笔记</div><div class="value">${s.obsidian_notes}</div></div>
      <div class="kpi ${s.embed_ok?'ok':'bad'}"><div class="label">嵌入链路</div>
        <div class="value" style="font-size:15px">${s.embed_ok?'可用':'不可用'}</div></div>
    </div>
    <div class="meta" style="margin-top:8px">
      模型 <code>${esc(s.model||'')}</code> · ${s.dim} 维 ｜ 库 <code>${esc(s.db||'')}</code>
      ｜ <code>${esc(s.obsidian||'')}</code>
    </div>`;
    $('c-kb').textContent = s.docs;
  }catch(e){ $('vec').innerHTML = '<div class="meta">体检失败</div>'; }
}
async function kbBuild(){
  if(!confirm('把产物目录里所有字幕灌进 Obsidian + 向量库？\n（按内容去重，可重复点）')) return;
  $('vec').innerHTML = '<div class="meta">灌库中…（每条一次嵌入调用）</div>';
  const d = await post('/api/douyin/kb/build',{});
  alert(d.ok ? `完成：扫描 ${d.scanned} 个字幕，入库 ${d.indexed}，跳过 ${d.skipped}，失败 ${d.failed}`
             : ('失败：'+(d.error||'')));
  loadVec();
}
async function openRoot(){
  const s = await J('/api/douyin/kb/vec');
  if(s.obsidian_root){ navigator.clipboard.writeText(s.obsidian_root);
    alert('Obsidian 目录已复制：\n'+s.obsidian_root); }
}

/* ── collection.db 台账（保留原有能力） ── */
async function loadKB(){
  const q = $('kbfilter').value.trim();
  const d = await J('/api/douyin/kb?q='+encodeURIComponent(q)+'&limit=200');
  if(!d.ok){ $('kblist').innerHTML = '<div class="empty">'+esc(d.error||'读取失败')+'</div>'; return; }
  $('kb-count').textContent = d.total + ' 条';
  if(!d.items.length){ $('kblist').innerHTML = '<div class="empty">没有匹配</div>'; return; }
  $('kblist').innerHTML = d.items.map(i=>`
    <div class="li" onclick="loadKbRow(${i.id})" style="cursor:pointer">
      <span class="pill ${i.status==='analyzed'?'ok':''}"><i class="dot"></i>${esc(i.status||'—')}</span>
      <span class="t" title="${esc(i.title)}">${esc((i.title||i.url||'').slice(0,80))}</span>
    </div>`).join('');
}
async function loadKbRow(id){
  const d = await J('/api/douyin/kb/detail?id='+id);
  if(!d.ok) return;
  hitDetail2(d.item);
}
function hitDetail2(it){
  let h = `<h3>${esc(it.title||'(无标题)')}</h3>
    <div class="meta">${esc(it.status||'')} ｜ 分析于 ${esc(it.analyzed_at||'—')}</div>`;
  if(it.url) h += `<div style="margin-top:6px"><a href="${esc(it.url)}" target="_blank">原链接</a></div>`;
  if(it.analysis_summary) h += `<h4>分析摘要</h4><div class="pane">${esc(it.analysis_summary)}</div>`;
  if(it.transcript) h += `<h4>逐字稿</h4><div class="pane">${esc(it.transcript)}</div>`;
  openDrawer('台账条目', h, true);
}
async function loadStats(){
  const d = await J('/api/douyin/kb/stats');
  if(!d.ok){ $('stats').innerHTML = '<div class="meta">'+esc(d.error||'')+'</div>'; return; }
  const chips = o => Object.entries(o||{}).map(([k,v])=>
    `<span class="tag">${esc(k)} ${v}</span>`).join('');
  $('stats').innerHTML = `<div class="meta">状态</div><div style="margin:4px 0 8px">${chips(d.by_status)}</div>
    <div class="meta">分类</div><div style="margin:4px 0 8px">${chips(d.by_category)}</div>
    <div class="meta">月份</div><div>${chips(d.by_month)}</div>`;
}
async function exportMD(){
  const d = await post('/api/douyin/kb/export',{});
  alert(d.ok ? ('已导出 '+d.count+' 条 →\n'+d.path) : ('失败：'+(d.error||'')));
}

/* ── 2026-10-20：挂机采集抽屉已删（选择全部+一键执行替代）——
   baFolders/baPreview/baStart/dlStart/dlKbOnly 一并移除；
   /api/douyin/batch/* 与 /api/douyin/dl/start 后端接口保留不动。 ── */
let DL_TIMER = null;
const DL_TXT = {new:'新下载', reuse:'已有·补库', album:'图集', partial:'半成品·缺字幕',
                fail:'失败', skip:'跳过'};
let DL_ALL = [], DL_FILTER = 'all', DL_Q = '';
function cpPath(p){
  try{ navigator.clipboard.writeText(p).then(()=>alert('已复制：\n'+p), ()=>prompt('手动复制：', p)); }
  catch(e){ prompt('手动复制：', p); }
}
function dlFilter(k){ DL_FILTER = k; dlRender(); }
function dlSearch(v){ DL_Q = (v||'').trim().toLowerCase(); dlRender(); }
function dlRender(){
  const box = $('dl-items');
  if(!box) return;
  const list = DL_ALL.filter(x=>{
    if(DL_FILTER==='done')  return x.state==='new' || x.state==='reuse';
    if(DL_FILTER==='bad')   return x.state==='partial' || x.state==='fail';
    if(DL_FILTER!=='all')   return x.state===DL_FILTER;
    return true;
  }).filter(x=> !DL_Q
      || String(x.title||'').toLowerCase().includes(DL_Q)
      || String(x.video_id||'').includes(DL_Q));
  if(!list.length){ box.innerHTML = '<div class="empty">没有符合筛选的条目。</div>'; return; }
  box.innerHTML = list.slice(0,500).map(x=>{
    const bad = x.state==='fail' || x.state==='partial';
    const cls = x.state==='fail' ? 'bad' : (x.state==='new' ? 'ok' : (bad ? 'warn' : ''));
    /* 逐条进度条：从 state/stage 反推四阶段走到哪（见 dlStage） */
    return `<div class="item ${cls}">
      <div class="t">${esc(String(x.title||'').slice(0,80))}</div>
      <div class="meta">${esc(DL_TXT[x.state]||x.state||'')} · ${esc(String(x.at||'').slice(5,16))}${x.kb_note?' · 已入库':''}${x.quality_actual?' · 画质 '+esc(String(x.quality_actual))+(x.quality_meets===false?'（未达请求档）':''):''}${x.err?' · '+esc(String(x.err).slice(0,60)):''}</div>
      <div style="margin-top:6px">${goBar(dlStage(x))}</div>
      <div class="row" style="margin-top:6px;gap:5px">${rowActs({
        video: String(x.video||''), srt: String(x.srt||''),
        url: String(x.url||(x.video_id?'https://www.douyin.com/video/'+x.video_id:''))
      })}</div>
    </div>`;
  }).join('');
}
/* ── 从现有字段反推四阶段（不新增后端字段，纯前端推导）──
   state/stage 的事实来源：挂机下载结果.json 的逐条 state 与 error_stage。
   partial + stt_unavailable  ⇒ 下载成了、字幕卡住（最常见的失败，必须看得见）。
   注意 `stage` 取自 state.stage，而 `x.stage` 是下载器的 error_stage —— 两者不同名，
   这里统一读 x.stage（后端已把 error_stage 落到 item["stage"]）。 */
function dlStage(x){
  const s = {dl:0, srt:0, vd:0, kb:0};
  const stg = String(x.stage||'');
  if (x.video) s.dl = 2;
  if (x.srt) s.srt = 2;
  if (x.vlm || x.vd_file) s.vd = 2;
  if (x.kb_note || x.kb) s.kb = 2;
  const st = String(x.state||'');
  if (st === 'new' || st === 'ok' || st === 'reuse') {
    if (s.dl !== 2) s.dl = 2;               // 这几种 state 都意味着视频已在磁盘
  } else if (st === 'partial') {
    if (stg === 'stt_unavailable' || stg === 'stt') s.srt = 3;   // 红：卡在字幕
    else if (s.dl !== 2) s.dl = 3;
  } else if (st === 'album') {
    s.dl = 3;                                // 图集：下载器不处理，红
  } else if (st === 'fail') {
    s.dl = 3;
  } else if (st === 'doing' || st === 'run') {
    s.dl = 1;                                // 处理中：斜纹
  }
  return s;
}
/* ── 整批总进度：转换成「四段各自走到哪」而不是单一百分比 ──
   每段进度 = 该段已完成条数 / 本次目标（分母用 target，没跑过就用 items 数）。
   正在跑的那一段给 doing（斜纹呼吸），使「现在卡在哪」一眼可见。 */
function dlOverall(st, cnt, target, done){
  const total = target || DL_ALL.length || 0;
  if (!total) return {dl:0, srt:0, vd:0, kb:0};
  const p = (n) => {
    const r = (n||0) / total;
    return r >= 1 ? 2 : (r > 0 ? 1 : 0);
  };
  // 下载段：新下载 + 磁盘已有 = 实际上「视频到手」的条数
  const dlN = (st.new||0) + (st.reuse||0);
  const out = {dl: p(dlN), srt: p(st.srt||cnt.srt), vd: p(st.vd||cnt.vd), kb: p(st.kb||0)};
  // 卡在字幕上（有 partial 且没在推进）→ 字幕段显红，主人一眼看到瓶颈
  if ((cnt.partial||0) > 0 && (st.srt||0) === 0) out.srt = 3;
  return out;
}
/* ── 「正在做什么」：读逐条状态，列出还没走完的，红=卡住 ── */
function dlNowHtml(){
  const rows = (DL_ALL||[]).slice(0, 6);
  if (!rows.length) return '<div class="meta">还没有跑过。设好参数点「开始下载」，这里会逐条显示它正在做什么。</div>';
  const tail = (DL_ALL||[]).length > 6
    ? `<div class="meta" style="margin-top:3px">…另有 ${DL_ALL.length-6} 条，见下方列表</div>` : '';
  return rows.map(x => {
    const stg = String(x.stage||'');
    const st  = String(x.state||'');
    let tag = 'dl', cls = 's', txt = '下载';
    if (st === 'partial' && (stg === 'stt_unavailable' || stg === 'stt')) {
      tag = 'srt'; cls = 's err'; txt = '字幕卡住';
    } else if (st === 'album' || st === 'fail') {
      tag = 'dl'; cls = 's err'; txt = st === 'album' ? '图集跳过' : '失败';
    } else if (x.kb_note) {
      tag = 'kb'; cls = 's ok'; txt = '已入库';
    } else if (st === 'new' || st === 'reuse') {
      tag = 'dl'; cls = 's ok'; txt = st === 'reuse' ? '已有文件' : '已下载';
    }
    return `<div class="row">
      <span class="t">${esc(String(x.at||'').slice(11,19) || '--:--:--')}</span>
      <span class="${cls}">${esc(txt)}</span>
      <span class="r" title="${esc(String(x.title||''))}">${esc(String(x.title||'(无标题)').slice(0,42))}</span>
      ${stg?`<span class="stg">${esc(stg)}</span>`:''}
    </div>`;
  }).join('') + tail;
}
/* ── 进度板（迅雷式）2026-10-22 ──
   一条视频一行，下载/转写/理解/入库 四格各自一条进度条。
   真值口径：产物在盘上=100%，不在=0%；只有"正在跑"那格是按已用时估算（显示 ~）。 */
var BD_TIMER = null;
function bdCell(st){
  if(!st) return '<span class="meta">—</span>';
  const cls = st.state==='done' ? '' : (st.state==='run' ? 'run'
            : (st.state==='fail' ? 'fail' : (st.state==='skip' ? 'skip' : 'wait')));
  const pct = Math.max(0, Math.min(100, Math.round(st.pct||0)));
  const w = st.state==='done' ? 100 : (st.state==='skip' ? 100 : pct);
  const lbl = st.state==='done' ? '✓ 完成'
            : st.state==='skip' ? '免做'
            : st.state==='run' ? ('~'+pct+'%')
            : st.state==='fail' ? '失败' : '—';
  return '<div class="bdbar '+cls+'" title="'+esc(st.hint||'')+'"><i style="width:'+w+'%"></i><b>'+lbl+'</b></div>';
}

/* 清理视频（2026-10-22，主人选 A）：
   四步全做完的删 mp4，只留字幕/理解稿/知识稿；「只点过下载」的不满足四步，自然删不到。
   先出清单（可删 N 条 / 释放 X MB），确认后才真删 —— 删了回不来。 */
async function bdCleanup(){
  let p;
  try{ p = await post('/api/douyin/cleanup/plan', {}); }catch(e){ alert('读清单失败：'+e); return; }
  if(!p.ok){ alert('读清单失败：'+(p.error||'')); return; }
  if(!p.del_n){ alert('没有可删的：四步全做完的都已经清过了。\n（保留 '+p.hold_n+' 条：字幕/理解稿/知识稿还有缺的）'); return; }
  const head = p.del.slice(0,12).map(function(x){ return '· '+x.title.slice(0,34)+'  '+x.mb+'MB'; }).join('\n');
  const ok = confirm('可删 '+p.del_n+' 条，释放约 '+p.freed_mb+' MB。\n只删 mp4，字幕、理解稿、知识稿全部保留。\n保留 '+p.hold_n+' 条（内容物不全 / 在保留名单）。\n\n前几条：\n'+head+'\n\n确定删除？删了回不来。');
  if(!ok) return;
  let r;
  try{ r = await post('/api/douyin/cleanup/apply', {apply:true}); }catch(e){ alert('执行失败：'+e); return; }
  alert('已删 '+r.deleted_n+' 条，释放 '+r.freed_mb+' MB。\n删前复核不通过、留下的：'+(r.held||[]).length+' 条\n失败：'+(r.failed_n||0)+' 条');
  bdLoad();
}

/* 手动拉起视觉后端（点运行本来就会自动拉，这里留一个显式入口） */
async function bdVlmUp(){
  try{
    const r = await post('/api/douyin/vlm/up', {});
    alert(r.ok ? '视觉后端已就绪：'+(r.backend||'') : '没拉起来：'+((r.up||{}).error||(r.up||{}).note||'未知'));
    bdLoad();
  }catch(e){ alert('失败：'+e); }
}
async function bdLoad(){
  const box = $('bd-rows'); if(!box) return;
  let d;
  try{ d = await J('/api/douyin/board/state?limit=40'); }catch(e){ d = {ok:false,error:String(e)} }
  if(!d.ok){ $('bd-sum').textContent = '读取失败：'+(d.error||''); return; }
  const s = d.svc||{};
  const setPill = (id, ok, txt)=>{
    const el = $(id); if(!el) return;
    el.className = 'pill ' + (ok?'ok':'bad');
    el.innerHTML = '<i class="dot"></i>'+txt;
  };
  setPill('bd-stt', !!s.stt, '字幕服务 '+(s.stt?'在线':'离线'));
  setPill('bd-vlm', !!s.vlm, '视觉后端 '+(s.vlm?'在线':'离线 · 理解跑不了'));
  $('bd-sum').textContent = '共 '+d.rows.length+' 条 ｜ 正在跑 '+d.running+' ｜ 四步全完 '+d.full+' ｜ '+d.at;

  if(!d.rows.length){ box.innerHTML = '<tr><td colspan="8" class="meta" style="padding:14px">还没有处理过的视频</td></tr>'; return; }
  box.innerHTML = d.rows.map((r,i)=>{
    const t = (r.title||'').trim();
    const full = r.done>=4;
    return '<tr'+(r.live?' style="background:color-mix(in oklch,var(--fg,#111) 4%,var(--surface,#fff))"':'')+'>'
      + '<td class="meta">'+(i+1)+(r.live?'<div class="sub2">跑</div>':'')+'</td>'
      + '<td><span class="ttl" title="'+esc(t)+'">'+esc(t)+'</span>'
      +   '<span class="sub2">'+esc(r.folder||'')+' ｜ '+esc(r.updated_at||'')+' ｜ '+esc(r.aid)+'</span></td>'
      + '<td>'+bdCell(r.dl)+'</td>'
      + '<td>'+bdCell(r.srt)+'</td>'
      + '<td>'+bdCell(r.vlm)+'</td>'
      + '<td>'+bdCell(r.kb)+'</td>'
      + '<td class="'+(full?'bddone4':'meta')+'">'+r.done+' / 4</td>'
      /* 操作列：复用收藏视频卡同一个 rowActs()，五个按钮恒定在位、缺文件置灰并写明原因。
         video_path / srt_path / url 都来自后端台账里该条的真实绝对路径与 aweme_id，不猜不拼。 */
      + '<td class="bdacts">'+rowActs({
            video: r.video_path||'', srt: r.srt_path||'', url: r.url||''
          })+'</td>'
      + '</tr>';
  }).join('');
}
function bdStart(){
  bdLoad();
  if(!BD_TIMER) BD_TIMER = setInterval(()=>{
    const f = $('bd-fold');
    if(f && f.open) bdLoad();          /* 抽屉收起就不刷，省请求 */
  }, 2000);
}

async function dlState(){  try{
    const d = await J('/api/douyin/dl/state');
    const r = d.result||{}, st = r.stat||{}, cnt = d.counts||{};
    const done = r.done||0, target = r.target||0;
    DL_ALL = (r.items||[]).slice().reverse();
    const flag = $('dl-run');
    if(flag){ flag.className = 'pill ' + (d.running?'ok':''); 
      flag.innerHTML = '<i class="dot"></i>' + (d.running?'正在跑':'空闲'); }
    $('dl-stat').innerHTML = `<div class="kpis">
      <div class="kpi"><div class="label">本次目标</div><div class="value">${target||0}</div></div>
      <div class="kpi ok"><div class="label">已处理</div><div class="value">${done||0}</div></div>
      <div class="kpi ok"><div class="label">新下载</div><div class="value">${st.new||0}</div></div>
      <div class="kpi"><div class="label">磁盘已有</div><div class="value">${st.reuse||0}</div></div>
      <div class="kpi ok"><div class="label">已进知识库</div><div class="value">${st.kb||0}</div></div>
      <div class="kpi warn"><div class="label">缺字幕</div><div class="value">${cnt.partial||0}</div></div>
      <div class="kpi ${cnt.fail?'warn':''}"><div class="label">失败</div><div class="value">${cnt.fail||0}</div></div>
      <div class="kpi"><div class="label">台账累计</div><div class="value">${d.ledger||0}</div></div>
    </div>
    <div class="meta" style="margin-top:8px">${d.running?'正在下':'最近一行'}：${esc(String(d.cur||'（无记录）').slice(0,150))}</div>
    <div class="meta">日志 ${esc(d.log||'—')} · 结果文件：${r.folder?('收藏夹 '+esc(r.folder)):'—'}</div>
    <div style="margin-top:9px">${goBar(dlOverall(st, cnt, target, done))}</div>
    <div class="gonow" id="dl-now" style="margin-top:9px">${dlNowHtml()}</div>`;
    const bar = $('dl-bar');
    if(bar){ bar.style.display='none'; }   // 旧细条已被归并进度条取代
    // 收藏夹清单 + 下拉补全
    const fs2 = d.folders||[];
    $('dl-folders').innerHTML = fs2.length ? fs2.map(f=>`
      <div class="item"><div class="t">${esc(f.name)}</div>
        <div class="meta">${f.n} 条${f.last?' · 最近 '+esc(String(f.last).slice(0,10)):''}</div></div>`).join('')
      : `<div class="empty">${esc(d.folders_err||'读不到收藏夹清单')}</div>`;
    const sel = $('dl-folder');
    if(sel && fs2.length && sel.dataset.filled!=='1'){
      sel.dataset.filled = '1';
      const keep = sel.value;
      sel.innerHTML = fs2.map(f=>`<option value="${esc(f.name)}">${esc(f.name)}（${f.n}）</option>`).join('');
      sel.value = [...sel.options].some(o=>o.value===keep) ? keep : (fs2[0]||{}).name;
    }
    // 筛选条
    const chip = (k,label,n)=>`<button class="btn btn-sm ${DL_FILTER===k?'btn-primary':''}" onclick="dlFilter('${k}')">${label} ${n}</button>`;
    $('dl-chips').innerHTML = chip('all','全部',DL_ALL.length)
      + chip('done','已就绪',(cnt.new||0)+(cnt.reuse||0))
      + chip('partial','缺字幕',cnt.partial||0)
      + chip('fail','失败',cnt.fail||0)
      + chip('album','图集',cnt.album||0)
      + `<input id="dl-q" placeholder="在下载列表里搜标题 / 编号" value="${esc(DL_Q)}" oninput="dlSearch(this.value)" style="max-width:190px" />`;
    dlRender();
  }catch(e){
    $('dl-stat').innerHTML = '<div class="meta">读取失败：'+esc(e&&e.message||e)+'</div>';
    const f = $('dl-run'); if(f){ f.className='pill'; f.innerHTML='<i class="dot"></i>读不到'; }
  }
}
async function dlStt(){
  $('dl-stt').innerHTML = '检测中…';
  try{
    const c = await J('/api/douyin/overview');
    const ok = !!c.stt_alive;
    $('dl-stt').innerHTML = `<span class="pill ${ok?'ok':'warn'}"><i class="dot"></i>`
      + (ok?'字幕服务在线':'字幕服务离线') + ' · 端口 ' + (c.stt_port||9977) + '</span>'
      + `<div class="meta" style="margin-top:6px">磁盘视频 ${c.videos||0} 个 · 有字幕 ${c.srt||0}`
      + ` · 缺字幕 ${c.no_srt||0} · 知识稿 ${c.kb_total||0} 篇（待整理 ${c.kb_pending||0}）</div>`;
  }catch(e){ $('dl-stt').innerHTML = '检测失败：'+esc(e&&e.message||e); }
}
function dlTick(now){
  if(DL_TIMER) clearInterval(DL_TIMER);
  dlState();
  DL_TIMER = setInterval(dlState, 5000);
}

/* ── 逐字稿工作流 ── */
let WF_ID = null;
/* 2026-10-18：豆包逐字稿流程按主人指令移除 —— 历史任务里的 doubao 计数
   只是旧任务的记录，展示层保留标签定义以免老记录渲染成空白。 */
const STAGE_TXT = {doubao:'豆包(历史)', stt:'下载+STT', kb:'进知识库'};
const ITEM_CLS = {pending:'', running:'warn', done:'ok', failed:'bad', skipped:''};
const ITEM_TXT = {pending:'排队', running:'进行中', done:'完成', failed:'失败', skipped:'跳过'};

async function tbCheck(){
  $('tb-box').innerHTML = '<div class="meta">检测中…</div>';
  try{
    const d = await J('/api/douyin/tabbit');
    const el = $('p-tb');
    if(d.ok){
      el.className = 'pill ' + (d.is_tabbit?'ok':'warn');
      el.innerHTML = '<i class="dot"></i>' + (d.is_tabbit?'Tabbit 已连':'浏览器已连');
    } else {
      el.className = 'pill bad'; el.innerHTML = '<i class="dot"></i>浏览器未连';
    }
    const th = $('tb-hint');   /* tb-hint 原在已删的采集设置抽屉里，null 安全 */
    if(th) th.style.display = d.ok ? 'none' : 'block';
    if(!d.ok && th){
      const pt = (d.port == null ? 9333 : d.port);
      const tried = (d.tried && d.tried.length) ? d.tried.join(' / ') : pt;
      $('tb-hint').innerHTML = `<b>接不上浏览器。</b>端口 ${pt} 上没有可控制的浏览器。
        <div class="meta" style="margin-top:6px">
          实际试过的端口：${tried}<br/>
          完全退出 Tabbit 后，用这条命令重开（复制即可）：</div>
        <div style="margin-top:6px"><code style="user-select:all">${esc(d.hint||'').replace(/^[\s\S]*?：\s*/,'') || ('"'+esc(d.exe||'')+'" --remote-debugging-port='+pt)}</code></div>`;
    }
    $('tb-box').innerHTML = d.ok ? `
      <div class="kpis">
        <div class="kpi ${d.is_tabbit?'ok':'warn'}"><div class="label">浏览器</div>
          <div class="value" style="font-size:14px">${esc((d.browser||'').slice(0,26))}</div></div>
        <div class="kpi"><div class="label">标签页</div><div class="value">${d.pages||0}</div></div>
        <div class="kpi ${d.douyin_tab?'ok':''}"><div class="label">抖音标签</div>
          <div class="value" style="font-size:15px">${d.douyin_tab?'有':'无'}</div></div>
      </div>
      <div class="meta" style="margin-top:8px">端口 ${(d.port==null?9333:d.port)}${d.is_tabbit?'（Tabbit）':''} ｜ ${esc((d.ua||'').slice(0,90))}</div>
      ${(d.titles||[]).length? '<div class="meta" style="margin-top:6px">当前标签：'+
        d.titles.map(t=>esc(t.title)).join(' ｜ ')+'</div>' : ''}`
      : '<div class="meta">按上面的命令重启浏览器后，点「检查浏览器连接」。</div>';
  }catch(e){ $('tb-box').innerHTML = '<div class="meta">检测失败</div>'; }
}
async function doubaoLogin(){
  /* 2026-10-18：豆包流程已废弃 —— 这个按钮从 UI 移除；函数保留成空壳，
     防止历史书签/旧标签页还挂着这个调用时报 ReferenceError。 */
  toast('豆包流程已按指令移除；登录态只看抖音');
}
function wfStart(mode){
  const t = $('wf-text').value.trim();
  if(!t) return alert('先粘贴分享文本');
  post('/api/douyin/wf/start', {
    text:t, mode:mode, folder:$('wf-folder').value.trim()||'ai',
    timeout: +(($('wf-timeout')||{}).value)||240,
  }).then(d=>{
    if(!d.ok) return alert(d.error||'启动失败');
    WF_ID = d.job.id;
    $('wf-text').value = '';
    $('wf-actions').style.display='flex';
    wfTick();
  });
}
async function wfList(){
  const d = await J('/api/douyin/wf/list');
  const js = d.jobs||[];
  $('wf-jobs').innerHTML = js.length ? js.map(j=>{
    const c = j.counts||{};
    return `<div class="li" onclick="wfOpen('${j.id}')" style="cursor:pointer">
      <span class="pill ${j.state==='done'?'ok':(j.state==='running'?'warn':'')}">
        <i class="dot"></i>${esc(j.state)}</span>
      <span class="t">${esc(j.label||j.id)}</span>
      <span class="n">完成 ${c.done||0}｜STT ${c.stt||0}｜败 ${c.failed||0}</span>
    </div>`;
  }).join('') : '<div class="empty">还没有历史</div>';
}
async function wfOpen(id){ WF_ID = id; $('wf-actions').style.display='flex'; wfTick(); }
async function wfStop(){
  if(!WF_ID) return;
  await post('/api/douyin/wf/stop',{id:WF_ID});
  setTimeout(wfTick, 800);
}
async function wfTick(){
  if(!WF_ID) return;
  const d = await J('/api/douyin/wf/get?id='+encodeURIComponent(WF_ID));
  if(!d.ok){ $('wf-stat').textContent = d.error||''; return; }
  const j = d.job, c = d.counts||{};
  const total = (j.items||[]).length;
  const done = (c.done||0)+(c.failed||0)+(c.skipped||0);
  $('wf-stat').textContent = `${j.state} ｜ ${done}/${total} ｜ 本地 ${c.stt||0} ｜ 失败 ${c.failed||0}`;
  $('wf-bar').style.display='block';
  $('wf-bar').className = 'bar' + (j.state==='running'?' run':'');
  $('wf-bar').firstElementChild.style.width = (total? Math.round(done/total*100):0)+'%';

  $('wf-items').innerHTML = (j.items||[]).map((it,i)=>{
    const st = it.stage||{};
    const chips = Object.keys(STAGE_TXT).map(k=>{
      const v = st[k];
      if(!v) return '';
      const col = v==='ok'?'ok':(v==='fail'?'bad':'warn');
      return `<span class="pill ${col}">${STAGE_TXT[k]}</span>`;
    }).join('');
    const last = (it.log||[]).slice(-1)[0];
    return `<div class="li" title="${esc(it.raw||'')}">
      <span class="pill ${ITEM_CLS[it.state]||''}"><i class="dot"></i>${ITEM_TXT[it.state]||it.state}</span>
      <span class="t">${esc(it.title||'')}
        ${chips?'<span style="margin-left:6px">'+chips+'</span>':''}
        ${last?'<div class="meta" style="margin-top:2px">'+esc(last.t+' '+last.msg).slice(0,110)+'</div>':''}
      </span>
      <span class="n">${it.chars?it.chars+'字':''}${it.note_path?' ✅':''}</span>
    </div>`;
  }).join('') || '<div class="empty">没有条目</div>';

  if(j.state==='running'||j.state==='queued') setTimeout(wfTick, 2500);
  else { wfList(); loadMedia(); loadVec(); }
}
async function favLoad(){
  const d = await J('/api/douyin/batch/fav');
  $('tb-box').innerHTML = d.ok ? `<div class="kpis">
    <div class="kpi"><div class="label">收藏夹</div><div class="value">${d.folders}</div></div>
    <div class="kpi"><div class="label">已索引 vid</div><div class="value">${d.vids}</div></div>
    <div class="kpi"><div class="label">已采口令</div><div class="value">${d.share}</div></div>
    <div class="kpi warn"><div class="label">待采</div><div class="value">${d.todo}</div></div>
  </div><div class="meta" style="margin-top:8px">${esc(d.db||'')}</div>`
  : `<div class="meta">${esc(d.error||'读不到')}</div>`;
}

/* ── 抽屉 ── */
function openDrawer(title, html, raw){
  $('dbox').innerHTML = raw ? html
    : `<h3>${esc(title)}</h3><div class="pane">${esc(html)}</div>`;
  $('drawer').classList.add('on');
}
function closeDrawer(){ $('drawer').classList.remove('on'); }
document.addEventListener('keydown', e=>{ if(e.key==='Escape') closeDrawer(); });

/* ── 启动 ── */
/* ── 单独处理（外部视频：转字幕 + 画面理解，各出一份文件）──
   主人 2026-10-12：给一个视频路径 → 线性跑两个模型 → 两文件同放一个文件夹
   文件夹 = 视频同路径下、以视频文件名命名。不拼文件、不加 AI。*/
let SOLO = {};
let SOLO_TIMER = null;   /* 单独处理页开着时 2 秒刷一次进度；切走就停 */

async function soloTick(){
  try{
    const d = await J('/api/douyin/solo/state');
    SOLO = d || {};
    soloRender();
  }catch(e){ /* 拉不到就保持原样，不刷屏报错 */ }
}

function soloFmtSize(kb){
  if(!kb) return '';
  return kb >= 1024 ? (kb/1024).toFixed(1)+' MB' : kb.toFixed(1)+' KB';
}

function soloRender(){
  const d = SOLO, run = $('solo-run');
  if(run){
    run.className = 'pill' + (d.running ? ' warn' : '');
    run.innerHTML = '<i class="dot"></i>' + (d.running ? '运行中' : '空闲');
  }

  /* ── 真进度条（主人 2026-10-12：「压根就没有动静，要么就是好了，要么就是没好」）
     三态：正在跑 = 流动条 + 百分比；心跳停 = 琥珀色「已停 N 分钟」；未跑 = 灰色。
     数据来自 数据\单独处理结果.json 的 pct / phase / step / frames —— 后端逐帧逐批写。 */
  const wrap = $('solo-prog');
  if(wrap){
    const p  = Math.max(0, Math.min(100, Number(d.pct||0)));
    const br = $('solo-prog-bar'), tx = $('solo-prog-txt'), sub = $('solo-prog-sub');
    if(d.running){
      wrap.style.display = '';
      if(br){
        br.style.width = Math.max(2, p) + '%';
        br.className = 'prog-fill live';
        br.style.background = '';
      }
      if(tx) tx.innerHTML = '<b>' + p.toFixed(1) + '%</b> · ' + esc(d.step || '处理中');
      if(sub){
        const bits = [];
        if(d.phase === 'frames' || (d.frames && d.frames_max))
          bits.push('抽帧 ' + (d.frames||0) + '/' + (d.frames_max||0));
        if(d.vlm_batches) bits.push('看图 第 ' + (d.vlm_batch||0) + '/' + d.vlm_batches + ' 批');
        if(d.phase === 'stt' && d.stt_pct != null) bits.push('字幕 ' + d.stt_pct + '%');
        if(d.dur_s) bits.push('片长 ' + Math.round(d.dur_s) + ' 秒');
        if(d.target_frames) bits.push('计划抽 ' + d.target_frames + ' 帧');
        sub.textContent = bits.join(' ｜ ');
      }
    }else if(d.pct === 100 || d.finished){
      wrap.style.display = '';
      if(br){ br.style.width = '100%'; br.className='prog-fill'; br.style.background = d.error ? '#f59e0b' : '#22c55e'; }
      if(tx) tx.innerHTML = d.error ? '⚠️ 跑完了，但有失败' : '✅ 100% · 已完成';
      if(sub) sub.textContent = d.finished ? ('结束于 ' + d.finished) : '';
    }else{
      wrap.style.display = 'none';
    }
  }

  const msg = $('solo-msg');
  if(msg){
    let h = '';
    if(d.running) h += '⏳ ' + (d.step||'处理中') + '……（长视频慢，耐心等）';
    if(d.error)   h += (h?'<br>':'') + '❌ ' + d.error;
    if(d.srt_note) h += (h?'<br>':'') + 'ℹ️ ' + d.srt_note;
    if(!h) h = d.out ? '✅ 上一次已完成' : '';
    msg.innerHTML = h;
  }
  const out = $('solo-out');
  if(out){
    if(d.out){
      const marks = [];
      marks.push(d.srt_ok ? ('字幕 ✅ '+soloFmtSize(d.srt_kb)) : '字幕 —');
      marks.push(d.vlm_ok ? ('画面理解 ✅ '+soloFmtSize(d.vlm_kb)) : '画面理解 —');
      out.innerHTML = '📁 ' + d.out + '<br><span style="color:var(--muted)">'
                    + marks.join(' ｜ ') + '</span>';
    }else{
      out.textContent = '还没有处理过 —— 上面填好路径，点「开始处理」';
    }
  }
  const fl = $('solo-files');
  if(fl){
    const fs = d.files || [];
    fl.innerHTML = fs.length
      ? fs.map(f=>'<div class="row" style="padding:5px 8px;border-bottom:1px solid var(--border)">'
                  +'<span style="font-family:var(--font-mono);font-size:11.5px">'+esc(f)+'</span></div>').join('')
      : '<div class="empty">目录里还没有文件</div>';
  }
}

function esc(s){
  return String(s==null?'':s).replace(/[&<>"']/g, c=>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function soloStart(opt){
  const v = ($('solo-path')||{}).value || '';
  if(!v.trim()){ alert('先填视频的完整路径'); return; }
  const body = Object.assign({video:v.trim()}, opt||{});
  const msg = $('solo-msg');
  if(msg) msg.innerHTML = '正在启动……';
  try{
    const r = await J('/api/douyin/solo/start','POST',body);
    if(!r.ok && msg) msg.innerHTML = '❌ ' + (r.error||'启动失败');
    if(r.ok && msg) msg.innerHTML = '✅ 已启动，产物目录：<br>' + esc(r.out||'');
    setTimeout(soloTick, 800);
  }catch(e){
    if(msg) msg.innerHTML = '❌ ' + e.message;
  }
}

async function soloOpen(){
  if(!SOLO.out){ alert('还没有产物目录'); return; }
  const r = await J('/api/douyin/solo/open?path='+encodeURIComponent(SOLO.out));
  if(!r.ok) alert(r.error||'打不开');
}

function soloCopyPath(){
  if(!SOLO.out){ alert('还没有产物目录'); return; }
  navigator.clipboard.writeText(SOLO.out).then(
    ()=>{ const m=$('solo-msg'); if(m) m.innerHTML='📋 路径已复制'; },
    ()=>{ alert(SOLO.out); });
}

/* ── 处理监控台（主人 2026-10-12：要一个能盯整个流程的页面）──
   队列归 `单独处理台.py` 管，网页只读 + 走接口入队。
   2 秒轮询一次；模型体检 30 秒一次（它要连两个服务，别刷太勤）。*/
let MON = {}, MONM = {}, MON_T = null;

async function monTick(){
  try{
    const d = await J('/api/douyin/mon/state');
    MON = d || {};
    monRender();
  }catch(e){ /* 拉不到就保持原样，不刷屏报错 */ }
}

async function monModels(){
  const stt=$('mon-stt'), vlm=$('mon-vlm'), gpu=$('mon-gpu'), bar=$('mon-gpu-bar'), warn=$('mon-warn');
  try{
    const d = await J('/api/douyin/mon/models');
    MONM = d || {};
    if(stt) stt.innerHTML = (d.stt&&d.stt.ok ? '🟢 ' : '🔴 ') + esc((d.stt||{}).msg||'');
    if(vlm){
      const V = d.vlm||{};
      let h = (V.ok?'🟢 ':'🔴 ') + esc(V.msg||'');
      if((V.models||[]).length) h += '<br><span style="color:var(--muted);font-size:11.5px">可用：'+esc(V.models.join(' · '))+'</span>';
      if((V.running||[]).length) h += '<br><span style="color:var(--muted);font-size:11.5px">正在跑：'+esc(V.running.map(r=>r.name+'（'+r.vram_mb+'MB）').join(' · '))+'</span>';
      vlm.innerHTML = h;
    }
    const G = d.gpu||{};
    if(gpu){
      gpu.innerHTML = (G.total_mb ? (G.used_mb+' / '+G.total_mb+' MB（剩 '+G.free_mb+' MB）')
                                  : '读不到 nvidia-smi');
    }
    if(bar && G.total_mb){
      bar.style.width = Math.min(100, G.pct||0) + '%';
      bar.style.background = (G.pct>=90 ? '#ef4444' : G.pct>=75 ? '#f59e0b' : '#22c55e');
    }
    if(warn){
      const free = G.free_mb||0;
      warn.innerHTML = (!G.total_mb) ? ''
        : (free < 2000
           ? '⚠️ <b>显存不够</b>：只剩 '+free+' MB。转字幕的模型要装进显卡，装不进的服务会「秒回空结果、一声不吭」——看起来像坏了，其实是没地方放。把别的吃显存的软件关掉再试。'
           : '显存还够跑（剩 '+free+' MB）。');
    }
  }catch(e){
    if(stt) stt.textContent = '🔴 体检接口不通：' + e.message;
  }
}

function monRender(){
  const D = MON, W = D.worker||{};
  const beat = $('mon-beat');
  if(beat){
    beat.className = 'pill' + (W.alive ? '' : ' warn');
    /* ⚠️ 2026-10-13 修「页面显示在线、其实早死了」：
       以前只看心跳文件上的 alive 字段，工人被杀后那个字段一直挂着 true，
       页面于是显示「工人运行中」，主人看到的是「完全没反应也不报错」。
       现在后端同时验 PID 是否还在进程表里（_mon_state 的 _pid_alive），
       这里如实显示后端给的结论 + note。 */
    beat.innerHTML = '<i class="dot"></i>' + (W.alive
      ? ('工人运行中' + (W.age!=null ? '（心跳 '+W.age+'s）' : '') + (W.pid ? ' · PID '+W.pid : ''))
      : ('⛔ ' + (W.note || '工人未启动')));
  }
  const st = D.stat||{};
  const sp = $('mon-stat');
  if(sp){
    /* 「第 K/N 条」—— 2026-10-13 主人问「单文件和文件夹流程不一样」时缺的就是这一块。
       单个视频时页面只有「本条第几批」；批处理时真正要回答的是
       **「一百二十六条做到第几个了、还剩多久」**。

       口径以后端 `overall` 为准（后端算，前端不自己数）—— 前端自己数过一版，
       跟队列里那条「处理中」对不上，K 会跳。 */
    const O = D.overall || {};
    const total = (O.n!=null ? O.n : (D.total||0));
    const done  = (O.done)||0;
    const fail  = (O.failed)||0;
    const run   = (O.running)||0;
    const queue = (O.queued)||0;
    const idx   = (O.k!=null ? O.k : Math.min(total, done + fail + run));
    let h = '<i class="dot"></i>';
    if(total > 1){
      h += '<b>第 ' + idx + ' / ' + total + ' 条</b>（已完成 ' + done
         + (fail ? ' · 失败 ' + fail : '')
         + ' · 待跑 ' + queue + '）';
    }else{
      h += '共 ' + total + ' ｜ 排队 ' + queue + ' ｜ 运行 ' + run
         + ' ｜ 完成 ' + done + (fail ? ' ｜ 失败 ' + fail : '');
    }
    sp.innerHTML = h;

    // 总进度条（批处理时才有意义）
    const gb = $('mon-global-bar');
    if(gb){
      const gp = (O.pct!=null ? O.pct : (total ? ((done + fail) / total * 100) : 0));
      gb.style.width = gp.toFixed(1) + '%';
      gb.parentNode.style.display = (total > 1) ? '' : 'none';
      const gt = $('mon-global-txt');
      if(gt){
        const rest = total - done - fail - run;
        gt.textContent = gp.toFixed(0) + '%（还剩 ' + Math.max(0, rest) + ' 条）';
      }
    }
  }

  // 正在跑的那条：大进度条
  const card = $('mon-cur-card'), C = D.cur;
  /* 日志尾巴：工人有没有在跑都要显示 —— 跑的时候看进度，跑完看复盘。
     ⚠️ 主人 2026-10-12 报「TTS 的日志也没有出来」：后端根本没回这个字段，
     现在 _mon_state() 补了 log_tail / log_job，这里负责渲染。 */
  const lg = $('mon-log');
  if(lg){
    const tail = D.log_tail || [];
    lg.textContent = tail.length ? tail.join('\n') : '（还没有日志）';
    const who = $('mon-log-who');
    if(who) who.textContent = D.log_job ? '· ' + D.log_job : '';
    lg.scrollTop = lg.scrollHeight;      /* 跟到底部，新行自己滚出来 */
  }
  if(card){
    card.style.display = (C || (D.log_tail||[]).length) ? '' : 'none';
    if(C){
      $('mon-cur-name').textContent = C.name || '';
      const pct = Math.max(0, Math.min(100, C.pct||0));
      $('mon-cur-bar').style.width = pct + '%';
      $('mon-cur-pct').textContent = pct.toFixed(1) + '%';
      $('mon-cur-step').textContent = C.step || '';
      $('mon-cur-detail').textContent = (C.detail ? C.detail + ' ｜ ' : '')
        + (C.size_mb ? C.size_mb + ' MB' : '')
        + (C.started ? ' ｜ 开始 ' + C.started : '');
    }else{
      $('mon-cur-name').textContent = '（没有在跑的任务 · 下面是最后一条的日志）';
      $('mon-cur-bar').style.width = '0%';
      $('mon-cur-pct').textContent = '';
      $('mon-cur-step').textContent = '';
      $('mon-cur-detail').textContent = '';
    }
  }

  // 队列表
  const box = $('mon-jobs');
  if(!box) return;
  const jobs = (D.jobs||[]).slice().reverse();
  if(!jobs.length){ box.innerHTML = '<div class="empty">队列是空的 —— 上面填路径加进来</div>'; return; }
  box.innerHTML = jobs.map(j=>{
    const pct = Math.max(0, Math.min(100, j.pct||0));
    const col = j.state==='已完成' ? '#22c55e'
              : j.state==='失败' ? '#ef4444'
              : j.state==='处理中' ? '#3b82f6' : '#94a3b8';
    let tail = '';
    if(j.state==='处理中' || j.state==='已完成' || j.state==='失败'){
      const marks=[];
      if(j.srt_segs) marks.push('字幕 '+j.srt_segs+' 段');
      else if(j.srt_error) marks.push('❌ 字幕：'+j.srt_error);
      if(j.frames) marks.push('画面 '+j.frames+' 帧');
      else if(j.vlm_error) marks.push('❌ 画面：'+j.vlm_error);
      if(j.cost_s) marks.push(Math.round(j.cost_s)+' 秒');
      if(marks.length) tail = marks.join(' ｜ ');
    }
    if(j.error && !tail) tail = j.error;
    const canRetry = (j.state==='失败');
    const canCancel = (j.state==='排队中');
    return '<div style="padding:8px;border-bottom:1px solid var(--border)">'
      + '<div class="row" style="justify-content:space-between;gap:8px">'
        + '<span style="font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
          + esc(j.name||'') + '</span>'
        + '<span style="font-size:11.5px;color:'+col+';white-space:nowrap">'
          + esc(j.state||'') + (j.state==='处理中' ? ' '+pct.toFixed(0)+'%' : '') + '</span>'
      + '</div>'
      + (j.state==='处理中'
          ? '<div style="height:6px;background:var(--fg-soft);border-radius:3px;margin:5px 0;overflow:hidden">'
            + '<div style="height:100%;width:'+pct+'%;background:'+col+'"></div></div>'
          : '')
      + '<div class="row" style="justify-content:space-between;gap:8px;margin-top:3px">'
        + '<span style="font-size:11px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
          + esc((j.detail||'') + (tail?' ｜ '+tail:'')) + '</span>'
        + '<span class="row" style="gap:5px;white-space:nowrap">'
          + '<button class="btn btn-sm" onclick="monOpenPath('+JSON.stringify(j.out||'').replace(/"/g,'&quot;')+')">📂</button>'
          + (canCancel ? '<button class="btn btn-sm" onclick="monAct(\'cancel\','+JSON.stringify(j.id).replace(/"/g,'&quot;')+')">取消</button>' : '')
          + (canRetry ? '<button class="btn btn-sm" onclick="monAct(\'retry\','+JSON.stringify(j.id).replace(/"/g,'&quot;')+')">重跑</button>' : '')
        + '</span>'
      + '</div>'
      + '</div>';
  }).join('');
}

/* 三个入口共用一个底层 add()，区别只在「填哪个框、要不要 outbase」：
     monAddOne()  单个视频  → 读 #mon-one，不带 outbase（产物落视频旁边）
     monAddDir()  整个文件夹 → 读 #mon-dir，**必须**带 outbase（产物统一收拢）
     monAdd()     老函数名保留，走单个视频那条，兼容旧调用
   2026-10-13 主人要求把两个入口拆开并列摆，不再挤在一个输入框里。 */
async function monAddSubmit(raw, opts){
  const msg = $('mon-msg');
  if(!raw.trim()){ alert(opts.hint); return; }
  const list = raw.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
  if(opts.needOutbase && !opts.outbase){
    alert('文件夹批量要填「产物统一存放目录」—— 126 个视频的产物不能散落在各处');
    return;
  }
  if(msg) msg.innerHTML = '正在入队 ' + list.length + ' 个路径……'
    + (opts.outbase ? '<br>产物统一收到：' + esc(opts.outbase) : '');
  try{
    const r = await J('/api/douyin/mon/add','POST',{
      videos: list,
      outbase: opts.outbase || '',
      no_stt: !!($('mon-nostt')||{}).checked,
      no_vlm: !!($('mon-novlm')||{}).checked
    });
    if(msg) msg.innerHTML = (r.ok ? '✅ ' : '❌ ') + esc(r.msg || r.error || '');
    const w = await J('/api/douyin/mon/worker','POST',{});
    if(msg && w && w.msg) msg.innerHTML += '<br>🤖 ' + esc(w.msg);
    monTick();
  }catch(e){
    if(msg) msg.innerHTML = '❌ ' + esc(e.message);
  }
}

async function monAddOne(){
  const ta = $('mon-one');
  await monAddSubmit((ta && ta.value) || '', {
    outbase: '', needOutbase: false,
    hint: '先填视频文件路径 —— 一行一个'
  });
  if(ta) ta.value = '';
}

async function monAddDir(){
  const ta = $('mon-dir');
  await monAddSubmit((ta && ta.value) || '', {
    outbase: (($('mon-outbase')||{}).value || '').trim(),
    needOutbase: true,
    hint: '先填文件夹路径 —— 里面（含子文件夹）的视频会被递归找齐'
  });
  if(ta) ta.value = '';
}

async function monAdd(){ return monAddOne(); }

/* 「先看看有多少个」—— 入队前先知道要干多少活，避免手滑提交 126 条 */
async function monScan(){
  const d = (($('mon-dir')||{}).value || '').trim();
  const box = $('mon-scanmsg');
  if(!d){ alert('先填一个文件夹路径'); return; }
  if(box) box.innerHTML = '正在数……';
  try{
    const r = await J('/api/douyin/mon/list?dir=' + encodeURIComponent(d));
    if(!r.ok){ if(box) box.innerHTML = '❌ ' + esc(r.error||'数不出来'); return; }
    const subs = {};
    (r.files||[]).forEach(f=>{
      const p = String(f.path||'').replace(/\\/g,'/');
      const rel = p.indexOf(d.replace(/\\/g,'/'))===0 ? p.slice(d.replace(/\\/g,'/').length+1) : p;
      const seg = rel.split('/');
      const k = seg.length>1 ? seg[0] : '(根目录)';
      subs[k] = (subs[k]||0)+1;
    });
    const n = (r.files||[]).length;
    let h = '<b>找到 ' + n + ' 个视频</b>，分 ' + Object.keys(subs).length + ' 组：<br>';
    h += Object.keys(subs).sort().map(k=>'　· ' + esc(k) + ' —— ' + subs[k] + ' 个').join('<br>');
    if(box) box.innerHTML = h;
  }catch(e){ if(box) box.innerHTML = '❌ ' + esc(e.message); }
}


async function monAct(action, id){
  try{
    const r = await J('/api/douyin/mon/act','POST',{action:action, id:id||''});
    const msg = $('mon-msg');
    if(msg) msg.innerHTML = (r.ok ? '✅ ' : '❌ ') + esc(r.error || ('已' + action));
    monTick();
  }catch(e){ alert(e.message); }
}

async function monOpenPath(p){
  if(!p){ alert('这条还没有产物目录'); return; }
  try{
    const r = await J('/api/douyin/solo/open?path=' + encodeURIComponent(p));
    if(!r.ok) alert(r.error || '打不开');
  }catch(e){ alert(e.message); }
}

async function monListDir(){
  const d = prompt('列出哪个目录里的视频？（直接粘贴一个文件夹路径）', '');
  if(!d) return;
  try{
    const r = await J('/api/douyin/mon/list?dir=' + encodeURIComponent(d));
    if(!r.ok){ alert(r.error || '列不出来'); return; }
    if(!r.files.length){ alert('这个目录里没有视频文件'); return; }
    const ta = $('mon-one') || $('mon-dir');
    if(ta){
      const cur = ta.value.trim();
      ta.value = (cur ? cur + '\n' : '') + r.files.map(f=>f.path).join('\n');
    }
    const msg = $('mon-msg');
    if(msg) msg.innerHTML = '📂 已列出 ' + r.files.length + ' 个（' + esc(r.dir) + '）—— 确认后点「加入队列」';
  }catch(e){ alert(e.message); }
}

/* ── ⚡ 分享链接快速处理（2026-10-20）──────────────────────────────
   真进度契约：百分比只来自后端真实回报（下载器/yt-dlp 的 %）；
   STT 阶段没有百分比 → 显示「步骤 + 已耗时」。禁止假进度、禁止伪造成功。 */
var QK_TIMER = null;
function qkLines(){
  return ($('qk-text').value || '').split('\n').map(s=>s.trim())
    .filter(s => /douyin\.com|iesdouyin|bilibili\.com|b23\.tv|https?:\/\//i.test(s));
}
setInterval(()=>{                       /* 输入区实时计数，只提示不拦截 */
  const h=$('qk-hint'); if(!h) return;
  const n=qkLines().length;
  if(n>0 && !h.dataset.busy) h.textContent='识别到 '+n+' 条（重复短链提交时自动去重）';
},800);

async function qkStart(){
  const ta=$('qk-text'), t=ta.value.trim();
  if(!t){ $('qk-hint').textContent='先粘贴分享口令或链接'; return; }
  const b=$('qk-start'); b.disabled=true; b.textContent='提交中…';
  $('qk-hint').dataset.busy='1'; $('qk-hint').textContent='提交中…';
  try{
    const d=await J('/api/douyin/quick/start','POST',{text:t});
    if(d.ok){
      ta.value='';
      $('qk-hint').textContent='已接收 '+(d.added||0)+' 条新任务' +
        (d.reused? '，另有 '+(d.reused)+' 条与历史结果相同、直接复用不重跑' : '');
      qkTick();
    }else{
      $('qk-hint').textContent='⨯ '+esc(d.error||'提交失败');
    }
  }catch(e){ $('qk-hint').textContent='⨯ '+esc(e.message||e); }
  delete $('qk-hint').dataset.busy;
  b.disabled=false; b.textContent='⚡ 开始处理';
}

async function qkRetry(id, btn){
  if(btn){ btn.disabled=true; btn.textContent='提交中…'; }
  try{
    const d=await J('/api/douyin/quick/retry','POST',{id:id});
    if(!d.ok && $('qk-hint')) $('qk-hint').textContent='⨯ '+esc(d.error||'重试失败');
    qkTick();
  }catch(e){}
  if(btn){ btn.disabled=false; btn.textContent='↻ 重试'; }
}

async function qkOpen(id, what, btn){
  const lbl = what==='srt'?'📄 字幕':(what==='video'?'🎬 视频':(what==='zip'?'🖼 图片包':
              (what==='audio'?'🔊 音频':(what==='images'?'🖼 图片目录':'📂 文件夹'))));
  if(btn){ btn.disabled=true; btn.textContent='…'; }
  try{
    const d=await J('/api/douyin/quick/open','POST',{id:id, what:what});
    if(!d.ok && $('qk-hint')) $('qk-hint').textContent='⨯ '+esc(d.error||'打不开');
  }catch(e){}
  if(btn){ btn.disabled=false; btn.textContent=lbl; }
}

async function qkArchive(id, target, btn){
  if(btn){ btn.disabled=true; btn.textContent='…'; }
  try{
    const d=await J('/api/douyin/quick/archive','POST',{id:id, target:target});
    if($('qk-hint')) $('qk-hint').textContent = d.ok?
      (d.already? '已在'+target+'里，未重复移动' : '已归档'+(d.moved||[]).length+'项 → '+target)
      : '⨯ '+esc(d.error||'归档失败');
  }catch(e){ if($('qk-hint')) $('qk-hint').textContent='⨯ '+esc(e.message||e); }
  if(btn){ btn.disabled=false; btn.textContent=btn.dataset.lb||target; }
  qkTick();
}

let QK_DEL={};
async function qkDelPreview(id){
  try{
    const d=await J('/api/douyin/quick/delete','POST',{id:id});
    const box=document.getElementById('qk-del-'+id);
    if(!d.ok || !box){ if($('qk-hint')) $('qk-hint').textContent='⨯ '+esc(d.error||'预览失败'); return; }
    QK_DEL[id]=1;
    const f=b=>{ const s=String(b); return s.endsWith('.0')? s.slice(0,-2) : s; };
    const sz=n=>n>1048576? f((n/1048576).toFixed(1))+' MB' : (n>1024? f((n/1024).toFixed(1))+' KB' : n+'B');
    const rows=d.preview.map(i=>
      '<div style="font-size:11px;word-break:break-all">'+
      (i.shared?'<b style="color:var(--warn)">共享</b>':i.missing?'<span style="color:var(--muted)">缺失</span>':'<b style="color:var(--ok)">专属</b>')+
      ' '+esc(i.kind)+' '+sz(i.size||0)+'<br><span class="mono" style="font-size:10px;color:var(--muted)">'+esc(i.path||'')+'</span></div>');
    box.innerHTML='<div style="border:1px solid var(--bad);border-radius:6px;padding:6px 8px;margin-top:4px">'+
      '<div style="font-size:12px;font-weight:600;color:var(--bad)">删除预览：将真删 '+d.del_count+
      ' 项 / '+sz(d.del_size)+ (d.shared_count? '；'+d.shared_count+' 项是共享件会保留':'')+
      '<div style="font-weight:400;font-size:10.5px;color:var(--muted)">删除的是整个作品的全部相关资料'+
      '（图文含文件夹+全部图片+zip+音频+字幕）</div></div>'+rows.join('')+
      '<div style="margin-top:4px;display:flex;gap:6px">'+
      '<button class="btn btn-sm" style="background:var(--bad);color:#fff" onclick="qkDelDo(\''+id+'\',this)">确认删除</button>'+
      '<button class="btn btn-sm" onclick="qkDelCancel(\''+id+'\')">取消</button></div></div>';
  }catch(e){ if($('qk-hint')) $('qk-hint').textContent='⨯ '+esc(e.message||e); }
}
async function qkDelDo(id, btn){
  btn.disabled=true; btn.textContent='删除中…';
  try{
    const d=await J('/api/douyin/quick/delete','POST',{id:id, execute:true});
    if($('qk-hint')) $('qk-hint').textContent = d.ok?
      ('已删除 '+((d.removed||[]).length)+' 项'+((d.kept||[]).length? '；保留 '+d.kept.length+' 项':''))
      : '⨯ '+esc(d.error||'删除失败');
  }catch(e){ if($('qk-hint')) $('qk-hint').textContent='⨯ '+esc(e.message||e); }
  qkTick();
}
function qkDelCancel(id){
  const b=document.getElementById('qk-del-'+id); delete QK_DEL[id];
  if(b) b.innerHTML='';
}

const QK_ST={wait:['排队中',''],running:['处理中','warn'],done:['完成','ok'],
             partial:['半成品','warn'],failed:['失败','bad'],skipped:['复用·跳过','ok']};
function _qkRowReal(t){
  const s=QK_ST[t.state]||['失败','bad'];
  const pill='<span class="pill '+s[1]+'"><i class="dot"></i>'+s[0]+'</span>';
  const pos=(t.pos&&t.batch_n>1)? '第 '+t.pos+'/'+t.batch_n+' 条 · ' : '';
  const now=Math.floor(Date.now()/1000);
  let prog='';
  if(t.state==='running'){
    if(t.pct!=null) prog=' · <b>'+t.pct+'%</b>';
    else if(t.t_start) prog=' · 已耗时 '+Math.max(0,now-t.t_start)+'s';
  }
  const cat=(t.cat||'未归档');
  const kind=(t.media_type==='图文')?'🖼 图文':(t.media_type?(t.media_type==='视频'?'🎬 视频':('🎬 '+esc(t.media_type))):'');
  const mt=kind? kind+' ｜ 分类:'+esc(cat) : '分类:'+esc(cat);
  let meta='';
  if(t.media_type==='图文'&&t.image_total) meta+='图片 '+((t.image_ok||0))+'/'+t.image_total;
  if(t.state==='done'&&t.secs) meta+=(meta?' ｜ ':'')+'耗时 '+t.secs+'s';
  if(t.note) meta+=(meta?' ｜ ':'')+esc(t.note);
  if(t.error) meta+=(meta?' ｜ ':'')+'<span style="color:var(--bad)">'+esc(t.error)+'</span>';
  const paths=(t.image_dir?'<div class="mono" style="font-size:10.5px;color:var(--muted);word-break:break-all">🖼 '+esc(t.image_dir)+'</div>':'')+
              (t.image_zip?'<div class="mono" style="font-size:10.5px;color:var(--muted);word-break:break-all">🖼 '+esc(t.image_zip)+'</div>':'')+
              (t.audio?'<div class="mono" style="font-size:10.5px;color:var(--muted);word-break:break-all">🔊 '+esc(t.audio)+'</div>':'')+
              (t.srt?'<div class="mono" style="font-size:10.5px;color:var(--muted);word-break:break-all">📄 '+esc(t.srt)+'</div>':'')+
              (t.video?'<div class="mono" style="font-size:10.5px;color:var(--muted);word-break:break-all">🎬 '+esc(t.video)+'</div>':'');
  const btns=[
    t.srt? '<button class="btn btn-sm" onclick="qkOpen(\''+t.id+'\',\'srt\',this)">📄 字幕</button>':'',
    t.video? '<button class="btn btn-sm" onclick="qkOpen(\''+t.id+'\',\'video\',this)">🎬 视频</button>':'',
    t.image_zip? '<button class="btn btn-sm" onclick="qkOpen(\''+t.id+'\',\'zip\',this)">🖼 图片包</button>':'',
    t.images_dir? '<button class="btn btn-sm" onclick="qkOpen(\''+t.id+'\',\'images\',this)">🖼 图片目录</button>':'',
    t.audio? '<button class="btn btn-sm" onclick="qkOpen(\''+t.id+'\',\'audio\',this)">🔊 音频</button>':'',
    (t.srt||t.video||t.images_dir)? '<button class="btn btn-sm" onclick="qkOpen(\''+t.id+'\',\'folder\',this)">📂 文件夹</button>':'',
    (t.state==='failed'||t.state==='partial')? '<button class="btn btn-sm" onclick="qkRetry(\''+t.id+'\',this)">↻ 重试</button>':'',
    (t.state==='done'&&t.cat!=='影片')? '<button class="btn btn-sm" data-lb="影片" onclick="qkArchive(\''+t.id+'\',\'影片\',this)">📦 归档·影片</button>':'',
    (t.state==='done'&&t.cat!=='零散知识')? '<button class="btn btn-sm" data-lb="零散知识" onclick="qkArchive(\''+t.id+'\',\'零散知识\',this)">📦 零散知识</button>':'',
    (t.state==='done'&&t.cat==='影片')? '<button class="btn btn-sm" data-lb="零散知识" onclick="qkArchive(\''+t.id+'\',\'零散知识\',this)">📦 移到·零散知识</button>':'',
    (t.state==='done'&&t.cat==='零散知识')? '<button class="btn btn-sm" data-lb="影片" onclick="qkArchive(\''+t.id+'\',\'影片\',this)">📦 移到·影片</button>':'',
    (t.aid&&(t.state==='done'||t.state==='partial'))? '<button class="btn btn-sm" style="background:var(--bad);color:#fff" onclick="qkDelPreview(\''+t.id+'\')">🗑 删除</button>':''
  ].filter(Boolean).join(' ');
  return '<div class="li"><div class="t" style="white-space:normal">'+
    '<div style="font-size:12.5px">'+(pill)+' '+mt+' · '+esc(t.title||t.raw||'')+'</div>'+
    '<div class="mono" style="font-size:11px;color:var(--muted);margin-top:2px">'+pos+esc(t.step||'')+prog+
    (meta?'<br>'+meta:'')+'</div>'+paths+
    '<div id="qk-del-'+t.id+'"></div></div>'+
    (btns?'<div class="n" style="display:flex;gap:4px;flex-wrap:wrap;max-width:260px">'+btns+'</div>':'')+
    '</div>';
}
async function qkTick(){
  let d;
  try{ d=await J('/api/douyin/quick/state'); }catch(e){ return; }
  if(!d || !d.ok) return;
  const run=$('qk-run');
  const stale=d.running && (Date.now()/1000-(d.heartbeat||0))>30;
  run.className='pill '+(stale?'bad':(d.running?'warn':'ok'));
  run.innerHTML='<i class="dot"></i>'+(stale? '心跳停 '+Math.round(Date.now()/1000-(d.heartbeat||0))+'s'
    : d.running? '处理中' : '空闲');
  const note=$('qk-note');
  if(d.note){ note.style.display='block'; note.innerHTML='⚠ '+esc(d.note); }
  else note.style.display='none';
  const box=$('qk-tasks'); if(!box) return;
  /* 博主批量转手过来的任务带 blog 标签：它们归「📡 博主批量」页显示，
     这里不混排（同一条链路、两份视图，不是两套任务）。 */
  const all=(d.tasks||[]);
  const ts=all.filter(t=>!t.blog);
  const hidden=all.length-ts.length;
  const tip=hidden? '<div class="note" style="padding:6px 8px">另有 '+hidden+
    ' 条来自「📡 博主批量」，去那一页看它们的状态</div>' : '';
  if(!ts.length){
    box.innerHTML=tip||'<div class="note" style="padding:6px 8px">还没有任务 —— 上面粘贴口令，点「开始处理」</div>';
    return;
  }
  box.innerHTML=tip+ts.map(_qkRowReal).join('');
}

/* ══════════ 📡 博主主页批量（2026-10-22 主人指令）══════════
   本页只做「抓清单 / 勾选 / 转手」；真正下载与字幕在快速处理那条链路里跑，
   进度是按 blog 标签从 /api/douyin/quick/state 对回来的真实状态，不是另记一套。 */
var BG_TIMER = null;
var BG_STATE = {batches:[]};

async function bgFetch(){
  const link=($('bg-link').value||'').trim();
  if(!link){ $('bg-hint').textContent='先贴博主主页地址'; return; }
  const lim=parseInt($('bg-limit').value||'30',10);
  const b=$('bg-fetch'); b.disabled=true; b.textContent='抓取中…';
  $('bg-hint').textContent='正在连浏览器抓列表（置顶会一起抓）…';
  try{
    const d=await J('/api/douyin/blog/preview','POST',{link:link, limit:lim});
    if(d.ok){
      $('bg-hint').textContent='已提交（批次 '+d.bid+'）—— 抓完这里会变成清单';
      $('bg-link').value='';
      bgTick();
    }else{
      const msg=d.error||'提交失败';
      $('bg-hint').textContent='⨯ '+esc(msg);
      /* 失败必须长在清单区里 —— 只在 hint 小字里说一句，主人会以为"点了没反应" */
      const pb=$('bg-pending');
      if(pb) pb.insertAdjacentHTML('afterbegin',
        '<div class="card" style="margin-bottom:10px;border-color:var(--bad)">'+
        '<div class="card-h"><h2 style="font-size:13.5px">⨯ 这个地址没抓出清单</h2></div>'+
        '<div class="note" style="padding:6px 10px;color:var(--bad);white-space:normal">'+esc(msg)+'</div>'+
        '<div class="mono" style="padding:0 10px 8px;font-size:10.5px;color:var(--muted);word-break:break-all">你贴的：'+esc(link.slice(0,140))+'</div></div>');
    }
  }catch(e){ $('bg-hint').textContent='⨯ '+esc(e.message||e); }
  b.disabled=false; b.textContent='① 抓取清单';
}

async function bgPick(bid, aid, on){
  try{ await J('/api/douyin/blog/pick','POST',{bid:bid, aid:aid, on:on?1:0}); }catch(e){}
  bgTick();
}
async function bgPickAll(bid, on){
  try{ await J('/api/douyin/blog/pick','POST',{bid:bid, all:on?1:0}); }catch(e){}
  bgTick();
}
async function bgStart(bid){
  const btn=document.getElementById('bg-go-'+bid);
  if(btn){ btn.disabled=true; btn.textContent='提交中…'; }
  try{
    const d=await J('/api/douyin/blog/start','POST',{bid:bid});
    if($('bg-hint')) $('bg-hint').textContent = d.ok?
      ('已交给快速处理：新任务 '+(d.added||0)+' 条'+(d.reused? '，复用历史 '+(d.reused)+' 条':'')+
       ' —— 下载与字幕在「⚡ 快速处理」那条链路里跑')
      : ('⨯ '+esc(d.error||'提交失败'));
    bgTick(); try{ qkTick(); }catch(e){}
  }catch(e){ if($('bg-hint')) $('bg-hint').textContent='⨯ '+esc(e.message||e); }
  if(btn){ btn.disabled=false; btn.textContent='② 开始处理'; }
}
async function bgDrop(bid){
  try{ await J('/api/douyin/blog/drop','POST',{bid:bid}); }catch(e){}
  bgTick();
}

function _bgBar(p){
  const tot=(p.total||0)||((p.done||0)+(p.running||0)+(p.wait||0)+(p.failed||0)+(p.partial||0)+(p.skipped||0));
  if(!tot) return '';
  const seg=[[p.done||0,'var(--ok)'],[p.skipped||0,'#22c55e'],[p.partial||0,'var(--warn)'],
             [p.running||0,'#3b82f6'],[p.failed||0,'var(--bad)'],[p.wait||0,'#9ca3af']];
  const inner=seg.filter(s=>s[0]>0).map(s=>
    '<div style="width:'+(s[0]/tot*100).toFixed(2)+'%;background:'+s[1]+';height:100%"></div>').join('');
  return '<div style="display:flex;height:8px;background:var(--fg-soft);border-radius:4px;overflow:hidden;margin-top:6px">'+inner+'</div>'+
    '<div class="mono" style="font-size:10.5px;color:var(--muted);margin-top:3px">完成 '+(p.done||0)+
    ' · 复用 '+(p.skipped||0)+' · 半成品 '+(p.partial||0)+' · 跑中 '+(p.running||0)+
    ' · 失败 '+(p.failed||0)+' · 排队 '+(p.wait||0)+' / 共 '+tot+'</div>';
}

/* ── 清单表格交互（2026-10-22 主人要求）
   ① 一行一个视频（Excel 式横排，不是一列一个字）
   ② 点一行＝这条不处理（灰掉、划线、序号变 —），不下载不解析
   ③ 按住最左 ⠿ 上下拖＝改处理顺序，拖到最上面它就是第一个下载的
   ④ 多个批次用页签切，不竖着堆成一长条 ── */
var BG_CUR = '';
var BG_DRAG = null;

function _bgStyle(){
  if(document.getElementById('bgcss')) return;
  var s = document.createElement('style');
  s.id = 'bgcss';
  s.textContent = [
    '.bgtabwrap{max-height:440px;overflow:auto;border:1px solid var(--border);border-radius:8px;margin:0 10px 8px;background:var(--surface)}',
    '.bgtab{width:100%;border-collapse:separate;border-spacing:0;table-layout:fixed;font-size:12px}',
    /* 表头必须**不透明**：--fg-soft 是 6% 半透明，滚动时下面的行会透上来和表头叠字（主人 2026-10-22 报的「顺序/处理/标题 这一行透明」）。用 surface + fg 6% 实色混合，视觉与原来一致但完全盖住。 */
    '.bgtab thead th{position:sticky;top:0;z-index:3;background:color-mix(in oklch, var(--fg) 6%, var(--surface));color:var(--muted);font-size:10.5px;font-weight:600;text-align:left;padding:6px;border-bottom:1px solid var(--border);white-space:nowrap}',
    '.bgtab tbody td{padding:4px 6px;border-bottom:1px solid var(--border);vertical-align:middle;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}',
    '.bgtab tbody tr{cursor:pointer}',
    '.bgtab tbody tr:nth-child(even){background:color-mix(in oklch, var(--fg) 3%, transparent)}',
    '.bgtab tbody tr:hover{background:var(--accent-soft)}',
    '.bgtab tbody tr.off td{opacity:.45}',
    '.bgtab tbody tr.off td.t{text-decoration:line-through}',
    '.bgtab td.g{text-align:center;color:var(--muted);cursor:grab;user-select:none}',
    '.bgtab td.n{text-align:right;color:var(--muted);font-family:var(--font-mono);font-size:11px}',
    '.bgtab td.c{text-align:center}',
    '.bgtab td.d{color:var(--muted);font-family:var(--font-mono);font-size:10.5px}',
    '.bgtab td.y{color:var(--muted)}',
    '.bgtab td.r{text-align:right;color:var(--muted);font-family:var(--font-mono);font-size:10.5px}',
    '.bgtab td.a{text-align:right}',
    '.bgtab tbody tr.drag{opacity:.5}'
  ].join('');
  document.head.appendChild(s);
}

function bgTabGo(bid){ BG_CUR = bid; bgTick(); }

function bgHit(ev, bid, aid){
  var tg = ev.target;
  if(!tg || tg.closest('a,input,button')) return;
  if(tg.closest('td.g')) return;                 /* 拖柄不当作点击 */
  var tr = tg.closest('tr');
  if(!tr) return;
  bgPick(bid, aid, tr.classList.contains('off') ? 1 : 0);
}

function bgDragStart(tr, ev){
  BG_DRAG = tr;
  tr.classList.add('drag');
  try{ ev.dataTransfer.effectAllowed='move'; ev.dataTransfer.setData('text/plain', tr.dataset.aid||''); }catch(e){}
}
function bgDragOver(tr, ev){
  if(!BG_DRAG || tr === BG_DRAG) return;
  ev.preventDefault();
  var r = tr.getBoundingClientRect();
  tr.parentNode.insertBefore(BG_DRAG, (ev.clientY - r.top) > r.height/2 ? tr.nextSibling : tr);
}
function bgDragEnd(tr){
  if(!BG_DRAG) return;
  BG_DRAG.classList.remove('drag');
  BG_DRAG = null;
  var tb = tr.parentNode, bid = (tb.id||'').replace('bgtb-','');
  var trs = Array.prototype.slice.call(tb.querySelectorAll('tr'));
  trs.forEach(function(x, i){
    var n = x.querySelector('td.n');
    if(n && n.getAttribute('data-on') === '1') n.textContent = i + 1;
  });
  J('/api/douyin/blog/reorder', 'POST', {
    bid: bid, aids: trs.map(function(x){ return x.dataset.aid; })
  }).then(function(){ bgTick(); }).catch(function(){});
}

function _bgPending(b){
  if(b.state==='failed'){
    return '<div class="card" style="margin-bottom:10px;border-color:var(--bad)">'+
      '<div class="card-h"><h2 style="font-size:13.5px">⨯ 抓取失败</h2>'+
      '<span class="spacer"></span><button class="btn btn-sm" onclick="bgDrop(\''+b.bid+'\')">删掉这条</button></div>'+
      '<div class="note" style="padding:6px 10px;color:var(--bad);white-space:normal">'+esc(b.err||'没抓到列表（原因未知）')+'</div>'+
      (b.link? '<div class="mono" style="padding:0 10px 8px;font-size:10.5px;color:var(--muted);word-break:break-all">你贴的：'+esc(String(b.link).slice(0,140))+'</div>':'')+
      '</div>';
  }
  if(b.state==='collecting'){
    return '<div class="card" style="margin-bottom:10px"><div class="card-h"><h2 style="font-size:13.5px">正在抓取清单</h2>'+
      '<span class="spacer"></span><span class="pill warn"><i class="dot"></i>抓取中</span></div>'+
      '<div class="note" style="padding:6px 10px">'+esc(b.note||'连浏览器…')+'</div></div>';
  }
  /* 一行一个视频的标准表格（Excel 式）。列宽用 colgroup + table-layout:fixed
     写死 —— 2026-10-22 主人报障「标题一个字一行、竖成一列」就是列宽塌陷：
     动态宽度在窄容器里会把中文一字一字挤成竖排。 */
  _bgStyle();
  const items=b.items||[];
  const vis=items.slice(0,300);
  const rows=vis.map((it,i)=>{
    return '<tr data-aid="'+it.aid+'" class="bgr'+(it.pick?'':' off')+'"'+
      ' onclick="bgHit(event,\''+b.bid+'\',\''+it.aid+'\')"'+
      ' draggable="true" ondragstart="bgDragStart(this,event)"'+
      ' ondragover="bgDragOver(this,event)" ondragend="bgDragEnd(this)">'+
      '<td class="g" title="按住上下拖 = 改处理顺序">⠿</td>'+
      '<td class="n"'+ (it.pick?' data-on="1"':'') +'>'+(it.pick? (i+1) : '—')+'</td>'+
      '<td class="c"><input type="checkbox" '+(it.pick?'checked':'')+
        ' onclick="event.stopPropagation();bgPick(\''+b.bid+'\',\''+it.aid+'\',this.checked)"></td>'+
      '<td class="t" title="'+esc(it.desc||'')+'">'+
        (it.top?'<span class="pill warn" style="font-size:9px;padding:0 4px;margin-right:4px">置顶</span>':'')+
        esc(it.desc||'(无标题)')+'</td>'+
      '<td class="d">'+esc(it.date||'')+'</td>'+
      '<td class="y">'+(it.type||'')+'</td>'+
      '<td class="r">'+(it.dur? it.dur+'s':'')+'</td>'+
      '<td class="a"><a href="'+it.url+'" target="_blank" onclick="event.stopPropagation()" title="在抖音打开">↗</a></td>'+
      '</tr>';
  }).join('');
  const more=items.length>300? '<div class="note" style="padding:6px">清单共 '+items.length+' 条，表格只显示前 300 条（勾选与顺序仍然生效）</div>':'';
  return '<div class="card" style="margin-bottom:10px"><div class="card-h">'+
    '<h2 style="font-size:13.5px">待确认：'+esc(b.name||'（博主）')+'</h2>'+
    '<span class="sub">'+items.length+' 条 · 待处理 '+b.picked+' 条 · '+
    '置顶 '+items.filter(x=>x.top).length+' 条</span><span class="spacer"></span>'+
    '<button class="btn btn-sm" onclick="bgPickAll(\''+b.bid+'\',1)">全勾</button>'+
    '<button class="btn btn-sm" onclick="bgPickAll(\''+b.bid+'\',0)">全不勾</button>'+
    '<button class="btn btn-primary btn-sm" id="bg-go-'+b.bid+'" onclick="bgStart(\''+b.bid+'\')">② 开始处理</button>'+
    '<button class="btn btn-sm" onclick="bgDrop(\''+b.bid+'\')">🗑 丢弃清单</button>'+
    '</div><div class="note" style="margin:0 10px 6px">'+esc(b.note||'')+
    ' · <b>点一行 = 这条不处理</b>；按住左边 ⠿ 上下拖 = 改处理顺序（拖到最上面就第一个下载）</div>'+
    '<div class="bgtabwrap"><table class="bgtab">'+
    '<colgroup><col style="width:26px"><col style="width:42px"><col style="width:30px"><col>'+
    '<col style="width:86px"><col style="width:44px"><col style="width:48px"><col style="width:34px"></colgroup>'+
    '<thead><tr><th></th><th>顺序</th><th>处理</th><th>标题</th><th>日期</th><th>类型</th><th>时长</th><th></th></tr></thead>'+
    '<tbody id="bgtb-'+b.bid+'">'+rows+'</tbody></table></div>'+more+'</div>';
}

function _bgBatch(b){
  const p=b.progress||{};
  const tot=(p.done||0)+(p.skipped||0)+(p.running||0)+(p.wait||0)+(p.failed||0)+(p.partial||0);
  const fin=(p.done||0)+(p.skipped||0)+(p.failed||0)+(p.partial||0);
  const allDone=(tot>0 && fin>=tot);
  const st=b.state==='failed'? ['抓取失败','bad']
    : (b.state==='preview'? ['待开始','']
    : (allDone? ((p.failed||0)+(p.partial||0)? ['跑完·有失败','warn'] : ['全部完成','ok'])
    : ['处理中','warn']));
  const done=(p.done||0)+(p.skipped||0);
  return '<div class="li"><div class="t" style="white-space:normal">'+
    '<div style="font-size:12.5px"><span class="pill '+st[1]+'"><i class="dot"></i>'+st[0]+'</span> '+
    esc(b.name||'(未命名)')+' · '+b.taken+' 条 · 勾 '+b.picked+' · '+esc(b.at||'')+'</div>'+
    _bgBar(p)+
    '<div class="mono" style="font-size:11px;color:var(--muted);margin-top:3px">'+esc(b.note||'')+
    (b.err? '<br><span style="color:var(--bad)">'+esc(b.err)+'</span>':'')+'</div></div>'+
    '<div class="n" style="display:flex;gap:4px;flex-wrap:wrap;max-width:240px">'+
    '<button class="btn btn-sm" onclick="go(\'quick\')">⚡ 去快速处理看明细</button>'+
    (done? '<button class="btn btn-sm">已处理 '+done+'</button>':'')+
    '</div></div>';
}

async function bgTick(){
  let d;
  try{ d=await J('/api/douyin/blog/state'); }catch(e){ return; }
  if(!d || !d.ok) return;
  BG_STATE = d;
  const bs=d.batches||[];
  /* 「还有没有在跑」按真实任务计数判断，不看批次自己记的 state
     （批次转手完 state 就停在 running，收工后必须由任务状态翻过来）。 */
  const running=bs.filter(b=>{
    const p=b.progress||{};
    return (p.running||0)+(p.wait||0) > 0;
  }).length;
  const run=$('bg-run');
  if(run){
    run.className='pill '+(running?'warn':'ok');
    run.innerHTML='<i class="dot"></i>'+(running? '处理中 '+running+' 批' : '空闲');
  }
  const pend=bs.filter(b=>b.state==='preview'||b.state==='collecting'||b.state==='failed');
  const pbox=$('bg-pending');
  if(pbox){
    /* 重绘别把滚动位置弄丢（勾选一次就跳回顶部很难用） */
    const scEl=document.querySelector('.bgtabwrap');
    const scTop=scEl? scEl.scrollTop : 0;
    /* 多批次用页签切，不竖着堆成一长条 */
    const prev=pend.filter(b=>b.state==='preview');
    if(prev.length && !prev.some(b=>b.bid===BG_CUR)) BG_CUR=prev[0].bid;
    let tabs='';
    if(pend.length>1){
      tabs='<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px">'+pend.map(b=>{
        const n = b.state==='preview'? ((b.items||[]).length+' 条')
                : (b.state==='collecting'? '抓取中' : '失败');
        return '<button class="btn btn-sm'+((b.bid===BG_CUR)?' btn-primary':'')+
          '" onclick="bgTabGo(\''+b.bid+'\')">'+esc(String(b.name||b.bid).slice(0,14))+
          ' · '+n+'</button>';
      }).join('')+'</div>';
    }
    let one=pend.filter(b=>b.bid===BG_CUR);
    if(!one.length) one=pend.slice(0,1);
    pbox.innerHTML = tabs + (one.map(_bgPending).join('') ||
      (bs.length? '' : '<div class="note">上面贴一个主页地址，点「① 抓取清单」—— 抓完先给你看清单，不会直接下载</div>'));
    const sc2=document.querySelector('.bgtabwrap');
    if(sc2) sc2.scrollTop=scTop;
  }
  const box=$('bg-batches');
  if(!box) return;
  const b2=bs.filter(b=>b.state!=='preview'&&b.state!=='collecting'&&b.state!=='failed');
  if(!b2.length){
    box.innerHTML='<div class="note" style="padding:6px 8px">还没有处理过的批次</div>';
    return;
  }
  box.innerHTML=b2.map(_bgBatch).join('');
}

/* ── 总进度：按时间 × 阶段细分 + 点开看明细（2026-10-23 主人要求）──────────
   数据源 /api/douyin/progress —— 后端以**磁盘产物**为准，不看 DB 的单个状态列。
   为什么不看 DB：2026-10-23 实测磁盘 982 个 mp4、DB 只认 665 条，拿 DB 报数
   就会出现「处理完的永远不动」，这正是主人这次抱怨的那句。
   五段每段可点开，展开的每一行都带 rowActs 的按钮（播放 / 打开文件夹 / 复制字幕 / 字幕全文）。 */
var PG_W = 'today', PG_OPEN = '', PG_DATA = null, PG_BUSY = false;

function pgWin(w){
  if(PG_BUSY) return;
  PG_W = w; PG_OPEN = '';
  var bs = document.querySelectorAll('.pg-w');
  for(var i=0;i<bs.length;i++){
    var on = bs[i].getAttribute('data-w') === w;
    bs[i].classList.toggle('on', on);
    bs[i].classList.toggle('btn-primary', on);
  }
  pgTick();
}

async function pgTick(){
  var body = $('pg-body');
  if(!body || PG_BUSY) return;
  PG_BUSY = true;
  if(!PG_DATA) body.innerHTML = '<div class="note" style="padding:8px">正在统计产物目录…</div>';
  try{
    PG_DATA = await J('/api/douyin/progress?win=' + PG_W + '&limit=80');
  }catch(e){
    body.innerHTML = '<div class="note" style="padding:8px;color:#c33">读取失败：' + esc(String(e)) + '</div>';
    PG_BUSY = false; return;
  }
  PG_BUSY = false;
  if(!PG_DATA || !PG_DATA.ok){
    body.innerHTML = '<div class="note" style="padding:8px;color:#c33">统计失败：'
      + esc(String((PG_DATA && PG_DATA.error) || '未知')) + '</div>';
    return;
  }
  pgRender();
}

function pgRender(){
  var d = PG_DATA, body = $('pg-body'), lst = $('pg-list');
  if(!body) return;
  var sub = $('pg-sub');
  if(sub){
    sub.textContent = d.window_label + ' · 收藏 ' + d.total + ' 条 · 磁盘 mp4 ' + d.disk.mp4
      + ' / srt ' + d.disk.srt + ' · 今日新增 ' + d.today_new_mp4 + ' · ' + String(d.updated_at).slice(11);
  }
  var colors = {todo_dl:'#f0a020', todo_srt:'#e05c5c', todo_vlm:'#7a6cf0', todo_kb:'#3aa0e0', done:'#35b06a'};
  var html = '';
  (d.stages || []).forEach(function(s){
    var c = colors[s.key] || '#888';
    var open = (PG_OPEN === s.key);
    html += '<div class="row" style="align-items:center;gap:8px;padding:7px 6px;border-radius:7px;cursor:pointer;'
          + (open ? 'background:var(--fg-soft);' : '') + '" onclick="pgOpen(\'' + s.key + '\')">'
          + '<span style="width:9px;height:9px;border-radius:50%;background:' + c + ';flex:0 0 auto"></span>'
          + '<span style="width:66px;font-size:12.5px;font-weight:600">' + esc(s.name) + '</span>'
          + '<span style="width:76px;font-size:13px;font-variant-numeric:tabular-nums">' + s.n + ' 条</span>'
          + '<span style="flex:1;height:9px;background:var(--fg-soft);border-radius:5px;overflow:hidden">'
          +   '<i style="display:block;height:100%;width:' + Math.min(100, s.pct) + '%;background:' + c + '"></i>'
          + '</span>'
          + '<span style="width:54px;text-align:right;font-size:12px;color:var(--sub)">' + s.pct + '%</span>'
          + '<span style="width:16px;text-align:center;color:var(--sub);font-size:11px">' + (open ? '▴' : '▾') + '</span>'
          + '</div>';
  });
  html += '<div class="note" style="margin-top:6px;font-size:11.5px">点任意一行可展开该阶段的视频清单，'
        + '展开后每行都带「播放 / 打开文件夹 / 复制字幕 / 字幕全文」按钮。</div>';
  body.innerHTML = html;

  if(!lst) return;
  if(!PG_OPEN){ lst.innerHTML = ''; return; }
  var g = (d.stages || []).filter(function(x){ return x.key === PG_OPEN; })[0];
  if(!g){ lst.innerHTML = ''; return; }
  if(!(g.items || []).length){
    lst.innerHTML = '<div class="note" style="padding:10px">「' + esc(g.name) + '」这一段当前没有条目。</div>';
    return;
  }
  lst.innerHTML = '<div class="card-h" style="margin:10px 0 6px">'
    + '<h2 style="font-size:13px">' + esc(g.name) + ' · ' + g.n + ' 条'
    + (g.n > g.items.length ? '（只列前 ' + g.items.length + ' 条）' : '') + '</h2>'
    + '<span class="spacer"></span>'
    + '<button class="btn btn-sm" onclick="pgOpen(\'' + g.key + '\')">▴ 收起</button></div>'
    + '<div class="list" style="max-height:520px;overflow:auto">'
    + g.items.map(function(x){
        return '<div class="item">'
          + '<div class="t">' + esc(String(x.title || '(无标题)').slice(0, 90)) + '</div>'
          + '<div class="meta">' + esc(String(x.folder || '—')) + ' · 收藏 ' + esc(String(x.found_at || '—'))
          + (x.video ? ' · 已有 mp4' : '') + (x.srt ? ' · 已有 srt' : '') + '</div>'
          + '<div class="row" style="margin-top:6px;gap:5px">'
          + rowActs({video:String(x.video || ''), srt:String(x.srt || ''), url:String(x.url || '')})
          + '</div></div>';
      }).join('')
    + '</div>';
}

function pgOpen(k){
  PG_OPEN = (PG_OPEN === k) ? '' : k;
  pgRender();
}

(function(){
  let t='pipe'; try{ t = localStorage.getItem('dy.tab')||'pipe'; }catch(e){}
  go(t);
  refreshAll();
  try{ qkTick(); }catch(e){}          // 重开页面即恢复全部任务记录（真源在服务端状态文件）
  try{ bgTick(); }catch(e){}          // 博主批量批次记录同样从服务端恢复
  try{ dlTick(); }catch(e){}          // 打开页面就把下载进度拉出来（原先不拉 = 永远空白）
  try{ pgTick(); }catch(e){}          // 总进度：打开页面即统计一次（按阶段细分，可点开看明细）
  try{ flFlowTick(); }catch(e){}      // 打开页面先查一次一键流水：在跑就接着显示进度，跑完显示对账
  try{ flQualityRestore(); }catch(e){} // 恢复上次选的下载画质（max/1080/720）
  setInterval(loadJob, 4000);
  setTimeout(dlStt, 1200);
  setTimeout(soloTick, 1500);
  setInterval(soloTick, 5000);
  setTimeout(monTick, 1000);
  setTimeout(monModels, 1600);
  setInterval(monTick, 2000);          // 队列 2 秒一次（盯进度要跟得上）
  setInterval(monModels, 30000);       // 体检 30 秒一次（要连两个服务，别刷太勤）
  setTimeout(bdStart, 1200);            // 进度板：先取一次，抽屉展开后每 2 秒刷
})();
