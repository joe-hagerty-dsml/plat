"""The parts of the viewer that are not about maps.

Figures, the model panel and the fold mechanism are wanted by any page
that carries a computation, and most computations are not geographic -
a dispatch trace, a reliability diagram, a tail fit. Keeping them here
rather than inside the deck template is what lets :mod:`plat.renderers.panel`
reuse them exactly rather than approximately: a figure that behaved
differently on a page without a basemap would be a second implementation
wearing the first one's name.

Both templates interpolate these by name, so there is one copy of the
drawing code and one copy of the CSS that styles it.
"""

from __future__ import annotations

KIT_CSS = """\
  #compute { width: 270px; display: none; }
  body.has-compute #compute { display: block; }

  #compute h2 { margin: 0 0 8px; font-size: 11px; letter-spacing: .06em;
                text-transform: uppercase; color: __MUTED__; }
  #compute #compute-params-head { margin: 2px 0 6px; font-size: 10.5px;
                 letter-spacing: .05em; text-transform: uppercase;
                 color: __MUTED__; cursor: pointer; user-select: none; }
  #compute #compute-params-head::before { content: '▾'; font-size: 9px;
                 margin-right: 5px; display: inline-block; }
  #compute #compute-params-head[aria-expanded="false"]::before {
                 transform: rotate(-90deg); }
  #compute .prow { display: grid; grid-template-columns: 1fr auto;
                   gap: 2px 8px; margin-bottom: 7px; font-size: 12px; }
  #compute .prow label { color: __MUTED__; }
  #compute .prow output { font-variant-numeric: tabular-nums; font-size: 11px; }
  #compute .prow input { grid-column: 1 / -1; width: 100%; accent-color: __ACCENT__; }
  #compute .prow .choice { grid-column: 1 / -1; display: flex; margin: 2px 0 1px; }
  #compute .prow .choice button { flex: 1; padding: 4px 6px; font-size: 11px;
                                  border: 1px solid __GRID__; background: none;
                                  color: __MUTED__; border-radius: 0; }
  #compute .prow .choice button:first-child { border-radius: 7px 0 0 7px; }
  #compute .prow .choice button:last-child { border-radius: 0 7px 7px 0; }
  #compute .prow .choice button[aria-pressed="true"] { background: __ACCENT__;
                                  color: #fff; border-color: __ACCENT__; }
  /* A set of independent toggles wraps rather than sharing one row: with
     four or more of them a single row squeezes every label to nothing. */
  #compute .prow .multi { grid-column: 1 / -1; display: flex; flex-wrap: wrap;
                          gap: 3px; margin: 2px 0 1px; }
  #compute .prow .multi button { padding: 3px 7px; font-size: 10.5px;
                          border: 1px solid __GRID__; border-radius: 999px;
                          background: none; color: __MUTED__; cursor: pointer; }
  #compute .prow .multi button[aria-pressed="true"] { background: __ACCENT__;
                          color: #fff; border-color: __ACCENT__; }
  #compute .prow .ph { grid-column: 1 / -1; font-size: 10.5px; color: __MUTED__; }
  #compute button { padding: 6px 13px; border: 1px solid __ACCENT__; border-radius: 8px;
                    background: __ACCENT__; color: #fff; font: inherit; font-size: 12px;
                    cursor: pointer; }
  #compute button[disabled] { opacity: .55; cursor: progress; }
  #compute #compute-state { margin-left: 9px; font-size: 11px; color: __MUTED__;
                            font-variant-numeric: tabular-nums; }
  #compute-out { margin-top: 9px; font-size: 12px; }
  #compute-out .srow { display: flex; justify-content: space-between; gap: 10px;
                       padding: 2px 0; border-top: 1px solid __GRID__;
                       font-variant-numeric: tabular-nums; }
  #compute-out .srow span:first-child { color: __MUTED__; }
  #compute-out .bandkey { display: flex; align-items: center; gap: 6px;
                          margin-top: 7px; font-size: 11px; color: __MUTED__; }
  #compute-out .bandkey i { width: 14px; height: 10px; border-radius: 2px;
                            display: inline-block; }
  #compute-report h3 { margin: 10px 0 3px; font-size: 10.5px; letter-spacing: .05em;
                       text-transform: uppercase; color: __MUTED__; }
  #compute-report .srow { display: flex; justify-content: space-between; gap: 10px;
                          padding: 2px 0; font-size: 12px;
                          font-variant-numeric: tabular-nums; }
  #compute-report .srow span:first-child { color: __MUTED__; }
  #compute-report .gnote { margin: 1px 0 4px; font-size: 10.5px; color: __MUTED__; }
  #compute-report .gnote.lead { margin: 0 0 5px; }
  #compute-report .gfig { margin: 4px 0 8px; color: __MUTED__; }
  .plat-fig { margin: 5px 0 9px; }
  .plat-fig canvas { display: block; width: 100%; touch-action: none; }
  .fig-head { display: flex; align-items: center; gap: 6px; font-size: 10.5px;
              color: __MUTED__; margin-bottom: 2px; }
  .fig-head span { flex: 1; }
  .fig-pop { border: 1px solid __GRID__; background: none; color: __MUTED__;
             border-radius: 5px; font-size: 11px; line-height: 1;
             padding: 2px 5px; cursor: pointer; }
  .fig-pop:hover { border-color: __ACCENT__; color: __ACCENT__; }
  .fig-foot { margin: 1px 0 0; font-size: 10px; color: __MUTED__; }
  /* Undocked: a real window, over the map, that the reader sizes. */
  .fig-window { position: fixed; left: 20vw; top: 16vh; z-index: 9;
                width: 520px; height: 420px; resize: both; overflow: hidden;
                display: flex; flex-direction: column; padding: 8px 10px 10px; }
  .fig-window .plat-fig { flex: 1; display: flex; flex-direction: column;
                          margin: 0; min-height: 0; }
  .fig-window .plat-fig canvas { flex: 1; min-height: 0; }
  .fig-bar { display: flex; align-items: center; gap: 8px; cursor: move;
             font-size: 10px; color: __MUTED__; margin-bottom: 4px;
             user-select: none; }
  .fig-bar span { flex: 1; }
  .fig-close { border: 0; background: none; color: __MUTED__; cursor: pointer;
               font-size: 15px; line-height: 1; padding: 0 2px; }
  .fig-close:hover { color: __ACCENT__; }
  #compute-select { display: none; margin-top: 10px; padding-top: 9px;
                    border-top: 2px solid __ACCENT__; }
  #compute-select.on { display: block; }
  #compute-select h2 { margin: 0 0 2px; font-size: 13px; text-transform: none;
                       letter-spacing: 0; color: __INK__; }
  #compute-select .sub { margin: 0 0 7px; font-size: 11px; color: __MUTED__; }
  #compute-select h3 { margin: 9px 0 3px; font-size: 10.5px; letter-spacing: .05em;
                       text-transform: uppercase; color: __MUTED__; }
  #compute-select .srow { display: flex; justify-content: space-between; gap: 10px;
                          padding: 2px 0; font-size: 12px;
                          font-variant-numeric: tabular-nums; }
  #compute-select .srow span:first-child { color: __MUTED__; }
  #compute-select .gnote { margin: 1px 0 4px; font-size: 10.5px; color: __MUTED__; }
  /* Every panel folds. A map that needs seven controls, an equipment key
     and a model panel does not have room for all of them open at once,
     and a reader who cannot put one away is reading the map through a
     letterbox. */
  .plat-panel > h2.fold { cursor: pointer; user-select: none; display: flex;
                          align-items: center; gap: 6px; }
  .plat-panel > h2.fold::before { content: '▾'; font-size: 9px; width: 8px;
                                  transition: transform .12s; }
  .plat-panel.collapsed > h2.fold::before { transform: rotate(-90deg); }
  .plat-panel.collapsed > *:not(h2) { display: none; }
  .plat-panel > h2.fold .count { margin-left: auto; font-weight: normal;
                                 font-size: 10px; opacity: .8; }
"""

FIGURES_JS = """\
// ------------------------------------------------------------- figures
// A chart in a side panel is a thumbnail of an argument. These undock
// into a window the reader can size and move, and the three-dimensional
// ones can be turned, because a point cloud seen from one angle is a
// scatter plot with a third of its information hidden behind itself.
const FIGS = {};
let FIG_N = 0;

function figureHTML(spec) {
  const id = 'fig' + (++FIG_N);
  const r0 = spec.fig === 'surface' ? {rx: -0.62, ry: 0.62}
    : {rx: -0.38, ry: 0.72};
  FIGS[id] = {spec, rx: r0.rx, ry: r0.ry, sel: null};
  const h = spec.height || 180;
  return '<div class="plat-fig" data-fig="' + id + '">' +
    '<div class="fig-head"><span>' + (spec.title || '') + '</span>' +
    '<button type="button" class="fig-pop" data-pop="' + id + '" ' +
    'title="open in a window">&#10530;</button></div>' +
    '<canvas data-canvas="' + id + '" style="height:' + h + 'px"></canvas>' +
    '<p class="fig-foot" data-foot="' + id + '"></p></div>';
}

function figColors() {
  return {
    ink: SPEC.badgeInk, muted: SPEC.muted, accent: SPEC.accent,
    face: SPEC.badgeFace,
    grid: 'rgba(' + SPEC.mutedRGB.slice(0, 3).join(',') + ',.22)',
    warm: 'rgb(214,69,38)', cool: 'rgb(42,120,214)',
  };
}

function drawFigure(id) {
  const st = FIGS[id];
  if (!st) return;
  const cv = document.querySelector('[data-canvas="' + id + '"]');
  if (!cv || !cv.clientWidth) return;
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  cv.width = Math.round(w * dpr);
  cv.height = Math.round(h * dpr);
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  g.font = '9px -apple-system, system-ui, sans-serif';
  const kind = st.sel ? 'pairCopula' : st.spec.fig;
  const fn = DRAW[kind];
  if (fn) fn(g, w, h, st);
  const foot = document.querySelector('[data-foot="' + id + '"]');
  if (foot) foot.textContent = st.note || st.spec.foot || '';
}

// A unit cube, rotated and projected. Mild perspective rather than none,
// because an orthographic cube reads as a flat hexagon until it moves.
function project3(p, st, w, h) {
  // A surface uses less of the unit cube than a point cloud does, so it
  // is drawn larger or it floats in a mostly empty panel.
  const s = Math.min(w, h) * (st.spec && st.spec.fig === 'surface' ? 0.92 : 0.62);
  const cx = Math.cos(st.rx), sx = Math.sin(st.rx);
  const cy = Math.cos(st.ry), sy = Math.sin(st.ry);
  const x = p[0] - 0.5, y = p[1] - 0.5, z = p[2] - 0.5;
  const X = x * cy + z * sy;
  let Z = -x * sy + z * cy;
  const Y = y * cx - Z * sx;
  Z = y * sx + Z * cx;
  const k = 1 / (1 + Z * 0.5);
  return [w / 2 + X * s * k, h / 2 - Y * s * k, Z];
}

const CUBE_EDGES = [
  [0, 1], [1, 3], [3, 2], [2, 0], [4, 5], [5, 7], [7, 6], [6, 4],
  [0, 4], [1, 5], [2, 6], [3, 7],
];
const CUBE_PTS = [
  [0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0],
  [0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1],
];

const DRAW = {};

// Three perils at once. The corner box is the region where all three sit
// in their worst decile - the joint exceedance a two-way plot cannot
// show, and the one that decides whether capital is diversified.
DRAW.scatter3d = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const q = d.q || 0.1;
  g.strokeStyle = c.grid;
  g.lineWidth = 1;
  for (const [a, b] of CUBE_EDGES) {
    const p = project3(CUBE_PTS[a], st, w, h);
    const r = project3(CUBE_PTS[b], st, w, h);
    g.beginPath(); g.moveTo(p[0], p[1]); g.lineTo(r[0], r[1]); g.stroke();
  }
  const lo = 1 - q;
  const corner = [
    [lo, lo, lo], [1, lo, lo], [lo, 1, lo], [1, 1, lo],
    [lo, lo, 1], [1, lo, 1], [lo, 1, 1], [1, 1, 1],
  ];
  g.strokeStyle = c.warm;
  g.globalAlpha = 0.75;
  for (const [a, b] of CUBE_EDGES) {
    const p = project3(corner[a], st, w, h);
    const r = project3(corner[b], st, w, h);
    g.beginPath(); g.moveTo(p[0], p[1]); g.lineTo(r[0], r[1]); g.stroke();
  }
  g.globalAlpha = 1;
  const pts = d.pts.map(p => {
    const q3 = project3(p, st, w, h);
    const hot = p[0] > lo && p[1] > lo && p[2] > lo;
    return [q3[0], q3[1], q3[2], hot];
  });
  pts.sort((a, b) => b[2] - a[2]);
  for (const p of pts) {
    g.fillStyle = p[3] ? c.warm : c.muted;
    g.globalAlpha = p[3] ? 0.95 : 0.3;
    g.beginPath();
    g.arc(p[0], p[1], p[3] ? 2.1 : 1.2, 0, 6.2832);
    g.fill();
  }
  g.globalAlpha = 1;
  g.fillStyle = c.muted;
  (d.labels || []).forEach((lab, i) => {
    const axis = [[1, 0, 0], [0, 1, 0], [0, 0, 1]][i].map(v => v ? 1.12 : -0.08);
    const p = project3(axis, st, w, h);
    g.fillText(lab, p[0] - 8, p[1]);
  });
  st.note = 'drag to turn · ' + d.pts.length.toLocaleString() + ' simulated years';
};

// Rank against rank, with the joint-exceedance corner shaded. Its area
// is the probability, which is the point of drawing it rather than
// quoting a coefficient.
function copulaPanel(g, w, h, pts, labels, q, c, tau) {
  const m = 20, X = w - m - 6, Y = h - m - 6;
  // Binned density, not a dot per year. A copula of two thousand points
  // drawn as dots is a grey fog whatever the dependence is; binning
  // makes the corners legible, which is the whole reason to look.
  // Few bins and then smoothed. Two thousand points over six hundred
  // bins is three points a bin, so an unsmoothed density is a
  // checkerboard of sampling error at roughly fifty per cent a cell -
  // which swamps the few per cent of real dependence it is there to
  // show. A 3x3 kernel raises the effective count per cell an order of
  // magnitude and leaves real structure standing.
  const nb = 12;
  const raw = new Float64Array(nb * nb);
  for (const p of pts) {
    const i = Math.min(nb - 1, Math.floor(p[0] * nb));
    const j = Math.min(nb - 1, Math.floor(p[1] * nb));
    raw[j * nb + i] += 1;
  }
  const bins = new Float64Array(nb * nb);
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      let acc = 0, cnt = 0;
      for (let dj = -1; dj <= 1; dj++) {
        for (let di = -1; di <= 1; di++) {
          const jj = j + dj, ii = i + di;
          if (jj < 0 || ii < 0 || jj >= nb || ii >= nb) continue;
          acc += raw[jj * nb + ii];
          cnt++;
        }
      }
      bins[j * nb + i] = acc / cnt;
    }
  }
  // Against the uniform, because the question is never "where are the
  // points" but "where are there more than independence would put".
  const expect = pts.length / (nb * nb);
  // A fixed scale, not the brightest cell: auto-scaling to the noisiest
  // bin makes every panel look equally dependent.
  const mx = 0.35;
  const bw = (X - m) / nb, bh = (Y - 6) / nb;
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      const r = bins[j * nb + i] / expect - 1;
      const a = Math.min(1, Math.abs(r) / mx);
      if (a < 0.04) continue;
      g.fillStyle = (r >= 0 ? 'rgba(42,120,214,' : 'rgba(214,69,38,')
        + (0.08 + 0.72 * a).toFixed(3) + ')';
      g.fillRect(m + i * bw, Y - (j + 1) * bh, bw + 0.5, bh + 0.5);
    }
  }
  g.strokeStyle = c.grid;
  g.strokeRect(m, 6, X - m, Y - 6);
  const cw = (X - m) * q, ch = (Y - 6) * q;
  g.strokeStyle = c.warm;
  g.lineWidth = 1.4;
  g.strokeRect(X - cw, 6, cw, ch);
  g.lineWidth = 1;
  g.fillStyle = c.muted;
  g.fillText(labels[0], m, h - 6);
  g.save();
  g.translate(10, Y);
  g.rotate(-Math.PI / 2);
  g.fillText(labels[1], 0, 0);
  g.restore();
  if (tau !== undefined) {
    g.fillStyle = c.ink;
    g.fillText('tau ' + tau.toFixed(2), m + 4, 18);
  }
  g.fillStyle = c.muted;
  g.fillText('±35% against independence, smoothed', m, h - 16);
}

DRAW.copula = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  copulaPanel(g, w, h, d.pts, d.labels, d.q || 0.1, c, d.tau);
  st.note = d.foot || '';
};

DRAW.pairCopula = (g, w, h, st) => {
  const d = st.spec.data;
  const key = st.sel.join(',');
  const pr = d.pairs[key];
  if (!pr) { st.sel = null; drawFigure(st.id); return; }
  // The same surface the headline pair gets. A drill-down that answered
  // in a different visual language would make the two incomparable.
  const sub = {
    spec: {fig: 'surface', wire: st.spec.wire, data: {
      pts: pr.pts, q: d.q || 0.1, nb: 12, tau: pr.tau,
      labels: [d.labels[st.sel[0]].split(' ')[0],
               d.labels[st.sel[1]].split(' ')[0]],
    }},
    rx: st.rx, ry: st.ry, grid: st.pairGrid,
  };
  DRAW.surface(g, w, h, sub);
  st.pairGrid = sub.grid;
  st.note = sub.note + ' · click to go back';
};

// The matrix. Labels in a gutter rather than over the cells, which is
// what the first version got wrong.
DRAW.matrix = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const n = d.labels.length;
  const gut = 52, top = 13;
  const cell = Math.min((w - gut - 4) / n, (h - top - 6) / n);
  st.geom = {gut, top, cell, n};
  for (let i = 0; i < n; i++) {
    const short = d.labels[i].split(' ')[0];
    g.fillStyle = c.muted;
    g.textAlign = 'right';
    g.fillText(short, gut - 5, top + cell * i + cell / 2 + 3);
    g.textAlign = 'center';
    g.fillText(short, gut + cell * i + cell / 2, top - 3);
    g.textAlign = 'left';
    for (let j = 0; j < n; j++) {
      const v = d.m[i][j];
      const mag = Math.min(1, Math.abs(v) / (d.scale || 1));
      g.fillStyle = i === j ? 'rgba(130,130,130,.18)'
        : (v >= 0 ? 'rgba(42,120,214,' : 'rgba(214,69,38,')
          + (0.10 + 0.78 * mag).toFixed(2) + ')';
      g.fillRect(gut + cell * j, top + cell * i, cell - 1.5, cell - 1.5);
      if (i !== j) {
        g.fillStyle = c.ink;
        g.textAlign = 'center';
        g.fillText(v.toFixed(2), gut + cell * j + cell / 2,
                   top + cell * i + cell / 2 + 3);
        g.textAlign = 'left';
      }
    }
  }
  st.note = d.pairs ? 'click a cell for that pair’s copula' : '';
};

// Axes for the ordinary charts. Log where the data spans decades,
// because a loss curve on linear axes is a vertical line and a floor.
function axes(g, w, h, c, opts) {
  const m = {l: 42, r: 8, t: 10, b: 20};
  g.strokeStyle = c.grid;
  g.lineWidth = 1;
  g.beginPath();
  g.moveTo(m.l, m.t); g.lineTo(m.l, h - m.b); g.lineTo(w - m.r, h - m.b);
  g.stroke();
  g.fillStyle = c.muted;
  g.textAlign = 'right';
  g.fillText(opts.ylab || '', m.l - 4, m.t + 6);
  g.textAlign = 'center';
  g.fillText(opts.xlab || '', (m.l + w - m.r) / 2, h - 4);
  g.textAlign = 'left';
  return m;
}

DRAW.curve = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const m = axes(g, w, h, c, d);
  const tx = v => d.logx ? Math.log10(Math.max(v, 1e-9)) : v;
  const ty = v => d.logy ? Math.log10(Math.max(v, 1e-9)) : v;
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const s of d.series) {
    for (const p of s.pts) {
      x0 = Math.min(x0, tx(p[0])); x1 = Math.max(x1, tx(p[0]));
      y0 = Math.min(y0, ty(p[1])); y1 = Math.max(y1, ty(p[1]));
    }
  }
  if (d.y0 !== undefined) y0 = ty(d.y0);
  const sx = v => m.l + (tx(v) - x0) / Math.max(x1 - x0, 1e-9) * (w - m.l - m.r);
  const sy = v => h - m.b - (ty(v) - y0) / Math.max(y1 - y0, 1e-9) * (h - m.t - m.b);
  (d.marks || []).forEach(mk => {
    g.strokeStyle = c.warm;
    g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(sx(mk.x), m.t); g.lineTo(sx(mk.x), h - m.b); g.stroke();
    g.setLineDash([]);
    g.fillStyle = c.warm;
    g.fillText(mk.label, sx(mk.x) + 3, m.t + 8);
  });
  d.series.forEach((s, i) => {
    g.strokeStyle = s.color || (i ? c.warm : c.cool);
    g.lineWidth = 1.8;
    g.beginPath();
    s.pts.forEach((p, k) => {
      const X = sx(p[0]), Y = sy(p[1]);
      if (k) g.lineTo(X, Y); else g.moveTo(X, Y);
    });
    g.stroke();
    if (s.name) {
      g.fillStyle = g.strokeStyle;
      g.fillText(s.name, m.l + 4, m.t + 8 + i * 11);
    }
  });
  g.fillStyle = c.muted;
  g.textAlign = 'right';
  g.fillText(d.fmt ? d.fmt(d.logy ? Math.pow(10, y1) : y1) : '', m.l - 4, m.t + 6);
  g.fillText(d.fmt ? d.fmt(d.logy ? Math.pow(10, y0) : y0) : '', m.l - 4, h - m.b);
  g.textAlign = 'left';
  st.note = d.foot || '';
};

// Vertical bars against a reference level. The reference is the point:
// a PIT histogram is read against uniform, a pinball profile against the
// loss a calibrated forecast would take, and a bar chart with no line on
// it leaves the reader estimating flatness by eye.
DRAW.bars = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const m = axes(g, w, h, c, d);
  const bars = d.bars;
  const n = bars.length;
  const top = d.max !== undefined
    ? d.max
    : Math.max(...bars.map(b => b.value), d.reference || 0) * 1.12;
  const plotW = w - m.l - m.r, plotH = h - m.t - m.b;
  const bw = plotW / n;
  const sy = v => h - m.b - (v / Math.max(top, 1e-9)) * plotH;

  bars.forEach((b, i) => {
    const x = m.l + i * bw;
    const y = sy(b.value);
    g.fillStyle = b.color || c.cool;
    // Bars that exceed the reference are the interesting half, so they
    // carry the warm color unless the caller has already chosen one.
    if (!b.color && d.reference !== undefined && b.value > d.reference) {
      g.fillStyle = c.warm;
    }
    g.globalAlpha = 0.85;
    g.fillRect(x + 0.5, y, Math.max(bw - 1, 1), h - m.b - y);
    g.globalAlpha = 1;
  });

  if (d.reference !== undefined) {
    g.strokeStyle = c.ink;
    g.setLineDash([4, 3]);
    g.beginPath();
    g.moveTo(m.l, sy(d.reference));
    g.lineTo(w - m.r, sy(d.reference));
    g.stroke();
    g.setLineDash([]);
    if (d.referenceLabel) {
      g.fillStyle = c.muted;
      g.fillText(d.referenceLabel, m.l + 4, sy(d.reference) - 3);
    }
  }

  g.fillStyle = c.muted;
  g.textAlign = 'right';
  g.fillText(d.fmt ? d.fmt(top) : top.toFixed(2), m.l - 4, m.t + 6);
  g.textAlign = 'left';
  // Only the end labels, because twenty tick labels in 150 pixels is a
  // grey smear that reads as decoration.
  if (d.tickLo || d.tickHi) {
    g.fillStyle = c.muted;
    g.fillText(d.tickLo || '', m.l, h - m.b + 11);
    g.textAlign = 'right';
    g.fillText(d.tickHi || '', w - m.r, h - m.b + 11);
    g.textAlign = 'left';
  }
  st.note = d.foot || '';
};

DRAW.lorenz = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const m = axes(g, w, h, c, {xlab: d.xlab, ylab: d.ylab});
  const sx = v => m.l + v * (w - m.l - m.r);
  const sy = v => h - m.b - v * (h - m.t - m.b);
  g.strokeStyle = c.grid;
  g.setLineDash([3, 3]);
  g.beginPath(); g.moveTo(sx(0), sy(0)); g.lineTo(sx(1), sy(1)); g.stroke();
  g.setLineDash([]);
  g.strokeStyle = c.cool;
  g.lineWidth = 1.9;
  g.beginPath();
  d.pts.forEach((p, k) => {
    if (k) g.lineTo(sx(p[0]), sy(p[1])); else g.moveTo(sx(p[0]), sy(p[1]));
  });
  g.stroke();
  g.fillStyle = 'rgba(42,120,214,.10)';
  g.beginPath();
  g.moveTo(sx(0), sy(0));
  d.pts.forEach(p => g.lineTo(sx(p[0]), sy(p[1])));
  g.lineTo(sx(1), sy(0));
  g.fill();
  st.note = d.foot || '';
};

DRAW.waterfall = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const m = {l: 64, r: 8, t: 8, b: 16};
  const bars = d.bars;
  const max = Math.max(...bars.map(b => b.value), d.total || 0);
  const bh = Math.min(16, (h - m.t - m.b) / bars.length - 3);
  bars.forEach((b, i) => {
    const y = m.t + i * (bh + 3);
    const len = (b.value / Math.max(max, 1e-9)) * (w - m.l - m.r);
    g.fillStyle = b.color || c.cool;
    g.globalAlpha = 0.85;
    g.fillRect(m.l, y, Math.max(len, 1), bh);
    g.globalAlpha = 1;
    g.fillStyle = c.muted;
    g.textAlign = 'right';
    g.fillText(b.name.split(' ')[0], m.l - 5, y + bh - 3);
    g.textAlign = 'left';
    g.fillStyle = c.ink;
    g.fillText(b.label || '', m.l + len + 4, y + bh - 3);
  });
  st.note = d.foot || '';
};

// The copula density as a surface, which is what a copula actually is.
// Height is c(u,v), so the volume under any patch of it is the
// probability of landing in that patch - the tail corner is shaded and
// its volume printed, because that number is the reason to look.
function copulaGrid(pts, nb) {
  const raw = new Float64Array(nb * nb);
  for (const p of pts) {
    const i = Math.min(nb - 1, Math.floor(p[0] * nb));
    const j = Math.min(nb - 1, Math.floor(p[1] * nb));
    raw[j * nb + i] += 1;
  }
  const expect = pts.length / (nb * nb);
  const sm = new Float64Array(nb * nb);
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      let acc = 0, cnt = 0;
      for (let dj = -1; dj <= 1; dj++) {
        for (let di = -1; di <= 1; di++) {
          const jj = j + dj, ii = i + di;
          if (jj < 0 || ii < 0 || jj >= nb || ii >= nb) continue;
          acc += raw[jj * nb + ii];
          cnt++;
        }
      }
      // 1.0 is independence, by construction: a uniform copula has
      // density one everywhere, so the surface is flat at that height
      // and every departure is readable as a multiple of it.
      sm[j * nb + i] = acc / cnt / expect;
    }
  }
  return sm;
}

DRAW.surface = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const nb = d.nb || 14;
  const grid = st.grid || (st.grid = copulaGrid(d.pts, nb));
  const q = d.q || 0.1;
  let mx = 0;
  for (let k = 0; k < grid.length; k++) mx = Math.max(mx, grid[k]);
  mx = Math.max(mx, 1.4);
  // Centred on the cube's own middle, so the surface sits in the frame
  // rather than hanging off the bottom of it.
  const zOf = v => 0.18 + 0.64 * (v / mx);

  // Vertex heights, averaged from the cells that meet at each corner,
  // so the surface is a terrain rather than a staircase.
  const nv = nb + 1;
  const hv = new Float64Array(nv * nv);
  for (let j = 0; j < nv; j++) {
    for (let i = 0; i < nv; i++) {
      let acc = 0, cnt = 0;
      for (const [dj, di] of [[-1, -1], [-1, 0], [0, -1], [0, 0]]) {
        const jj = j + dj, ii = i + di;
        if (jj < 0 || ii < 0 || jj >= nb || ii >= nb) continue;
        acc += grid[jj * nb + ii];
        cnt++;
      }
      hv[j * nv + i] = cnt ? acc / cnt : 1;
    }
  }

  const P = (u, v, z) => project3([u, z, v], st, w, h);

  // The floor, so the surface has something to stand on and the corner
  // footprint is visible under it.
  g.strokeStyle = c.grid;
  g.lineWidth = 1;
  const floor = [[0, 0], [1, 0], [1, 1], [0, 1]];
  g.beginPath();
  floor.forEach((p, k) => {
    const r = P(p[0], p[1], 0);
    if (k) g.lineTo(r[0], r[1]); else g.moveTo(r[0], r[1]);
  });
  g.closePath();
  g.stroke();
  g.fillStyle = 'rgba(214,69,38,.12)';
  g.strokeStyle = c.warm;
  g.beginPath();
  [[1 - q, 1 - q], [1, 1 - q], [1, 1], [1 - q, 1]].forEach((p, k) => {
    const r = P(p[0], p[1], 0);
    if (k) g.lineTo(r[0], r[1]); else g.moveTo(r[0], r[1]);
  });
  g.closePath();
  g.fill();
  g.stroke();

  // Quads, painted back to front. No depth buffer here, so the order is
  // the only thing stopping the far side of the surface drawing over
  // the near side.
  const quads = [];
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      const pts = [
        P(i / nb, j / nb, zOf(hv[j * nv + i])),
        P((i + 1) / nb, j / nb, zOf(hv[j * nv + i + 1])),
        P((i + 1) / nb, (j + 1) / nb, zOf(hv[(j + 1) * nv + i + 1])),
        P(i / nb, (j + 1) / nb, zOf(hv[(j + 1) * nv + i])),
      ];
      const depth = (pts[0][2] + pts[1][2] + pts[2][2] + pts[3][2]) / 4;
      const v = grid[j * nb + i];
      const tail = (i + 0.5) / nb > 1 - q && (j + 0.5) / nb > 1 - q;
      quads.push({pts, depth, v, tail});
    }
  }
  quads.sort((a, b) => b.depth - a.depth);
  for (const qd of quads) {
    // Sequential, not diverging: denser is darker. A reader should not
    // have to learn that red means less.
    const t = Math.min(1, Math.max(0, (qd.v - 0.4) / Math.max(mx - 0.4, 0.2)));
    qd.pts.forEach(() => {});
    g.fillStyle = qd.tail
      ? `rgba(214,69,38,${(0.25 + 0.65 * t).toFixed(3)})`
      : `rgba(42,120,214,${(0.10 + 0.72 * t).toFixed(3)})`;
    g.strokeStyle = `rgba(255,255,255,${st.spec.wire === false ? 0 : 0.35})`;
    g.beginPath();
    qd.pts.forEach((p, k) => { if (k) g.lineTo(p[0], p[1]); else g.moveTo(p[0], p[1]); });
    g.closePath();
    g.fill();
    g.stroke();
  }

  g.fillStyle = c.muted;
  g.fillText(d.labels[0], ...P(1.14, 0, 0).slice(0, 2));
  g.fillText(d.labels[1], ...P(0, 1.14, 0).slice(0, 2));
  if (d.tau !== undefined) {
    g.fillStyle = c.ink;
    g.fillText('tau ' + d.tau.toFixed(2), 8, 12);
  }
  // The volume under the shaded corner is its probability, and that is
  // the whole claim of the picture.
  let vol = 0;
  for (const qd of quads) if (qd.tail) vol += qd.v / (nb * nb);
  st.note = 'drag to turn · height 1 is independence · shaded corner holds '
    + (100 * vol).toFixed(1) + '% of years, against ' + (100 * q * q).toFixed(1)
    + '% under independence';
};

// Undocking. A figure in a 19-rem column is a thumbnail; the same figure
// in a window the reader has dragged wide is a chart.
function popFigure(id) {
  const node = document.querySelector('[data-fig="' + id + '"]');
  if (!node || node.closest('.fig-window')) return;
  const home = document.createElement('span');
  home.className = 'fig-home';
  home.dataset.home = id;
  node.parentNode.insertBefore(home, node);
  const win = document.createElement('div');
  win.className = 'plat-panel fig-window';
  win.dataset.win = id;
  const bar = document.createElement('div');
  bar.className = 'fig-bar';
  bar.innerHTML = '<span>drag to move, corner to size</span>' +
    '<button type="button" class="fig-close">&times;</button>';
  win.appendChild(bar);
  win.appendChild(node);
  document.body.appendChild(win);
  const cv = node.querySelector('canvas');
  if (cv) cv.style.height = '';
  let dx = 0, dy = 0, moving = false;
  bar.addEventListener('pointerdown', ev => {
    if (ev.target.closest('.fig-close')) return;
    moving = true;
    dx = ev.clientX - win.offsetLeft;
    dy = ev.clientY - win.offsetTop;
    bar.setPointerCapture(ev.pointerId);
  });
  bar.addEventListener('pointermove', ev => {
    if (!moving) return;
    win.style.left = Math.max(0, ev.clientX - dx) + 'px';
    win.style.top = Math.max(0, ev.clientY - dy) + 'px';
  });
  bar.addEventListener('pointerup', () => { moving = false; });
  bar.querySelector('.fig-close').addEventListener('click', () => {
    home.parentNode.insertBefore(node, home);
    home.remove();
    win.remove();
    if (cv) cv.style.height = (FIGS[id].spec.height || 180) + 'px';
    drawFigure(id);
  });
  if (window.ResizeObserver) {
    new ResizeObserver(() => drawFigure(id)).observe(win);
  }
  drawFigure(id);
}

function wireFigures(root) {
  (root || document).querySelectorAll('.plat-fig').forEach(node => {
    const id = node.dataset.fig;
    const st = FIGS[id];
    if (!st || st.wired) return;
    st.wired = true;
    st.id = id;
    const cv = node.querySelector('canvas');
    const pop = node.querySelector('.fig-pop');
    if (pop) pop.addEventListener('click', () => popFigure(id));
    const spins = st.spec.fig === 'scatter3d' || st.spec.fig === 'surface'
      || (st.spec.fig === 'matrix' && st.spec.data.pairs);
    if (cv && spins) {
      let last = null;
      cv.style.cursor = 'grab';
      cv.addEventListener('pointerdown', ev => {
        last = [ev.clientX, ev.clientY];
        cv.setPointerCapture(ev.pointerId);
        cv.style.cursor = 'grabbing';
      });
      cv.addEventListener('pointermove', ev => {
        if (!last) return;
        st.ry += (ev.clientX - last[0]) * 0.011;
        st.rx += (ev.clientY - last[1]) * 0.011;
        st.rx = Math.max(-1.4, Math.min(1.4, st.rx));
        last = [ev.clientX, ev.clientY];
        drawFigure(id);
      });
      const stop = () => { last = null; cv.style.cursor = 'grab'; };
      cv.addEventListener('pointerup', stop);
      cv.addEventListener('pointerleave', stop);
    }
    if (cv && st.spec.fig === 'matrix' && st.spec.data.pairs) {
      cv.style.cursor = 'pointer';
      cv.addEventListener('click', ev => {
        if (st.sel) { st.sel = null; st.pairGrid = null; drawFigure(id); return; }
        const r = cv.getBoundingClientRect();
        const gm = st.geom;
        if (!gm) return;
        const j = Math.floor((ev.clientX - r.left - gm.gut) / gm.cell);
        const i = Math.floor((ev.clientY - r.top - gm.top) / gm.cell);
        if (i < 0 || j < 0 || i >= gm.n || j >= gm.n || i === j) return;
        const a = Math.min(i, j), b = Math.max(i, j);
        if (st.spec.data.pairs[a + ',' + b]) {
          st.sel = [a, b];
          st.pairGrid = null;
          drawFigure(id);
        }
      });
    }
    drawFigure(id);
  });
}
"""
