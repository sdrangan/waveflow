// waveflow.viz activity-timeline page (plans/activity_trace.md Stage 3). Part of Waveflow.
// Draws the lanes in #tl-data on a canvas: zoom, pan, hover cards, measure.  No dependencies.
(function () {
  'use strict';
  const data = JSON.parse(document.getElementById('tl-data').textContent);
  const stage = document.getElementById('tl-stage');
  const canvas = document.getElementById('tl-canvas');
  const card = document.getElementById('tl-card');
  const ctx = canvas.getContext('2d');
  const LABEL_W = 240, AXIS_H = 30, ROW_H = 22, PAIR_GAP = 2, GROUP_GAP = 10, PAD_R = 18;
  const TICK_AT = 2.5, BOX_AT = 14;       // px per cycle: ticks a word at a time, then boxed messages

  const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const fmt = (v) => (Math.abs(v - Math.round(v)) < 1e-6 ? String(Math.round(v)) : v.toFixed(2));
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // ---- lanes -------------------------------------------------------------------------------------
  const lanes = data.lanes.map((ln, i) => {
    const order = ln.spans.map((s, k) => k).sort((p, q) => ln.spans[p][0] - ln.spans[q][0]);
    const spans = order.map((k) => ln.spans[k]);
    const info = order.map((k) => (ln.info && ln.info[k]) || {});
    const pos = order.slice();                                // position in the source's own order
    let maxLen = 0;
    for (const [a, b] of spans) maxLen = Math.max(maxLen, b - a);
    const beats = ln.beats ? ln.beats.slice().sort((p, q) => p - q) : null;
    return Object.assign({}, ln, { id: i, spans, info, pos, maxLen, beats, runs: beats ? runsOf(beats) : null });
  });
  for (const ln of lanes) {
    ln.twin = lanes.find((o) => o !== ln && o.path === ln.path && o.source !== ln.source) || null;
  }
  function runsOf(beats) {
    const out = [];
    for (const c of beats) {
      const last = out[out.length - 1];
      if (last && c <= last[1] + 1) last[1] = c; else out.push([c, c]);
    }
    return out;
  }

  // ---- filters -----------------------------------------------------------------------------------
  const shown = { kind: {}, source: {} };
  function checkboxes(groupId, key, values, names) {
    const el = document.getElementById(groupId);
    for (const v of values) {
      shown[key][v] = true;
      const lab = document.createElement('label');
      const box = document.createElement('input');
      box.type = 'checkbox'; box.checked = true; box.dataset[key] = v;
      box.addEventListener('change', () => { shown[key][v] = box.checked; relayout(); });
      lab.append(box, document.createTextNode(names[v] || v));
      el.append(lab);
    }
  }
  const kinds = [...new Set(lanes.map((l) => l.kind))];
  const sources = [...new Set(lanes.map((l) => l.source))];
  checkboxes('tl-kinds', 'kind', kinds, { transfer: 'transfers', firing: 'firings', phase: 'phases' });
  if (sources.length > 1) checkboxes('tl-sources', 'source', sources, { pysim: 'pysim', rtl: 'RTL' });
  else for (const s of sources) shown.source[s] = true;
  const filter = document.getElementById('tl-filter');
  filter.addEventListener('input', () => relayout());

  // ---- view state --------------------------------------------------------------------------------
  const [lo, hi] = data.range;
  const view = { x0: lo, scale: 1, w: 800, h: 200, rows: [], hover: null, cursor: null, measure: null };
  const plotW = () => Math.max(50, view.w - LABEL_W - PAD_R);
  const cx = (c) => LABEL_W + (c - view.x0) * view.scale;
  const cycleAt = (x) => view.x0 + (x - LABEL_W) / view.scale;

  function relayout() {
    const q = filter.value.trim().toLowerCase();
    const vis = lanes.filter((l) => shown.kind[l.kind] && shown.source[l.source]
      && (!q || l.path.toLowerCase().includes(q) || l.label.toLowerCase().includes(q)));
    let y = AXIS_H + 6;
    view.rows = [];
    vis.forEach((ln, i) => {
      if (i > 0) y += vis[i - 1].path === ln.path ? PAIR_GAP : GROUP_GAP;
      view.rows.push({ lane: ln, y });
      y += ROW_H;
    });
    view.w = stage.clientWidth || 800;
    view.h = y + 10;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(view.w * dpr);
    canvas.height = Math.round(view.h * dpr);
    canvas.style.width = view.w + 'px';
    canvas.style.height = view.h + 'px';
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    document.body.dataset.lanes = String(view.rows.length);
    schedule();
  }
  function fit() {
    view.scale = plotW() / Math.max(1, hi - lo);
    view.x0 = lo;
    schedule();
  }
  function zoomAt(x, factor) {
    const c = cycleAt(Math.max(LABEL_W, x));
    const min = plotW() / Math.max(1, (hi - lo) * 4);
    view.scale = Math.min(400, Math.max(min, view.scale * factor));
    view.x0 = c - (Math.max(LABEL_W, x) - LABEL_W) / view.scale;
    schedule();
  }

  // ---- drawing -----------------------------------------------------------------------------------
  let pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; draw(); });
  }
  function niceStep(minCycles) {
    const p = Math.pow(10, Math.floor(Math.log10(Math.max(minCycles, 1e-9))));
    for (const m of [1, 2, 5, 10]) if (m * p >= minCycles) return Math.max(1, m * p);
    return Math.max(1, 10 * p);
  }
  function firstIndex(ln, c0) {               // the first span that may reach c0
    const target = c0 - ln.maxLen - 1;
    let a = 0, b = ln.spans.length;
    while (a < b) { const m = (a + b) >> 1; if (ln.spans[m][0] < target) a = m + 1; else b = m; }
    return a;
  }
  function draw() {
    const W = view.w, H = view.h;
    const ink = cssVar('--ink'), ink2 = cssVar('--ink2'), grid = cssVar('--grid'), line = cssVar('--line');
    ctx.fillStyle = cssVar('--surface');
    ctx.fillRect(0, 0, W, H);
    const c0 = view.x0, c1 = view.x0 + plotW() / view.scale;

    // grid and axis
    const step = niceStep(80 / view.scale);
    ctx.font = '11px Helvetica, Arial, sans-serif';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    for (let c = Math.ceil(c0 / step) * step; c <= c1; c += step) {
      const x = Math.round(cx(c)) + 0.5;
      ctx.strokeStyle = grid; ctx.beginPath(); ctx.moveTo(x, AXIS_H); ctx.lineTo(x, H); ctx.stroke();
      ctx.fillStyle = ink2; ctx.fillText(fmt(c), x, AXIS_H / 2);
    }
    ctx.strokeStyle = line;
    ctx.beginPath(); ctx.moveTo(LABEL_W, AXIS_H + 0.5); ctx.lineTo(W - PAD_R, AXIS_H + 0.5); ctx.stroke();

    // measure band (under the lanes)
    if (view.measure) {
      const a = Math.min(view.measure.a, view.measure.b), b = Math.max(view.measure.a, view.measure.b);
      ctx.fillStyle = cssVar('--measure');
      ctx.fillRect(cx(a), AXIS_H, (b - a) * view.scale, H - AXIS_H);
    }

    for (const row of view.rows) drawLane(row, c0, c1, ink, ink2);

    // cursor
    if (view.cursor !== null && view.cursor >= LABEL_W && view.cursor <= W - PAD_R) {
      const c = Math.floor(cycleAt(view.cursor));
      const x = Math.round(cx(c + 0.5)) + 0.5;
      ctx.strokeStyle = cssVar('--focus'); ctx.beginPath(); ctx.moveTo(x, AXIS_H); ctx.lineTo(x, H); ctx.stroke();
      const label = 'cycle ' + c;
      ctx.font = '600 11px Helvetica, Arial, sans-serif';
      const tw = ctx.measureText(label).width + 10;
      ctx.fillStyle = cssVar('--focus'); ctx.fillRect(x - tw / 2, 4, tw, AXIS_H - 10);
      ctx.fillStyle = cssVar('--surface'); ctx.textAlign = 'center'; ctx.fillText(label, x, AXIS_H / 2 - 1);
    }
    if (view.measure) {
      const a = Math.min(view.measure.a, view.measure.b), b = Math.max(view.measure.a, view.measure.b);
      const text = '\u0394 ' + fmt(b - a) + ' cycles';
      ctx.font = '600 12px Helvetica, Arial, sans-serif'; ctx.textAlign = 'left';
      ctx.fillStyle = cssVar('--focus');
      ctx.fillText(text, Math.min(W - 120, cx(b) + 6), AXIS_H + 12);
      document.body.dataset.measure = fmt(b - a);
    }
    // label gutter over anything that spilled left
    document.body.dataset.renders = String(Number(document.body.dataset.renders || 0) + 1);
    document.body.dataset.mode = view.scale >= BOX_AT ? 'box' : view.scale >= TICK_AT ? 'tick' : 'bar';
  }

  function drawLane(row, c0, c1, ink, ink2) {
    const ln = row.lane, y = row.y;
    // label
    ctx.save();
    ctx.fillStyle = cssVar('--surface'); ctx.fillRect(0, y - 1, LABEL_W - 4, ROW_H + 2);
    ctx.fillStyle = ln.colour; ctx.fillRect(8, y + 5, 4, ROW_H - 10);
    ctx.font = '12px Helvetica, Arial, sans-serif'; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    const badge = ln.source === 'rtl' ? 'RTL' : 'pysim';
    ctx.fillStyle = ink2; ctx.font = '10px Helvetica, Arial, sans-serif';
    const bw = ctx.measureText(badge).width;
    ctx.fillText(badge, LABEL_W - 12 - bw, y + ROW_H / 2);
    ctx.fillStyle = ink; ctx.font = '12px Helvetica, Arial, sans-serif';
    let text = ln.label;
    const room = LABEL_W - 30 - bw - 12;
    while (text.length > 4 && ctx.measureText(text).width > room) text = '\u2026' + text.slice(2);
    ctx.fillText(text, 18, y + ROW_H / 2);
    // plot area
    ctx.beginPath(); ctx.rect(LABEL_W, y - 1, plotW(), ROW_H + 2); ctx.clip();
    ctx.globalAlpha = ln.source === 'pysim' && ln.twin ? 0.6 : 1;
    ctx.fillStyle = ln.colour; ctx.strokeStyle = ln.colour;
    const s = view.scale;
    if (ln.kind === 'transfer') {
      const top = y + 3, h = ROW_H - 6;
      if (s >= TICK_AT) {
        // a tick per word: its beats, or a word every cycle of each message
        const tw = Math.max(1, s * 0.7);
        const tick = (c) => ctx.fillRect(cx(c) + (s - tw) / 2, top, tw, h);
        if (ln.beats) {
          for (const c of ln.beats) if (c >= c0 - 1 && c <= c1 + 1) tick(c);
        } else {
          for (let i = firstIndex(ln, c0); i < ln.spans.length && ln.spans[i][0] <= c1; i++) {
            const [a, b] = ln.spans[i];
            for (let c = Math.max(Math.floor(a), Math.floor(c0) - 1); c <= Math.min(b, c1 + 1); c++) tick(c);
          }
        }
        if (s >= BOX_AT) {                    // each message boxed, its index and words written
          ctx.globalAlpha = 1; ctx.lineWidth = 1.5;
          ctx.font = '600 10px Helvetica, Arial, sans-serif'; ctx.textBaseline = 'top'; ctx.textAlign = 'left';
          for (let i = firstIndex(ln, c0); i < ln.spans.length && ln.spans[i][0] <= c1; i++) {
            const [a, b] = ln.spans[i];
            const x = cx(a), w = (b - a + 1) * s;
            ctx.strokeStyle = ln.colour; ctx.strokeRect(x + 0.75, y + 0.75, w - 1.5, ROW_H - 1.5);
            const inf = ln.info[i] || {};
            const label = '#' + (inf.index !== undefined ? inf.index : ln.pos[i]) +
              (inf.nwords !== undefined ? ' \u00b7 ' + inf.nwords + 'w' : '') + (inf.stalled ? ' \u00b7 stall' : '');
            const vx = Math.max(x, LABEL_W), vw = Math.min(x + w, LABEL_W + plotW()) - vx;
            if (ctx.measureText(label).width + 8 < vw) {
              ctx.fillStyle = ink; ctx.fillText(label, vx + 4, y + 2);
            }
          }
        }
      } else {
        const runs = ln.runs || ln.spans;
        for (const [a, b] of runs) {
          if (b < c0 - 1 || a > c1 + 1) continue;
          ctx.fillRect(cx(a), top, Math.max(1, (b - a + 1) * s), h);
        }
      }
    } else {
      // a firing or a phase span: a bar, outlined, with its length when it fits
      const top = y + 5, h = ROW_H - 10;
      ctx.font = '600 10px Helvetica, Arial, sans-serif'; ctx.textBaseline = 'middle'; ctx.textAlign = 'center';
      for (let i = firstIndex(ln, c0); i < ln.spans.length && ln.spans[i][0] <= c1; i++) {
        const [a, b] = ln.spans[i];
        const x = cx(a), w = Math.max(1, (b - a) * s);
        ctx.fillStyle = ln.colour;
        ctx.globalAlpha = (ln.source === 'pysim' && ln.twin ? 0.6 : 1) * 0.45;
        ctx.fillRect(x, top, w, h);
        ctx.globalAlpha = ln.source === 'pysim' && ln.twin ? 0.6 : 1;
        ctx.strokeRect(x + 0.5, top + 0.5, Math.max(0, w - 1), h - 1);
        const label = fmt(b - a) + 'c';
        const vx = Math.max(x, LABEL_W), vw = Math.min(x + w, LABEL_W + plotW()) - vx;
        if (vw > ctx.measureText(label).width + 8) {
          ctx.globalAlpha = 1; ctx.fillStyle = ink; ctx.fillText(label, vx + vw / 2, y + ROW_H / 2);
        }
      }
    }
    ctx.restore();
  }

  // ---- hover cards -------------------------------------------------------------------------------
  function hit(x, y) {
    const row = view.rows.find((r) => y >= r.y - 1 && y <= r.y + ROW_H + 1);
    if (!row || x < LABEL_W) return null;
    const ln = row.lane, c = cycleAt(x), tol = Math.max(0.5, 4 / view.scale);
    let best = null, bestD = Infinity;
    for (let i = firstIndex(ln, c - tol); i < ln.spans.length && ln.spans[i][0] <= c + tol; i++) {
      const [a, b] = ln.spans[i];
      const end = ln.kind === 'transfer' ? b + 1 : b;
      const d = c < a ? a - c : c > end ? c - end : 0;
      if (d <= tol && d < bestD) { best = i; bestD = d; }
    }
    return best === null ? { lane: ln } : { lane: ln, i: best };
  }
  function occurrence(ln, i) {
    const inf = ln.info[i] || {};
    if (inf.index !== undefined) return ['index', inf.index];
    if (inf.occurrence !== undefined) return ['occurrence', inf.occurrence];
    return ['pos', ln.pos[i]];
  }
  function spanRows(ln, i) {
    const [a, b] = ln.spans[i];
    const inf = ln.info[i] || {};
    const len = ln.kind === 'transfer' ? b - a + 1 : b - a;
    const rows = [['cycles', fmt(a) + ' \u2013 ' + fmt(b) + '  (' + fmt(len) + (ln.kind === 'transfer' ? ' cycles)' : ' long)')]];
    const [key, val] = occurrence(ln, i);
    rows.unshift([ln.kind === 'firing' ? 'firing' : key === 'index' ? 'message' : 'occurrence', '#' + val]);
    if (inf.nwords !== undefined) rows.push(['words', inf.nwords]);
    if (inf.stalled) rows.push(['stalled', 'yes \u2013 the other side held it']);
    if (inf.features && Object.keys(inf.features).length) {
      rows.push(['features', Object.entries(inf.features).map(([k, v]) => k + '=' + v).join(', ')]);
    }
    if (inf.predicted !== undefined) rows.push(['predicted', fmt(inf.predicted) + ' cycles']);
    if (inf.pysim !== undefined && ln.source === 'rtl') rows.push(['pysim', fmt(inf.pysim) + ' cycles']);
    if (inf.unframed) rows.push(['note', 'word total differs from pysim: not framed']);
    return rows;
  }
  function twinOf(ln, i) {
    const t = ln.twin;
    if (!t) return null;
    const [key, val] = occurrence(ln, i);
    for (let j = 0; j < t.spans.length; j++) {
      const [k2, v2] = occurrence(t, j);
      if (k2 === key && v2 === val) return j;
    }
    return null;
  }
  function showCard(h, ev) {
    if (!h || h.i === undefined) { card.hidden = true; return; }
    const ln = h.lane;
    const table = (rows) => '<table>' + rows.map(([k, v]) => '<tr><td>' + esc(k) + '</td><td>' + esc(v) + '</td></tr>').join('') + '</table>';
    let htm = '<h2>' + esc(ln.path) + '</h2>' + table([['source', ln.source === 'rtl' ? 'RTL' : 'pysim'], ['kind', ln.kind]].concat(spanRows(ln, h.i)));
    const j = twinOf(ln, h.i);
    if (j !== null) {
      const t = ln.twin;
      const d = t.spans[j][0] - ln.spans[h.i][0];
      const len = (l, k) => (l.kind === 'transfer' ? l.spans[k][1] - l.spans[k][0] + 1 : l.spans[k][1] - l.spans[k][0]);
      const dl = len(t, j) - len(ln, h.i);
      htm += '<div class="tl-twin">' + table([
        [(t.source === 'rtl' ? 'RTL' : 'pysim'), fmt(t.spans[j][0]) + ' \u2013 ' + fmt(t.spans[j][1])],
        ['starts', (d === 0 ? 'together' : (d > 0 ? fmt(d) + ' cycles later' : fmt(-d) + ' cycles earlier'))],
        ['length', dl === 0 ? 'the same' : (dl > 0 ? '+' : '') + fmt(dl) + ' cycles'],
      ]) + '</div>';
    }
    card.innerHTML = htm;
    card.hidden = false;
    const r = card.getBoundingClientRect();
    let left = ev.clientX + 14, top = ev.clientY + 14;
    if (left + r.width > window.innerWidth - 8) left = ev.clientX - r.width - 14;
    if (top + r.height > window.innerHeight - 8) top = ev.clientY - r.height - 14;
    card.style.left = Math.max(4, left) + 'px';
    card.style.top = Math.max(4, top) + 'px';
  }

  // ---- interaction -------------------------------------------------------------------------------
  let drag = null;
  const local = (ev) => { const r = canvas.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
  canvas.addEventListener('wheel', (ev) => {
    ev.preventDefault();
    const [x] = local(ev);
    zoomAt(x, Math.exp(-ev.deltaY * 0.0015));
  }, { passive: false });
  canvas.addEventListener('pointerdown', (ev) => {
    const [x] = local(ev);
    canvas.setPointerCapture(ev.pointerId);
    if (ev.shiftKey && x >= LABEL_W) {
      const c = Math.round(cycleAt(x));
      view.measure = { a: c, b: c };
      drag = { measure: true };
    } else {
      drag = { x, x0: view.x0 };
      canvas.classList.add('dragging');
    }
    card.hidden = true;
  });
  canvas.addEventListener('pointermove', (ev) => {
    const [x, y] = local(ev);
    view.cursor = x;
    if (drag && drag.measure) {
      view.measure.b = Math.round(cycleAt(x));
    } else if (drag) {
      view.x0 = drag.x0 - (x - drag.x) / view.scale;
    } else {
      showCard(hit(x, y), ev);
    }
    schedule();
  });
  canvas.addEventListener('pointerup', () => { drag = null; canvas.classList.remove('dragging'); });
  canvas.addEventListener('pointerleave', () => { view.cursor = null; card.hidden = true; schedule(); });
  canvas.addEventListener('dblclick', (ev) => { const [x] = local(ev); zoomAt(x, ev.shiftKey ? 0.5 : 2); });
  document.getElementById('tl-fit').addEventListener('click', fit);
  window.addEventListener('keydown', (ev) => {
    if (ev.target === filter) return;
    const mid = LABEL_W + plotW() / 2;
    if (ev.key === '+' || ev.key === '=') zoomAt(mid, 1.5);
    else if (ev.key === '-') zoomAt(mid, 1 / 1.5);
    else if (ev.key === '0') fit();
    else if (ev.key === 'ArrowLeft') { view.x0 -= plotW() / view.scale / 8; schedule(); }
    else if (ev.key === 'ArrowRight') { view.x0 += plotW() / view.scale / 8; schedule(); }
    else if (ev.key === 'Escape') { view.measure = null; delete document.body.dataset.measure; schedule(); }
  });
  window.addEventListener('resize', () => { const c = view.x0; relayout(); view.x0 = c; });
  if (window.matchMedia) window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', schedule);

  // test hooks: what a browser test drives
  window.wfTimeline = {
    view, lanes, fit,
    zoomTo(a, b) { view.scale = plotW() / Math.max(1e-6, b - a); view.x0 = a; schedule(); },
    xOf: (c) => cx(c), rowOf: (path, source) => view.rows.find((r) => r.lane.path === path && r.lane.source === source),
  };

  try {
    relayout();
    fit();
  } catch (e) {
    document.body.dataset.error = String(e);
    throw e;
  }
})();
