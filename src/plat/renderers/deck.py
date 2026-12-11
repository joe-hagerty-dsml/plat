"""GPU renderer: deck.gl over MapLibre, emitted as a self-contained page.

The output is one HTML file with the data embedded as base64 typed arrays and
no server component, so it can be committed, opened from disk, or published to
GitHub Pages unchanged.

Two choices here are worth stating because they are what make it fast. First,
H3 identifiers are passed through and resolved to geometry on the GPU, so the
payload carries no coordinates. Second, colors travel as a uint8 buffer rather
than as per-feature JSON properties, so there is no per-feature object graph
for the browser to allocate and garbage-collect.

MapLibre and the CARTO basemaps are used because both are open and need no API
key; nothing here depends on a commercial tile service.
"""

from __future__ import annotations

import json
from typing import Any

from plat.layers import CubeLayer, HexLayer, Layer, Legend, PathLayer, PointLayer
from plat.palette import CATEGORICAL, INK, INK_MUTED, SURFACE, hex_to_rgba

DECK_VERSION = "9.0.33"
MAPLIBRE_VERSION = "4.7.1"

BASEMAPS = {
    # CARTO's open styles: no token, and both modes are designed rather than
    # inverted, so labels stay legible on each surface.
    "light": "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
    "dark": "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
    "none": None,
}

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<script src="https://unpkg.com/deck.gl@__DECK__/dist.min.js"></script>
<script src="https://unpkg.com/maplibre-gl@__MAPLIBRE__/dist/maplibre-gl.js"></script>
<link href="https://unpkg.com/maplibre-gl@__MAPLIBRE__/dist/maplibre-gl.css" rel="stylesheet">
<style>
  :root { color-scheme: light dark; }
  html, body { margin: 0; height: 100%; background: __SURFACE__; }
  #map { position: absolute; inset: 0; }
  .plat-panel {
    position: absolute; z-index: 2; background: __SURFACE__;
    color: __INK__; border: 1px solid __GRID__; border-radius: 10px;
    padding: 12px 14px; font: 13px/1.45 -apple-system, BlinkMacSystemFont,
    "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    box-shadow: 0 2px 10px rgba(0,0,0,.08);
  }
  #title { top: 14px; left: 14px; max-width: 24rem; }
  #title h1 { margin: 0; font-size: 15px; letter-spacing: -.01em; }
  #title p { margin: 5px 0 0; font-size: 12px; color: __MUTED__; }
  #legend { bottom: 18px; left: 14px; }
  #scrubber { bottom: 18px; right: 14px; min-width: 268px; }
  #scrubber h2 { margin: 0 0 7px; font-size: 12px; letter-spacing: .04em; }
  #scrubber .step { display: block; font-variant-numeric: tabular-nums;
                    color: __MUTED__; margin: 0 0 8px; font-size: 12px; }
  #scrubber input[type=range] { width: 100%; accent-color: __ACCENT__; }
  #scrubber select { width: 100%; margin: 0 0 9px; font: inherit; font-size: 12px;
                     background: __SURFACE__; color: __INK__; border: 1px solid __GRID__;
                     border-radius: 5px; padding: 4px 6px; }
  #scrubber button { margin-top: 8px; font: inherit; font-size: 11px; cursor: pointer;
                     background: transparent; color: __MUTED__; border: 1px solid __MUTED__;
                     border-radius: 5px; padding: 3px 9px; }
  #scrubber button:hover { color: __INK__; border-color: __INK__; }
  #legend .row { display: flex; align-items: center; gap: 8px; margin-top: 5px; }
  #legend .sw { width: 15px; height: 15px; border-radius: 3px; }
  #legend .lbl { font-variant-numeric: tabular-nums; color: __MUTED__; }
  #legend h2 { margin: 0 0 4px; font-size: 12px; letter-spacing: .04em;
               text-transform: uppercase; color: __MUTED__; font-weight: 600; }
  .deck-tooltip {
    font: 12px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
    background: __SURFACE__ !important; color: __INK__ !important;
    border: 1px solid __GRID__ !important; border-radius: 8px !important;
    padding: 7px 9px !important;
  }
</style>
</head>
<body>
<div id="map"></div>
<div class="plat-panel" id="title">
  <h1>__TITLE__</h1>
  __SUBTITLE__
</div>
__LEGEND_HTML__
__SCRUBBER_HTML__
<script>
const SPEC = __SPEC__;

// Base64 -> typed array. The whole point of the wire format: one allocation
// per attribute instead of one object per feature.
// Every dtype the Python side can emit. A missing entry does not degrade,
// it throws on the first unpack and the canvas never appears, so
// test_dtypes_the_python_side_emits_are_all_known pins this to encode().
const DTYPES = {
  uint8: Uint8Array, uint16: Uint16Array, uint32: Uint32Array,
  int16: Int16Array, int32: Int32Array,
  float32: Float32Array, float64: Float64Array,
};
function unpack(payload) {
  const bin = atob(payload.b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new DTYPES[payload.dtype](bytes.buffer);
}

function buildLayer(spec) {
  const {H3HexagonLayer, ScatterplotLayer, PathLayer, SolidPolygonLayer} = deck;
  if (spec.kind === 'cube') {
    // One flat polygon per occupied (time, cell). The ring geometry is sent
    // once for the whole cube and looked up by index here, so a slice costs
    // an index, an altitude and a colour rather than seven coordinate pairs.
    const rings = unpack(spec.rings);
    const cell = unpack(spec.cell);
    const step = unpack(spec.time);
    const alt = unpack(spec.altitude);
    const colors = unpack(spec.colors);
    const stride = spec.ringLength * 2;
    const lo = window.__platTimeLo === undefined ? 0 : window.__platTimeLo;
    const hi = window.__platTimeHi === undefined ? spec.times.length - 1 : window.__platTimeHi;
    return new SolidPolygonLayer({
      id: spec.id,
      data: {length: cell.length},
      getPolygon: (_, {index}) => {
        const base = cell[index] * stride;
        const z = alt[index];
        const ring = [];
        for (let v = 0; v < spec.ringLength; v++) {
          ring.push([rings[base + v * 2], rings[base + v * 2 + 1], z]);
        }
        return ring;
      },
      getFillColor: (_, {index}) => {
        const t = step[index];
        const faded = (t < lo || t > hi) ? spec.fade : 1.0;
        return [
          colors[index * 4], colors[index * 4 + 1], colors[index * 4 + 2],
          Math.round(colors[index * 4 + 3] * faded),
        ];
      },
      extruded: false,
      filled: true,
      wireframe: false,
      pickable: spec.pickable,
      visible: spec.visible && (!window.__platCube || window.__platCube === spec.id),
      _full3d: true,
      updateTriggers: {getFillColor: [spec.id, lo, hi]},
    });
  }
  if (spec.kind === 'hex') {
    const colors = unpack(spec.colors);
    const values = unpack(spec.values);
    return new H3HexagonLayer({
      id: spec.id,
      data: {length: spec.hexes.length},
      getHexagon: (_, {index}) => spec.hexes[index],
      getFillColor: (_, {index}) => [
        colors[index * 4], colors[index * 4 + 1],
        colors[index * 4 + 2], colors[index * 4 + 3],
      ],
      getElevation: (_, {index}) => (spec.elevation ? values[index] : 0),
      extruded: spec.elevation,
      elevationScale: spec.elevationScale,
      stroked: spec.stroke,
      getLineColor: [255, 255, 255, 40],
      lineWidthMinPixels: 0.5,
      pickable: spec.pickable,
      visible: spec.visible,
      updateTriggers: {getFillColor: spec.id, getElevation: spec.id},
    });
  }
  if (spec.kind === 'point') {
    const pos = unpack(spec.positions);
    const radii = unpack(spec.radii);
    const pointColors = spec.colors ? unpack(spec.colors) : null;
    return new ScatterplotLayer({
      id: spec.id,
      data: {length: radii.length},
      getPosition: (_, {index}) => [pos[index * 2], pos[index * 2 + 1]],
      getRadius: (_, {index}) => radii[index],
      getFillColor: pointColors
        ? (_, {index}) => [
            pointColors[index * 4], pointColors[index * 4 + 1],
            pointColors[index * 4 + 2], pointColors[index * 4 + 3],
          ]
        : spec.color,
      updateTriggers: {getFillColor: spec.id},
      radiusMinPixels: 2,
      radiusMaxPixels: 60,
      stroked: true,
      getLineColor: [255, 255, 255, 120],
      lineWidthMinPixels: 0.6,
      pickable: spec.pickable,
      visible: spec.visible,
    });
  }
  if (spec.kind === 'path') {
    return new PathLayer({
      id: spec.id,
      data: spec.paths,
      getPath: d => d,
      getColor: spec.color,
      getWidth: spec.width,
      widthMinPixels: 1.5,
      capRounded: true,
      jointRounded: true,
      pickable: spec.pickable,
      visible: spec.visible,
    });
  }
  throw new Error('unknown layer kind: ' + spec.kind);
}

let layers = SPEC.layers.map(buildLayer);

const DECK = new deck.DeckGL({
  container: 'map',
  mapStyle: SPEC.basemap,
  initialViewState: SPEC.view,
  controller: true,
  layers,
  getTooltip: ({layer, index}) => {
    if (index < 0 || !layer) return null;
    const spec = SPEC.layers.find(s => s.id === layer.id);
    if (!spec || !spec.values) return null;
    const v = unpack(spec.values)[index];
    return {html: `<b>${spec.name}</b><br/>${v.toFixed(3)} ${spec.unit || ''}`};
  },
});

// Time scrubber. A cube shows every step at once; the scrubber is how you
// isolate one without losing the stack it sits in - steps outside the window
// fade rather than vanish, so the slice keeps its context.
(function () {
  const cubes = SPEC.layers.filter(s => s.kind === 'cube');
  const cube = cubes[0];
  const panel = document.getElementById('scrubber');
  if (!cube || !panel) return;
  const pick = document.getElementById('cube-pick');
  // Only one volume is shown at a time; several share the same altitudes
  // and would occlude one another into mud.
  window.__platCube = pick ? pick.value : cube.id;
  const n = cube.times.length;
  const slider = panel.querySelector('input');
  const label = panel.querySelector('.step');
  const allBtn = panel.querySelector('button');
  slider.max = String(n - 1);
  let isolated = false;

  function apply() {
    const t = Number(slider.value);
    window.__platTimeLo = isolated ? t : 0;
    window.__platTimeHi = isolated ? t : n - 1;
    label.textContent = cube.times[t] + (isolated ? '' : '  ·  all ' + n + ' steps');
    DECK.setProps({layers: SPEC.layers.map(buildLayer)});
  }
  slider.addEventListener('input', () => {
    isolated = true;
    allBtn.textContent = 'show all';
    apply();
  });
  if (pick) {
    pick.addEventListener('change', () => { window.__platCube = pick.value; apply(); });
  }
  allBtn.addEventListener('click', () => {
    isolated = !isolated;
    allBtn.textContent = isolated ? 'show all' : 'isolate step';
    apply();
  });
  apply();
})();
</script>
</body>
</html>
"""


def _view_state(
    bounds: tuple[float, float, float, float] | None, *, pitch: float = 0.0
) -> dict[str, Any]:
    """Frame the data. A map that opens on the wrong continent reads as broken.

    ``pitch`` is tilted for a space-time cube, because a stack of slices seen
    from directly overhead is indistinguishable from a single map.
    """
    if bounds is None:
        return {"longitude": -98.0, "latitude": 39.5, "zoom": 3.2, "pitch": pitch, "bearing": 0}
    west, south, east, north = bounds
    span = max(east - west, north - south, 1e-4)
    # Web Mercator doubles scale per zoom level, so fitting a span is
    # logarithmic in it. The previous linear fit was tuned around
    # state-sized extents and saturated badly below them: a 0.2 degree
    # region came out at zoom 8, which frames a distribution circuit as a
    # smudge somewhere near a city name. One level is held back as margin so
    # the outermost features are never clipped by the viewport edge.
    import math

    zoom = max(1.0, min(15.0, math.log2(360.0 / span) - 1.0))
    return {
        "longitude": (west + east) / 2,
        "latitude": (south + north) / 2,
        "zoom": round(zoom, 2) - (0.8 if pitch else 0.0),
        "pitch": pitch,
        "bearing": -22.0 if pitch else 0.0,
    }


def _layer_spec(layer: Layer) -> dict[str, Any]:
    base = {
        "id": _slug(layer.name),
        "name": layer.name,
        "visible": layer.visible,
        "pickable": layer.pickable,
    }
    if isinstance(layer, HexLayer):
        payload = layer.frame.to_gpu_payload(layer.colors())
        return {
            **base,
            "kind": "hex",
            **payload,
            "elevation": layer.elevation,
            "elevationScale": layer.elevation_scale,
            "stroke": layer.stroke,
        }
    if isinstance(layer, CubeLayer):
        from plat.data import encode

        rec = layer.slices()
        rings = layer.frame.boundaries()
        return {
            **base,
            "kind": "cube",
            "rings": encode(rings.reshape(len(rings), -1), "float32"),
            "ringLength": int(rings.shape[1]),
            "cell": encode(rec["cell"], "uint32"),
            "time": encode(rec["time"], "uint16"),
            "altitude": encode(rec["altitude"], "float32"),
            "colors": encode(rec["rgba"], "uint8"),
            "values": encode(rec["values"], "float32"),
            "times": [str(t) for t in layer.frame.times],
            "fade": 0.12,
            "sliceHeight": layer.slice_height_m,
        }
    if isinstance(layer, PointLayer):
        from plat.data import encode

        point_colors = layer.colors()

        return {
            **base,
            "kind": "point",
            "positions": encode(layer.frame.positions(), "float32"),
            "radii": encode(layer.radii(), "float32"),
            "values": encode(layer.frame.values, "float32")
            if layer.frame.values is not None
            else None,
            "color": list(hex_to_rgba(layer.color, int(layer.opacity * 255))),
            "colors": encode(point_colors, "uint8") if point_colors is not None else None,
        }
    if isinstance(layer, PathLayer):
        return {
            **base,
            "kind": "path",
            "paths": [p.tolist() for p in layer.frame.paths],
            "color": list(hex_to_rgba(layer.color, int(layer.opacity * 255))),
            "width": layer.width_m,
            "values": None,
        }
    raise TypeError(f"deck renderer cannot draw {type(layer).__name__}")


def _slug(name: str) -> str:
    return name.lower().replace(" ", "-")


def _scrubber_html(layers: list[Layer]) -> str:
    """Only drawn when there is a time axis to scrub.

    With more than one cube the panel also carries a selector, because
    stacking several space-time volumes in the same view is unreadable -
    they occupy the same altitudes and occlude each other.
    """
    cubes = [lay for lay in layers if isinstance(lay, CubeLayer)]
    if not cubes:
        return ""
    chooser = ""
    if len(cubes) > 1:
        options = "".join(f'<option value="{_slug(c.name)}">{c.name}</option>' for c in cubes)
        chooser = f'<select id="cube-pick" aria-label="model">{options}</select>'
    return (
        '<div class="plat-panel" id="scrubber">'
        f"<h2>{cubes[0].frame.n_times} time steps</h2>"
        f"{chooser}"
        '<span class="step"></span>'
        '<input type="range" min="0" value="0" step="1" aria-label="time step">'
        "<button>isolate step</button>"
        "</div>"
    )


def _legend_html(legends: list[Legend], mode: str) -> str:
    if not legends:
        return ""
    rows = []
    for legend in legends:
        rows.append(f"<h2>{legend.title}</h2>")
        for value, color in legend.stops:
            label = f"{value:,.3g} {legend.unit}".strip()
            rows.append(
                f'<div class="row"><span class="sw" style="background:{color}"></span>'
                f'<span class="lbl">{label}</span></div>'
            )
    return '<div class="plat-panel" id="legend">' + "".join(rows) + "</div>"


def render(
    layers: list[Layer],
    *,
    title: str,
    subtitle: str = "",
    mode: str = "light",
    basemap: str = "auto",
    bounds: tuple[float, float, float, float] | None = None,
    legends: list[Legend] | None = None,
) -> str:
    """Return a complete HTML document."""
    if mode not in ("light", "dark"):
        raise ValueError("mode must be 'light' or 'dark'")
    style = BASEMAPS[mode] if basemap == "auto" else BASEMAPS.get(basemap, basemap)

    spec = {
        "layers": [_layer_spec(layer) for layer in layers],
        # A cube seen from overhead is just a map, so tilt when one is present.
        "view": _view_state(
            bounds,
            pitch=52.0 if any(isinstance(lay, CubeLayer) for lay in layers) else 0.0,
        ),
        "basemap": style,
    }
    grid = "#e1e0d9" if mode == "light" else "#2c2c2a"
    subtitle_html = f"<p>{subtitle}</p>" if subtitle else ""

    return (
        _TEMPLATE.replace("__TITLE__", title)
        .replace("__SUBTITLE__", subtitle_html)
        .replace("__DECK__", DECK_VERSION)
        .replace("__MAPLIBRE__", MAPLIBRE_VERSION)
        .replace("__SURFACE__", SURFACE[mode])
        .replace("__INK__", INK[mode])
        .replace("__MUTED__", INK_MUTED[mode])
        .replace("__GRID__", grid)
        .replace("__LEGEND_HTML__", _legend_html(legends or [], mode))
        .replace("__SCRUBBER_HTML__", _scrubber_html(layers))
        .replace("__ACCENT__", CATEGORICAL[mode][0])
        .replace("__SPEC__", json.dumps(spec, separators=(",", ":")))
    )
