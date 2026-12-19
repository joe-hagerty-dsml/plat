"""Regressions for defects that passed the rest of the suite."""

import numpy as np
import pytest

from plat.data import PointFrame
from plat.layers import PointLayer
from plat.palette import SEQUENTIAL, SURFACE, hex_to_rgba


def layer(values, **kw):
    n = len(values)
    frame = PointFrame(lon=np.zeros(n), lat=np.zeros(n), values=np.array(values, dtype=float))
    return PointLayer(name="x", frame=frame, radius_by_value=True, **kw)


def areas(values, **kw):
    return np.asarray(layer(values, **kw).radii(), dtype=float) ** 2


# ======================================================================
# marker area
# ======================================================================
def test_area_is_proportional_to_value_not_merely_affine_in_it():
    """A reader comparing two bubbles infers a ratio, so the ratio must hold.

    The scale was a min-max normalization onto ``[0.25, 1]`` of area, which
    is monotone and perfectly correlated with value and still reports the
    wrong ratio: 200 against 100 came out 4x in a layer holding only those
    two and 1.6x in a layer that also held a zero. Neither is the 2x the
    reader takes from the picture.
    """
    pair = areas([100.0, 200.0])
    assert pair[1] / pair[0] == pytest.approx(2.0, rel=1e-6)

    with_zero = areas([0.0, 100.0, 200.0])
    assert with_zero[2] / with_zero[1] == pytest.approx(2.0, rel=1e-6)


def test_area_ratio_does_not_depend_on_what_else_is_in_the_layer():
    for extra in ([], [50.0], [0.0], [1000.0]):
        values = [100.0, 200.0, *extra]
        a = areas(values)
        assert a[1] / a[0] == pytest.approx(2.0, rel=1e-6)


def test_a_shared_domain_makes_layers_comparable():
    """Sized per layer, a 150 MW site can draw the same ink as a 60 MW one."""
    domain = (0.0, 260.0)
    wind = areas([60.0, 260.0], radius_domain=domain)
    solar = areas([150.0, 150.0], radius_domain=domain)
    assert solar[0] / wind[0] == pytest.approx(150.0 / 60.0, rel=1e-6)

    # Without the shared domain they are both sized against their own maximum.
    unshared_wind = areas([60.0, 260.0])
    unshared_solar = areas([150.0, 150.0])
    assert unshared_solar[0] / unshared_wind[1] == pytest.approx(1.0, rel=1e-6)


def test_values_above_the_domain_are_clamped_not_allowed_to_overflow():
    r = layer([50.0, 500.0], radius_domain=(0.0, 100.0), radius_m=400.0).radii()
    assert r.max() == pytest.approx(400.0, rel=1e-6)


def test_a_minimum_radius_is_opt_in():
    """Because it buys visibility by breaking the proportionality above."""
    exact = areas([1.0, 100.0])
    assert exact[1] / exact[0] == pytest.approx(100.0, rel=1e-6)
    floored = areas([1.0, 100.0], min_radius_m=100.0)
    assert floored[1] / floored[0] < 100.0


def test_area_cannot_encode_a_negative_value():
    with pytest.raises(ValueError, match="cannot represent a negative"):
        layer([-5.0, 5.0])


# ======================================================================
# non-finite values
# ======================================================================
def test_point_frames_filter_non_finite_values_like_hex_frames_do():
    """A NaN does not produce a gap in a colour scale, it produces a colour.

    ``HexLayer`` had filtered since the beginning and said why in its own
    docstring; ``PointLayer`` did not, so a NaN drew at the bottom of the
    ramp with a NaN radius beside it.
    """
    frame = PointFrame(
        lon=np.array([0.0, 1.0, 2.0]),
        lat=np.array([0.0, 1.0, 2.0]),
        values=np.array([1.0, np.nan, 3.0]),
    )
    assert len(frame.finite()) == 2
    built = PointLayer(name="x", frame=frame, radius_by_value=True)
    assert len(built.frame) == 2
    assert np.isfinite(built.radii()).all()


def test_a_non_finite_coordinate_is_dropped_too():
    frame = PointFrame(lon=np.array([0.0, np.nan]), lat=np.array([0.0, 1.0]))
    assert len(frame.finite()) == 1


def test_an_entirely_non_finite_frame_is_an_error_not_an_empty_map():
    frame = PointFrame(lon=np.array([np.nan, np.nan]), lat=np.array([0.0, 1.0]))
    with pytest.raises(ValueError, match="non-finite"):
        frame.finite()


# ======================================================================
# palette
# ======================================================================
def _relative_luminance(value: str) -> float:
    channels = [c / 255 for c in hex_to_rgba(value)[:3]]
    linear = [(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _lab_lightness(value: str) -> float:
    y = _relative_luminance(value)
    return 116.0 * y ** (1 / 3) - 16.0 if y > 0.008856 else 903.3 * y


def _saturation(value: str) -> float:
    r, g, b = (c / 255 for c in hex_to_rgba(value)[:3])
    top = max(r, g, b)
    return 0.0 if top == 0 else (top - min(r, g, b)) / top


def test_the_dark_sequential_ramp_is_not_the_light_one_reversed():
    """The module claims each variant was chosen against its own surface.

    It was a mechanical reversal, which gets the direction right and inherits
    the light ramp's spacing and chroma along with it.
    """
    assert SEQUENTIAL["dark"] != tuple(reversed(SEQUENTIAL["light"]))


def test_both_ramps_run_the_right_way_for_their_surface():
    """High has to be the far end from the background, or the ramp inverts."""
    light = [_lab_lightness(s) for s in SEQUENTIAL["light"]]
    dark = [_lab_lightness(s) for s in SEQUENTIAL["dark"]]
    assert _lab_lightness(SURFACE["light"]) > max(light)
    assert _lab_lightness(SURFACE["dark"]) < min(dark)
    assert light[-1] < light[0], "light ramp runs pale to deep"
    assert dark[-1] > dark[0], "dark ramp runs deep to bright"


def test_the_dark_ramp_steps_more_evenly_than_a_reversal_would():
    """Uneven steps mean equal data increments are not equal colour steps.

    This is the measurement quoted in the module comment, so it is asserted
    rather than left as prose.
    """
    reversed_light = np.diff([_lab_lightness(s) for s in reversed(SEQUENTIAL["light"])])
    designed = np.diff([_lab_lightness(s) for s in SEQUENTIAL["dark"]])
    assert np.std(np.abs(designed)) < 0.5 * np.std(np.abs(reversed_light))


def test_the_dark_ramp_is_less_saturated_at_its_bright_end():
    assert max(_saturation(s) for s in SEQUENTIAL["dark"]) < max(
        _saturation(s) for s in SEQUENTIAL["light"]
    )


def test_every_ramp_step_is_distinguishable_from_its_neighbour():
    for mode in ("light", "dark"):
        steps = np.array([_lab_lightness(s) for s in SEQUENTIAL[mode]])
        assert np.all(np.abs(np.diff(steps)) > 1.0)
