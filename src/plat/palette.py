"""Color, as a computation rather than a taste.

Two ideas carry the whole module. First, a color scale is chosen by the *job*
the data does - identity, magnitude, polarity - not by what looks nice.
Second, every scale ships a light and a dark variant that were each chosen
against their own surface, because darkening a light palette produces mud.

The categorical order below is fixed. Hues are assigned in sequence and never
cycled: a ninth series folds into "other" rather than repeating a hue, because
a repeated hue silently claims two things are the same.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

Mode = str  # "light" | "dark"

CATEGORICAL: dict[Mode, tuple[str, ...]] = {
    "light": (
        "#2a78d6",
        "#eb6834",
        "#1baf7a",
        "#eda100",
        "#e87ba4",
        "#008300",
        "#4a3aa7",
        "#e34948",
    ),
    "dark": (
        "#3987e5",
        "#d95926",
        "#199e70",
        "#c98500",
        "#d55181",
        "#008300",
        "#9085e9",
        "#e66767",
    ),
}

# Single-hue ramp, ordered low to high in each mode. On light the ramp runs
# pale to deep, and the lightest step is allowed to recede into the surface
# because in a sequential encoding that means "near zero".
#
# The dark ramp is not the light ramp reversed. Reversing gets the
# *direction* right - on a dark surface "high" has to be the bright end, or
# the ramp reads inverted against its own background - and that is as far as
# it gets you, because it also inherits the light ramp's uneven spacing and
# its saturation. Two measurements, both reproducible from this file:
#
#   step uniformity   reversed light: L* steps mean 7.35, sd 2.62
#                     below:          L* steps mean 7.08, sd 0.77
#   peak saturation   reversed light: 0.88      below: 0.69
#
# Uneven steps mean equal increments of data are not equal increments of
# color, so a choropleth read against the legend misstates its own middle;
# the sd here is three times tighter. The saturation matters because a
# near-fully-saturated blue is what the eye lands on first, and on a dark
# surface the brightest step is already carrying the top of the scale - it
# does not need the extra chroma, and glares with it.
SEQUENTIAL: dict[Mode, tuple[str, ...]] = {
    "light": (
        "#cde2fb",
        "#9ec5f4",
        "#6da7ec",
        "#3987e5",
        "#2a78d6",
        "#256abf",
        "#1c5cab",
        "#184f95",
        "#104281",
        "#0d366b",
    ),
    "dark": (
        "#27384f",
        "#2d4668",
        "#325681",
        "#36679c",
        "#3878b7",
        "#418ac9",
        "#589dd6",
        "#78b1e1",
        "#9dc6ec",
        "#c4dcf6",
    ),
}

# Two poles that read as opposite, with a neutral - never a hue - in the middle.
DIVERGING: dict[Mode, tuple[str, ...]] = {
    "light": ("#1c5cab", "#3987e5", "#9ec5f4", "#f0efec", "#f0a3a3", "#e34948", "#b12a2a"),
    "dark": ("#3987e5", "#6da7ec", "#9ec5f4", "#383835", "#e66767", "#d03b3b", "#a62020"),
}

# Ramps a reader can switch between, because the right encoding for a field
# is not always knowable in advance - a reader hunting a single hot cell and
# a reader judging overall level want different things from the same data.
# Switching is offered; inventing is not. Each ramp below was measured by the
# same test applied to SEQUENTIAL above, and one candidate was cut by it:
#
#   ramp        L* steps mean/sd    peak chroma
#   sequential        7.35 / 2.62          0.44   (light; the dark variant is 7.08 / 0.77)
#   viridis           8.44 / 0.54          0.67
#   heat              8.64 / 0.95          0.61
#   magma            10.87 / 4.22          0.51   <- not shipped
#
# Magma looks better than it measures. An sd of 4.22 means its steps run from
# nearly flat to nearly four times the average, so equal increments of data
# are visibly unequal increments of color across the ramp, and a reader
# comparing two cells against the legend is misled in the middle of it. It is
# a popular ramp and that is not a reason.
#
# Viridis and heat ship as one variant rather than two. Their uniformity is
# the property being bought, and it is a property of the specific endpoints:
# re-anchoring them against a second surface is what produced the 2.62 the
# blue ramp above had to be rebuilt to fix. The cost is real and is stated
# rather than designed around - on a light surface the top step of each is
# low-contrast against the page, so the blue sequential remains the default
# there and these are the alternatives a reader reaches for deliberately.
RAMPS: dict[str, dict[Mode, tuple[str, ...]]] = {}

VIRIDIS: tuple[str, ...] = (
    "#440154",
    "#482878",
    "#3e4989",
    "#31688e",
    "#26828e",
    "#1f9e89",
    "#35b779",
    "#6ece58",
    "#b5de2b",
    "#fde725",
)

# Warm single-direction ramp for fields where high means alarm. Ordered so
# that "nothing happening" is the pale end, same convention as SEQUENTIAL.
HEAT: tuple[str, ...] = (
    "#fff5e6",
    "#fee0b6",
    "#fdc086",
    "#fd9e55",
    "#f87a33",
    "#e85a1f",
    "#cc3f12",
    "#a82d0d",
    "#811f0a",
    "#5c1406",
)

SURFACE: dict[Mode, str] = {"light": "#fcfcfb", "dark": "#1a1a19"}
INK: dict[Mode, str] = {"light": "#0b0b0b", "dark": "#ffffff"}
INK_MUTED: dict[Mode, str] = {"light": "#52514e", "dark": "#c3c2b7"}

# Reserved for state. Never reused as a series color, always paired with a
# label so meaning never rests on color alone.
STATUS: dict[str, str] = {
    "good": "#0ca30c",
    "warning": "#fab219",
    "serious": "#ec835a",
    "critical": "#d03b3b",
}


def hex_to_rgba(value: str, alpha: int = 255) -> tuple[int, int, int, int]:
    """``"#2a78d6"`` to ``(42, 120, 214, alpha)``."""
    v = value.lstrip("#")
    if len(v) not in (6, 8):
        raise ValueError(f"expected #rrggbb or #rrggbbaa, got {value!r}")
    rgb = tuple(int(v[i : i + 2], 16) for i in (0, 2, 4))
    a = int(v[6:8], 16) if len(v) == 8 else alpha
    return (*rgb, a)  # type: ignore[return-value]


@dataclass(frozen=True)
class ColorScale:
    """A named ramp plus the mapping from value to RGBA.

    Parameters
    ----------
    stops:
        Hex colors, ordered low to high.
    domain:
        ``(low, high)`` in data units. Values outside are clamped rather than
        wrapped - a value above the domain is still the top of the scale, not
        the bottom of it.
    """

    stops: tuple[str, ...]
    domain: tuple[float, float]

    def __post_init__(self) -> None:
        if len(self.stops) < 2:
            raise ValueError("a scale needs at least two stops")
        lo, hi = self.domain
        if not np.isfinite([lo, hi]).all() or hi <= lo:
            raise ValueError(f"domain must be finite and increasing, got {self.domain}")

    def to_rgba(self, values: np.ndarray, alpha: int = 200) -> np.ndarray:
        """Map values to an ``(n, 4)`` uint8 array, interpolating between stops."""
        v = np.asarray(values, dtype=float)
        lo, hi = self.domain
        t = np.clip((v - lo) / (hi - lo), 0.0, 1.0)

        rgb = np.array([hex_to_rgba(s)[:3] for s in self.stops], dtype=float)
        pos = t * (len(self.stops) - 1)
        idx = np.clip(pos.astype(int), 0, len(self.stops) - 2)
        frac = (pos - idx)[:, None]
        mixed = rgb[idx] * (1 - frac) + rgb[idx + 1] * frac

        out = np.empty((v.size, 4), dtype=np.uint8)
        out[:, :3] = np.clip(np.round(mixed), 0, 255).astype(np.uint8)
        out[:, 3] = np.uint8(np.clip(alpha, 0, 255))
        return out

    def legend_stops(self, n: int = 5) -> list[tuple[float, str]]:
        """Evenly spaced ``(value, hex)`` pairs for a legend."""
        lo, hi = self.domain
        values = np.linspace(lo, hi, n)
        rgba = self.to_rgba(values, alpha=255)
        return [
            (float(v), f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}")
            for v, c in zip(values, rgba, strict=True)
        ]


def sequential(domain: tuple[float, float], mode: Mode = "light") -> ColorScale:
    """Magnitude: one hue, light to dark."""
    return ColorScale(SEQUENTIAL[_check_mode(mode)], domain)


def diverging(domain: tuple[float, float], mode: Mode = "light") -> ColorScale:
    """Polarity: two poles around a neutral midpoint.

    The domain should be symmetric about the meaningful center, otherwise the
    neutral stop lands somewhere that means nothing.
    """
    return ColorScale(DIVERGING[_check_mode(mode)], domain)


def categorical(index: int, mode: Mode = "light") -> str:
    """Identity: the fixed hue order, never cycled."""
    hues = CATEGORICAL[_check_mode(mode)]
    if not 0 <= index < len(hues):
        raise IndexError(
            f"categorical slot {index} out of range; {len(hues)} hues are defined and "
            "they are deliberately not cycled - fold extra series into 'other'"
        )
    return hues[index]


def _check_mode(mode: Mode) -> Mode:
    if mode not in SURFACE:
        raise ValueError(f"mode must be 'light' or 'dark', got {mode!r}")
    return mode


def ramps(mode: Mode = "light") -> dict[str, tuple[str, ...]]:
    """Every named ramp available to a renderer, resolved for one surface.

    The order is the order a chooser should offer them in: the default
    first. ``sequential`` and ``diverging`` carry per-surface variants;
    ``viridis`` and ``heat`` are deliberately single-variant - see the note
    above :data:`VIRIDIS` for why re-anchoring them would cost the property
    they are chosen for.
    """
    m = _check_mode(mode)
    return {
        "sequential": SEQUENTIAL[m],
        "viridis": VIRIDIS,
        "heat": HEAT,
        "diverging": DIVERGING[m],
    }
