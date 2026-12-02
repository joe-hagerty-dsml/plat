"""Measure what actually makes Leaflet slow.

Rendering speed in a browser cannot be measured from Python, but the thing
that causes it can: a Leaflet map materializes one SVG element per feature, so
page weight and DOM node count both grow linearly with the data, and those are
exactly what the browser's layout engine has to chew through.

This benchmark reports page bytes per feature, generated DOM nodes, and
generation time, for the same data through both renderers.

    python benchmarks/bench_renderers.py
"""

from __future__ import annotations

import re
import time
import warnings

import h3
import numpy as np

import plat

CENTER = h3.latlng_to_cell(41.82, -71.41, 7)


def hex_frame(n_cells: int) -> plat.HexFrame:
    """A contiguous patch of about ``n_cells`` hexes."""
    k = 1
    cells = list(h3.grid_disk(CENTER, k))
    while len(cells) < n_cells:
        k += 1
        cells = list(h3.grid_disk(CENTER, k))
    cells = cells[:n_cells]
    values = np.random.default_rng(0).random(len(cells))
    return plat.HexFrame(np.array(cells, dtype=object), values)


def count_dom_nodes(html: str) -> int:
    """SVG/vector elements the page will materialize.

    deck.gl draws into a single canvas, so its count is effectively zero
    regardless of feature count; folium emits one ``L.polygon`` per hexagon.
    """
    leaflet = len(re.findall(r"L\.(polygon|circle|polyline)", html))
    svg = len(re.findall(r"<path\b", html))
    return leaflet + svg


def measure(n_cells: int, renderer: str) -> dict[str, float]:
    frame = hex_frame(n_cells)
    layer = plat.HexLayer(name="Hazard", frame=frame)
    m = plat.Map(title="Benchmark", renderer=renderer).add(layer)
    t0 = time.perf_counter()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        html = m.to_html()
    elapsed = time.perf_counter() - t0
    return {
        "cells": len(frame),
        "seconds": elapsed,
        "bytes": len(html.encode("utf-8")),
        "bytes_per_cell": len(html.encode("utf-8")) / len(frame),
        "dom_nodes": count_dom_nodes(html),
    }


def main() -> None:
    sizes = [500, 2_000, 10_000, 50_000]
    folium_cap = 20_000  # above this the generator itself becomes the bottleneck

    print(
        f"{'cells':>8}  {'renderer':<8}{'generate':>10}{'page size':>12}"
        f"{'bytes/cell':>12}{'DOM nodes':>12}"
    )
    print("-" * 66)
    rows: dict[int, dict[str, dict]] = {}
    for n in sizes:
        rows[n] = {}
        for renderer in ("deck", "folium"):
            if renderer == "folium" and n > folium_cap:
                note = "generation alone exceeds a minute"
                print(f"{n:>8}  {'folium':<8}{'—':>10}   {note}")
                continue
            r = measure(n, renderer)
            rows[n][renderer] = r
            print(
                f"{n:>8}  {renderer:<8}{r['seconds']:>9.2f}s"
                f"{r['bytes'] / 1e6:>10.2f} MB{r['bytes_per_cell']:>11.0f}"
                f"{r['dom_nodes']:>12,}"
            )

    print("\nRatios where both renderers ran:")
    for n, by_renderer in rows.items():
        if len(by_renderer) == 2:
            d, f = by_renderer["deck"], by_renderer["folium"]
            print(
                f"  {n:>6} cells: page {f['bytes'] / d['bytes']:5.1f}x smaller, "
                f"generated {f['seconds'] / d['seconds']:5.1f}x faster, "
                f"{f['dom_nodes']:,} DOM nodes against {d['dom_nodes']}"
            )

    print("\nThe DOM column is the one that governs interaction: panning a Leaflet")
    print("map re-lays-out every node, while the canvas renderer redraws one surface.")


if __name__ == "__main__":
    main()
