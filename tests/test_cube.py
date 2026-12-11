"""Space-time cube tests.

The cube is the one layer where the reduction is load-bearing: a full
``n_cells x n_times`` stack is too much geometry to draw, so the threshold
decides what renders at all. These assert that the reduction happens, that
it is reported, and that nothing silently reorders.
"""

import numpy as np
import pytest

import plat
from plat.data import CubeFrame
from plat.layers import CubeLayer

h3 = pytest.importorskip("h3", reason="the cube needs H3 to resolve geometry")


def cube(n_times=5, k=2, seed=0):
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(41.82, -71.41, 8), k))
    rng = np.random.default_rng(seed)
    values = rng.random((n_times, len(cells)))
    times = [f"2026-01-{d + 1:02d}" for d in range(n_times)]
    return CubeFrame(np.array(cells, dtype=object), times, values)


def test_frame_rejects_a_shape_that_does_not_line_up():
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(41.82, -71.41, 8), 1))
    with pytest.raises(ValueError, match="len\\(times\\), len\\(cells\\)"):
        CubeFrame(np.array(cells, dtype=object), ["a", "b"], np.zeros((3, len(cells))))


def test_frame_rejects_a_flat_array():
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(41.82, -71.41, 8), 1))
    with pytest.raises(ValueError, match="2-D"):
        CubeFrame(np.array(cells, dtype=object), ["a"], np.zeros(len(cells)))


def test_boundaries_are_closed_rings_one_per_cell():
    frame = cube()
    rings = frame.boundaries()
    assert rings.shape == (frame.n_cells, 7, 2)
    # First and last vertex coincide, or the GPU draws an open polygon.
    assert np.allclose(rings[:, 0, :], rings[:, -1, :])


def test_the_threshold_actually_drops_slices_and_says_how_many():
    frame = cube(n_times=6)
    low = CubeLayer(name="all", frame=frame, threshold=-1.0)
    high = CubeLayer(name="most", frame=frame, threshold=0.75)
    assert low.summary()["drawn"] == frame.n_cells * frame.n_times
    assert low.summary()["dropped_by_threshold"] == 0
    assert high.summary()["drawn"] < low.summary()["drawn"]
    # The reduction is reported rather than silent.
    assert high.summary()["dropped_by_threshold"] > 0
    assert 0.0 <= high.summary()["occupancy"] <= 1.0


def test_altitude_increases_one_slice_height_per_step():
    frame = cube(n_times=4)
    layer = CubeLayer(
        name="c", frame=frame, threshold=-1.0, slice_height_m=250.0, base_altitude_m=100.0
    )
    rec = layer.slices()
    for t in range(frame.n_times):
        alt = rec["altitude"][rec["time"] == t]
        assert np.allclose(alt, 100.0 + 250.0 * t)


def test_records_stay_aligned_across_every_array():
    frame = cube(n_times=4)
    layer = CubeLayer(name="c", frame=frame, threshold=0.4)
    rec = layer.slices()
    n = rec["cell"].size
    assert rec["time"].size == n and rec["altitude"].size == n
    assert rec["values"].size == n and len(rec["rgba"]) == n
    # Every retained value really is above the threshold.
    assert (rec["values"] > 0.4).all()


def test_a_non_positive_slice_height_is_rejected():
    with pytest.raises(ValueError, match="slice_height_m must be positive"):
        CubeLayer(name="c", frame=cube(), slice_height_m=0.0)


def test_a_cube_of_nothing_is_an_error_rather_than_an_empty_map():
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(41.82, -71.41, 8), 1))
    frame = CubeFrame(np.array(cells, dtype=object), ["a"], np.full((1, len(cells)), np.nan))
    with pytest.raises(ValueError, match="no finite values"):
        CubeLayer(name="c", frame=frame)


def test_the_rendered_page_carries_a_scrubber_and_a_tilted_camera(tmp_path):
    """Seen from directly overhead a stack of slices is just a map."""
    import re

    m = plat.Map(title="cube", mode="dark")
    m.add(CubeLayer(name="onset", frame=cube(n_times=7), threshold=0.5), legend="onset")
    path = m.save(tmp_path / "cube.html")
    html = path.read_text() if hasattr(path, "read_text") else open(path).read()
    assert 'id="scrubber"' in html
    assert '"kind":"cube"' in html
    pitch = float(re.search(r'"pitch":([\d.]+)', html).group(1))
    assert pitch > 30.0
    assert not re.findall(r"__[A-Z_]+__", html), "template tokens left unsubstituted"


def test_dtypes_the_python_side_emits_are_all_known_to_the_renderer():
    """A dtype the JS map is missing does not degrade, it blanks the map.

    ``unpack`` does ``new DTYPES[payload.dtype](...)``, so an unknown name
    throws on the first layer and no canvas is ever created. This caught the
    cube shipping ``uint16`` and ``uint32`` against a map that knew only
    ``uint8``, ``int32`` and ``float32``.
    """
    import re

    from plat.renderers import deck

    known = set(re.findall(r"(\w+):\s*\w+Array", deck._TEMPLATE))
    emitted = set()
    for layer in (
        CubeLayer(name="c", frame=cube(n_times=3), threshold=-1.0),
        plat.HexLayer(
            name="h",
            frame=plat.HexFrame(
                np.array(sorted(h3.grid_disk(h3.latlng_to_cell(41.8, -71.4, 8), 1)), dtype=object),
                np.arange(7, dtype=float),
            ),
        ),
    ):
        spec = deck._layer_spec(layer)
        for value in spec.values():
            if isinstance(value, dict) and "dtype" in value:
                emitted.add(value["dtype"])
    assert emitted, "no encoded arrays found - the walk is wrong, not the map"
    assert emitted <= known, f"renderer cannot decode {sorted(emitted - known)}"
