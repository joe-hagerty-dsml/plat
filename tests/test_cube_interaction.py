"""The interactive cube: resolutions, the network view, and what the page ships.

The viewer's controls each expose a decision that used to be baked into the
file. These tests pin the decisions, not the widgets - that a coarse cell
really is the maximum of its children, that the network and the grid describe
the same moments, and that the payload carries values rather than colors so
the reader's choices are still open when the page loads.
"""

from __future__ import annotations

import json
import re

import numpy as np
import pytest

import plat
from plat.data import QUANTIZE_LEVELS, CubeFrame, NetworkCubeFrame, dequantize, quantize
from plat.layers import CubeLayer
from plat.palette import ramps
from plat.renderers import deck

h3 = pytest.importorskip("h3")


def grid(res: int = 9, k: int = 3):
    return sorted(h3.grid_disk(h3.latlng_to_cell(48.03, 7.83, res), k))


def cube(n_times: int = 5, res: int = 9, k: int = 3, seed: int = 0) -> CubeFrame:
    cells = grid(res, k)
    rng = np.random.default_rng(seed)
    return CubeFrame(
        np.array(cells, dtype=object),
        [f"day {i}" for i in range(n_times)],
        rng.random((n_times, len(cells))),
    )


def network(n_times: int = 5, n_points: int = 6, seed: int = 1) -> NetworkCubeFrame:
    rng = np.random.default_rng(seed)
    lon = 7.83 + rng.normal(0, 0.004, n_points)
    lat = 48.03 + rng.normal(0, 0.004, n_points)
    segs = [np.array([[lon[i], lat[i]], [lon[i + 1], lat[i + 1]]]) for i in range(n_points - 1)]
    return NetworkCubeFrame(
        lon,
        lat,
        rng.random((n_times, n_points)),
        segs,
        rng.random((n_times, len(segs))),
        [f"day {i}" for i in range(n_times)],
    )


def spec_from(html: str) -> dict:
    return json.loads(re.search(r"const SPEC = (\{.*?\});\n", html, re.S).group(1))


# ---------------------------------------------------------------- resolution
def test_a_coarse_cell_reports_the_worst_of_its_children():
    """``max`` is the default because a hazard is a worst-case question."""
    frame = cube(n_times=3)
    rolled = frame.coarsen(8, how="max")
    parents = [h3.cell_to_parent(str(c), 8) for c in frame.cells]
    for j, parent in enumerate(rolled.cells):
        mine = [i for i, p in enumerate(parents) if p == str(parent)]
        for t in range(frame.n_times):
            assert rolled.values[t, j] == pytest.approx(frame.values[t, mine].max())


def test_mean_and_max_disagree_and_the_summary_says_which_ran():
    frame = cube(n_times=3)
    by_max = frame.coarsen(8, how="max").values
    by_mean = frame.coarsen(8, how="mean").values
    assert (by_max >= by_mean - 1e-12).all()
    assert not np.allclose(by_max, by_mean)
    layer = CubeLayer(name="m", frame=frame, resolutions=(8,), coarsen_how="mean")
    assert layer.summary()["coarsen_how"] == "mean"


def test_coarsening_never_invents_detail():
    frame = cube(res=8, k=2)
    with pytest.raises(ValueError, match="finer"):
        frame.coarsen(9)
    with pytest.raises(ValueError, match="finer"):
        CubeLayer(name="c", frame=frame, resolutions=(9,)).levels()


def test_a_parent_with_no_finite_child_stays_absent():
    """Empty is not zero, and a roll-up that confuses them floors the cube."""
    frame = cube(n_times=2)
    values = frame.values.copy()
    values[0, :] = np.nan
    blanked = CubeFrame(frame.cells, frame.times, values)
    rolled = blanked.coarsen(8)
    assert np.isnan(rolled.values[0]).all()
    assert np.isfinite(rolled.values[1]).all()


def test_levels_run_coarse_to_native_and_shrink_by_about_seven():
    layer = CubeLayer(name="c", frame=cube(k=5), resolutions=(7, 8))
    levels = layer.levels()
    assert [r for r, _ in levels] == [7, 8, 9]
    counts = [f.n_cells for _, f in levels]
    assert counts[0] < counts[1] < counts[2]
    assert counts[2] / counts[1] > 3


# ---------------------------------------------------------------- quantizing
def test_a_value_survives_the_byte_it_is_shipped_in():
    domain = (0.0, 12.0)
    values = np.linspace(0.0, 12.0, 997)
    back = dequantize(quantize(values, domain), domain)
    worst = np.abs(back - values).max()
    # Half a step of a 254-level ramp, which is what one byte buys.
    assert worst <= (domain[1] - domain[0]) / (QUANTIZE_LEVELS - 1) / 2 + 1e-9


def test_absent_is_distinguishable_from_the_bottom_of_the_scale():
    """The reason zero is reserved: otherwise an empty cube draws a floor."""
    codes = quantize(np.array([np.nan, 0.0]), (0.0, 1.0))
    assert codes[0] == 0
    assert codes[1] == 1
    assert np.isnan(dequantize(codes, (0.0, 1.0))[0])


# ------------------------------------------------------------------- network
def test_the_network_and_the_grid_must_describe_the_same_moments():
    frame = cube(n_times=5)
    with pytest.raises(ValueError, match="share a time axis"):
        CubeLayer(name="c", frame=frame, network=network(n_times=4))


def test_segment_values_must_line_up_with_segments():
    rng = np.random.default_rng(0)
    segs = [np.array([[0.0, 0.0], [1.0, 1.0]])]
    with pytest.raises(ValueError, match="segment_values"):
        NetworkCubeFrame([0.0], [0.0], rng.random((3, 1)), segs, rng.random((3, 2)), list("abc"))


def test_a_segment_needs_two_ends():
    rng = np.random.default_rng(0)
    with pytest.raises(ValueError, match="at least two vertices"):
        NetworkCubeFrame(
            [0.0],
            [0.0],
            rng.random((2, 1)),
            [np.array([[0.0, 0.0]])],
            rng.random((2, 1)),
            list("ab"),
        )


def test_the_summary_counts_both_views_of_the_model():
    layer = CubeLayer(name="c", frame=cube(), network=network())
    summary = layer.summary()
    assert summary["network"] == {"points": 6, "segments": 5}


# ------------------------------------------------------------------- payload
def test_the_page_ships_values_not_colors():
    """Shipping a ramp applied would freeze the reader's choices into the file."""
    layer = CubeLayer(name="Ice load", frame=cube(), resolutions=(8,), unit="mm")
    html = plat.Map(title="T").add(layer).to_html()
    payload = next(s for s in spec_from(html)["layers"] if s["kind"] == "cube")
    assert "colors" not in payload
    assert payload["domain"] == list(layer.scale.domain)
    assert payload["unit"] == "mm"
    for level in payload["levels"]:
        assert level["codes"]["dtype"] == "uint8"


def test_every_level_ships_a_code_per_cell_per_step():
    layer = CubeLayer(name="c", frame=cube(n_times=4, k=4), resolutions=(7, 8))
    spec = spec_from(plat.Map(title="T").add(layer).to_html())
    payload = next(s for s in spec["layers"] if s["kind"] == "cube")
    import base64

    for level, (_, frame) in zip(payload["levels"], layer.levels(), strict=True):
        raw = base64.b64decode(level["codes"]["b64"])
        assert len(raw) == frame.n_times * frame.n_cells
        assert level["nCells"] == frame.n_cells
        grid = spec["grids"][level["grid"]]
        assert len(grid["cells"]) == frame.n_cells


def test_models_over_one_grid_ship_its_geometry_once():
    """Geometry belongs to the resolution; a second model must not re-send it."""
    frame = cube(n_times=4, k=5)
    one = plat.Map(title="T").add(CubeLayer(name="a", frame=frame, resolutions=(8,)))
    two = (
        plat.Map(title="T")
        .add(CubeLayer(name="a", frame=frame, resolutions=(8,)))
        .add(CubeLayer(name="b", frame=frame, resolutions=(8,)))
    )
    spec_one, spec_two = spec_from(one.to_html()), spec_from(two.to_html())
    assert set(spec_one["grids"]) == set(spec_two["grids"])
    # The second model adds its values and nothing else, so the page grows by
    # far less than it would if the rings came with it.
    rings = sum(len(g["rings"]["b64"]) for g in spec_one["grids"].values())
    assert len(two.to_html()) - len(one.to_html()) < rings


def test_the_threshold_ships_as_a_position_not_as_a_filter():
    """A reader must be able to lower the floor and see what the default hid."""
    frame = cube(n_times=4)
    layer = CubeLayer(name="c", frame=frame, threshold=float(np.median(frame.values)))
    payload = next(
        s
        for s in spec_from(plat.Map(title="T").add(layer).to_html())["layers"]
        if s["kind"] == "cube"
    )
    assert 0.0 < payload["threshold"] < 1.0
    import base64

    codes = np.frombuffer(base64.b64decode(payload["levels"][0]["codes"]["b64"]), dtype=np.uint8)
    # Everything is on the wire, including what the default floor hides.
    assert (codes == 0).sum() == 0
    assert codes.size == frame.n_times * frame.n_cells


def test_the_page_carries_every_ramp_the_library_offers():
    layer = CubeLayer(name="c", frame=cube())
    for mode in ("light", "dark"):
        html = plat.Map(title="T", mode=mode).add(layer).to_html()
        shipped = json.loads(re.search(r"const RAMPS = (\{.*?\});\n", html, re.S).group(1))
        assert set(shipped) == set(deck._RAMP_NAMES)
        for name, stops in shipped.items():
            assert stops == list(ramps(mode)[name])


def test_the_controls_name_every_capability_they_offer():
    layer = CubeLayer(name="Ice load", frame=cube(), resolutions=(8,), network=network())
    html = plat.Map(title="T").add(CubeLayer(name="Wind", frame=cube())).add(layer).to_html()
    for widget in ("model", "level", "ramp", "time", "speed", "threshold", "play", "geometry"):
        assert f'id="{widget}"' in html, widget
    assert 'data-geometry="network"' in html
    assert 'id="readout"' in html
    assert not re.findall(r"__[A-Z_]+__", html), "template tokens left unsubstituted"


def test_a_cube_without_a_network_offers_no_geometry_toggle():
    html = plat.Map(title="T").add(CubeLayer(name="c", frame=cube())).to_html()
    assert 'id="geometry"' not in html


def test_the_payload_shrinks_when_a_resolution_is_dropped():
    """Each level costs about a seventh of the one below it, not a multiple."""
    fine = CubeLayer(name="c", frame=cube(k=6), resolutions=(7, 8))
    native_only = CubeLayer(name="c", frame=cube(k=6))
    big = len(plat.Map(title="T").add(fine).to_html())
    small = len(plat.Map(title="T").add(native_only).to_html())
    assert big > small
    assert big < small * 1.6


# ------------------------------------------------------------------ wiring
def test_every_control_the_panel_renders_is_actually_wired():
    """A control that renders and does nothing is worse than no control.

    The panel is built in Python and driven in JavaScript, with the element
    id as the only thing joining them. Nothing checks that join at import
    time, so a renamed id - or a handler that was never added - produces a
    widget that moves and changes nothing, which reads as a broken page
    rather than a missing feature.
    """
    layer = CubeLayer(name="a", frame=cube(), resolutions=(8,), network=network())
    html = plat.Map(title="T").add(CubeLayer(name="b", frame=cube())).add(layer).to_html()
    body = html[html.index("<body>") :]
    ids = set(re.findall(r'id="([a-z\-]+)"', body))
    # Panels and containers are not controls.
    controls = ids - {
        "map",
        "title",
        "legend",
        "legend-rows",
        "controls",
        "readout",
        "left-stack",
        "right-stack",
        "coarse-note",
        "thr-val",
        "speed-val",
        "step",
        "model-what",
        "statusbar",
    }
    script = body[body.index("<script>") :]
    for name in sorted(controls):
        assert f"getElementById('{name}')" in script or f"#{name}" in script, (
            f"control {name!r} is rendered but never read by the page"
        )


def test_the_view_survives_a_round_trip_through_the_address_bar():
    """Shareable state, asserted structurally.

    A reader who finds something can otherwise only send the page, not the
    thing they saw on it. The round trip itself needs a browser; what is
    checkable here is that the fragment is both written and read, and that
    reading happens during setup rather than after the first paint.
    """
    from plat.renderers import deck

    t = deck._TEMPLATE
    assert "function writeHash" in t and "function readHash" in t
    assert "readHash()" in t, "the fragment is written but never read back"
    # Every control that changes what is on screen records it.
    assert t.count("writeHash()") >= 7
    # Playback must not rewrite history every frame.
    tick = t[t.index("function tick()") : t.index("function setPlaying")]
    assert "writeHash" not in tick


def test_the_keyboard_shortcuts_the_panel_advertises_exist():
    """The panel tells the reader three keys work. They have to work."""
    from plat.renderers import deck

    html = plat.Map(title="T").add(CubeLayer(name="a", frame=cube())).to_html()
    advertised = html[html.index("space plays") :]
    advertised = advertised[: advertised.index("</p>")]
    # The document-level handler specifically. Panels wire their own
    # keydown listeners for folding, and slicing from the first match
    # found one of those instead.
    handler = deck._TEMPLATE[deck._TEMPLATE.index("document.addEventListener('keydown'") :]
    handler = handler[: handler.index("\n  });")]
    for key, token in (("space", "' '"), ("arrows", "ArrowRight"), ("r", "'r'")):
        assert key in advertised, f"{key} is not advertised to the reader"
        assert token in handler, f"{key} is advertised but not handled"


# ------------------------------------------------------------- accretion
def test_the_stack_offers_three_amounts_of_itself():
    """Build is the default, and it is the one that fixes occlusion.

    A slice in the middle of a finished volume has every later slice drawn
    above it, so scrubbing to it shows the reader the ones on top instead.
    Letting the stack accrete puts the step in focus at the summit, where
    nothing can be in front of it.
    """
    html = plat.Map(title="T").add(CubeLayer(name="c", frame=cube(n_times=6))).to_html()
    for mode in ("build", "one", "all"):
        assert f'data-stack="{mode}"' in html, mode
    # Build is pressed on load.
    seg = html[html.index('id="stack"') :]
    seg = seg[: seg.index("</div>")]
    pressed = re.findall(r'data-stack="(\w+)" aria-pressed="true"', seg)
    assert pressed == ["build"]

    from plat.renderers import deck

    t = deck._TEMPLATE
    assert "stackMode: 'build'" in t
    # Later steps are not drawn at all in build mode: the range stops at
    # the current step rather than fading past it.
    build = t[t.index("} else if (mode === 'build') {") :]
    build = build[: build.index("} else {")]
    assert "here[0]" in build and "rec.cell.length" not in build


def test_links_written_before_the_third_mode_still_land():
    """1 meant isolated and 0 meant the finished stack. Both were published."""
    from plat.renderers import deck

    read = deck._TEMPLATE[deck._TEMPLATE.index("function readHash") :]
    read = read[: read.index("\nfunction ")]
    assert "'one'" in read and "'all'" in read
    assert "p[5] === '1'" in read


def test_the_cumulative_chart_sums_what_is_drawn():
    """The volume is a picture of a quantity it cannot be read for.

    Thirteen translucent slices do not add up by eye, and how much has
    landed so far is the number an operator actually wants.
    """
    from plat.renderers import deck

    t = deck._TEMPLATE
    assert "function cumulative" in t and "function renderCumulative" in t
    assert 'id="cumulative"' in plat.Map(title="T").add(CubeLayer(name="c", frame=cube())).to_html()
    fn = t[t.index("function cumulative()") :]
    fn = fn[: fn.index("\nfunction ")]
    # Summed over the records actually drawn, so it answers for what is on
    # screen rather than for the whole array.
    assert "thresholdCode()" in fn and "rec.offsets" in fn
    # Reported as a share of the final total, so it is readable without units.
    render = t[t.index("function renderCumulative") :]
    render = render[: render.index("\nfunction ")]
    assert "total" in render and "% of the window" in render


def test_a_running_total_is_not_printed_in_exponential():
    """It is literally a count; e+3 on a count reads as an error."""
    from plat.renderers import deck

    fn = deck._TEMPLATE[deck._TEMPLATE.index("function fmtTotal") :]
    fn = fn[: fn.index("\nfunction ")]
    assert "toLocaleString" in fn and "toExponential" not in fn


# --------------------------------------------------------- widths and badges
def _one_span(**kw):
    """A one-point, one-span network, for checking the per-feature extras."""
    rng = np.random.default_rng(0)
    return NetworkCubeFrame(
        [0.0],
        [0.0],
        rng.random((3, 1)),
        [np.array([[0.0, 0.0], [1.0, 1.0]])],
        rng.random((3, 1)),
        list("abc"),
        **kw,
    )


def test_a_width_is_needed_for_every_feature_or_none_of_them():
    with pytest.raises(ValueError, match="one entry per feature"):
        _one_span(point_width=[0.5, 0.5])


def test_a_non_finite_width_is_refused_rather_than_drawn_as_nothing():
    with pytest.raises(ValueError, match="non-finite width draws nothing"):
        _one_span(point_width=[np.nan])


def test_a_width_outside_the_unit_range_is_clipped_not_rejected():
    """A caller normalizing by a nominal voltage lands over 1 on an
    off-nominal asset - 400 kV on a 380 kV system - and that is not a
    reason to stop a build."""
    net = _one_span(point_width=[1.125], segment_width=[-0.2])
    assert net.point_width[0] == 1.0
    assert net.segment_width[0] == 0.0


def test_a_badge_must_name_something_the_catalog_defines():
    with pytest.raises(ValueError, match="missing from badges"):
        _one_span(
            point_badges=[("breaker",)],
            badges={"reactor": {"label": "shunt reactor", "symbol": "M0 0"}},
        )


def test_a_badge_needs_a_label_and_a_symbol_to_be_drawable():
    with pytest.raises(ValueError, match="label and a symbol"):
        _one_span(point_badges=[()], badges={"breaker": {"label": "circuit breaker"}})


def test_badges_survive_as_tuples_so_the_catalog_can_be_looked_up():
    net = _one_span(
        point_badges=[["breaker"]],
        badges={"breaker": {"label": "circuit breaker", "symbol": "M0 0"}},
    )
    assert net.point_badges == [("breaker",)]


def test_a_structure_symbol_must_name_something_the_catalog_defines():
    with pytest.raises(ValueError, match="missing from symbols"):
        _one_span(point_symbols=["tower"], symbols={"portal": {"label": "p", "symbol": "M0 0"}})


def test_a_structure_symbol_is_needed_for_every_point_or_none_of_them():
    with pytest.raises(ValueError, match="one entry per point"):
        _one_span(
            point_symbols=["tower", "tower"],
            symbols={"tower": {"label": "t", "symbol": "M0 0"}},
        )


def test_what_an_asset_is_and_what_is_inside_it_are_separate_catalogs():
    """The map draws the first and the dossier lists the second, so a frame
    may carry either on its own."""
    net = _one_span(
        point_symbols=["tower"],
        symbols={"tower": {"label": "suspension tower", "symbol": "M0 0"}},
    )
    assert net.point_symbols == ["tower"]
    assert net.point_badges is None


# ------------------------------------------------------------------ compute
def test_a_compute_model_must_define_the_entry_point():
    from plat import Compute

    with pytest.raises(ValueError, match="platCompute"):
        Compute(source="function somethingElse() {}")


def test_a_param_must_start_inside_its_own_range():
    from plat import Param

    with pytest.raises(ValueError, match="outside"):
        Param("rate", "rate", 5.0, 0.0, 1.0)


def test_a_param_key_has_to_be_usable_as_one():
    from plat import Param

    with pytest.raises(ValueError, match="identifier"):
        Param("fault rate", "fault rate", 0.5, 0.0, 1.0)


def test_two_params_cannot_share_a_key():
    from plat import Compute, Param

    with pytest.raises(ValueError, match="duplicate"):
        Compute(
            source="function platCompute() { return {}; }",
            params=[Param("a", "a", 1, 0, 2), Param("a", "b", 1, 0, 2)],
        )


def test_the_fallback_refuses_a_model_rather_than_dropping_it():
    """Silently rendering the same map minus its central control would
    hand a reader a page whose model never existed."""
    from plat.renderers import folium_

    with pytest.raises(ValueError, match="cannot run a Compute model"):
        folium_.render([], title="t", compute=object())


def test_a_discrete_param_pins_its_own_range():
    """Choices are an index, so low/high/step are not the caller's to set."""
    from plat import Param

    p = Param("driver", "driver", 1, 0, 99, choices=("spot", "cumulative", "both"))
    assert (p.low, p.high, p.step) == (0.0, 2.0, 1.0)


def test_a_discrete_param_must_start_on_one_of_them():
    from plat import Param

    with pytest.raises(ValueError, match="not one of"):
        Param("driver", "driver", 5, 0, 1, choices=("a", "b"))


def test_one_choice_is_not_a_choice():
    from plat import Param

    with pytest.raises(ValueError, match="at least two choices"):
        Param("driver", "driver", 0, 0, 1, choices=("only",))


def test_a_multi_param_is_a_bitmask_over_its_choices():
    from plat import Param

    p = Param("perils", "perils", 5, 0, 1, choices=("a", "b", "c"), multi=True)
    assert (p.low, p.high, p.step) == (0.0, 7.0, 1.0)


def test_a_multi_param_cannot_start_with_nothing_selected():
    """A model asked to run on no inputs has no answer to give."""
    from plat import Param

    with pytest.raises(ValueError, match="nothing selected"):
        Param("perils", "perils", 0, 0, 1, choices=("a", "b"), multi=True)


def test_a_bitmask_cannot_carry_more_than_it_can_hold():
    from plat import Param

    with pytest.raises(ValueError, match="bitmask carries 30"):
        Param("many", "many", 1, 0, 1, choices=tuple(f"c{i}" for i in range(31)), multi=True)


# -------------------------------------------------------------------- panel
def _panel(**kw):
    from plat import Compute, Panel, Param

    src = """
    function platCompute(ctx, params) {
      return {summary: [['n', String(ctx.data.length)]],
              report: [{title: 'r', rows: [['', '', {fig: 'curve',
                data: {series: [{pts: ctx.data.map((v, i) => [i, v])}]}}]]}]};
    }
    """
    return Panel(
        title="T",
        compute=Compute(source=src, params=[Param("k", "k", 1, 0, 2)]),
        data=[1, 2, 3],
        **kw,
    )


def test_a_panel_renders_without_a_map_library():
    """The whole point: a line chart should not ship a GPU map engine."""
    html = _panel().to_html()
    assert "deck.gl" not in html
    assert "maplibre" not in html
    assert len(html) < 300_000


def test_a_panel_carries_the_colours_the_figure_kit_reads():
    """figColors() reads these off SPEC; a host that omits one ships
    charts that throw on their first fill rather than drawing wrong."""
    html = _panel().to_html()
    for key in ("mutedRGB", "accentRGB", "badgeFace", "badgeInk", "muted"):
        assert f'"{key}"' in html, key


def test_a_panel_without_a_model_refuses_rather_than_rendering_blank():
    from plat import Panel

    with pytest.raises(ValueError, match="the model is the page"):
        Panel(title="T").to_html()


def test_the_panel_and_the_map_share_one_figure_kit():
    """Not two implementations wearing the same name."""
    from plat.renderers import kit

    html = _panel().to_html()
    assert "function drawFigure" in kit.FIGURES_JS
    assert kit.FIGURES_JS.strip()[:60] in html
