"""A page that carries a model and no map.

Most computations are not geographic. A dispatch trace, a reliability
diagram, a reconciliation ladder, a tail fit - none of them wants a
basemap, and shipping deck.gl and maplibre to draw a line chart is a
third of a megabyte spent on nothing.

So this is the same model panel and the same figure kit as the map
viewer, hosted on a page that has neither. The sliders, the run button,
the report, the undocking windows and the three-dimensional surfaces
all come from :mod:`plat.renderers.kit`, which is to say they are the
same code rather than a second implementation of it.

What differs is what the model is handed. A map's ``platCompute`` reads
cells and networks; here it reads whatever the caller shipped as
:attr:`plat.Panel.data`, so the page carries its own inputs and the
model runs against exactly the numbers the reader is looking at.
"""

from __future__ import annotations

import json

from plat.layers import Compute
from plat.palette import CATEGORICAL, INK, INK_MUTED, SURFACE, hex_to_rgba
from plat.renderers.kit import FIGURES_JS, KIT_CSS

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { color-scheme: light dark; }
  html, body { margin: 0; min-height: 100%; background: __SURFACE__;
               color: __INK__;
               font: 13px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI",
               Roboto, Helvetica, Arial, sans-serif; }
  /* One column, because a page whose whole purpose is a model and its
     answer has no second thing competing for the width. */
  #page { max-width: 62rem; margin: 0 auto; padding: 26px 20px 60px;
          display: grid; grid-template-columns: 19rem 1fr; gap: 22px;
          align-items: start; }
  @media (max-width: 760px) { #page { grid-template-columns: 1fr; } }
  #head { grid-column: 1 / -1; }
  #head h1 { margin: 0 0 4px; font-size: 19px; letter-spacing: -.01em; }
  #head p { margin: 0; font-size: 13px; color: __MUTED__; max-width: 46rem; }
  .plat-panel { background: __SURFACE__; color: __INK__;
                border: 1px solid __GRID__; border-radius: 10px;
                padding: 12px 14px; }
  #compute { position: sticky; top: 16px; }
  #out { min-width: 0; }
  #out .plat-panel { margin-bottom: 14px; }
__KIT_CSS__
  /* On a page with no map the model is the page, so its panel is not
     hidden until a model is found - it is the reason the page exists. */
  #compute { display: block; width: auto; }
  #compute-report .gfig { margin: 6px 0 10px; }
</style>
</head>
<body>
<div id="page">
  <div id="head"><h1>__TITLE__</h1>__SUBTITLE__</div>
__COMPUTE_HTML__
  <div id="out"></div>
</div>
<script>
// The caller's model, ahead of the harness that calls it, so the run
// button is only shown once platCompute is known to exist.
__COMPUTE_JS__
</script>
<script>
const SPEC = __SPEC__;

function unpack(payload) {
  // Kept for signature compatibility with the map viewer, so a model
  // written against one host runs unchanged on the other.
  if (!payload || !payload.b64) return payload;
  const bin = atob(payload.b64);
  const buf = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
  const kinds = {uint8: Uint8Array, uint32: Uint32Array, float32: Float32Array};
  return new (kinds[payload.dtype] || Uint8Array)(buf.buffer);
}

const COMPUTE = {bands: [], params: {}, stale: true, selected: null};

function computeCtx() {
  return {data: SPEC.data, unpack};
}

__FIGURES_JS__

function renderReport(res) {
  const el = document.getElementById('out');
  if (!el) return;
  document.querySelectorAll('.fig-window .fig-close').forEach(b => b.click());
  for (const k of Object.keys(FIGS)) delete FIGS[k];
  const groups = (res && res.report) || [];
  el.innerHTML = groups.map(g => {
    const rows = (g.rows || []).map(([k, v, note]) => {
      const head = (k || v)
        ? `<div class="srow"><span>${k}</span><span>${v}</span></div>` : '';
      if (!note) return head;
      if (typeof note === 'object' && note.fig) return head + figureHTML(note);
      return head + (String(note).trimStart().startsWith('<')
        ? `<div class="gfig">${note}</div>`
        : `<p class="gnote">${note}</p>`);
    }).join('');
    return '<div class="plat-panel" id="compute-report">'
      + (g.title ? `<h3>${g.title}</h3>` : '')
      + (g.note ? `<p class="gnote lead">${g.note}</p>` : '') + rows + '</div>';
  }).join('');
  wireFigures(el);
}

function renderComputeOut(res, ms) {
  const out = document.getElementById('compute-out');
  if (!out) return;
  out.innerHTML = ((res && res.summary) || []).map(
    ([k, v]) => `<div class="srow"><span>${k}</span><span>${v}</span></div>`).join('');
}

function wireFolds() {
  document.querySelectorAll('.plat-panel').forEach(panel => {
    const h = panel.querySelector(':scope > h2');
    if (!h || h.classList.contains('fold')) return;
    h.classList.add('fold');
    h.setAttribute('role', 'button');
    h.setAttribute('tabindex', '0');
    const set = open => {
      panel.classList.toggle('collapsed', !open);
      h.setAttribute('aria-expanded', String(open));
    };
    const toggle = () => set(panel.classList.contains('collapsed'));
    h.addEventListener('click', toggle);
    h.addEventListener('keydown', ev => {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggle(); }
    });
    set(panel.dataset.fold !== 'closed');
  });
}

(function wire() {
  const runBtn = document.getElementById('compute-run');
  if (!runBtn || typeof platCompute !== 'function') return;
  const readParams = () => {
    const out = {};
    document.querySelectorAll('#compute [data-param]').forEach(el => {
      out[el.dataset.param] = Number(el.value);
      const o = document.getElementById('cpv-' + el.dataset.param);
      if (o) o.textContent = el.value;
    });
    return out;
  };
  const markStale = () => {
    const st = document.getElementById('compute-state');
    if (st) st.textContent = 'parameters changed';
  };
  const run = () => {
    const st = document.getElementById('compute-state');
    runBtn.disabled = true;
    if (st) st.textContent = 'running…';
    setTimeout(() => {
      const t0 = performance.now();
      let res = null, err = null;
      try {
        res = platCompute(computeCtx(), readParams());
      } catch (e) {
        err = e;
      }
      const ms = Math.round(performance.now() - t0);
      if (err) {
        if (st) st.textContent = 'failed';
        const o = document.getElementById('compute-out');
        if (o) o.innerHTML = `<p class="gnote">${String(err.message || err)}</p>`;
        runBtn.disabled = false;
        return;
      }
      renderComputeOut(res, ms);
      renderReport(res);
      if (st) st.textContent = `${ms} ms`;
      runBtn.disabled = false;
    }, 16);
  };
  document.querySelectorAll('#compute [data-param]').forEach(el =>
    el.addEventListener('input', () => { readParams(); markStale(); }));
  document.querySelectorAll('#compute [data-bit]').forEach(b =>
    b.addEventListener('click', () => {
      const hidden = document.querySelector(
        `#compute input[data-param="${b.dataset.bit}"]`);
      if (!hidden) return;
      const bit = 1 << Number(b.dataset.value);
      const mask = Number(hidden.value) ^ bit;
      if (!mask) return;
      hidden.value = mask;
      b.setAttribute('aria-pressed', String(!!(mask & bit)));
      readParams();
      run();
    }));
  document.querySelectorAll('#compute [data-choice]').forEach(b =>
    b.addEventListener('click', () => {
      const key = b.dataset.choice;
      document.querySelectorAll(`#compute [data-choice="${key}"]`).forEach(o =>
        o.setAttribute('aria-pressed', String(o === b)));
      const hidden = document.querySelector(`#compute input[data-param="${key}"]`);
      if (hidden) hidden.value = b.dataset.value;
      readParams();
      run();
    }));
  const head = document.getElementById('compute-params-head');
  const box = document.querySelector('#compute .params');
  if (head && box) {
    head.addEventListener('click', () => {
      const open = box.style.display === 'none';
      box.style.display = open ? '' : 'none';
      head.setAttribute('aria-expanded', String(open));
    });
  }
  runBtn.addEventListener('click', run);
  readParams();
  wireFolds();
  if (SPEC.computeAuto) run();
})();
</script>
</body>
</html>
"""


def render(
    *,
    title: str,
    subtitle: str = "",
    mode: str = "light",
    compute: Compute,
    data=None,
) -> str:
    """Return a complete HTML document hosting ``compute``."""
    if mode not in ("light", "dark"):
        raise ValueError("mode must be 'light' or 'dark'")
    if compute is None:
        raise ValueError(
            "a Panel is a page whose only content is a model; without one "
            "there is nothing for it to show"
        )
    from plat.renderers.deck import _compute_html

    grid = "#e1e0d9" if mode == "light" else "#2c2c2a"
    # The figure kit reads its colours off SPEC, so a host that omits
    # them ships charts that throw on the first fill. Same keys as the
    # map viewer, so one kit serves both without branching.
    spec = {
        "data": data,
        "computeAuto": bool(compute.auto_run),
        "accent": CATEGORICAL[mode][0],
        "muted": INK_MUTED[mode],
        "badgeInk": INK[mode],
        "badgeDim": INK_MUTED[mode],
        "badgeFace": SURFACE[mode],
        "badgeOnFace": CATEGORICAL[mode][0],
        "accentRGB": list(hex_to_rgba(CATEGORICAL[mode][0])),
        "mutedRGB": list(hex_to_rgba(INK_MUTED[mode], 215)),
    }
    html = (
        _TEMPLATE.replace("__KIT_CSS__", KIT_CSS)
        .replace("__FIGURES_JS__", FIGURES_JS)
        .replace("__TITLE__", title)
        .replace("__SUBTITLE__", f"<p>{subtitle}</p>" if subtitle else "")
        .replace("__SURFACE__", SURFACE[mode])
        .replace("__INK__", INK[mode])
        .replace("__MUTED__", INK_MUTED[mode])
        .replace("__GRID__", grid)
        .replace("__COMPUTE_HTML__", _compute_html(compute))
        .replace("__COMPUTE_JS__", compute.source)
        .replace("__ACCENT__", CATEGORICAL[mode][0])
        .replace("__SPEC__", json.dumps(spec, separators=(",", ":")))
    )
    if "__" in html.replace("__pycache__", ""):
        import re

        left = set(re.findall(r"__[A-Z_]+__", html))
        if left:
            raise AssertionError(f"template tokens left unsubstituted: {sorted(left)}")
    return html
