"""Layer specifications.

A layer is a declarative description of what to draw, deliberately separate
from how any particular renderer draws it. That separation is what lets the
same map render on the GPU or fall back to Leaflet without the calling code
changing, and it is what makes the layers testable without a browser.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from plat.data import CubeFrame, HexFrame, NetworkCubeFrame, PathFrame, PointFrame
from plat.palette import ColorScale, sequential


@dataclass
class Layer:
    """Common layer behavior."""

    name: str
    opacity: float = 0.82
    visible: bool = True
    pickable: bool = True

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("every layer needs a name - it is the legend entry")
        if not 0.0 <= self.opacity <= 1.0:
            raise ValueError(f"opacity must lie in [0, 1], got {self.opacity}")

    def bounds(self):  # pragma: no cover - overridden
        raise NotImplementedError


@dataclass
class HexLayer(Layer):
    """H3 cells shaded by value.

    The default renderer passes H3 identifiers straight to the GPU and lets it
    derive the geometry, which is why this layer scales to a full state at
    resolution 8 where a DOM-based renderer does not.
    """

    frame: HexFrame | None = None
    scale: ColorScale | None = None
    elevation: bool = False
    elevation_scale: float = 120.0
    stroke: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.frame is None:
            raise ValueError("HexLayer requires a frame")
        self.frame = self.frame.finite()
        if self.scale is None:
            lo, hi = float(self.frame.values.min()), float(self.frame.values.max())
            if hi <= lo:
                hi = lo + 1.0  # a constant field still deserves a legend
            self.scale = sequential((lo, hi))

    def colors(self) -> np.ndarray:
        return self.scale.to_rgba(self.frame.values, alpha=int(self.opacity * 255))

    def bounds(self):
        return self.frame.bounds()

    def summary(self) -> dict[str, Any]:
        return {
            "type": "hex",
            "name": self.name,
            "features": len(self.frame),
            "resolutions": sorted(self.frame.resolutions),
            "domain": list(self.scale.domain),
        }


@dataclass
class PointLayer(Layer):
    """Scattered features, optionally shaded and sized by value."""

    frame: PointFrame | None = None
    scale: ColorScale | None = None
    radius_m: float = 400.0
    color: str = "#2a78d6"
    radius_by_value: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.frame is None:
            raise ValueError("PointLayer requires a frame")
        if self.radius_m <= 0:
            raise ValueError("radius_m must be positive")
        if self.radius_by_value and self.frame.values is None:
            raise ValueError("radius_by_value needs values on the frame")

    def colors(self) -> np.ndarray | None:
        """Per-point RGBA when a scale is given, else ``None`` for a flat color.

        Returning ``None`` rather than an array of one repeated color keeps the
        payload small in the common case and lets the renderer pick the cheaper
        path.
        """
        if self.scale is None:
            return None
        if self.frame.values is None:
            raise ValueError(
                "a color scale needs values on the frame; pass values= to PointFrame "
                "or drop the scale"
            )
        return self.scale.to_rgba(self.frame.values, alpha=int(self.opacity * 255))

    def radii(self) -> np.ndarray:
        if not self.radius_by_value:
            return np.full(len(self.frame), self.radius_m, dtype=np.float32)
        v = self.frame.values
        lo, hi = float(np.nanmin(v)), float(np.nanmax(v))
        t = np.zeros_like(v) if hi <= lo else (v - lo) / (hi - lo)
        # area, not radius, carries magnitude: doubling the value should double
        # the ink, and radius scaling would quadruple it.
        return (self.radius_m * np.sqrt(0.25 + 0.75 * t)).astype(np.float32)

    def bounds(self):
        return self.frame.bounds()

    def summary(self) -> dict[str, Any]:
        return {"type": "point", "name": self.name, "features": len(self.frame)}


@dataclass
class CubeLayer(Layer):
    """A space-time cube: H3 cells stacked by time step.

    A map answers *where*. A hazard model, a forecast and a price surface all
    answer *where and when*, and flattening the time axis to draw a map is
    the step that makes such a product look authoritative and act useless.
    This layer keeps the axis: each time step becomes a translucent slice at
    its own altitude, and the stack is the cube.

    Only cells above ``threshold`` are drawn, per slice. That is not a
    cosmetic choice. A full cube is ``n_cells x n_times`` polygons, and for a
    field that is mostly quiet the occupied fraction is small - so the
    threshold is what makes the thing render at all, and
    :meth:`summary` reports how much it dropped so the reduction is never
    silent.

    Parameters
    ----------
    frame:
        The cube itself.
    slice_height_m:
        Vertical spacing between consecutive time steps, in meters of map
        altitude. Larger values separate the slices; smaller ones make the
        stack read as a volume.
    threshold:
        Values at or below this are not drawn. The renderer exposes it as a
        control rather than freezing it here, because a threshold that
        decides what exists should be something the reader can move.
    base_altitude_m:
        Altitude of the first slice.
    resolutions:
        Extra H3 resolutions to ship alongside the frame's own, coarsest
        first - ``(7, 8)`` on an r9 frame gives three levels the reader can
        switch between. Each is rolled up with :meth:`CubeFrame.coarsen`
        under :attr:`coarsen_how`, and costs roughly a seventh of the level
        below it.
    coarsen_how:
        ``"max"`` or ``"mean"``. See :meth:`CubeFrame.coarsen` - this choice
        changes what a coarse cell *claims*, so the renderer displays it.
    network:
        The same model sampled on the network itself. When present the
        renderer can toggle between the grid and the structures and spans,
        which is the comparison that shows what the grid averaged away.
    """

    frame: CubeFrame | None = None
    scale: ColorScale | None = None
    slice_height_m: float = 900.0
    threshold: float = 0.0
    base_altitude_m: float = 0.0
    stroke: bool = False
    resolutions: tuple[int, ...] = ()
    coarsen_how: str = "max"
    network: NetworkCubeFrame | None = None
    unit: str = ""
    description: str = ""
    """One line on what this model is and what its number means.

    A selector listing six models by name tells a reader which one is
    showing and nothing about what it measures, which is the difference
    between a control and a label. Shown under the chooser."""

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.frame is None:
            raise ValueError("CubeLayer requires a frame")
        if self.slice_height_m <= 0:
            raise ValueError(f"slice_height_m must be positive, got {self.slice_height_m}")
        finite = self.frame.values[np.isfinite(self.frame.values)]
        if finite.size == 0:
            raise ValueError("the cube has no finite values to draw")
        if self.scale is None:
            lo, hi = float(finite.min()), float(finite.max())
            if hi <= lo:
                hi = lo + 1.0
            self.scale = sequential((lo, hi))
        if self.coarsen_how not in ("max", "mean"):
            raise ValueError(f"coarsen_how must be 'max' or 'mean', got {self.coarsen_how!r}")
        if self.network is not None:
            theirs = [str(t) for t in self.network.times]
            mine = [str(t) for t in self.frame.times]
            if theirs != mine:
                raise ValueError(
                    "the network and the grid must share a time axis, or toggling between "
                    f"them compares different moments: {len(theirs)} steps against {len(mine)}"
                    + ("" if len(theirs) != len(mine) else " with different labels")
                )

    def levels(self) -> list[tuple[int, CubeFrame]]:
        """Every resolution this layer ships, coarsest first.

        The frame's own resolution is always included and is always the
        finest. A cube whose cells span several resolutions cannot be rolled
        up coherently and is rejected here rather than quietly mixed.
        """
        own = sorted(self.frame.resolutions)
        if len(own) != 1:
            raise ValueError(
                f"a multi-resolution cube cannot be coarsened coherently; the frame mixes "
                f"resolutions {own}"
            )
        native = own[0]
        extra = sorted({int(r) for r in self.resolutions} - {native})
        for r in extra:
            if r > native:
                raise ValueError(
                    f"resolution {r} is finer than the frame's r{native}; coarsen only "
                    "aggregates upward, and inventing detail would be a lie about the data"
                )
        out = [(r, self.frame.coarsen(r, how=self.coarsen_how)) for r in extra]
        out.append((native, self.frame))
        return out

    def occupancy(self) -> tuple[np.ndarray, np.ndarray]:
        """Indices of the (time, cell) pairs that will be drawn."""
        mask = self.frame.occupied(self.threshold)
        return np.nonzero(mask)

    def slices(self) -> dict[str, Any]:
        """Flattened draw records: which cell, at what altitude, in what color."""
        t_idx, c_idx = self.occupancy()
        values = self.frame.values[t_idx, c_idx]
        altitudes = self.base_altitude_m + t_idx.astype(float) * self.slice_height_m
        return {
            "cell": c_idx.astype(np.uint32),
            "time": t_idx.astype(np.uint16),
            "altitude": altitudes.astype(np.float32),
            "rgba": self.scale.to_rgba(values, alpha=int(self.opacity * 255)),
            "values": values.astype(np.float32),
        }

    def bounds(self):
        return self.frame.bounds()

    def summary(self) -> dict[str, Any]:
        drawn = int(self.frame.occupied(self.threshold).sum())
        total = self.frame.n_cells * self.frame.n_times
        return {
            "type": "cube",
            "name": self.name,
            "cells": self.frame.n_cells,
            "times": self.frame.n_times,
            "drawn": drawn,
            "dropped_by_threshold": total - drawn,
            "occupancy": round(drawn / total, 4) if total else 0.0,
            "resolutions": sorted(self.frame.resolutions),
            "domain": list(self.scale.domain),
            "levels": [{"resolution": r, "cells": f.n_cells} for r, f in self.levels()],
            "coarsen_how": self.coarsen_how,
            "network": None
            if self.network is None
            else {
                "points": self.network.n_points,
                "segments": self.network.n_segments,
            },
        }


@dataclass
class PathLayer(Layer):
    """Connected features - conductors, feeders, corridors."""

    frame: PathFrame | None = None
    color: str = "#eb6834"
    width_m: float = 60.0

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.frame is None:
            raise ValueError("PathLayer requires a frame")
        if self.width_m <= 0:
            raise ValueError("width_m must be positive")

    def bounds(self):
        return self.frame.bounds()

    def summary(self) -> dict[str, Any]:
        return {"type": "path", "name": self.name, "features": len(self.frame)}


@dataclass
class Legend:
    """What the colors mean. Not optional in practice.

    A choropleth without a legend is decoration: the reader can see that one
    cell differs from another and has no way to say by how much.
    """

    title: str
    stops: list[tuple[float, str]] = field(default_factory=list)
    unit: str = ""

    @classmethod
    def from_scale(cls, title: str, scale: ColorScale, unit: str = "", n: int = 5) -> Legend:
        return cls(title=title, stops=scale.legend_stops(n), unit=unit)
