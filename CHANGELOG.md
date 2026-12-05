# Changelog

All notable changes to `plat` are recorded here, following
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.1]

### Added
- Generated documentation figures (`docs/figures/make_figures.py`): renderer
  scaling in page weight and DOM nodes, generation time, the four palettes as
  rendered, and the categorical hues under simulated color vision deficiency.
- CI gate proving the committed figures match the script, with the timing
  figure excluded because wall-clock measurements legitimately differ between
  machines.
- `docs` extra for the figure dependencies.

### Fixed
- `PointLayer.scale` was accepted and then ignored: both renderers drew every
  point in the layer's flat `color` regardless of the scale and the frame's
  values. Both now build per-point RGBA buffers, and the Leaflet path shades
  each marker individually.

### Known limitations
- Eight categorical hues cannot be made safely distinguishable under every
  color vision deficiency, and this palette is not an exception. Measured
  separations are published in
  [docs/getting-started.md](docs/getting-started.md#how-the-categorical-hues-hold-up-under-color-vision-deficiency);
  the dark palette separates worse than the light one. Below about five series
  the separation is comfortable in every simulation.

## [0.1.0]

### Added
- GPU renderer built on deck.gl and MapLibre, emitting one self-contained HTML
  file with data as base64 typed arrays and H3 identifiers resolved on the GPU.
- Leaflet fallback renderer, kept as the reference implementation and used for
  environments without WebGL.
- `HexFrame`, `PointFrame`, `PathFrame`, validated at construction, with Arrow
  and mapping constructors.
- `HexLayer`, `PointLayer`, `PathLayer`, declarative and renderer-agnostic.
  Point radii scale by area rather than radius.
- Palette with designed light and dark variants: sequential, diverging and a
  fixed categorical order that refuses to cycle.
- Renderer registry with `auto` resolution and a warning on fallback.
- Benchmark comparing page weight, DOM node count and generation time against
  folium.

### Known limitations
- The Leaflet fallback has no key-free dark basemap, cannot extrude, and
  computes hexagon boundaries on the CPU. CartoDB raster tiles now require an
  API key, so the fallback defaults to OpenStreetMap. See
  [docs/renderers.md](docs/renderers.md).

