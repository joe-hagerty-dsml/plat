# User acceptance testing

UAT here means: *can a competent user, reading only the documentation, reach
the documented outcome?* Each scenario below states the goal, the steps, and
the observable acceptance criterion. Every one is backed by an automated test
so the document cannot quietly go stale.

## How to run the acceptance suite

```bash
pip install -e ".[dev]"
pytest -q
```

Scenario coverage is traced to tests in the table's final column.

## Scenarios

| ID | Goal | Steps | Acceptance criterion | Traced to |
|---|---|---|---|---|
| UAT-01 | Draw a shaded hex map | HexFrame + HexLayer, then Map.save() | Self-contained HTML with decodable colors and a legend | `tests/test_render.py` |
| UAT-02 | Frame the data automatically | Map.to_html() with no view state given | View center lies inside the data bounds | `tests/test_render.py` |
| UAT-03 | Read from a gold-layer table | HexFrame.from_arrow(table) | Matches the equivalent from_mapping frame | `tests/test_data.py` |
| UAT-04 | Keep colors honest | sequential / diverging / categorical | Ramp is monotone in luminance; midpoint neutral; hues never cycle | `tests/test_palette.py` |
| UAT-05 | Fall back without WebGL | Map(renderer='folium') | Same data renders, one SVG node per cell | `tests/test_render.py` |
| UAT-06 | Be warned before a slow page | folium renderer above max_features | RuntimeWarning naming the feature count and the limit | `tests/test_render.py` |
| UAT-07 | Scale past Leaflet's ceiling | 50,000-cell map on the GPU path | Page under 2 MB with no per-feature DOM nodes | `tests/test_render.py` |
| UAT-08 | Catch malformed input early | Misaligned frame, transposed coordinates, single-vertex path | ValueError at construction, naming the problem | `tests/test_data.py` |

## Exit criteria for a release

- [ ] Every scenario above passes on a clean checkout
- [ ] Every scenario's traced test passes on Python 3.11 and 3.12
- [ ] The quickstart in `README.md` runs end to end without edits
- [ ] Example scripts and notebooks execute top to bottom
- [ ] No scenario depends on network access, credentials, or a GPU

## Defect classification

| Severity | Definition | Response |
|---|---|---|
| S1 | Produces a wrong number without error | Fix before any other work; add a regression test naming the wrong value |
| S2 | Documented workflow fails | Fix in the next patch release |
| S3 | Confusing API or documentation gap | Scheduled |
| S4 | Cosmetic | Backlog |

S1 is separated from the rest deliberately: in numerical software, the
dangerous failure is the one that returns a plausible answer.
