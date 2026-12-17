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

from plat.data import (
    CubeFrame,
    HexFrame,
    NetworkCubeFrame,
    PathFrame,
    PointFrame,
    RasterFrame,
)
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
    radius_domain: tuple[float, float] | None = None
    """``(zero, full)`` value range for :attr:`radius_by_value`, where
    ``full`` is the value drawn at :attr:`radius_m`.

    Pass the same domain to every layer on a map whose markers are meant to
    be compared. Left as ``None`` each layer takes its own maximum, so a
    150 MW site in a layer that tops out at 150 draws the same ink as a
    60 MW site in a layer that tops out at 60 - and splitting a fleet into
    one layer per technology is the usual way to end up there.
    """
    min_radius_m: float = 0.0
    """Floor on the drawn radius, in meters. Zero keeps area exactly
    proportional to value; anything larger trades that proportionality for
    making the smallest features visible, and inflates them."""

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.frame is None:
            raise ValueError("PointLayer requires a frame")
        self.frame = self.frame.finite()
        if self.radius_m <= 0:
            raise ValueError("radius_m must be positive")
        if self.min_radius_m < 0 or self.min_radius_m > self.radius_m:
            raise ValueError("min_radius_m must lie in [0, radius_m]")
        if self.radius_by_value:
            if self.frame.values is None:
                raise ValueError("radius_by_value needs values on the frame")
            finite = self.frame.values[np.isfinite(self.frame.values)]
            if finite.size and finite.min() < 0:
                raise ValueError(
                    "radius_by_value encodes magnitude as area, which cannot represent a "
                    "negative value; use a diverging color scale for signed data"
                )
            if self.radius_domain is not None:
                lo, hi = self.radius_domain
                if not hi > lo:
                    raise ValueError(f"radius_domain must be increasing, got {self.radius_domain}")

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
        """Per-point radius in meters, with **area** proportional to value.

        Area carries magnitude, so twice the value is twice the ink. That
        requires the scale to be anchored at zero, which is the part a
        min-max normalization quietly breaks: mapping the layer's own
        minimum to a non-zero floor makes the ratio between two markers
        depend on what else happens to be in the layer, so the same pair of
        values reads as 4x in one layer and 1.6x in another and neither is
        the 2x the reader will infer.

        Values above :attr:`radius_domain` are clamped rather than allowed to
        exceed :attr:`radius_m`; non-finite values draw nothing.
        """
        if not self.radius_by_value:
            return np.full(len(self.frame), self.radius_m, dtype=np.float32)
        v = np.asarray(self.frame.values, dtype=float)
        if self.radius_domain is not None:
            lo, hi = (float(x) for x in self.radius_domain)
        else:
            finite = v[np.isfinite(v)]
            lo, hi = 0.0, float(finite.max()) if finite.size else 1.0
        if hi <= lo:
            hi = lo + 1.0
        frac = np.clip((np.nan_to_num(v, nan=lo) - lo) / (hi - lo), 0.0, 1.0)
        r = self.min_radius_m + (self.radius_m - self.min_radius_m) * np.sqrt(frac)
        return np.where(np.isfinite(v), r, 0.0).astype(np.float32)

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
    corridors: dict[int, CubeFrame] = field(default_factory=dict)
    """Cells that follow a line, keyed by H3 resolution.

    A grid has to be coarse enough to cover whatever it covers, and over a
    country most of that has no asset in it. A corridor covers a few per
    cent, so the same page affords it an order of magnitude finer - and
    because it is offered at every resolution the grid is, snapping to the
    line is a toggle rather than a different map.

    Supplied rather than derived: which cells a line touches is a question
    about the line, not about the grid.
    """
    math: str = ""
    """The model's own mathematics, as HTML, shown beside its map.

    A hazard index on a map is a number with no derivation attached. A
    reader who can see the expression, the parameters it carries and
    which input the result is actually sensitive to can argue with it;
    a reader who cannot is being asked to trust a colour."""
    raster: RasterFrame | None = None
    """The same model on a regular grid, as pixels.

    The third representation of one model, alongside the H3 grid and the
    network. A raster is not a worse hexagon: every pixel is the same size,
    so area is comparable across the image without a projection argument,
    and it is what a model that solves on a grid actually produces."""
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
        mine = [str(t) for t in self.frame.times]
        for res, cf in (self.corridors or {}).items():
            if [str(t) for t in cf.times] != mine:
                raise ValueError(
                    f"the r{res} corridor and the grid must share a time axis, or "
                    "switching between them compares different moments"
                )
            own = sorted(cf.resolutions)
            if own != [res]:
                raise ValueError(
                    f"corridor keyed r{res} holds cells at {own}; the key is the "
                    "resolution and has to be the truth about the cells"
                )
        if self.raster is not None:
            if not self.raster.is_temporal:
                raise ValueError(
                    "a cube's raster needs a time axis; pass times to the RasterFrame "
                    "or add it as a standalone RasterLayer instead"
                )
            mine = [str(t) for t in self.frame.times]
            theirs = [str(t) for t in self.raster.times]
            if theirs != mine:
                raise ValueError(
                    "the raster and the grid must share a time axis, or toggling "
                    f"between them compares different moments: {len(theirs)} steps "
                    f"against {len(mine)}"
                )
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
            "corridors": {int(r): cf.n_cells for r, cf in sorted((self.corridors or {}).items())},
            "raster": None
            if self.raster is None
            else {
                "rows": self.raster.rows,
                "cols": self.raster.cols,
                "pixel_size_m": [round(v, 1) for v in self.raster.pixel_size_m()],
            },
        }


@dataclass
class RasterLayer(Layer):
    """A gridded field, drawn as pixels rather than as features.

    A raster is not a worse hexagon. It is what a model that solves on a
    grid actually produces, and converting it to cells to draw it throws
    away the one property it has that a vector layer does not: every pixel
    is the same size, so area is comparable across the whole image without
    a projection argument.

    The image is built in the browser from values and the current ramp, not
    baked here, for the same reason the cube ships values: a pre-colored
    raster cannot be recolored, rethresholded, or read for a number under
    the cursor.

    Parameters
    ----------
    frame:
        The grid and its box. 3-D frames carry a time axis and can be
        stacked in the cube alongside hex volumes.
    scale:
        Defaults to a sequential ramp over the frame's own finite range.
    smooth:
        Bilinear sampling between pixels. Off by default: a smoothed raster
        reads as higher resolution than it is, and the whole reason a
        reader is given ``pixel_size_m`` is so they know what they are
        looking at.
    """

    frame: RasterFrame | None = None
    scale: ColorScale | None = None
    smooth: bool = False
    unit: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.frame is None:
            raise ValueError("RasterLayer requires a frame")
        finite = self.frame.values[np.isfinite(self.frame.values)]
        if self.scale is None:
            lo, hi = float(finite.min()), float(finite.max())
            if hi <= lo:
                hi = lo + 1.0
            self.scale = sequential((lo, hi))

    def bounds(self):
        return self.frame.bounds()

    def summary(self) -> dict[str, Any]:
        dx, dy = self.frame.pixel_size_m()
        return {
            "type": "raster",
            "name": self.name,
            "rows": self.frame.rows,
            "cols": self.frame.cols,
            "pixels": self.frame.rows * self.frame.cols,
            "times": self.frame.n_times,
            "pixel_size_m": [round(dx, 1), round(dy, 1)],
            "domain": list(self.scale.domain),
            "smooth": self.smooth,
        }


@dataclass
class PathLayer(Layer):
    """Connected features - conductors, feeders, corridors."""

    frame: PathFrame | None = None
    color: str = "#eb6834"
    width_m: float = 60.0
    stands_in_for_network: bool = False
    """Hide this layer when the network cube itself is on screen.

    A simplified copy of a network is useful context under a hex or raster
    view, where the real geometry is not drawn. Under the network view it
    is the same lines twice, and because the stand-in is drawn wide enough
    to read at national scale it covers the thing it was standing in for.
    """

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


@dataclass
class Param:
    """One knob on a :class:`Compute` panel.

    A model with hidden parameters is a model whose answer cannot be
    argued with. Every number the caller's code reads comes from one of
    these, so the reader can see what it was and move it.
    """

    key: str
    label: str
    value: float
    low: float
    high: float
    step: float = 0.0
    unit: str = ""
    hint: str = ""
    multi: bool = False
    """Draw ``choices`` as a set of independent toggles, not one pick.

    The model receives a bitmask: choice *i* is in the set when bit *i*
    of the value is set. A bitmask rather than a list because every other
    parameter arrives as a number and the hash that restores a view is a
    row of numbers - one parameter that is secretly an array would have
    to be special-cased in four places."""
    choices: tuple[str, ...] = ()
    """Names for a discrete knob, drawn as a segmented control.

    The model still receives a number - the index of the chosen option -
    because a parameter that arrives as a string invites a typo nobody
    catches until the answer is wrong."""

    def __post_init__(self) -> None:
        if not self.key.isidentifier():
            raise ValueError(f"param key must be an identifier, got {self.key!r}")
        if self.choices:
            if len(self.choices) < 2:
                raise ValueError(f"param {self.key!r} needs at least two choices")
            if self.multi:
                if len(self.choices) > 30:
                    raise ValueError(
                        f"param {self.key!r} has {len(self.choices)} choices; a bitmask carries 30"
                    )
                self.low, self.high, self.step = 0.0, float(2 ** len(self.choices) - 1), 1.0
                if not 0 <= self.value <= self.high:
                    raise ValueError(
                        f"param {self.key!r} starts at {self.value}, outside the "
                        f"mask range 0 to {int(self.high)}"
                    )
                if not self.value:
                    raise ValueError(
                        f"param {self.key!r} starts with nothing selected; a model "
                        "asked to run on no inputs has no answer to give"
                    )
                return
            self.low, self.high, self.step = 0.0, float(len(self.choices) - 1), 1.0
            if self.value not in range(len(self.choices)):
                raise ValueError(
                    f"param {self.key!r} starts at {self.value}, which is not one of "
                    f"{len(self.choices)} choices"
                )
            return
        if not self.low < self.high:
            raise ValueError(f"param {self.key!r} needs low < high")
        if not self.low <= self.value <= self.high:
            raise ValueError(
                f"param {self.key!r} starts at {self.value}, outside [{self.low}, {self.high}]"
            )
        if self.step <= 0:
            self.step = (self.high - self.low) / 100.0


@dataclass
class Compute:
    """A model the reader can run, in the browser, on the data already there.

    A published map is normally the output of a model somebody else ran
    with parameters the reader cannot see or change. This is the other
    arrangement: the page carries the inputs, the caller supplies the
    model as source, and the reader runs it and watches the answer move.

    The source must define ``platCompute(ctx, params)`` and return
    ``{bands, assets, summary}``:

    * ``bands`` - a list of ``{label, cells, color}``, each a set of H3
      cell ids that the viewer dissolves into polygons. Dissolving rather
      than drawing hexagons is the point: a risk corridor is a region, and
      a region drawn as six thousand separate cells reads as a texture.
    * ``assets`` - optional ``{points: [...], segments: [...]}`` of indices
      to emphasize, for "and these are the assets inside it".
    * ``summary`` - rows of ``[label, value]`` shown under the button.

    ``ctx`` gives the model the page's own arrays - hazard codes by model,
    the network, the cell lists - so the computation is over exactly the
    data the reader is looking at rather than a second copy of it.
    """

    source: str
    title: str = "model"
    button: str = "run"
    params: list[Param] = field(default_factory=list)
    note: str = ""
    auto_run: bool = False

    def __post_init__(self) -> None:
        if "platCompute" not in self.source:
            raise ValueError("Compute.source must define platCompute(ctx, params)")
        seen = set()
        for p in self.params:
            if p.key in seen:
                raise ValueError(f"duplicate param key {p.key!r}")
            seen.add(p.key)

    def summary(self) -> dict[str, Any]:
        return {
            "kind": "compute",
            "title": self.title,
            "params": [p.key for p in self.params],
            "bytes": len(self.source),
        }
