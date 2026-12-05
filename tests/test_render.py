"""Rendering is checked by inspecting the emitted document.

A browser is not available in CI, so these tests assert on the contract the
page must satisfy: the data is present and decodable, the layer kinds are
correct, the theme is applied, and the fallback behaves as documented.
"""

import json
import re
import warnings

import numpy as np
import pytest

h3 = pytest.importorskip("h3")

import plat  # noqa: E402  (guarded by importorskip above)
from plat.data import decode  # noqa: E402  (guarded by importorskip above)
from plat.renderers import available, resolve  # noqa: E402  (guarded by importorskip above)

CENTER = h3.latlng_to_cell(41.82, -71.41, 7)


def hex_layer(k=2, name="Hazard"):
    cells = np.array(list(h3.grid_disk(CENTER, k)), dtype=object)
    values = np.random.default_rng(0).random(len(cells))
    return plat.HexLayer(name=name, frame=plat.HexFrame(cells, values))


def spec_from(html):
    match = re.search(r"const SPEC = (\{.*?\});\n", html, re.S)
    assert match, "the deck page must embed a SPEC object"
    return json.loads(match.group(1))


def test_renderer_registry():
    assert "deck" in available()
    assert resolve("auto")[0] == "deck"
    with pytest.raises(ValueError, match="unknown renderer"):
        resolve("nope")


def test_deck_page_embeds_decodable_colors():
    layer = hex_layer()
    html = plat.Map(title="T").add(layer).to_html()
    spec = spec_from(html)
    assert len(spec["layers"]) == 1
    payload = spec["layers"][0]
    assert payload["kind"] == "hex"
    assert len(payload["hexes"]) == len(layer.frame)
    colors = decode(payload["colors"])
    assert colors.shape == (len(layer.frame) * 4,) or colors.shape == (len(layer.frame), 4)


def test_deck_page_carries_no_per_feature_dom_nodes():
    """The point of the GPU path: page weight must not scale with the DOM."""
    small = plat.Map(title="T").add(hex_layer(1)).to_html()
    large = plat.Map(title="T").add(hex_layer(6)).to_html()
    assert small.count("<path") == 0 and large.count("<path") == 0
    assert large.count("L.polygon") == 0


def test_view_state_frames_the_data():
    layer = hex_layer(3)
    spec = spec_from(plat.Map(title="T").add(layer).to_html())
    west, south, east, north = layer.frame.bounds()
    assert west <= spec["view"]["longitude"] <= east
    assert south <= spec["view"]["latitude"] <= north
    assert 1.0 <= spec["view"]["zoom"] <= 14.0


def test_dark_mode_is_designed_not_inverted():
    light = plat.Map(title="T", mode="light").add(hex_layer()).to_html()
    dark = plat.Map(title="T", mode="dark").add(hex_layer()).to_html()
    assert "#fcfcfb" in light and "#1a1a19" in dark
    assert "positron" in light and "dark-matter" in dark


def test_legend_is_added_for_shaded_layers():
    m = plat.Map(title="T").add(hex_layer(), legend="mm")
    html = m.to_html()
    assert 'id="legend"' in html and "mm" in html
    assert len(m.legends) == 1


def test_duplicate_layer_names_are_rejected():
    m = plat.Map(title="T").add(hex_layer(1, "A"))
    with pytest.raises(ValueError, match="already on this map"):
        m.add(hex_layer(1, "A"))


def test_empty_map_refuses_to_render():
    with pytest.raises(ValueError, match="nothing to draw"):
        plat.Map(title="T").to_html()


def test_point_and_path_layers_render():
    pts = plat.PointLayer(
        name="Assets", frame=plat.PointFrame([-71.4, -71.5], [41.8, 41.9], [1.0, 2.0])
    )
    paths = plat.PathLayer(
        name="Feeder", frame=plat.PathFrame([np.array([[-71.4, 41.8], [-71.3, 41.85]])])
    )
    spec = spec_from(plat.Map(title="T").add(pts).add(paths).to_html())
    kinds = {layer["kind"] for layer in spec["layers"]}
    assert kinds == {"point", "path"}


@pytest.mark.skipif("folium" not in available(), reason="folium not installed")
def test_folium_fallback_renders_the_same_data():
    layer = hex_layer(2)
    html = plat.Map(title="T", renderer="folium").add(layer).to_html()
    assert "leaflet" in html.lower()
    assert html.count("L.polygon") == len(layer.frame)


@pytest.mark.skipif("folium" not in available(), reason="folium not installed")
def test_folium_warns_above_its_practical_feature_limit():
    from plat.renderers.folium_ import render

    layer = hex_layer(6)
    with pytest.warns(RuntimeWarning, match="SVG node"):
        render([layer], title="T", max_features=10)


@pytest.mark.skipif("folium" not in available(), reason="folium not installed")
def test_fallback_page_is_far_heavier_than_the_gpu_page():
    layer = hex_layer(5)
    gpu = plat.Map(title="T", renderer="deck").add(layer).to_html()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        leaflet = plat.Map(title="T", renderer="folium").add(layer).to_html()
    assert len(leaflet) > 8 * len(gpu)


def test_summary_reports_what_was_drawn():
    m = plat.Map(title="T").add(hex_layer(2))
    m.to_html()
    s = m.summary()
    assert s["renderer"] == "deck" and s["features"] == len(m.layers[0].frame)
    assert s["layers"][0]["type"] == "hex"


def test_save_writes_a_file(tmp_path):
    out = plat.Map(title="T").add(hex_layer(1)).save(tmp_path / "sub" / "m.html")
    assert out.exists() and out.read_text().startswith("<!doctype html>")


def test_point_layer_scale_actually_colors_the_points():
    """A scale on a PointLayer must reach the renderer, not be silently dropped."""
    frame = plat.PointFrame(
        lon=[-71.4, -71.5, -71.6], lat=[41.8, 41.9, 42.0], values=[0.0, 5.0, 10.0]
    )
    layer = plat.PointLayer(name="Risk", frame=frame, scale=plat.sequential((0.0, 10.0)))
    colors = layer.colors()
    assert colors is not None and colors.shape == (3, 4)
    assert not np.array_equal(colors[0], colors[-1]), "low and high must differ"

    spec = spec_from(plat.Map(title="T").add(layer).to_html())["layers"][0]
    assert spec["colors"] is not None
    assert decode(spec["colors"]).size == 12


def test_point_layer_without_a_scale_sends_one_flat_color():
    frame = plat.PointFrame(lon=[-71.4], lat=[41.8])
    layer = plat.PointLayer(name="Assets", frame=frame)
    assert layer.colors() is None
    spec = spec_from(plat.Map(title="T").add(layer).to_html())["layers"][0]
    assert spec["colors"] is None and len(spec["color"]) == 4


def test_scale_without_values_is_an_error_not_a_silent_flat_map():
    frame = plat.PointFrame(lon=[-71.4], lat=[41.8])
    layer = plat.PointLayer(name="Risk", frame=frame, scale=plat.sequential((0.0, 1.0)))
    with pytest.raises(ValueError, match="needs values"):
        layer.colors()
