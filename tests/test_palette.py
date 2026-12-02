import numpy as np
import pytest

from plat.palette import ColorScale, categorical, diverging, hex_to_rgba, sequential


def test_hex_parsing():
    assert hex_to_rgba("#2a78d6") == (42, 120, 214, 255)
    assert hex_to_rgba("#2a78d680")[3] == 128
    with pytest.raises(ValueError):
        hex_to_rgba("#abc")


def test_scale_endpoints_are_the_end_stops():
    s = sequential((0.0, 1.0))
    lo = s.to_rgba(np.array([0.0]))[0, :3]
    hi = s.to_rgba(np.array([1.0]))[0, :3]
    assert tuple(lo) == hex_to_rgba(s.stops[0])[:3]
    assert tuple(hi) == hex_to_rgba(s.stops[-1])[:3]


def test_out_of_domain_clamps_rather_than_wrapping():
    """A value above the domain is the top of the scale, not the bottom."""
    s = sequential((0.0, 1.0))
    assert np.array_equal(s.to_rgba(np.array([5.0])), s.to_rgba(np.array([1.0])))
    assert np.array_equal(s.to_rgba(np.array([-5.0])), s.to_rgba(np.array([0.0])))


def test_sequential_is_monotone_in_lightness():
    s = sequential((0.0, 1.0))
    rgba = s.to_rgba(np.linspace(0, 1, 10))
    luma = rgba[:, :3].astype(float) @ np.array([0.2126, 0.7152, 0.0722])
    assert np.all(np.diff(luma) < 0), "a magnitude ramp must darken monotonically"


def test_diverging_midpoint_is_neutral():
    s = diverging((-1.0, 1.0))
    mid = s.to_rgba(np.array([0.0]))[0, :3].astype(int)
    assert max(mid) - min(mid) < 24, "the midpoint must read as neutral, not as a hue"


def test_categorical_order_is_fixed_and_not_cycled():
    assert categorical(0) != categorical(1)
    assert categorical(0, "light") != categorical(0, "dark")
    with pytest.raises(IndexError, match="not cycled"):
        categorical(99)


def test_scale_validation():
    with pytest.raises(ValueError):
        ColorScale(("#000000",), (0.0, 1.0))
    with pytest.raises(ValueError):
        ColorScale(("#000000", "#ffffff"), (1.0, 0.0))
    with pytest.raises(ValueError):
        ColorScale(("#000000", "#ffffff"), (0.0, float("nan")))


def test_legend_stops_cover_the_domain():
    stops = sequential((10.0, 50.0)).legend_stops(5)
    assert [round(v) for v, _ in stops] == [10, 20, 30, 40, 50]
