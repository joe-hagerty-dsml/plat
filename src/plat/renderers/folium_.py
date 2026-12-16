"""Fallback renderer: folium / Leaflet.

This exists for three reasons. It is the reference implementation - the GPU
path is checked against it rather than trusted - it works in environments where
WebGL is unavailable, and it keeps existing folium-based pipelines running
while they migrate.

It is also, deliberately, the slow path. Leaflet draws one SVG element per
feature, so the cost is linear in features and paid by the browser's layout
engine. The module caps the feature count by default rather than emitting a
page that will hang a tab.
"""

from __future__ import annotations

import warnings

from plat.layers import HexLayer, Layer, Legend, PathLayer, PointLayer
from plat.palette import INK_MUTED, SURFACE

try:
    import folium

    HAVE_FOLIUM = True
except ImportError:  # pragma: no cover
    HAVE_FOLIUM = False

# Beyond roughly this many SVG nodes, panning a Leaflet map stops being
# interactive. The limit is advisory and can be raised explicitly.
FEATURE_WARN_LIMIT = 10_000

# folium 1.0 emits a warning that CartoDB's raster tiles now require an API
# key, so the fallback defaults to OpenStreetMap, which does not. The dark
# variant has no key-free raster equivalent, so dark mode here styles the
# panels only and keeps a light basemap - the GPU renderer uses CARTO's vector
# GL styles, which remain open and do have a designed dark map.
TILES = {
    "light": "OpenStreetMap",
    "dark": "OpenStreetMap",
    "none": None,
}


def render(
    layers: list[Layer],
    *,
    title: str,
    subtitle: str = "",
    mode: str = "light",
    basemap: str = "auto",
    bounds: tuple[float, float, float, float] | None = None,
    legends: list[Legend] | None = None,
    max_features: int = FEATURE_WARN_LIMIT,
    compute=None,
) -> str:
    """Return a complete HTML document, drawn with Leaflet."""
    if compute is not None:
        # Refused rather than dropped. The fallback exists for machines
        # without a working GPU, and silently returning the same map minus
        # its model would hand that reader a page whose central control is
        # missing with no indication that it ever existed.
        raise ValueError(
            "the folium fallback cannot run a Compute model; it has no layer "
            "to draw the result on. Render with the deck renderer, or drop "
            "Map.compute for the fallback build."
        )
    if not HAVE_FOLIUM:  # pragma: no cover
        raise ImportError("the folium renderer requires folium: pip install 'plat[folium]'")
    if mode not in ("light", "dark"):
        raise ValueError("mode must be 'light' or 'dark'")

    total = sum(len(layer.frame) for layer in layers if hasattr(layer, "frame"))
    if total > max_features:
        warnings.warn(
            f"{total:,} features on the Leaflet fallback: it draws one SVG node each, "
            f"so the page will be slow to pan above roughly {max_features:,}. "
            "The deck renderer handles this count comfortably.",
            RuntimeWarning,
            stacklevel=2,
        )

    tiles = TILES[mode] if basemap == "auto" else TILES.get(basemap, basemap)
    if bounds:
        west, south, east, north = bounds
        center = [(south + north) / 2, (west + east) / 2]
    else:
        center = [39.5, -98.0]

    fmap = folium.Map(location=center, tiles=tiles, zoom_start=8, control_scale=True)

    for layer in layers:
        if not layer.visible:
            continue
        group = folium.FeatureGroup(name=layer.name)
        _draw(layer, group)
        group.add_to(fmap)

    folium.LayerControl(collapsed=False).add_to(fmap)
    if bounds:
        fmap.fit_bounds([[south, west], [north, east]])

    _add_panel(fmap, title, subtitle, legends or [], mode)
    return fmap.get_root().render()


def _draw(layer: Layer, group) -> None:
    if isinstance(layer, HexLayer):
        colors = layer.colors()
        for cell, value, rgba in zip(layer.frame.cells, layer.frame.values, colors, strict=True):
            import h3

            ring = [(lat, lon) for lat, lon in h3.cell_to_boundary(str(cell))]
            folium.Polygon(
                locations=ring,
                color=None,
                weight=0,
                fill=True,
                fill_color=f"#{rgba[0]:02x}{rgba[1]:02x}{rgba[2]:02x}",
                fill_opacity=float(rgba[3]) / 255.0,
                tooltip=f"{layer.name}: {value:,.3f}",
            ).add_to(group)
    elif isinstance(layer, PointLayer):
        radii = layer.radii()
        values = layer.frame.values
        shades = layer.colors()
        for i in range(len(layer.frame)):
            if shades is None:
                shade = layer.color
            else:
                shade = f"#{shades[i][0]:02x}{shades[i][1]:02x}{shades[i][2]:02x}"
            folium.Circle(
                location=(float(layer.frame.lat[i]), float(layer.frame.lon[i])),
                radius=float(radii[i]),
                color=shade,
                weight=1,
                fill=True,
                fill_color=shade,
                fill_opacity=layer.opacity,
                tooltip=(f"{layer.name}: {values[i]:,.3f}" if values is not None else layer.name),
            ).add_to(group)
    elif isinstance(layer, PathLayer):
        for path in layer.frame.paths:
            folium.PolyLine(
                locations=[(float(lat), float(lon)) for lon, lat in path],
                color=layer.color,
                weight=2.5,
                opacity=layer.opacity,
                tooltip=layer.name,
            ).add_to(group)
    else:
        raise TypeError(f"folium renderer cannot draw {type(layer).__name__}")


def _add_panel(fmap, title: str, subtitle: str, legends: list[Legend], mode: str) -> None:
    rows = []
    for legend in legends:
        rows.append(
            f'<div style="font-size:11px;letter-spacing:.04em;text-transform:uppercase;'
            f'color:{INK_MUTED[mode]};margin-top:6px">{legend.title}</div>'
        )
        for value, color in legend.stops:
            rows.append(
                f'<div style="display:flex;gap:7px;align-items:center;margin-top:3px">'
                f'<span style="width:14px;height:14px;border-radius:3px;background:{color}"></span>'
                f'<span style="font-size:12px;color:{INK_MUTED[mode]}">'
                f"{value:,.3g} {legend.unit}</span></div>"
            )
    html = (
        f'<div style="position:fixed;top:12px;left:60px;z-index:9999;background:{SURFACE[mode]};'
        f"padding:10px 13px;border-radius:9px;box-shadow:0 2px 10px rgba(0,0,0,.12);"
        f'font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif">'
        f'<div style="font-size:14px;font-weight:600">{title}</div>'
        + (
            f'<div style="font-size:12px;color:{INK_MUTED[mode]};margin-top:3px">{subtitle}</div>'
            if subtitle
            else ""
        )
        + "".join(rows)
        + "</div>"
    )
    fmap.get_root().html.add_child(folium.Element(html))
