"""Regenerate every figure in the documentation.

    python docs/figures/make_figures.py

Each figure is written twice, once for a light background and once for a dark
one, because GitHub renders markdown in whichever theme the reader chose and a
single SVG cannot satisfy both. The markdown embeds them behind a ``<picture>``
element so the browser picks.

Every number plotted is measured by calling the library, not transcribed.

One figure is deliberately **not** byte-reproducible: ``renderer-timing``
measures wall-clock generation time, which differs between machines and
between runs on the same machine. It is excluded from the CI diff gate for
that reason, and the rest are not.
"""

from __future__ import annotations

import re
import time
import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
# Deterministic element ids. Without a fixed salt, matplotlib derives SVG clip
# and glyph ids from a per-process random value, so identical figures differ
# byte-for-byte on every run.
matplotlib.rcParams["svg.hashsalt"] = "plat-docs"

import h3  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

import plat  # noqa: E402
from plat.palette import (  # noqa: E402
    CATEGORICAL,
    DIVERGING,
    INK,
    INK_MUTED,
    SEQUENTIAL,
    STATUS,
    SURFACE,
    hex_to_rgba,
)

OUT = Path(__file__).parent

THEME = {
    mode: {
        "surface": SURFACE[mode],
        "ink": INK[mode],
        "ink2": INK_MUTED[mode],
        "grid": "#e1e0d9" if mode == "light" else "#2c2c2a",
        "s1": CATEGORICAL[mode][0],
        "s2": CATEGORICAL[mode][1],
        "s3": CATEGORICAL[mode][2],
    }
    for mode in ("light", "dark")
}


def styled(mode, figsize=(7.2, 4.0), nrows=1, ncols=1, **kw):
    t = THEME[mode]
    fig, axes = plt.subplots(nrows, ncols, figsize=figsize, facecolor=t["surface"], **kw)
    for ax in np.atleast_1d(axes).ravel():
        ax.set_facecolor(t["surface"])
        ax.grid(True, color=t["grid"], linewidth=0.8, alpha=0.9)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(t["grid"])
        ax.tick_params(colors=t["ink2"], labelsize=9, length=3)
        ax.xaxis.label.set_color(t["ink2"])
        ax.yaxis.label.set_color(t["ink2"])
    return fig, axes, t


def save(fig, name, mode):
    fig.tight_layout()
    fig.savefig(OUT / f"{name}-{mode}.svg", format="svg", metadata={"Date": None})
    plt.close(fig)


def title(ax, text, t):
    ax.set_title(text, color=t["ink"], fontsize=11, loc="left", pad=10)


def legend(ax, t, **kw):
    leg = ax.legend(frameon=False, fontsize=9, **kw)
    for text in leg.get_texts():
        text.set_color(t["ink2"])


# ---------------------------------------------------------------------------
# measurement helpers, shared with benchmarks/bench_renderers.py
# ---------------------------------------------------------------------------
CENTER = h3.latlng_to_cell(41.82, -71.41, 7)
SIZES = (250, 500, 1_000, 2_500, 5_000, 10_000, 25_000, 50_000)
FOLIUM_CAP = 10_000
"""Above this the Leaflet generator itself becomes the bottleneck. Plotting
points past it would measure patience rather than the renderer."""


def hex_frame(n_cells: int) -> plat.HexFrame:
    k = 1
    cells = list(h3.grid_disk(CENTER, k))
    while len(cells) < n_cells:
        k += 1
        cells = list(h3.grid_disk(CENTER, k))
    cells = cells[:n_cells]
    values = np.random.default_rng(0).random(len(cells))
    return plat.HexFrame(np.array(cells, dtype=object), values)


def count_dom_nodes(html: str) -> int:
    """Vector elements the browser will have to lay out.

    deck.gl draws into one canvas, so its count is zero regardless of feature
    count; folium emits one ``L.polygon`` per hexagon. This is the number that
    governs whether panning feels instant, and it does not appear in a page
    weight comparison at all.
    """
    return len(re.findall(r"L\.(polygon|circle|polyline)", html)) + len(
        re.findall(r"<path\b", html)
    )


def measure(n_cells: int, renderer: str) -> dict[str, float]:
    frame = hex_frame(n_cells)
    layer = plat.HexLayer(name="Hazard", frame=frame)
    m = plat.Map(title="Benchmark", renderer=renderer).add(layer)
    t0 = time.perf_counter()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        html = m.to_html()
    elapsed = time.perf_counter() - t0
    return {
        "cells": len(frame),
        "seconds": elapsed,
        "bytes": len(html.encode("utf-8")),
        "dom_nodes": count_dom_nodes(html),
    }


def collect() -> dict[str, list[dict[str, float]]]:
    out: dict[str, list[dict[str, float]]] = {"deck": [], "folium": []}
    for n in SIZES:
        out["deck"].append(measure(n, "deck"))
        if n <= FOLIUM_CAP:
            out["folium"].append(measure(n, "folium"))
    return out


# ---------------------------------------------------------------------------
# 1. Page weight and DOM nodes - deterministic, and the numbers that matter
# ---------------------------------------------------------------------------
def fig_scaling(mode):
    """Why the ceiling is where it is.

    Page weight is the cost of *loading* the map. DOM nodes are the cost of
    *using* it: panning a Leaflet map makes the browser re-lay-out every node
    it holds, while panning a canvas redraws one surface. The second number
    never appears in a page-size comparison and is the one that decides
    whether a map feels responsive.
    """
    data = collect()
    fig, axes, t = styled(mode, figsize=(7.6, 4.3), ncols=2)
    left, right = axes

    for key, shade, label in (
        ("folium", t["s2"], "folium (Leaflet)"),
        ("deck", t["s1"], "deck (WebGL)"),
    ):
        rows = data[key]
        cells = [r["cells"] for r in rows]
        left.loglog(
            cells,
            [r["bytes"] / 1e6 for r in rows],
            color=shade,
            linewidth=2.0,
            marker="o",
            markersize=4,
            label=label,
        )
        right.loglog(
            cells,
            [max(r["dom_nodes"], 0.5) for r in rows],
            color=shade,
            linewidth=2.0,
            marker="o",
            markersize=4,
            label=label,
        )

    big = data["deck"][-1]
    small = data["folium"][-1]
    ratio = (small["bytes"] / small["cells"]) / (big["bytes"] / big["cells"])
    left.set_xlabel("hexagons on the map")
    left.set_ylabel("page size (MB)")
    title(left, f"Page weight: {ratio:.0f}x per cell", t)
    legend(left, t, loc="upper left")

    right.set_xlabel("hexagons on the map")
    right.set_ylabel("vector elements the browser lays out")
    right.set_ylim(0.3, 2e5)
    # deck emits no vector elements at all. A log axis cannot plot zero, so the
    # series sits on a floor - relabel that tick as the zero it represents
    # rather than leaving a reader to infer half a DOM node.
    right.set_yticks([0.5, 1e1, 1e2, 1e3, 1e4, 1e5])
    right.set_yticklabels(["0", "10", "100", "1k", "10k", "100k"])
    right.annotate(
        "one canvas, zero nodes",
        xy=(SIZES[len(SIZES) // 2], 0.5),
        xytext=(0, 10),
        textcoords="offset points",
        ha="center",
        color=t["s1"],
        fontsize=9,
        fontweight="bold",
    )
    title(right, "DOM nodes: linear against constant", t)
    save(fig, "renderer-scaling", mode)


# ---------------------------------------------------------------------------
# 2. Generation time - measured, and therefore not byte-reproducible
# ---------------------------------------------------------------------------
def fig_timing(mode):
    data = collect()
    fig, ax, t = styled(mode, figsize=(7.2, 4.0))
    for key, shade, label in (
        ("folium", t["s2"], "folium (Leaflet)"),
        ("deck", t["s1"], "deck (WebGL)"),
    ):
        rows = data[key]
        ax.loglog(
            [r["cells"] for r in rows],
            [r["seconds"] for r in rows],
            color=shade,
            linewidth=2.0,
            marker="o",
            markersize=4,
            label=label,
        )
    deck_last = data["deck"][-1]
    folium_last = data["folium"][-1]
    speedup = (folium_last["seconds"] / folium_last["cells"]) / (
        deck_last["seconds"] / deck_last["cells"]
    )
    ax.set_xlabel("hexagons on the map")
    ax.set_ylabel("time to generate the page (s)")
    title(
        ax,
        f"The Leaflet path computes every hexagon ring in Python: {speedup:.0f}x per cell",
        t,
    )
    legend(ax, t, loc="upper left")
    save(fig, "renderer-timing", mode)


# ---------------------------------------------------------------------------
# 3. The palettes, as they are actually rendered
# ---------------------------------------------------------------------------
def fig_palette(mode):
    """Each scale drawn on the surface it was designed against.

    The light and dark variants are chosen separately rather than derived from
    one another, because darkening a light palette produces mud - the hues
    drift toward each other and the lightest steps stop separating from the
    background.
    """
    t = THEME[mode]
    fig, axes = plt.subplots(4, 1, figsize=(7.6, 4.6), facecolor=t["surface"])
    for ax in axes:
        ax.set_facecolor(t["surface"])
        ax.set_xticks([])
        ax.set_yticks([])
        for side in ax.spines.values():
            side.set_visible(False)

    rows = (
        ("categorical - identity, never cycled", CATEGORICAL[mode]),
        ("sequential - magnitude", SEQUENTIAL[mode]),
        ("diverging - polarity, neutral centre", DIVERGING[mode]),
        ("status - reserved for state, never a series", tuple(STATUS.values())),
    )
    for ax, (label, colors) in zip(axes, rows, strict=True):
        n = len(colors)
        for i, color in enumerate(colors):
            ax.add_patch(plt.Rectangle((i / n, 0.0), 1 / n, 1.0, color=color, linewidth=0))
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_title(label, color=t["ink2"], fontsize=9.5, loc="left", pad=5)

    fig.suptitle(
        f"plat palettes, {mode} surface",
        color=t["ink"],
        fontsize=11,
        x=0.012,
        ha="left",
        y=0.985,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(OUT / f"palette-{mode}.svg", format="svg", metadata={"Date": None})
    plt.close(fig)


# ---------------------------------------------------------------------------
# 4. Does the categorical palette survive color vision deficiency?
# ---------------------------------------------------------------------------
# Viénot, Brettel & Mollon (1999) linear approximation, in linear RGB. Crude
# next to a full Brettel simulation and more than adequate for the question
# being asked, which is whether any two series collapse onto each other.
_LMS = np.array(
    [
        [0.31399022, 0.63951294, 0.04649755],
        [0.15537241, 0.75789446, 0.08670142],
        [0.01775239, 0.10944209, 0.87256922],
    ]
)
_LMS_INV = np.linalg.inv(_LMS)
_SIM = {
    "protanopia": np.array([[0.0, 1.05118294, -0.05116099], [0, 1, 0], [0, 0, 1]]),
    "deuteranopia": np.array([[1, 0, 0], [0.9513092, 0.0, 0.04866992], [0, 0, 1]]),
    "tritanopia": np.array([[1, 0, 0], [0, 1, 0], [-0.86744736, 1.86727089, 0.0]]),
}


def _srgb_to_linear(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def simulate(hex_colors, kind):
    rgb = np.array([hex_to_rgba(h)[:3] for h in hex_colors], dtype=float) / 255.0
    lin = _srgb_to_linear(rgb)
    lms = lin @ _LMS.T
    out = (lms @ _SIM[kind].T) @ _LMS_INV.T
    return _linear_to_srgb(out)


def _distance(colors_rgb):
    """Smallest pairwise separation, in a roughly perceptual space.

    Plain Euclidean distance in sRGB would overstate the separation of dark
    pairs; weighting the channels by their contribution to luminance is the
    cheap correction, and is enough to rank which pair is closest.
    """
    w = np.array([0.30, 0.59, 0.11])
    diff = colors_rgb[:, None, :] - colors_rgb[None, :, :]
    d = np.sqrt((w * diff**2).sum(axis=2))
    np.fill_diagonal(d, np.inf)
    return d


def fig_colorblind(mode):
    t = THEME[mode]
    base = CATEGORICAL[mode]
    n = len(base)
    kinds = ("normal", "deuteranopia", "protanopia", "tritanopia")

    fig, axes = plt.subplots(len(kinds), 1, figsize=(7.6, 4.6), facecolor=t["surface"])
    worst_overall = np.inf
    for ax, kind in zip(axes, kinds, strict=True):
        rgb = (
            np.array([hex_to_rgba(h)[:3] for h in base], dtype=float) / 255.0
            if kind == "normal"
            else simulate(base, kind)
        )
        for i in range(n):
            ax.add_patch(plt.Rectangle((i / n, 0.0), 1 / n, 1.0, color=rgb[i], linewidth=0))
        d = _distance(rgb)
        closest = float(d.min())
        worst_overall = min(worst_overall, closest)
        i, j = np.unravel_index(int(np.argmin(d)), d.shape)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_facecolor(t["surface"])
        for side in ax.spines.values():
            side.set_visible(False)
        ax.set_title(
            f"{kind} - closest pair is series {min(i, j) + 1} and {max(i, j) + 1}, "
            f"separation {closest:.3f}",
            color=t["ink2"],
            fontsize=9.5,
            loc="left",
            pad=5,
        )

    fig.suptitle(
        f"Eight categorical hues under simulated color vision deficiency "
        f"(worst separation {worst_overall:.3f})",
        color=t["ink"],
        fontsize=11,
        x=0.012,
        ha="left",
        y=0.985,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(OUT / f"palette-cvd-{mode}.svg", format="svg", metadata={"Date": None})
    plt.close(fig)


FIGURES = {
    "renderer-scaling": fig_scaling,
    "renderer-timing": fig_timing,
    "palette": fig_palette,
    "palette-cvd": fig_colorblind,
}


def main() -> None:
    for name, fn in FIGURES.items():
        for mode in ("light", "dark"):
            fn(mode)
        print(f"  {name}")
    print(f"{len(FIGURES)} figures written to {OUT}")


if __name__ == "__main__":
    main()
