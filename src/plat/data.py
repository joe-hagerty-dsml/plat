"""Getting data to the GPU without going through the DOM.

This module is the reason `plat` exists. Leaflet-based libraries serialize one
SVG path per feature into the page, so a hexagon costs several hundred bytes of
markup and one DOM node, and the browser's layout engine becomes the
bottleneck somewhere around ten thousand features.

`plat` serializes the same data as **typed arrays** - positions as float32,
colors as uint8 - which the renderer uploads to the GPU as vertex attributes.
A hexagon costs tens of bytes and no DOM nodes, and the bottleneck moves to
fill rate, which is millions of features away.

The encoding here is deliberately boring: base64 of the raw little-endian
buffer, which every browser can decode natively with no dependency.
"""

from __future__ import annotations

import base64
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np

try:  # h3 is required for hex work but not for point or path layers
    import h3

    HAVE_H3 = True
except ImportError:  # pragma: no cover - exercised by the import guard test
    HAVE_H3 = False


def encode(array: np.ndarray, dtype: str) -> dict[str, Any]:
    """Pack an array as base64 with the metadata a renderer needs to read it.

    Returns the shape alongside the payload so the consumer never has to infer
    stride from length - inferring it is how an off-by-one in the vertex count
    turns into a silently mangled map rather than an error.
    """
    arr = np.ascontiguousarray(array, dtype=dtype)
    return {
        "dtype": dtype,
        "shape": list(arr.shape),
        "b64": base64.b64encode(arr.tobytes()).decode("ascii"),
        "bytes": int(arr.nbytes),
    }


def decode(payload: dict[str, Any]) -> np.ndarray:
    """Inverse of :func:`encode`, for tests and round-trip checks."""
    raw = base64.b64decode(payload["b64"])
    return np.frombuffer(raw, dtype=payload["dtype"]).reshape(payload["shape"])


@dataclass
class HexFrame:
    """H3 cells with one scalar value each.

    Parameters
    ----------
    cells:
        H3 cell identifiers as strings. Mixed resolutions are allowed - H3 is
        hierarchical and the renderer draws whatever it is given - but mixing
        them in one layer usually means an aggregation step was skipped.
    values:
        One value per cell, in the same order.
    """

    cells: np.ndarray
    values: np.ndarray

    def __post_init__(self) -> None:
        self.cells = np.asarray(self.cells, dtype=object)
        self.values = np.asarray(self.values, dtype=float)
        if self.cells.shape != self.values.shape:
            raise ValueError(
                f"cells and values must align: {self.cells.shape} vs {self.values.shape}"
            )
        if self.cells.size == 0:
            raise ValueError("a hex frame needs at least one cell")

    def __len__(self) -> int:
        return int(self.cells.size)

    @property
    def resolutions(self) -> set[int]:
        _require_h3()
        return {h3.get_resolution(str(c)) for c in self.cells}

    def finite(self) -> HexFrame:
        """Drop cells whose value is NaN or infinite.

        A non-finite value in a color scale maps to an arbitrary color rather
        than to nothing, so filtering is better done here than hidden in the
        renderer.
        """
        keep = np.isfinite(self.values)
        if keep.all():
            return self
        return HexFrame(self.cells[keep], self.values[keep])

    def boundaries(self) -> tuple[np.ndarray, np.ndarray]:
        """Explicit polygon rings for renderers that cannot resolve H3 ids.

        Returns ``(flat_positions, ring_starts)``: an ``(n_vertices, 2)`` array
        of lon/lat and the index at which each cell's ring begins. This is the
        representation a Leaflet-style renderer needs, and computing it is
        precisely the work the GPU path avoids.
        """
        _require_h3()
        rings: list[np.ndarray] = []
        starts = np.empty(len(self) + 1, dtype=np.int32)
        starts[0] = 0
        for i, cell in enumerate(self.cells):
            boundary = h3.cell_to_boundary(str(cell))
            ring = np.array([(lon, lat) for lat, lon in boundary], dtype=np.float32)
            rings.append(ring)
            starts[i + 1] = starts[i] + len(ring)
        return np.vstack(rings), starts

    def centroids(self) -> np.ndarray:
        """``(n, 2)`` lon/lat centers, for labels and camera framing."""
        _require_h3()
        out = np.empty((len(self), 2), dtype=np.float32)
        for i, cell in enumerate(self.cells):
            lat, lon = h3.cell_to_latlng(str(cell))
            out[i] = (lon, lat)
        return out

    def bounds(self) -> tuple[float, float, float, float]:
        """``(west, south, east, north)`` over every vertex, not just centers.

        Framing on centroids clips the outermost ring of cells at high zoom,
        which looks like a data error and is not one.
        """
        positions, _ = self.boundaries()
        return (
            float(positions[:, 0].min()),
            float(positions[:, 1].min()),
            float(positions[:, 0].max()),
            float(positions[:, 1].max()),
        )

    def to_gpu_payload(self, rgba: np.ndarray) -> dict[str, Any]:
        """Hex ids plus colors - the smallest useful encoding.

        deck.gl resolves H3 identifiers to geometry on the GPU, so the wire
        format carries no coordinates at all: 8 bytes of id and 4 bytes of
        color per cell, against roughly 400 bytes of SVG markup for the same
        hexagon in a DOM-based renderer.
        """
        if len(rgba) != len(self):
            raise ValueError(f"expected {len(self)} colors, got {len(rgba)}")
        return {
            "hexes": [str(c) for c in self.cells],
            "colors": encode(rgba, "uint8"),
            "values": encode(self.values, "float32"),
        }

    def to_polygon_payload(self, rgba: np.ndarray) -> dict[str, Any]:
        """Explicit rings plus colors, for the fallback renderer."""
        positions, starts = self.boundaries()
        return {
            "positions": encode(positions, "float32"),
            "starts": encode(starts, "int32"),
            "colors": encode(rgba, "uint8"),
            "values": encode(self.values, "float32"),
        }

    @classmethod
    def from_mapping(cls, mapping: dict[str, float]) -> HexFrame:
        """Build from a ``{cell: value}`` dict, the shape most pipelines emit."""
        if not mapping:
            raise ValueError("a hex frame needs at least one cell")
        cells = list(mapping)
        return cls(np.array(cells, dtype=object), np.array([mapping[c] for c in cells]))

    @classmethod
    def from_arrow(cls, table: Any, cell_column: str = "cell", value_column: str = "value"):
        """Build from an Arrow table or anything exposing ``column(name)``.

        Arrow is the intended transport: a gold-layer table read with
        ``pyarrow.parquet`` goes straight to the renderer with one copy, rather
        than through Python objects.
        """
        for column in (cell_column, value_column):
            if column not in table.column_names:
                raise KeyError(f"column {column!r} not in table: {table.column_names}")
        cells = np.array(table.column(cell_column).to_pylist(), dtype=object)
        values = np.asarray(table.column(value_column).to_pylist(), dtype=float)
        return cls(cells, values)


@dataclass
class PointFrame:
    """Scattered features - assets, meters, substations."""

    lon: np.ndarray
    lat: np.ndarray
    values: np.ndarray | None = None

    def __post_init__(self) -> None:
        self.lon = np.asarray(self.lon, dtype=np.float32)
        self.lat = np.asarray(self.lat, dtype=np.float32)
        if self.lon.shape != self.lat.shape:
            raise ValueError("lon and lat must align")
        if self.lon.size == 0:
            raise ValueError("a point frame needs at least one point")
        if self.values is not None:
            self.values = np.asarray(self.values, dtype=float)
            if self.values.shape != self.lon.shape:
                raise ValueError("values must align with coordinates")
        if np.abs(self.lat).max() > 90 or np.abs(self.lon).max() > 180:
            raise ValueError("coordinates outside the valid range - lon/lat may be transposed")

    def __len__(self) -> int:
        return int(self.lon.size)

    def finite(self) -> PointFrame:
        """Drop points whose coordinate or value is NaN or infinite.

        Same reasoning as :meth:`HexFrame.finite`: a non-finite value does
        not produce a gap in a color scale, it produces an arbitrary color -
        ``int()`` of a NaN scale position lands wherever the cast happens to
        land - and a non-finite radius draws nothing at all without saying
        so. Filtering here beats discovering it in the renderer.
        """
        keep = np.isfinite(self.lon) & np.isfinite(self.lat)
        if self.values is not None:
            keep &= np.isfinite(self.values)
        if keep.all():
            return self
        if not keep.any():
            raise ValueError("every point has a non-finite coordinate or value")
        return PointFrame(
            lon=self.lon[keep],
            lat=self.lat[keep],
            values=None if self.values is None else self.values[keep],
        )

    def positions(self) -> np.ndarray:
        return np.column_stack([self.lon, self.lat]).astype(np.float32)

    def bounds(self) -> tuple[float, float, float, float]:
        return (
            float(self.lon.min()),
            float(self.lat.min()),
            float(self.lon.max()),
            float(self.lat.max()),
        )


@dataclass
class CubeFrame:
    """H3 cells with a value per cell **per time step**.

    The frame a space-time cube needs. ``values`` is ``(n_times, n_cells)``,
    which is the orientation the hazard and forecast libraries produce and
    the one that slices cheaply by time.

    Parameters
    ----------
    cells:
        H3 cell identifiers, one per column of ``values``.
    times:
        Labels for each row. Anything string-able - dates, ISO timestamps,
        step numbers - since the renderer only shows them.
    values:
        Shape ``(len(times), len(cells))``.
    """

    cells: np.ndarray
    times: np.ndarray
    values: np.ndarray

    def __post_init__(self) -> None:
        self.cells = np.asarray(self.cells, dtype=object)
        self.times = np.asarray([str(t) for t in np.asarray(self.times).ravel()], dtype=object)
        self.values = np.asarray(self.values, dtype=float)
        if self.values.ndim != 2:
            raise ValueError(f"values must be 2-D (times x cells), got {self.values.ndim}-D")
        if self.values.shape != (self.times.size, self.cells.size):
            raise ValueError(
                "values must be (len(times), len(cells)): "
                f"got {self.values.shape} against ({self.times.size}, {self.cells.size})"
            )
        if self.cells.size == 0 or self.times.size == 0:
            raise ValueError("a cube needs at least one cell and one time step")

    def __len__(self) -> int:
        return int(self.values.size)

    @property
    def n_cells(self) -> int:
        return int(self.cells.size)

    @property
    def n_times(self) -> int:
        return int(self.times.size)

    @property
    def resolutions(self) -> set[int]:
        _require_h3()
        return {h3.get_resolution(str(c)) for c in self.cells}

    def bounds(self) -> tuple[float, float, float, float]:
        _require_h3()
        lats, lons = [], []
        for c in self.cells:
            lat, lon = h3.cell_to_latlng(str(c))
            lats.append(lat)
            lons.append(lon)
        return (min(lons), min(lats), max(lons), max(lats))

    def boundaries(self) -> np.ndarray:
        """Ring coordinates per cell, closed, as ``(n_cells, 7, 2)`` lon/lat.

        Sent once for the whole cube rather than once per time step. A slice
        then costs an index and a color instead of seven coordinate pairs,
        which is the difference between a cube that loads and one that does
        not.
        """
        _require_h3()
        rings = []
        for c in self.cells:
            ring = [(lng, lat) for lat, lng in h3.cell_to_boundary(str(c))]
            # H3 cells are hexagons except the twelve pentagons; pad a
            # pentagon by repeating its last vertex so the array stays
            # rectangular and the GPU sees a degenerate edge rather than a
            # ragged buffer.
            while len(ring) < 6:
                ring.append(ring[-1])
            rings.append(ring[:6] + [ring[0]])
        return np.asarray(rings, dtype=float)

    def occupied(self, threshold: float) -> np.ndarray:
        """Boolean mask of (time, cell) entries worth drawing."""
        return np.isfinite(self.values) & (self.values > threshold)

    def coarsen(self, resolution: int, *, how: str = "max") -> CubeFrame:
        """Roll the cube up to a parent H3 resolution.

        A volume costs cells times time steps, so one resolution coarser is
        roughly a seventh of the geometry. That is what makes several
        resolutions shippable in one page, and what lets a reader zoom the
        *data* rather than only the camera.

        ``how`` is not a detail. Coarsening is a claim about what a parent
        cell means, and the two defensible claims give different pictures:

        ``"max"``
            The parent reports its hottest child. A hazard is a worst-case
            question - a span fails where the ice is thickest, not where the
            average is - so this is the default, and it is the only reducer
            here under which a cell that looks quiet at r7 is genuinely
            quiet at r9.
        ``"mean"``
            The parent reports the average over its children, which is what
            a density or a rate wants, and which will hide a single hot cell
            inside six calm ones.

        Both are offered because both are right for some field; neither is
        offered silently, because a reader who changes resolution and sees
        the numbers move deserves to know the rule that moved them.
        """
        _require_h3()
        if how not in ("max", "mean"):
            raise ValueError(f"how must be 'max' or 'mean', got {how!r}")
        current = self.resolutions
        if any(resolution > r for r in current):
            raise ValueError(
                f"coarsen only aggregates upward: resolution {resolution} is finer than "
                f"the cube's {sorted(current)}"
            )
        parents = [h3.cell_to_parent(str(c), resolution) for c in self.cells]
        order = sorted(set(parents))
        at = {c: i for i, c in enumerate(order)}
        idx = np.array([at[p] for p in parents])

        # A parent with no finite child has no value, which is different
        # from a parent whose children are all zero. Both reducers below
        # start from a sentinel the data cannot produce and convert it back
        # to NaN, so "nothing here" survives the roll-up as nothing.
        out = np.full((self.n_times, len(order)), np.nan)
        for t in range(self.n_times):
            row = self.values[t]
            ok = np.isfinite(row)
            if how == "max":
                acc = np.full(len(order), -np.inf)
                np.maximum.at(acc, idx[ok], row[ok])
                out[t] = np.where(np.isneginf(acc), np.nan, acc)
            else:
                total = np.bincount(idx[ok], weights=row[ok], minlength=len(order))
                count = np.bincount(idx[ok], minlength=len(order)).astype(float)
                out[t] = np.where(count > 0, total / np.where(count > 0, count, 1.0), np.nan)
        return CubeFrame(np.asarray(order, dtype=object), self.times, out)


@dataclass
class PathFrame:
    """Connected features - conductors, feeders, pipelines."""

    paths: list[np.ndarray]
    values: np.ndarray | None = None

    def __post_init__(self) -> None:
        self.paths = [np.asarray(p, dtype=np.float32) for p in self.paths]
        if not self.paths:
            raise ValueError("a path frame needs at least one path")
        for i, p in enumerate(self.paths):
            if p.ndim != 2 or p.shape[1] != 2:
                raise ValueError(f"path {i} must be (n, 2) lon/lat, got {p.shape}")
            if len(p) < 2:
                raise ValueError(f"path {i} has fewer than two vertices")
        if self.values is not None:
            self.values = np.asarray(self.values, dtype=float)
            if len(self.values) != len(self.paths):
                raise ValueError("one value per path")

    def __len__(self) -> int:
        return len(self.paths)

    def flat(self) -> tuple[np.ndarray, np.ndarray]:
        """Concatenated vertices and the index where each path starts."""
        starts = np.zeros(len(self.paths) + 1, dtype=np.int32)
        for i, p in enumerate(self.paths):
            starts[i + 1] = starts[i] + len(p)
        return np.vstack(self.paths).astype(np.float32), starts

    def bounds(self) -> tuple[float, float, float, float]:
        allv = np.vstack(self.paths)
        return (
            float(allv[:, 0].min()),
            float(allv[:, 1].min()),
            float(allv[:, 0].max()),
            float(allv[:, 1].max()),
        )


def union_bounds(items: Iterable[Any]) -> tuple[float, float, float, float] | None:
    """Combined extent of anything exposing ``bounds()``."""
    boxes = [i.bounds() for i in items if hasattr(i, "bounds")]
    if not boxes:
        return None
    west = min(b[0] for b in boxes)
    south = min(b[1] for b in boxes)
    east = max(b[2] for b in boxes)
    north = max(b[3] for b in boxes)
    return (west, south, east, north)


def _require_h3() -> None:
    if not HAVE_H3:  # pragma: no cover
        raise ImportError("H3 geometry requires the h3 package: pip install 'plat[hex]'")


@dataclass
class NetworkCubeFrame:
    """The same model's values on the network itself, not on a grid.

    A hex grid answers "what is the hazard over this ground". An asset owner
    asks a narrower question - what is the hazard *at my structures and
    along my spans* - and a grid can only answer it by assigning every asset
    the number of whatever cell contains it.

    How wrong that is depends entirely on the cell size, and measurably so.
    On the circuit this was built for, the grid and the network agree to
    within about 0.2% of the model's range at the resolution the model ran
    at: the forcing varies over terrain that is smoother than a 330 m
    hexagon, so a structure inside a cell sees very nearly the cell's own
    conditions. Coarsen two levels and the same comparison reaches 0.94 on
    a 0-to-1 onset scale - a cell reporting an onset no structure inside it
    experiences.

    So the frame earns its place twice. It gives each structure and span its
    own series, which is what ranking assets requires and what a cell index
    cannot provide. And held against the grid while the resolution changes,
    it shows what the aggregation costs rather than asserting that it is
    small.

    Parameters
    ----------
    point_lon, point_lat:
        Structure coordinates.
    point_values:
        ``(n_times, n_points)``.
    segments:
        One ``(n_vertices, 2)`` lon/lat array per span.
    segment_values:
        ``(n_times, n_segments)``.
    times:
        Shared with the grid cube, and checked against it when both are on
        the same layer.
    """

    point_lon: np.ndarray
    point_lat: np.ndarray
    point_values: np.ndarray
    segments: list[np.ndarray]
    segment_values: np.ndarray
    times: np.ndarray
    point_labels: np.ndarray | None = None
    """What each point *is*, if the caller knows.

    "structure 41" is an index into an array. "STR-0042 · angle pole" is
    an asset, and the difference decides whether a reader can act on what
    the map says. Optional, because a frame built from a bare coordinate
    list has nothing truthful to put here."""
    segment_labels: np.ndarray | None = None
    point_width: np.ndarray | None = None
    """Relative size per point, 0 to 1, or ``None`` for one size everywhere.

    A map that draws a 380 kV structure and a 220 kV one at the same size is
    making them look equally consequential, which is a claim about the
    network rather than a neutral default. Relative rather than absolute so
    the renderer keeps control of the pixel floor and ceiling."""
    segment_width: np.ndarray | None = None
    """Relative width per span, 0 to 1. Same reasoning as ``point_width``."""
    point_badges: list[tuple[str, ...]] | None = None
    """Equipment keys per point, naming entries in :attr:`badges`.

    What *resides* at an asset, as opposed to what the asset is. A reader
    who can see that one site holds the transformers and another is a
    switching station is reading a network; a reader looking at identical
    dots is reading a point cloud."""
    point_symbols: list[str] | None = None
    """What each structure *is*, naming an entry in :attr:`symbols`.

    A tower, a dead-end portal and a switching station are three different
    objects, and drawing all three as the same dot asks the reader to take
    the network on trust. This is the asset's own identity, which is a
    different question from :attr:`point_badges` - what is standing inside
    it - and the two are deliberately not the same field."""
    symbols: dict[str, dict] | None = None
    """Catalog for :attr:`point_symbols`: key to ``{label, symbol, title}``.

    Same contract as :attr:`badges`, and supplied by the caller for the same
    reason."""
    badges: dict[str, dict] | None = None
    """Catalog for :attr:`point_badges`: key to ``{label, symbol, title}``.

    ``symbol`` is SVG path data drawn in a 24-unit box. Supplied by the
    caller rather than held here, because which glyph is correct is a
    question about the reader's discipline - an electrical single-line
    symbol means one thing to a protection engineer and nothing to anyone
    else - and this module has no business deciding it."""

    def __post_init__(self) -> None:
        self.point_lon = np.asarray(self.point_lon, dtype=float).ravel()
        self.point_lat = np.asarray(self.point_lat, dtype=float).ravel()
        self.point_values = np.asarray(self.point_values, dtype=float)
        self.segment_values = np.asarray(self.segment_values, dtype=float)
        self.segments = [np.asarray(s, dtype=float) for s in self.segments]
        self.times = np.asarray([str(t) for t in np.asarray(self.times).ravel()], dtype=object)
        if self.point_lon.size != self.point_lat.size:
            raise ValueError(
                f"point_lon and point_lat must match: "
                f"{self.point_lon.size} against {self.point_lat.size}"
            )
        for label, values, width in (
            ("point_values", self.point_values, self.point_lon.size),
            ("segment_values", self.segment_values, len(self.segments)),
        ):
            if values.ndim != 2:
                raise ValueError(f"{label} must be 2-D (times x features), got {values.ndim}-D")
            if values.shape != (self.times.size, width):
                raise ValueError(
                    f"{label} must be (len(times), {width}): got {values.shape} "
                    f"against ({self.times.size}, {width})"
                )
        for name, labels, width in (
            ("point_labels", self.point_labels, self.point_lon.size),
            ("segment_labels", self.segment_labels, len(self.segments)),
        ):
            if labels is None:
                continue
            arr = np.asarray([str(x) for x in np.asarray(labels).ravel()], dtype=object)
            if arr.size != width:
                raise ValueError(
                    f"{name} must have one entry per feature: {arr.size} against {width}"
                )
            setattr(self, name, arr)
        for i, seg in enumerate(self.segments):
            if seg.ndim != 2 or seg.shape[1] != 2 or len(seg) < 2:
                raise ValueError(
                    f"segment {i} must be (n_vertices, 2) with at least two vertices, "
                    f"got shape {seg.shape}"
                )
        for name, width in (
            ("point_width", self.point_lon.size),
            ("segment_width", len(self.segments)),
        ):
            value = getattr(self, name)
            if value is None:
                continue
            arr = np.asarray(value, dtype=float).ravel()
            if arr.size != width:
                raise ValueError(
                    f"{name} must have one entry per feature: {arr.size} against {width}"
                )
            if not np.isfinite(arr).all():
                raise ValueError(f"{name} must be finite; a non-finite width draws nothing")
            # Clipped rather than rejected: a caller normalizing by a
            # nominal voltage can land just over 1 on an off-nominal asset,
            # and that is not an error worth stopping a build for.
            setattr(self, name, np.clip(arr, 0.0, 1.0))
        if self.point_badges is not None:
            if len(self.point_badges) != self.point_lon.size:
                raise ValueError(
                    f"point_badges must have one entry per point: "
                    f"{len(self.point_badges)} against {self.point_lon.size}"
                )
            self.point_badges = [tuple(b or ()) for b in self.point_badges]
            known = set(self.badges or {})
            unknown = {k for b in self.point_badges for k in b} - known
            if unknown:
                raise ValueError(
                    f"point_badges name entries missing from badges: {sorted(unknown)}"
                )
        if self.point_symbols is not None:
            if len(self.point_symbols) != self.point_lon.size:
                raise ValueError(
                    f"point_symbols must have one entry per point: "
                    f"{len(self.point_symbols)} against {self.point_lon.size}"
                )
            self.point_symbols = [str(k) for k in self.point_symbols]
            missing = set(self.point_symbols) - set(self.symbols or {})
            if missing:
                raise ValueError(
                    f"point_symbols name entries missing from symbols: {sorted(missing)}"
                )
        for field_name, catalog in (("badge", self.badges), ("symbol", self.symbols)):
            for key, spec in (catalog or {}).items():
                if not isinstance(spec, dict) or not spec.get("symbol") or not spec.get("label"):
                    raise ValueError(f"{field_name} {key!r} needs at least a label and a symbol")

    @property
    def n_points(self) -> int:
        return int(self.point_lon.size)

    @property
    def n_segments(self) -> int:
        return len(self.segments)

    @property
    def n_times(self) -> int:
        return int(self.times.size)

    def midpoints(self) -> np.ndarray:
        """One lon/lat per segment, for labelling and for picking readouts."""
        mids = []
        for seg in self.segments:
            half = len(seg) // 2
            mids.append(seg[half] if len(seg) % 2 else seg[half - 1 : half + 1].mean(0))
        return np.asarray(mids, dtype=float)

    def bounds(self) -> tuple[float, float, float, float]:
        lons = [self.point_lon]
        lats = [self.point_lat]
        for seg in self.segments:
            lons.append(seg[:, 0])
            lats.append(seg[:, 1])
        lon = np.concatenate(lons)
        lat = np.concatenate(lats)
        ok_lon, ok_lat = lon[np.isfinite(lon)], lat[np.isfinite(lat)]
        if ok_lon.size == 0 or ok_lat.size == 0:
            raise ValueError("the network has no finite coordinates")
        return (
            float(ok_lon.min()),
            float(ok_lat.min()),
            float(ok_lon.max()),
            float(ok_lat.max()),
        )


# Zero is reserved for "no value here", so a real measurement occupies 1..255
# and an absent one is distinguishable from a low one. That distinction is the
# whole reason this is not a plain min-max to 0..255: a cube is mostly empty,
# and a renderer that cannot tell empty from quiet draws the empty parts in
# the lowest color of the ramp, which is a solid floor under the whole volume.
QUANTIZE_LEVELS = 254


def quantize(values: np.ndarray, domain: tuple[float, float]) -> np.ndarray:
    """Values to ``uint8`` against a known domain, 0 meaning absent.

    One byte per (time, cell) instead of four for a float and fourteen for a
    pre-colored record, which is what lets a page carry several resolutions
    and several models at once. The cost is quantization to one part in 254
    of the domain - invisible in a color ramp, and stated in the readout
    rather than hidden, since a reader clicking a cell gets a number back.
    """
    lo, hi = (float(x) for x in domain)
    if not np.isfinite([lo, hi]).all() or hi <= lo:
        raise ValueError(f"domain must be finite and increasing, got {domain}")
    v = np.asarray(values, dtype=float)
    t = np.clip((v - lo) / (hi - lo), 0.0, 1.0)
    out = np.where(np.isfinite(v), 1 + np.round(t * (QUANTIZE_LEVELS - 1)), 0)
    return out.astype(np.uint8)


def dequantize(codes: np.ndarray, domain: tuple[float, float]) -> np.ndarray:
    """The inverse of :func:`quantize`; absent entries come back as NaN."""
    lo, hi = (float(x) for x in domain)
    c = np.asarray(codes, dtype=float)
    out = lo + (c - 1) / (QUANTIZE_LEVELS - 1) * (hi - lo)
    return np.where(c == 0, np.nan, out)


@dataclass
class RasterFrame:
    """A gridded field and the geographic box it covers.

    Deliberately the same shape as ``hazard_platform``'s ``RasterWindow``:
    ``values`` indexed ``[row, col]`` with **row 0 on the northern edge**,
    plus a lat/lon box. A raster that arrives from the platform, from a
    GeoTIFF read, or from ``xarray`` should drop in without a reshape, and
    the one convention worth getting wrong - which way is up - is stated
    once here instead of in every caller.

    ``values`` may be 2-D for a single field or 3-D ``(n_times, rows,
    cols)`` for one that moves, in which case ``times`` labels the steps and
    the layer can be stacked in a space-time cube like any other.

    Non-finite cells are transparent rather than drawn at the bottom of the
    ramp, which is the raster equivalent of the distinction the cube's
    quantizer reserves zero for: *no data here* is not *a low value here*.
    """

    values: np.ndarray
    west: float
    south: float
    east: float
    north: float
    times: np.ndarray | None = None

    def __post_init__(self) -> None:
        self.values = np.asarray(self.values, dtype=float)
        if self.values.ndim not in (2, 3):
            raise ValueError(
                f"values must be 2-D (rows, cols) or 3-D (times, rows, cols), "
                f"got {self.values.ndim}-D"
            )
        if self.values.ndim == 3 and self.times is None:
            raise ValueError("a 3-D raster needs times to label its steps")
        if self.times is not None:
            self.times = np.asarray([str(t) for t in np.asarray(self.times).ravel()], dtype=object)
            if self.values.ndim == 2:
                self.values = self.values[None, :, :]
            if len(self.times) != self.values.shape[0]:
                raise ValueError(
                    f"values has {self.values.shape[0]} steps against {len(self.times)} time labels"
                )
        for name in ("west", "south", "east", "north"):
            setattr(self, name, float(getattr(self, name)))
        if not self.east > self.west:
            raise ValueError(f"east must exceed west, got {self.west} to {self.east}")
        if not self.north > self.south:
            raise ValueError(f"north must exceed south, got {self.south} to {self.north}")
        if min(self.rows, self.cols) < 1:
            raise ValueError("a raster needs at least one cell")
        if not np.isfinite(self.values).any():
            raise ValueError("the raster has no finite values to draw")

    @property
    def rows(self) -> int:
        return int(self.values.shape[-2])

    @property
    def cols(self) -> int:
        return int(self.values.shape[-1])

    @property
    def n_times(self) -> int:
        return 1 if self.values.ndim == 2 else int(self.values.shape[0])

    @property
    def is_temporal(self) -> bool:
        return self.times is not None

    def bounds(self) -> tuple[float, float, float, float]:
        return (self.west, self.south, self.east, self.north)

    def pixel_size_m(self) -> tuple[float, float]:
        """Meters per pixel at the window's mid-latitude.

        Reported rather than assumed, because a raster's resolution is the
        first thing that decides whether a reader is looking at a
        measurement or at an interpolation.
        """
        import math

        mid = math.radians((self.north + self.south) / 2.0)
        dx = (self.east - self.west) / self.cols * 111_320.0 * math.cos(mid)
        dy = (self.north - self.south) / self.rows * 110_540.0
        return (abs(dx), abs(dy))

    def frame_at(self, step: int = 0) -> np.ndarray:
        """One 2-D field, north-up."""
        return self.values[step] if self.values.ndim == 3 else self.values
