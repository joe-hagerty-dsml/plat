"""Renderer registry and fallback.

The same pattern the rest of the suite uses for array backends: one API, several
implementations, and the slow reference implementation kept available so the
fast one has something to be checked against.

``"auto"`` prefers the GPU renderer and falls back to Leaflet when it cannot be
used, warning rather than failing - a map that renders slowly is better than no
map, and the warning says which happened.
"""

from __future__ import annotations

import warnings
from collections.abc import Callable
from typing import Any

from plat.renderers import deck as _deck
from plat.renderers import folium_ as _folium

RENDERERS: dict[str, Callable[..., str]] = {
    "deck": _deck.render,
    "folium": _folium.render,
}

PREFERENCE = ("deck", "folium")


def available() -> list[str]:
    """Renderers usable in this environment."""
    out = ["deck"]  # emits static HTML; needs nothing installed
    if _folium.HAVE_FOLIUM:
        out.append("folium")
    return out


def resolve(name: str = "auto") -> tuple[str, Callable[..., str]]:
    """Pick a renderer, falling back along ``PREFERENCE`` when asked for auto."""
    if name == "auto":
        for candidate in PREFERENCE:
            if candidate in available():
                return candidate, RENDERERS[candidate]
        raise RuntimeError("no renderer available")  # pragma: no cover
    if name not in RENDERERS:
        raise ValueError(f"unknown renderer {name!r}; expected one of {sorted(RENDERERS)}")
    if name not in available():
        fallback = next((c for c in PREFERENCE if c in available()), None)
        if fallback is None:  # pragma: no cover
            raise RuntimeError(f"renderer {name!r} unavailable and nothing to fall back to")
        warnings.warn(
            f"renderer {name!r} is not installed; falling back to {fallback!r}",
            RuntimeWarning,
            stacklevel=2,
        )
        return fallback, RENDERERS[fallback]
    return name, RENDERERS[name]


def render(name: str = "auto", **kwargs: Any) -> tuple[str, str]:
    """Render with the resolved renderer; returns ``(renderer_name, html)``."""
    chosen, fn = resolve(name)
    return chosen, fn(**kwargs)
