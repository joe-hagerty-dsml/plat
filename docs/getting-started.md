# Getting started

A shaded hazard map in about ten lines.

## Install

```bash
pip install "plat[all] @ git+https://github.com/joe-hagerty-dsml/plat.git"
```

The core needs only NumPy. Everything else is an extra, so a deployment that
only draws points never installs H3:

| Extra | Install | Adds |
|---|---|---|
| `hex` | `pip install "plat[hex]"` | H3 geometry — required for hex layers |
| `arrow` | `pip install "plat[arrow]"` | Reading frames straight from Parquet/Arrow |
| `folium` | `pip install "plat[folium]"` | The Leaflet fallback renderer |
| `all` | `pip install "plat[all]"` | All of the above |

## Your first map

```python
import h3
import numpy as np
import plat

center = h3.latlng_to_cell(41.82, -71.41, 7)
cells = list(h3.grid_disk(center, 20))
values = np.random.default_rng(0).random(len(cells))

frame = plat.HexFrame(np.array(cells, dtype=object), values)
m = plat.Map(title="Ice accretion hazard", subtitle="Rhode Island · H3 r7", mode="dark")
m.add(plat.HexLayer(name="Ice index", frame=frame), legend="index")
m.save("hazard.html")
```

That writes a **self-contained** HTML file: no server, no build step, no API
key. Open it from disk, commit it, or publish it to GitHub Pages unchanged.

> Nothing is drawn until `to_html()` or `save()` is called, so layers can be
> added, reordered and hidden without recomputing anything.

## Reading from a gold-layer table

Arrow is the intended transport — a Parquet table goes to the renderer without
passing through Python objects per row:

```python
import pyarrow.parquet as pq

table = pq.read_table("gold/hazard_ice.parquet", columns=["cell", "value"])
frame = plat.HexFrame.from_arrow(table)
```

A missing column raises and names what it looked for, rather than producing an
empty map.

## Three layer types

```python
m = plat.Map(title="Exposure")

m.add(plat.HexLayer(name="Hazard index", frame=frame), legend="index")

m.add(plat.PointLayer(
    name="Substations",
    frame=plat.PointFrame(lon=[-71.41, -71.52], lat=[41.82, 41.90], values=[115.0, 345.0]),
    radius_by_value=True,          # area scales with value, not radius
    color=plat.categorical(3),
))

m.add(plat.PathLayer(
    name="Transmission corridor",
    frame=plat.PathFrame([np.array([[-71.52, 41.90], [-71.41, 41.82]])]),
))
```

Point radii scale by **area**: doubling the value doubles the ink, where radius
scaling would quadruple it and overstate the difference.

## Color, chosen by the job it does

```python
plat.sequential((0.0, 1.0))        # magnitude - one hue, light to dark
plat.diverging((-2.0, 2.0))        # polarity - two poles, neutral midpoint
plat.categorical(0)                # identity - fixed hue order
```

Pass a scale explicitly when the domain should be fixed across maps:

```python
scale = plat.sequential((0.0, 25.0))     # mm of radial ice, same every month
plat.HexLayer(name="Ice", frame=frame, scale=scale)
```

Without an explicit domain the scale fits the data, which makes a quiet month
look as severe as a storm — fix the domain whenever maps are compared.

Two guard rails worth knowing: values outside the domain **clamp** rather than
wrap, and `categorical` **refuses** to cycle past its eighth hue rather than
silently reusing one.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/palette-dark.svg">
  <img alt="Four palette rows: eight categorical hues, a ten-step sequential blue ramp, a seven-step diverging blue-to-red ramp with a neutral center, and four reserved status colors." src="figures/palette-light.svg">
</picture>

Each mode's palette is designed against its own surface rather than derived
from the other. Darkening a light palette produces mud: the hues drift toward
each other and the lightest steps stop separating from the background.

The status colors are reserved for state and never reused as a series hue, and
they are always paired with a label — meaning should never rest on color
alone.

### How the categorical hues hold up under color vision deficiency

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="figures/palette-cvd-dark.svg">
  <img alt="The eight categorical hues shown four times: as seen normally, and simulated under deuteranopia, protanopia and tritanopia. Each row is annotated with its closest-separated pair and the separation value." src="figures/palette-cvd-light.svg">
</picture>

Simulated with the Viénot, Brettel & Mollon (1999) linear approximation and
scored by the smallest luminance-weighted separation between any two hues.
The honest summary, measured rather than asserted:

| | normal | deuteranopia | protanopia | tritanopia |
|---|---|---|---|---|
| light surface | 0.098 | 0.065 | 0.069 | 0.079 |
| dark surface | 0.083 | 0.042 | 0.034 | 0.022 |

Eight hues cannot be made safely distinguishable under every deficiency, and
this palette is not an exception. On the light surface the closest pair under
deuteranopia is the orange and the red — series 2 and 8 — which both converge
toward olive. **The dark palette separates worse than the light one**, with
its closest pair under tritanopia at 0.022.

So: at eight series, do not let color carry meaning on its own. Direct labels,
distinct markers, or small multiples should do the work, with color as
reinforcement. Below about five series the separation is comfortable in every
simulation, which is the practical recommendation.

## Dark mode

```python
plat.Map(title="…", mode="dark")
```

Both modes are designed against their own surface rather than one being an
inversion of the other. On the GPU renderer this includes the basemap; on the
Leaflet fallback it does **not** — see
[Choosing a renderer](renderers.md#2-there-is-no-key-free-dark-basemap).

## Picking a renderer

```python
plat.Map(title="…")                      # auto: GPU, falling back if needed
plat.Map(title="…", renderer="folium")   # force Leaflet
```

The default is right for almost everything. Before forcing the fallback, read
[its known limitations](renderers.md#known-limitations-of-the-leaflet-fallback)
— in particular that **CartoDB tiles now require an API key** and that there is
no key-free dark basemap.

## Run the example

```bash
python examples/quickstart.py
```

Writes light, dark and fallback versions of the same 1,519-cell map, and prints
the size difference between them.

## Where to go next

| If you want to… | Read |
|---|---|
| Choose between renderers | [Choosing a renderer](renderers.md) |
| Understand the wire format | [Architecture](architecture.md) |
| Verify behavior yourself | [Acceptance tests](uat.md) |
