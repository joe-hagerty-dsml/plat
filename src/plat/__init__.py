"""plat - fast, legible maps for H3-keyed geospatial data.

A plat is a surveyed map of land parcels, which is roughly what this draws:
hazard indices, asset exposure and network geometry over a hexagonal grid.

The GPU renderer resolves H3 identifiers on the graphics card and ships colors
as typed arrays, so a map holding a full state at resolution 8 stays
interactive. The Leaflet renderer is kept as a reference implementation and a
fallback.
"""

from plat.data import (
    CubeFrame,
    HexFrame,
    NetworkCubeFrame,
    PathFrame,
    PointFrame,
    RasterFrame,
)
from plat.layers import (
    Compute,
    CubeLayer,
    HexLayer,
    Legend,
    Param,
    PathLayer,
    PointLayer,
    RasterLayer,
)
from plat.map import Map, Panel
from plat.palette import categorical, diverging, sequential
from plat.renderers import available, resolve

__version__ = "0.1.1"
__all__ = [
    "Compute",
    "Panel",
    "Param",
    "CubeFrame",
    "NetworkCubeFrame",
    "RasterFrame",
    "RasterLayer",
    "CubeLayer",
    "Map",
    "HexFrame",
    "PointFrame",
    "PathFrame",
    "HexLayer",
    "PointLayer",
    "PathLayer",
    "Legend",
    "sequential",
    "diverging",
    "categorical",
    "available",
    "resolve",
]
