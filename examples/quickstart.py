"""Draw a hazard surface over Rhode Island, both renderers.

python examples/quickstart.py
"""

from __future__ import annotations

import warnings
from pathlib import Path

import h3
import numpy as np

import plat

OUT = Path("out")


def hazard_surface(k: int = 22, resolution: int = 7) -> plat.HexFrame:
    """A smooth field over a disk of H3 cells, as a hazard index would look."""
    center = h3.latlng_to_cell(41.82, -71.41, resolution)
    cells = list(h3.grid_disk(center, k))
    lat0, lon0 = h3.cell_to_latlng(center)
    values = []
    for cell in cells:
        lat, lon = h3.cell_to_latlng(cell)
        d = np.hypot(lat - lat0, (lon - lon0) * np.cos(np.radians(lat0)))
        values.append(float(np.exp(-(d**2) / 0.02) + 0.15 * np.sin(lon * 40)))
    return plat.HexFrame(np.array(cells, dtype=object), np.array(values))


def main() -> None:
    frame = hazard_surface()
    hazard = plat.HexLayer(name="Ice accretion index", frame=frame, opacity=0.85)
    assets = plat.PointLayer(
        name="Substations",
        frame=plat.PointFrame(
            lon=[-71.41, -71.52, -71.31, -71.45],
            lat=[41.82, 41.90, 41.74, 41.95],
            values=[115.0, 345.0, 69.0, 230.0],
        ),
        color=plat.categorical(3),
        radius_m=700.0,
        radius_by_value=True,
    )
    feeder = plat.PathLayer(
        name="Transmission corridor",
        frame=plat.PathFrame(
            [np.array([[-71.52, 41.90], [-71.45, 41.95], [-71.41, 41.82], [-71.31, 41.74]])]
        ),
        color=plat.categorical(1),
    )

    for mode in ("light", "dark"):
        m = (
            plat.Map(
                title="Ice accretion hazard",
                subtitle=f"Rhode Island · H3 resolution 7 · {len(frame):,} cells",
                mode=mode,
            )
            .add(hazard, legend="index")
            .add(assets)
            .add(feeder)
        )
        path = m.save(OUT / f"hazard-{mode}.html")
        print(
            f"  {mode:<5} {path}  ({path.stat().st_size / 1024:.0f} KB, "
            f"renderer={m.summary()['renderer']})"
        )

    # The same map on the fallback, for comparison.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        fallback = (
            plat.Map(title="Ice accretion hazard", mode="light", renderer="folium")
            .add(hazard, legend="index")
            .add(assets)
            .add(feeder)
        )
        path = fallback.save(OUT / "hazard-folium.html")
    print(f"  {'folium':<5} {path}  ({path.stat().st_size / 1024:.0f} KB, Leaflet fallback)")

    gpu_kb = (OUT / "hazard-light.html").stat().st_size / 1024
    leaflet_kb = path.stat().st_size / 1024
    print(f"\n{len(frame):,} cells: {leaflet_kb / gpu_kb:.0f}x smaller on the GPU path")


if __name__ == "__main__":
    main()
