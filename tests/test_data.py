import numpy as np
import pytest

h3 = pytest.importorskip("h3")

from plat.data import HexFrame, PathFrame, PointFrame, decode, encode, union_bounds  # noqa: E402  (guarded by importorskip above)
from plat.palette import sequential  # noqa: E402  (guarded by importorskip above)

CENTER = h3.latlng_to_cell(41.82, -71.41, 7)


def frame(k=3):
    cells = list(h3.grid_disk(CENTER, k))
    return HexFrame(np.array(cells, dtype=object), np.random.default_rng(0).random(len(cells)))


def test_encode_round_trip():
    a = np.arange(12, dtype=np.float32).reshape(6, 2)
    assert np.array_equal(decode(encode(a, "float32")), a)


def test_encode_reports_shape_so_stride_is_never_inferred():
    payload = encode(np.zeros((7, 4), dtype=np.uint8), "uint8")
    assert payload["shape"] == [7, 4] and payload["bytes"] == 28


def test_frame_validates_alignment_and_emptiness():
    with pytest.raises(ValueError):
        HexFrame(np.array(["a", "b"], dtype=object), np.array([1.0]))
    with pytest.raises(ValueError):
        HexFrame(np.array([], dtype=object), np.array([]))


def test_non_finite_values_are_dropped_not_colored():
    cells = np.array(list(h3.grid_disk(CENTER, 1)), dtype=object)
    values = np.ones(len(cells))
    values[0] = np.nan
    values[1] = np.inf
    assert len(HexFrame(cells, values).finite()) == len(cells) - 2


def test_bounds_cover_vertices_not_just_centers():
    f = frame()
    west, south, east, north = f.bounds()
    centers = f.centroids()
    assert west < centers[:, 0].min() and east > centers[:, 0].max()
    assert south < centers[:, 1].min() and north > centers[:, 1].max()


def test_gpu_payload_is_smaller_than_the_polygon_payload():
    f = frame(4)
    rgba = sequential((0.0, 1.0)).to_rgba(f.values)
    gpu = f.to_gpu_payload(rgba)
    poly = f.to_polygon_payload(rgba)
    gpu_bytes = gpu["colors"]["bytes"] + sum(len(h) for h in gpu["hexes"])
    poly_bytes = poly["positions"]["bytes"] + poly["colors"]["bytes"] + poly["starts"]["bytes"]
    assert gpu_bytes < poly_bytes


def test_colors_must_align_with_cells():
    f = frame(1)
    with pytest.raises(ValueError, match="expected"):
        f.to_gpu_payload(np.zeros((len(f) + 1, 4), dtype=np.uint8))


def test_boundaries_close_each_ring_consistently():
    f = frame(1)
    positions, starts = f.boundaries()
    assert starts[0] == 0 and starts[-1] == len(positions)
    assert len(starts) == len(f) + 1


def test_from_mapping_and_from_arrow_agree():
    pa = pytest.importorskip("pyarrow")
    cells = list(h3.grid_disk(CENTER, 1))
    values = np.arange(len(cells), dtype=float)
    a = HexFrame.from_mapping(dict(zip(cells, values, strict=True)))
    table = pa.table({"cell": cells, "value": values})
    b = HexFrame.from_arrow(table)
    assert list(a.cells) == list(b.cells)
    assert np.array_equal(a.values, b.values)


def test_from_arrow_names_the_missing_column():
    pa = pytest.importorskip("pyarrow")
    table = pa.table({"h3": ["x"], "v": [1.0]})
    with pytest.raises(KeyError, match="cell"):
        HexFrame.from_arrow(table)


def test_point_frame_rejects_out_of_range_coordinates():
    with pytest.raises(ValueError, match="transposed"):
        PointFrame([41.8], [-171.4 * 2])


def test_path_frame_requires_two_vertices():
    with pytest.raises(ValueError, match="fewer than two"):
        PathFrame([np.array([[-71.4, 41.8]])])


def test_union_bounds_spans_every_frame():
    f = frame(1)
    pts = PointFrame([-80.0], [35.0])
    west, south, east, north = union_bounds([f, pts])
    assert west <= -80.0 and south <= 35.0
