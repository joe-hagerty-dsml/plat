# `plat` documentation

**Fast, legible maps for H3-keyed geospatial data, with Leaflet kept as a fallback.**

| Document | What it covers |
|---|---|
| [Getting started](getting-started.md) | Install, first map, layers, color |
| [Choosing a renderer](renderers.md) | The comparison, and the fallback's limits |
| [Architecture](architecture.md) | Wire format, renderer boundary, what is absent |
| [Acceptance tests](uat.md) | Scenarios traced to automated tests |
| [Development lifecycle](sdlc.md) | Branching, verification, release policy |

## Conventions used throughout

- **Units are stated** on every physical quantity. Prices are USD/MWh, power
  is MW, energy is MWh, time is UTC.
- **Mathematics is given in full** where a result is not obvious, with a
  citation to the source rather than a hand wave.
- **Every number in the documentation is reproducible** by a script in the
  repository; none are quoted from memory.
