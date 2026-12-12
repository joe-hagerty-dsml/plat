# plat

**Fast, legible maps for H3-keyed geospatial data — with Leaflet kept as a fallback.**

[![ci](https://github.com/joe-hagerty-dsml/plat/actions/workflows/ci.yml/badge.svg)](https://github.com/joe-hagerty-dsml/plat/actions/workflows/ci.yml)
[![python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](https://www.python.org/downloads/)
[![license](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![code style](https://img.shields.io/badge/style-ruff-261230.svg)](https://github.com/astral-sh/ruff)

A plat is a surveyed map of land parcels, which is roughly what this draws:
hazard indices, asset exposure and network geometry over a hexagonal grid.

Leaflet-based libraries serialize one SVG element per feature into the page, so
the browser's layout engine — not the drawing — becomes the bottleneck somewhere
around ten thousand features. `plat` ships the same data as typed arrays and
lets the GPU resolve H3 identifiers to geometry, so a map holding a full state
at resolution 8 stays interactive.

## Install

```bash
pip install "plat[all] @ git+https://github.com/joe-hagerty-dsml/plat.git"
```

The core needs only NumPy; H3, Arrow and folium are extras.

## Quickstart

```python
import h3
import numpy as np
import plat

cells = list(h3.grid_disk(h3.latlng_to_cell(41.82, -71.41, 7), 20))
values = np.random.default_rng(0).random(len(cells))

m = plat.Map(title="Ice accretion hazard", subtitle="Rhode Island · H3 r7", mode="dark")
m.add(plat.HexLayer(name="Ice index", frame=plat.HexFrame(np.array(cells, dtype=object), values)),
      legend="index")
m.save("hazard.html")
```

One self-contained HTML file. No server, no build step, no API key.

## Measured against folium

Same data, both renderers (`benchmarks/bench_renderers.py`):

| cells | renderer | generate | page size | bytes/cell | DOM nodes |
|---|---|---|---|---|---|
| 500 | folium | 0.31 s | 0.49 MB | 987 | 500 |
| 500 | **plat** | **0.00 s** | **0.02 MB** | **40** | **0** |
| 10,000 | folium | 6.18 s | 9.56 MB | 956 | 10,000 |
| 10,000 | **plat** | **0.05 s** | **0.29 MB** | **29** | **0** |
| 50,000 | folium | *exceeds a minute to generate* | — | — | — |
| 50,000 | **plat** | **0.23 s** | **1.44 MB** | **29** | **0** |

**33× smaller pages, two orders of magnitude faster generation, and no DOM
growth at all.** The last column is the one that decides whether panning is
smooth: Leaflet re-lays-out every node it holds, a canvas redraws one surface.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/renderer-scaling-dark.svg">
  <img alt="Two log-log panels. Left: page size against hexagon count, with the Leaflet line about thirty times above the WebGL line at every size. Right: vector elements the browser must lay out, rising linearly for Leaflet and pinned at zero for the canvas renderer." src="docs/figures/renderer-scaling-light.svg">
</picture>

Both axes are log scaled, and both lines are straight: page weight is linear
in features for each renderer, and the gap is a constant factor rather than
something that closes with scale. The right panel is the one with no
equivalent in a page-size comparison — a canvas emits no vector elements at
all, so the cost of *using* the map does not grow with the data.

## Color is a computation, not a taste

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/palette-dark.svg">
  <img alt="Four palette rows on a light surface: eight categorical hues, a ten-step sequential blue ramp, a seven-step diverging blue-to-red ramp with a neutral center, and four reserved status colors." src="docs/figures/palette-light.svg">
</picture>

A scale is chosen by the job the data does — identity, magnitude, polarity —
and each mode's palette is designed against its own surface rather than
derived from the other, because darkening a light palette produces mud.
`categorical` refuses to cycle past its eighth hue rather than silently
claiming two series are the same.

Rendering speed inside a browser cannot be measured from Python, so the
benchmark reports the things that cause it — page weight, node count and
generation time — rather than asserting a frame rate it cannot observe.

## Space-time cubes

Most of what gets drawn on a map answers *where and when*. Flattening the time
axis to fit a map throws away the two questions an operator actually has: when
does this start, and is it still getting worse.

```python
cube = plat.CubeLayer(
    name="Galloping onset",
    frame=plat.CubeFrame(cells_r9, days, values),
    resolutions=(7, 8),       # the reader picks; the frame's own r9 is always there
    coarsen_how="max",        # a parent reports its hottest child
    network=plat.NetworkCubeFrame(  # the same model, run on the circuit itself
        bus_lon, bus_lat, at_structures, segments, along_spans, days,
    ),
    threshold=0.22,
)
plat.Map(title="Space-time cube", mode="dark").add(cube).save("cube.html")
```

Each time step becomes a translucent slice at its own altitude, and the page
opens tilted because a stack seen from overhead is just a map. From there the
reader drives it: **play** through the series, change **resolution**, switch
between the hex grid and the **network** the model was run against, move the
**floor**, change the **ramp**, and click any hexagon, structure or span.

A click opens a dossier, not a tooltip: the feature's own series, its
percentile against every peer at that step, the same place under every other
model, and — for an asset — the number the grid would have handed it, with the
gap. Since the typical asset agrees with its cell, the readout also links to
the worst disagreement anywhere on the network at that step, so the comparison
is reachable rather than theoretical.

**The stack builds up.** By default the volume accretes: steps 0 to *t* are
drawn with *t* on top, and nothing after it. A slice in the middle of a finished
stack has every later slice in front of it, so scrubbing to one shows the reader
the ones above it — letting it build puts the step in focus at the summit where
nothing can occlude it, and playback reads as the storm arriving rather than as
a highlight sliding through a solid. *One step* and *all* are still there.

**And it reports what it has accumulated.** A volume is a picture of a quantity
nobody can read off it — thirteen translucent slices do not add up by eye. A
running total under the transport charts the sum over the cells actually drawn
as the stack accretes, with a dashed ghost of the rest of the window and the
share alongside.

A strip above the transport shows the share of cells above the floor per step,
which says which moments are worth looking at before the reader looks at any of
them. And the whole view is eight numbers in the URL fragment, so a link lands
on the state it was taken from.

**Three geometries for one model.** H3 cells, a regular raster, and the network
the model was run at — switched with the camera, clock and floor held fixed. A
raster is not a worse hexagon: every pixel covers the same ground, so area is
comparable across the image without anyone arguing about the projection, and it
is what a model that solves on a grid actually produces. `RasterFrame` takes the
same shape `hazard_platform`'s `RasterWindow` produces — values indexed
`[row, col]` with row 0 on the northern edge — so a platform raster, a GeoTIFF
read or an `xarray` field drops in without a reshape.

**Cube or flat map.** A volume answers when something happened; a flat map
answers where it is now. The view toggle collapses the stack to the step in
focus and flattens the camera with it, because a 2-D map seen through a 3-D lens
turns every cell into a trapezoid.

**Scale, position, basemap** — the three things a GIS is expected to answer
without being asked. The scale bar recomputes from the camera on every change,
the cursor reports its coordinates, and the basemap chooser includes *none*,
which matters: a field whose own structure is the subject gets judged against
whatever is underneath it.

Every one of those was a decision frozen into the file before. The page now
ships **values rather than colors** — one byte per cell per step, zero reserved
for absent — which is what leaves all of them open, and which made the page
*smaller* rather than larger: six models at three resolutions, plus 179
structures and 181 spans, in 0.86 MB against 0.77 MB for the old
single-resolution version with none of it.

Two things the controls are there to expose rather than decide:

**The floor decides what the map claims exists.** A full cube is
`n_cells × n_times` polygons and a quiet field is mostly empty, so some floor
is what makes it render at all. It is a slider, and the panel reports what it
is currently hiding.

**Coarsening is a claim about what a parent cell means.** `max` and `mean` give
different pictures, the viewer names which one ran, and the network view is how
you see what the roll-up cost: on a real distribution circuit the grid and the
structures agree to 0.2% of the model's range at native resolution and diverge
to 0.94 on a 0-to-1 onset scale two levels coarser — a cell reporting an onset
no structure inside it experiences.

Full detail in [docs/space-time-cube.md](docs/space-time-cube.md).

## Design

**Color is chosen by the job the data does**, not by taste: one hue light-to-dark
for magnitude, two poles around a neutral for polarity, a fixed order for
identity. Sequential ramps are asserted monotone in luminance and the diverging
midpoint is asserted neutral, in the test suite rather than by eye. Categorical
hues **refuse to cycle** past the eighth slot — a repeated hue silently claims
two things are the same.

**Both modes are designed.** Dark is not an inversion of light; each palette was
stepped against its own surface, basemap included.

**Validation happens at construction**, so a malformed frame fails where the
caller can see it rather than inside a renderer.

## Renderers

```python
plat.Map(title="…")                      # auto: GPU, falling back if needed
plat.Map(title="…", renderer="folium")   # force Leaflet
```

The fallback is a genuine alternative — the same `Map` renders both ways, and
the test suite compares them — but it carries real limitations, including that
**CartoDB tiles now require an API key** and that no key-free dark basemap
exists. Read [Choosing a renderer](docs/renderers.md) before forcing it.

## Documentation

| Document | Covers |
|---|---|
| [Getting started](docs/getting-started.md) | Install, first map, layers, color |
| [Choosing a renderer](docs/renderers.md) | The comparison, and the fallback's limits |
| [Architecture](docs/architecture.md) | Wire format, renderer boundary, what is absent |
| [Acceptance tests](docs/uat.md) | Scenarios traced to automated tests |
| [Development lifecycle](docs/sdlc.md) | Branching, verification, release policy |
| [Contributing](CONTRIBUTING.md) | Setup and the three gates |

Runnable: [`examples/quickstart.py`](examples/quickstart.py)

## The suite

| Repository | Role |
|---|---|
| [`filt`](https://github.com/joe-hagerty-dsml/filt) | state-space filtering, scoring rules, array backends |
| [`nodal`](https://github.com/joe-hagerty-dsml/nodal) | multi-ISO price forecasting and benchmark harness |
| [`firm`](https://github.com/joe-hagerty-dsml/firm) | coherent probabilistic generation forecasting |
| [`arb`](https://github.com/joe-hagerty-dsml/arb) | degradation-aware battery dispatch |
| [`hzrd`](https://github.com/joe-hagerty-dsml/hzrd) | physics-first spatio-temporal hazard modeling |
| [`rsk`](https://github.com/joe-hagerty-dsml/rsk) | actuarial risk, capital and allocation |
| **`plat`** | **mapping for everything above** |

## License

MIT — see [LICENSE](LICENSE).
