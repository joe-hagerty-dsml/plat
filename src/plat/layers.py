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

from plat.data import HexFrame, PathFrame, PointFrame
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
