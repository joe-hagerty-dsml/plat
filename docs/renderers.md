# Choosing a renderer

`plat` draws the same map two ways. This page is about which one to pick, and
what you give up by picking the second.

```python
plat.Map(title="…", renderer="auto")     # GPU, falling back if unavailable
plat.Map(title="…", renderer="deck")     # force the GPU path
plat.Map(title="…", renderer="folium")   # force the Leaflet fallback
```

`auto` is the default and prefers `deck`. If you have not thought about it, you
are on the fast path.

---

## The short version

| | `deck` (default) | `folium` (fallback) |
|---|---|---|
| Rendering | WebGL, one canvas | SVG, one node per feature |
| Practical ceiling | millions of features | ~10,000 before panning stutters |
| Page weight | ~29 bytes/cell | ~956 bytes/cell |
| Geometry | H3 resolved on the GPU | boundaries computed in Python |
| Basemap | CARTO vector styles, light **and** dark | OpenStreetMap, light only |
| Needs installing | nothing beyond `numpy` | `folium` |
| Works without WebGL | no | yes |

Measured on identical data (`benchmarks/bench_renderers.py`):

| cells | renderer | generate | page size | DOM nodes |
|---|---|---|---|---|
| 500 | folium | 0.31 s | 0.49 MB | 500 |
| 500 | deck | 0.00 s | 0.02 MB | 0 |
| 10,000 | folium | 6.18 s | 9.56 MB | 10,000 |
| 10,000 | deck | 0.05 s | 0.29 MB | 0 |
| 50,000 | folium | *exceeds a minute to generate* | — | — |
| 50,000 | deck | 0.23 s | 1.44 MB | 0 |

The DOM column is the one that governs whether the map feels responsive.
Panning a Leaflet map makes the browser re-lay-out every node it holds; panning
a canvas redraws one surface. That difference does not appear in page-weight
numbers and is the reason the ceiling is where it is.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/renderer-scaling-dark.svg">
  <img alt="Two log-log panels. Left: page size against hexagon count, with the Leaflet line about thirty times above the WebGL line at every size. Right: vector elements the browser must lay out, rising linearly for Leaflet and pinned at zero for the canvas renderer." src="figures/renderer-scaling-light.svg">
</picture>

Both panels are measured by `docs/figures/make_figures.py` over eight sizes
from 250 to 50,000 cells, with the Leaflet series stopping at 10,000 — past
that the *generator* becomes the bottleneck and the measurement stops being
about rendering.

Page weight per cell is roughly constant for each renderer — 956 bytes against
29 — so the ratio does not improve with scale. What does change with scale is
the absolute number: at 500 cells half a megabyte is merely wasteful, and at
10,000 cells 9.6 MB is a page that will not load on a phone.

### Generation time

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/renderer-timing-dark.svg">
  <img alt="Log-log plot of page generation time against hexagon count. Both renderers scale linearly, with the Leaflet line roughly two orders of magnitude above the WebGL line." src="figures/renderer-timing-light.svg">
</picture>

Almost all of the Leaflet path's time is spent computing hexagon boundary
rings in Python — about seven coordinate pairs per cell — which the GPU path
skips entirely by shipping the H3 identifiers and resolving them on the card.

This figure is **not** byte-reproducible and is excluded from the repository's
figure-diff gate: it measures wall-clock time, which differs between machines
and between runs on one machine. Treat the ratio as the claim and the absolute
numbers as indicative of a 2024 laptop.

---

## Known limitations of the Leaflet fallback

Read this section before choosing `renderer="folium"`. None of these are bugs
in `plat` and none of them have workarounds inside it.

### 1. CartoDB basemap tiles now require an API key

As of folium 1.0, requesting `CartoDB positron` or `CartoDB dark_matter`
emits:

```
UserWarning: CartoDB tiles now require an API key. Please provide one to
continue using the tiles. You can request the key at
https://carto.com/basemaps/apikey/
```

The tiles may render today and stop rendering tomorrow, at CARTO's discretion,
leaving a map with data drawn over a blank background.

**What `plat` does about it.** The fallback defaults to **OpenStreetMap**,
which needs no key. If you want CARTO raster tiles you must opt in and supply
your own key:

```python
plat.Map(title="…", renderer="folium", basemap="https://…/{z}/{x}/{y}.png?api_key=…")
```

**If you maintain existing folium code**, this affects you whether or not you
use `plat`: any call of the form `folium.Map(tiles="CartoDB positron")` is
already requesting key-gated tiles. Searching a codebase for `CartoDB` is
usually enough to find them.

The GPU renderer is unaffected. It uses CARTO's **vector GL styles**
(`basemaps.cartocdn.com/gl/...`), which remain open and unauthenticated — a
different product from the raster tile service.

### 2. There is no key-free dark basemap

`mode="dark"` on the fallback styles the panels, legend and tooltips for a dark
surface but leaves a **light basemap underneath**, because no open raster dark
basemap exists that does not require a key.

If dark mode matters, use the GPU renderer, which has a properly designed dark
map. If you must have both dark and Leaflet, you are supplying your own tile
source.

### 3. Boundaries are computed in Python

The fallback cannot resolve H3 identifiers, so `plat` computes every hexagon
ring on the CPU before rendering — roughly 7 coordinate pairs per cell. That
work is most of the generation time in the table above, and it scales linearly
with cells. The GPU path skips it entirely.

### 4. A feature ceiling, warned rather than enforced

Above 10,000 features the fallback emits:

```
RuntimeWarning: 48,000 features on the Leaflet fallback: it draws one SVG node
each, so the page will be slow to pan above roughly 10,000. The deck renderer
handles this count comfortably.
```

It still renders — a slow map beats no map — and the threshold is adjustable:

```python
from plat.renderers.folium_ import render
render(layers, title="…", max_features=50_000)   # silence it deliberately
```

Raising the limit does not make the page faster. It makes the warning go away.

### 5. Elevation and 3-D are not supported

`HexLayer(elevation=True)` extrudes cells by value on the GPU path. Leaflet is
a 2-D renderer; the flag is ignored rather than approximated, because a faked
extrusion would misrepresent the data.

---

## When the fallback is the right choice

It is a fallback, not a mistake. Reach for it when:

- **WebGL is unavailable** — a locked-down corporate browser, a headless
  environment, a VDI session with no GPU passthrough.
- **You are verifying the GPU path.** The fallback is the reference
  implementation. If a map looks wrong on the fast path, render the same
  `Map` with `renderer="folium"` and compare; the test suite does exactly this.
- **The feature count is genuinely small** — a few hundred assets, where the
  difference is imperceptible and folium's plugin ecosystem may be useful.
- **You need a folium object** to hand to existing code. The fallback's
  rendering path is plain folium, so an existing pipeline keeps working while
  it migrates.

## When it is the wrong choice

- Anything at H3 resolution 8 or finer over a county or larger.
- Anything you intend to publish, where page weight is a user-facing cost:
  9.56 MB against 0.29 MB is the difference between a page that loads on a
  phone and one that does not.
- Anything needing a dark basemap, extrusion, or more than one shaded layer at
  scale.

---

## Forcing a renderer, and what happens if it is missing

```python
from plat.renderers import available, resolve

available()          # ['deck', 'folium'] - what this environment can do
resolve("auto")      # ('deck', <function render>)
resolve("folium")    # ('folium', <function render>) - or falls back, warning
```

Asking for a renderer that is not installed produces a warning and the next
preference, rather than an exception:

```
RuntimeWarning: renderer 'folium' is not installed; falling back to 'deck'
```

This is deliberate and matches the rest of the suite: a degraded result with a
loud explanation is more useful than a traceback, and the warning names exactly
what happened so a surprising-looking map is never a mystery.
