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
        then costs an index and a colour instead of seven coordinate pairs,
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
