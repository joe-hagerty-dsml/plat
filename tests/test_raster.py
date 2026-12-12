"""Rasters: the geometry a model that solves on a grid actually produces."""

from __future__ import annotations

import base64
import json
import re

import numpy as np
import pytest

import plat
from plat.data import RasterFrame
from plat.layers import CubeLayer, RasterLayer

h3 = pytest.importorskip("h3")


def field(rows=6, cols=8, seed=0):
    return np.random.default_rng(seed).random((rows, cols)) * 400 + 140


def spec_from(html):
    return json.loads(re.search(r"const SPEC = (\{.*?\});\n", html, re.S).group(1))


def test_row_zero_is_the_northern_edge():
    """The one convention worth getting wrong, stated once and tested.

    ``hazard_platform``'s RasterWindow, GeoTIFF readers and deck.gl's
    BitmapLayer all agree that row zero is north. A frame that silently
    flipped would draw a plausible map of the wrong place.
    """
    rows = 4
    values = np.arange(rows * 3, dtype=float).reshape(rows, 3)
    frame = RasterFrame(values, 7.0, 48.0, 8.0, 49.0)
    assert frame.frame_at()[0, 0] == values[0, 0]
    layer = RasterLayer(name="r", frame=frame)
    payload = spec_from(plat.Map(title="T").add(layer).to_html())["layers"][0]
    codes = np.frombuffer(base64.b64decode(payload["codes"]["b64"]), dtype=np.uint8)
    # Codes stream row-major from the north, so the first byte is the
    # north-west corner and the last is the south-east one.
    assert codes[0] < codes[-1]
    assert payload["bbox"] == [7.0, 48.0, 8.0, 49.0]


def test_pixel_size_is_reported_rather_than_assumed():
    """Resolution decides whether a reader sees a measurement or a guess."""
    frame = RasterFrame(field(100, 100), 7.73, 48.31, 7.95, 48.49)
    dx, dy = frame.pixel_size_m()
    # 0.22 deg of longitude at 48.4 N is about 16.3 km over 100 columns.
    assert 150 < dx < 175
    assert 190 < dy < 210
    assert RasterLayer(name="r", frame=frame).summary()["pixel_size_m"] == [
        round(dx, 1),
        round(dy, 1),
    ]


def test_absent_pixels_are_transparent_not_the_bottom_of_the_ramp():
    values = field()
    values[0, 0] = np.nan
    payload = spec_from(
        plat.Map(title="T")
        .add(RasterLayer(name="r", frame=RasterFrame(values, 7.0, 48.0, 8.0, 49.0)))
        .to_html()
    )["layers"][0]
    codes = np.frombuffer(base64.b64decode(payload["codes"]["b64"]), dtype=np.uint8)
    assert codes[0] == 0
    assert (codes[1:] > 0).all()


def test_a_raster_ships_values_not_pixels():
    """Same reason the cube does: a baked image cannot be recolored."""
    payload = spec_from(
        plat.Map(title="T")
        .add(RasterLayer(name="r", unit="m", frame=RasterFrame(field(), 7, 48, 8, 49)))
        .to_html()
    )["layers"][0]
    assert payload["kind"] == "raster"
    assert payload["codes"]["dtype"] == "uint8"
    assert "image" not in payload and "colors" not in payload
    assert payload["unit"] == "m"


def test_a_raster_earns_a_legend_like_any_other_shaded_layer():
    m = plat.Map(title="T").add(
        RasterLayer(name="Elevation", frame=RasterFrame(field(), 7, 48, 8, 49)), legend="m"
    )
    assert len(m.legends) == 1
    assert "Elevation" in m.to_html()


def test_a_cube_raster_must_share_the_models_time_axis():
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(48.03, 7.83, 9), 2))
    frame = plat.CubeFrame(
        np.array(cells, dtype=object),
        [f"d{i}" for i in range(4)],
        np.random.default_rng(0).random((4, len(cells))),
    )
    with pytest.raises(ValueError, match="share a time axis"):
        CubeLayer(
            name="c",
            frame=frame,
            raster=RasterFrame(
                np.random.default_rng(1).random((3, 5, 5)),
                7,
                48,
                8,
                49,
                times=[f"d{i}" for i in range(3)],
            ),
        )
    with pytest.raises(ValueError, match="needs a time axis"):
        CubeLayer(name="c", frame=frame, raster=RasterFrame(field(), 7, 48, 8, 49))


def test_the_geometry_chooser_offers_raster_only_when_there_is_one():
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(48.03, 7.83, 9), 2))
    times = [f"d{i}" for i in range(3)]
    frame = plat.CubeFrame(
        np.array(cells, dtype=object),
        times,
        np.random.default_rng(0).random((3, len(cells))),
    )
    plain = plat.Map(title="T").add(CubeLayer(name="c", frame=frame)).to_html()
    assert 'data-geometry="raster"' not in plain

    withras = (
        plat.Map(title="T")
        .add(
            CubeLayer(
                name="c",
                frame=frame,
                raster=RasterFrame(
                    np.random.default_rng(1).random((3, 5, 5)), 7, 48, 8, 49, times=times
                ),
            )
        )
        .to_html()
    )
    assert 'data-geometry="raster"' in withras


def test_a_flat_map_and_a_scale_bar_are_both_offered():
    """A GIS is expected to answer scale and position without being asked."""
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(48.03, 7.83, 9), 2))
    html = (
        plat.Map(title="T")
        .add(
            plat.CubeLayer(
                name="c",
                frame=plat.CubeFrame(
                    np.array(cells, dtype=object),
                    ["a", "b"],
                    np.random.default_rng(0).random((2, len(cells))),
                ),
            )
        )
        .to_html()
    )
    assert 'data-view="flat"' in html and 'data-view="cube"' in html
    assert 'id="scalebar"' in html and 'id="coords"' in html
    assert 'id="basemap"' in html
    from plat.renderers import deck

    assert "function renderScale" in deck._TEMPLATE
    # The bar is recomputed from the camera, not drawn once.
    assert "onViewStateChange" in deck._TEMPLATE
