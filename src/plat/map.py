"""The Map object - what callers actually use."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from plat.data import union_bounds
from plat.layers import Compute, HexLayer, Layer, Legend, RasterLayer
from plat.renderers import render as _render


@dataclass
class Map:
    """A composition of layers, rendered on demand.

    Nothing is drawn until :meth:`to_html` is called, so layers can be added,
    reordered or hidden without recomputing anything.

    Parameters
    ----------
    title, subtitle:
        Shown in the panel. The title is also the page title.
    mode:
        ``"light"`` or ``"dark"``; each has its own designed palette and
        basemap rather than one being an inversion of the other.
    renderer:
        ``"auto"`` prefers the GPU path, ``"deck"`` or ``"folium"`` force one.
    """

    title: str = "Untitled map"
    subtitle: str = ""
    mode: str = "light"
    renderer: str = "auto"
    basemap: str = "auto"
    layers: list[Layer] = field(default_factory=list)
    compute: Compute | None = None
    """A model the reader can run in the browser against this page's data."""
    legends: list[Legend] = field(default_factory=list)
    _rendered_with: str | None = field(default=None, init=False, repr=False)

    def add(self, layer: Layer, *, legend: bool | str = True) -> Map:
        """Add a layer, returning self so calls chain.

        A ``HexLayer`` or ``RasterLayer`` contributes a legend
        automatically, because a shaded map without a scale cannot be read -
        and that is as true of pixels as of cells.
        """
        if any(existing.name == layer.name for existing in self.layers):
            raise ValueError(f"a layer named {layer.name!r} is already on this map")
        self.layers.append(layer)
        if legend and isinstance(layer, (HexLayer, RasterLayer)):
            unit = legend if isinstance(legend, str) else ""
            self.legends.append(Legend.from_scale(layer.name, layer.scale, unit))
        return self

    def bounds(self) -> tuple[float, float, float, float] | None:
        return union_bounds(self.layers)

    def to_html(self) -> str:
        """Render to a complete, self-contained HTML document."""
        if not self.layers:
            raise ValueError("nothing to draw: add at least one layer")
        name, html = _render(
            self.renderer,
            layers=self.layers,
            title=self.title,
            subtitle=self.subtitle,
            mode=self.mode,
            basemap=self.basemap,
            bounds=self.bounds(),
            legends=self.legends,
            compute=self.compute,
        )
        self._rendered_with = name
        return html

    def save(self, path: str | Path) -> Path:
        """Write the map to disk and return the path."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_html(), encoding="utf-8")
        return target

    def summary(self) -> dict[str, Any]:
        """Layer inventory - useful in a notebook and in tests."""
        return {
            "title": self.title,
            "mode": self.mode,
            "renderer": self._rendered_with or self.renderer,
            "features": sum(len(ly.frame) for ly in self.layers if hasattr(ly, "frame")),
            "layers": [ly.summary() for ly in self.layers],
        }

    def _repr_html_(self) -> str:  # pragma: no cover - notebook integration
        html = self.to_html().replace('"', "&quot;")
        return f'<iframe srcdoc="{html}" style="width:100%;height:560px;border:0"></iframe>'


@dataclass
class Panel:
    """A page that is a model and its answer, with no map underneath.

    :class:`Map` exists because some arguments are geographic. Most are
    not: a dispatch trace against a price series, a reliability diagram,
    a reconciliation ladder, the fit of a tail. Those want the same
    model panel, the same figures and the same pop-out windows, and none
    of them wants a basemap or the third of a megabyte it costs.

    The model is handed :attr:`data` verbatim as ``ctx.data``, so the
    page carries its own inputs and the computation runs against exactly
    the numbers the reader is looking at rather than against a copy
    fetched from somewhere else.
    """

    title: str = "Untitled"
    subtitle: str = ""
    mode: str = "light"
    compute: Compute | None = None
    data: Any = None

    def to_html(self) -> str:
        """Render to a complete, self-contained HTML document."""
        from plat.renderers import panel as _panel

        if self.compute is None:
            raise ValueError(
                "Panel needs a compute: the model is the page, and without "
                "one there is nothing to draw"
            )
        return _panel.render(
            title=self.title,
            subtitle=self.subtitle,
            mode=self.mode,
            compute=self.compute,
            data=self.data,
        )

    def save(self, path: str) -> str:
        """Write the document, returning the path written."""
        from pathlib import Path

        Path(path).write_text(self.to_html(), encoding="utf-8")
        return path
