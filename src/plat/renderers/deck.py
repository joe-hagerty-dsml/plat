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

from plat.layers import HexLayer, Layer, Legend, PathLayer, PointLayer
from plat.palette import INK, INK_MUTED, SURFACE, hex_to_rgba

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
<script>
const SPEC = __SPEC__;

// Base64 -> typed array. The whole point of the wire format: one allocation
// per attribute instead of one object per feature.
const DTYPES = {uint8: Uint8Array, int32: Int32Array, float32: Float32Array};
function unpack(payload) {
  const bin = atob(payload.b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new DTYPES[payload.dtype](bytes.buffer);
}

function buildLayer(spec) {
  const {H3HexagonLayer, ScatterplotLayer, PathLayer} = deck;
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

const layers = SPEC.layers.map(buildLayer);

new deck.DeckGL({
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
</script>
</body>
</html>
"""


def _view_state(bounds: tuple[float, float, float, float] | None) -> dict[str, Any]:
    """Frame the data. A map that opens on the wrong continent reads as broken."""
    if bounds is None:
        return {"longitude": -98.0, "latitude": 39.5, "zoom": 3.2, "pitch": 0, "bearing": 0}
    west, south, east, north = bounds
    span = max(east - west, north - south, 1e-4)
    # Empirical fit to the Web Mercator zoom ladder, biased one notch out so
    # the outermost features are never clipped by the viewport edge.
    zoom = max(1.0, min(14.0, 8.6 - 1.45 * (span / 0.5)))
    return {
        "longitude": (west + east) / 2,
        "latitude": (south + north) / 2,
        "zoom": round(zoom, 2),
        "pitch": 0,
        "bearing": 0,
    }


def _layer_spec(layer: Layer) -> dict[str, Any]:
    base = {
        "id": layer.name.lower().replace(" ", "-"),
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
        "view": _view_state(bounds),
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
        .replace("__SPEC__", json.dumps(spec, separators=(",", ":")))
    )
