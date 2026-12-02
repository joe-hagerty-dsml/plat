# Architecture

```
HexFrame / PointFrame / PathFrame        data, validated at construction
            │
            ▼
   HexLayer / PointLayer / PathLayer     declarative, renderer-agnostic
            │
            ▼
          Map.add(...)                   composition, nothing drawn yet
            │
            ▼
   renderers.resolve("auto")              deck ─┬─► self-contained HTML
                                         folium ─┘
```

## Why the data layer is the interesting part

A Leaflet-based library serializes one SVG element per feature into the page.
A hexagon therefore costs several hundred bytes of markup and one DOM node, and
the browser's layout engine becomes the bottleneck somewhere around ten
thousand features. Nothing about the drawing is slow; the *document* is slow.

`plat` serializes the same data as typed arrays — colors as `uint8`, positions
as `float32` — which the renderer uploads as GPU vertex attributes. Measured on
identical data, 29 bytes per cell against 956, and zero DOM nodes against one
per cell.

The H3 path goes further: deck.gl resolves cell identifiers to geometry on the
GPU, so the payload carries **no coordinates at all**. That is why the fast
path is also the one that does less work in Python.

## The renderer boundary

Layers describe *what* to draw and never *how*. That separation buys three
things:

1. **A fallback that is a genuine alternative** rather than a different
   product — the same `Map` renders both ways.
2. **Testability without a browser.** The suite asserts on the emitted
   document: colors decode, view state frames the data, the fallback emits
   exactly one `L.polygon` per cell.
3. **A reference implementation.** The GPU path is checked against Leaflet
   rather than trusted, the same way the array backends elsewhere in the suite
   are checked against NumPy.

## Wire format

```python
{"dtype": "uint8", "shape": [1519, 4], "b64": "…", "bytes": 6076}
```

Base64 of the raw little-endian buffer — every browser decodes it natively with
no dependency. The shape travels with the payload so a consumer never infers
stride from length; inferring it is how an off-by-one in a vertex count becomes
a silently mangled map instead of an error.

## Validation at the edges

Frames validate on construction rather than at draw time, because a draw-time
failure is reported from inside a renderer with no useful context:

- cells and values must align, and a frame cannot be empty
- coordinates outside valid lon/lat range raise, which catches transposed pairs
  (though only when the transposition lands out of range — a point in the
  Atlantic is still a point)
- paths need at least two vertices
- non-finite values are dropped by `finite()` rather than mapped to an
  arbitrary color

## What is deliberately absent

- **No tile server.** Output is a static file. Hosting is a web server or
  GitHub Pages, not infrastructure.
- **No commercial basemap dependency.** MapLibre and CARTO's open vector styles
  need no token. The one place a key creeps in is CARTO's *raster* tiles on the
  Leaflet fallback, which is [documented](renderers.md#1-cartodb-basemap-tiles-now-require-an-api-key).
- **No clustering or aggregation.** Deciding what a cell means is the caller's
  job; `plat` draws what it is given. Mixed H3 resolutions are allowed for this
  reason, though mixing them in one layer usually means an aggregation step was
  skipped.
