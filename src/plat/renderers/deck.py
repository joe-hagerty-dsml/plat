"""GPU renderer: deck.gl over MapLibre, emitted as a self-contained page.

The output is one HTML file with the data embedded as base64 typed arrays and
no server component, so it can be committed, opened from disk, or published to
GitHub Pages unchanged.

Two choices here are worth stating because they are what make it fast. First,
H3 identifiers are passed through and resolved to geometry on the GPU, so the
payload carries no coordinates. Second, colors travel as a uint8 buffer rather
than as per-feature JSON properties, so there is no per-feature object graph
for the browser to allocate and garbage-collect.

MapLibre and the CARTO basemaps are used because both are open and need no API
key; nothing here depends on a commercial tile service.
"""

from __future__ import annotations

import json
from typing import Any

from plat.data import QUANTIZE_LEVELS
from plat.layers import (
    Compute,
    CubeLayer,
    HexLayer,
    Layer,
    Legend,
    PathLayer,
    PointLayer,
    RasterLayer,
)
from plat.palette import CATEGORICAL, INK, INK_MUTED, SURFACE, hex_to_rgba, ramps

# Offered in this order; the first is the default. Resolved per surface at
# render time, so a page's ramps are the library's ramps rather than a copy.
_RAMP_NAMES = ("sequential", "viridis", "heat", "diverging")

# Assumed width of the window a static page will open in. See _view_state.
VIEWPORT_PX = 1100.0

DECK_VERSION = "9.0.33"
MAPLIBRE_VERSION = "4.7.1"
# deck.gl's standalone bundle does not contain h3-js. It externalizes it and
# looks for a global, so H3HexagonLayer initializes against an empty module
# and fails with "getResolution is not a function" - on the console, where
# nothing was reading. The layer then draws nothing at all while reporting
# itself visible with the right feature count, which is why this survived
# every payload test the suite has: the bytes were always correct and the
# canvas was always empty. Loading h3-js is the whole fix.
H3_VERSION = "4.1.0"

BASEMAPS = {
    # CARTO's open styles: no token, and both modes are designed rather than
    # inverted, so labels stay legible on each surface.
    "light": "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
    "dark": "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
    "none": None,
}

# Offered in the viewer's basemap chooser. "voyager" carries roads and
# place names a muted style drops, which is what a reader doing anything
# operational asks for first; "none" removes the reference entirely, which
# is the honest way to look at a field whose own structure is the subject
# and whose colors would otherwise be judged against a shaded relief.
VIEWER_BASEMAPS = {
    "muted": {
        "light": BASEMAPS["light"],
        "dark": BASEMAPS["dark"],
    },
    "detailed": {
        "light": "https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json",
        "dark": "https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json",
    },
    # Not None. Handing deck.gl a null style after the map exists does not
    # tear the basemap down - it keeps the one it has - so "none" silently
    # did nothing on switch while working at construction. A real empty
    # style with one background layer removes the reference and paints the
    # page's own surface, which also makes the choice look deliberate
    # rather than broken.
    "none": {
        "light": {
            "version": 8,
            "sources": {},
            "layers": [
                {
                    "id": "background",
                    "type": "background",
                    "paint": {"background-color": SURFACE["light"]},
                }
            ],
        },
        "dark": {
            "version": 8,
            "sources": {},
            "layers": [
                {
                    "id": "background",
                    "type": "background",
                    "paint": {"background-color": SURFACE["dark"]},
                }
            ],
        },
    },
}

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<script src="https://unpkg.com/h3-js@__H3__/dist/h3-js.umd.js"></script>
<script src="https://unpkg.com/deck.gl@__DECK__/dist.min.js"></script>
<script src="https://unpkg.com/maplibre-gl@__MAPLIBRE__/dist/maplibre-gl.js"></script>
<link href="https://unpkg.com/maplibre-gl@__MAPLIBRE__/dist/maplibre-gl.css" rel="stylesheet">
<style>
  :root { color-scheme: light dark; }
  html, body { margin: 0; height: 100%; background: __SURFACE__; }
  #map { position: absolute; inset: 0; }
  .plat-panel {
    position: absolute; z-index: 2; background: __SURFACE__;
    color: __INK__; border: 1px solid __GRID__; border-radius: 10px;
    padding: 12px 14px; font: 13px/1.45 -apple-system, BlinkMacSystemFont,
    "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    box-shadow: 0 2px 10px rgba(0,0,0,.08);
  }
  #title { top: 14px; left: 14px; max-width: 23rem; }
  #title h1 { margin: 0; font-size: 15px; letter-spacing: -.01em; }
  #title p { margin: 5px 0 0; font-size: 12px; color: __MUTED__; }
  /* Readout and legend share a left-hand column rather than competing with
     the controls for the right edge. Putting the readout on the right meant
     that pinning a feature clipped the panel above it and took the ramp
     chooser off screen entirely. */
  #left-stack { position: absolute; left: 14px; bottom: 18px; z-index: 2;
                display: flex; flex-direction: column; gap: 10px;
                max-height: calc(100% - 128px); }
  /* Panels keep their natural height and the column scrolls instead.
     Letting flex shrink them meant that opening a dossier clipped it
     against the key below - the panel reported a number and then cut off
     the evidence for it. */
  #left-stack { overflow-y: auto; }
  #left-stack .plat-panel { position: relative; inset: auto; flex: 0 0 auto; }
  /* A pinned feature is the thing being read, so the key yields to it
     rather than the other way round. */
  body.pinned #equipment .rows { max-height: 9rem; }
  /* The equipment key. A legend that only names things is a lookup table;
     this one is the control for finding them, so every row has to look
     pressable and has to show what pressing it did. */
  /* The model panel sits under the controls, on the side the reader is
     already changing things from. */
  /* Capped and scrollable. Seven sliders, a summary and a selection add
     up to more than a laptop viewport, and the selection is appended at
     the bottom - so without this, clicking a region renders its answer
     off the bottom of the screen and looks like nothing happened. */
  #compute { width: 270px; display: none; }
  body.has-compute #compute { display: block; }

  #compute h2 { margin: 0 0 8px; font-size: 11px; letter-spacing: .06em;
                text-transform: uppercase; color: __MUTED__; }
  #compute #compute-params-head { margin: 2px 0 6px; font-size: 10.5px;
                 letter-spacing: .05em; text-transform: uppercase;
                 color: __MUTED__; cursor: pointer; user-select: none; }
  #compute #compute-params-head::before { content: '▾'; font-size: 9px;
                 margin-right: 5px; display: inline-block; }
  #compute #compute-params-head[aria-expanded="false"]::before {
                 transform: rotate(-90deg); }
  #compute .prow { display: grid; grid-template-columns: 1fr auto;
                   gap: 2px 8px; margin-bottom: 7px; font-size: 12px; }
  #compute .prow label { color: __MUTED__; }
  #compute .prow output { font-variant-numeric: tabular-nums; font-size: 11px; }
  #compute .prow input { grid-column: 1 / -1; width: 100%; accent-color: __ACCENT__; }
  #compute .prow .choice { grid-column: 1 / -1; display: flex; margin: 2px 0 1px; }
  #compute .prow .choice button { flex: 1; padding: 4px 6px; font-size: 11px;
                                  border: 1px solid __GRID__; background: none;
                                  color: __MUTED__; border-radius: 0; }
  #compute .prow .choice button:first-child { border-radius: 7px 0 0 7px; }
  #compute .prow .choice button:last-child { border-radius: 0 7px 7px 0; }
  #compute .prow .choice button[aria-pressed="true"] { background: __ACCENT__;
                                  color: #fff; border-color: __ACCENT__; }
  /* A set of independent toggles wraps rather than sharing one row: with
     four or more of them a single row squeezes every label to nothing. */
  #compute .prow .multi { grid-column: 1 / -1; display: flex; flex-wrap: wrap;
                          gap: 3px; margin: 2px 0 1px; }
  #compute .prow .multi button { padding: 3px 7px; font-size: 10.5px;
                          border: 1px solid __GRID__; border-radius: 999px;
                          background: none; color: __MUTED__; cursor: pointer; }
  #compute .prow .multi button[aria-pressed="true"] { background: __ACCENT__;
                          color: #fff; border-color: __ACCENT__; }
  #compute .prow .ph { grid-column: 1 / -1; font-size: 10.5px; color: __MUTED__; }
  #compute button { padding: 6px 13px; border: 1px solid __ACCENT__; border-radius: 8px;
                    background: __ACCENT__; color: #fff; font: inherit; font-size: 12px;
                    cursor: pointer; }
  #compute button[disabled] { opacity: .55; cursor: progress; }
  #compute #compute-state { margin-left: 9px; font-size: 11px; color: __MUTED__;
                            font-variant-numeric: tabular-nums; }
  #compute-out { margin-top: 9px; font-size: 12px; }
  #compute-out .srow { display: flex; justify-content: space-between; gap: 10px;
                       padding: 2px 0; border-top: 1px solid __GRID__;
                       font-variant-numeric: tabular-nums; }
  #compute-out .srow span:first-child { color: __MUTED__; }
  #compute-out .bandkey { display: flex; align-items: center; gap: 6px;
                          margin-top: 7px; font-size: 11px; color: __MUTED__; }
  #compute-out .bandkey i { width: 14px; height: 10px; border-radius: 2px;
                            display: inline-block; }
  #compute-report h3 { margin: 10px 0 3px; font-size: 10.5px; letter-spacing: .05em;
                       text-transform: uppercase; color: __MUTED__; }
  #compute-report .srow { display: flex; justify-content: space-between; gap: 10px;
                          padding: 2px 0; font-size: 12px;
                          font-variant-numeric: tabular-nums; }
  #compute-report .srow span:first-child { color: __MUTED__; }
  #compute-report .gnote { margin: 1px 0 4px; font-size: 10.5px; color: __MUTED__; }
  #compute-report .gnote.lead { margin: 0 0 5px; }
  #compute-report .gfig { margin: 4px 0 8px; color: __MUTED__; }
  .plat-fig { margin: 5px 0 9px; }
  .plat-fig canvas { display: block; width: 100%; touch-action: none; }
  .fig-head { display: flex; align-items: center; gap: 6px; font-size: 10.5px;
              color: __MUTED__; margin-bottom: 2px; }
  .fig-head span { flex: 1; }
  .fig-pop { border: 1px solid __GRID__; background: none; color: __MUTED__;
             border-radius: 5px; font-size: 11px; line-height: 1;
             padding: 2px 5px; cursor: pointer; }
  .fig-pop:hover { border-color: __ACCENT__; color: __ACCENT__; }
  .fig-foot { margin: 1px 0 0; font-size: 10px; color: __MUTED__; }
  /* Undocked: a real window, over the map, that the reader sizes. */
  .fig-window { position: fixed; left: 20vw; top: 16vh; z-index: 9;
                width: 520px; height: 420px; resize: both; overflow: hidden;
                display: flex; flex-direction: column; padding: 8px 10px 10px; }
  .fig-window .plat-fig { flex: 1; display: flex; flex-direction: column;
                          margin: 0; min-height: 0; }
  .fig-window .plat-fig canvas { flex: 1; min-height: 0; }
  .fig-bar { display: flex; align-items: center; gap: 8px; cursor: move;
             font-size: 10px; color: __MUTED__; margin-bottom: 4px;
             user-select: none; }
  .fig-bar span { flex: 1; }
  .fig-close { border: 0; background: none; color: __MUTED__; cursor: pointer;
               font-size: 15px; line-height: 1; padding: 0 2px; }
  .fig-close:hover { color: __ACCENT__; }
  #compute-select { display: none; margin-top: 10px; padding-top: 9px;
                    border-top: 2px solid __ACCENT__; }
  #compute-select.on { display: block; }
  #compute-select h2 { margin: 0 0 2px; font-size: 13px; text-transform: none;
                       letter-spacing: 0; color: __INK__; }
  #compute-select .sub { margin: 0 0 7px; font-size: 11px; color: __MUTED__; }
  #compute-select h3 { margin: 9px 0 3px; font-size: 10.5px; letter-spacing: .05em;
                       text-transform: uppercase; color: __MUTED__; }
  #compute-select .srow { display: flex; justify-content: space-between; gap: 10px;
                          padding: 2px 0; font-size: 12px;
                          font-variant-numeric: tabular-nums; }
  #compute-select .srow span:first-child { color: __MUTED__; }
  #compute-select .gnote { margin: 1px 0 4px; font-size: 10.5px; color: __MUTED__; }
  #mathbox { max-width: 23rem; }
  #mathbox h3 { margin: 8px 0 3px; font-size: 10.5px; letter-spacing: .05em;
                text-transform: uppercase; color: __MUTED__; }
  #mathbox .expr { font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
                   font-size: 11.5px; line-height: 1.5; background: __GRID__;
                   padding: 6px 8px; border-radius: 6px; margin: 2px 0 5px;
                   overflow-x: auto; white-space: pre; }
  #mathbox p { margin: 3px 0; font-size: 11.5px; }
  #mathbox .srow { display: flex; justify-content: space-between; gap: 8px;
                   font-size: 11.5px; padding: 1px 0;
                   font-variant-numeric: tabular-nums; }
  #mathbox .srow span:first-child { color: __MUTED__; }
  #mathbox .flip { color: __ACCENT__; }
  #equipment { max-width: 19rem; }
  #equipment h2 { margin: 0 0 7px; font-size: 11px; letter-spacing: .06em;
                  text-transform: uppercase; color: __MUTED__; }
  /* Tall enough to hold the whole catalog: a key that silently scrolls
     half its classes out of view is not a key, it is a guess about which
     half the reader wanted. The cap only bites on a short window. */
  #equipment .rows { display: flex; flex-direction: column; gap: 2px;
                     max-height: 26rem; overflow-y: auto; }
  #equipment button { display: flex; align-items: center; gap: 8px; width: 100%;
                      padding: 3px 6px; border: 1px solid transparent;
                      border-radius: 7px; background: none; color: inherit;
                      font: inherit; font-size: 12px; text-align: left;
                      cursor: pointer; }
  #equipment button:hover { border-color: __GRID__; }
  #equipment button[aria-pressed="true"] { border-color: __ACCENT__;
                      background: color-mix(in srgb, __ACCENT__ 12%, transparent); }
  #equipment svg { flex: 0 0 auto; width: 20px; height: 20px; }
  #equipment .n { margin-left: auto; color: __MUTED__;
                  font-variant-numeric: tabular-nums; font-size: 11px; }
  #equipment .foot { margin: 7px 0 0; font-size: 11px; color: __MUTED__; }
  #equipment .foot button { display: inline; width: auto; padding: 0;
                            border: 0; text-decoration: underline; }
  /* Scale and position: the two things a GIS is expected to answer without
     being asked, and the two a pretty map most often omits. */
  #statusbar { position: absolute; bottom: 18px; left: 50%; transform: translateX(-50%);
               z-index: 2; display: flex; align-items: center; gap: 14px;
               padding: 6px 12px; font-size: 11px; color: __MUTED__;
               font-variant-numeric: tabular-nums; white-space: nowrap; }
  #scalebar { display: flex; align-items: center; gap: 6px; }
  #scalebar i { display: block; height: 7px; border: 1px solid __MUTED__;
                border-top: 0; min-width: 24px; }
  #coords { min-width: 11.5em; }
  #legend .row { display: flex; align-items: center; gap: 8px; margin-top: 5px; }
  #legend .sw { width: 15px; height: 15px; border-radius: 3px; }
  #legend .lbl { font-variant-numeric: tabular-nums; color: __MUTED__; }
  #legend h2, #controls h2 { margin: 0 0 6px; font-size: 11px; letter-spacing: .05em;
               text-transform: uppercase; color: __MUTED__; font-weight: 600; }

  /* The right-hand column. With only the cube controls in it this is
     exactly where they always sat; with a model panel too, the two stack
     and the column scrolls. Overlaying them instead - which is what a
     second absolutely-positioned panel does - buried the model chooser
     completely, so a page with a model on it could not be leafed
     through. */
  /* Every panel folds. A map that needs seven controls, an equipment key
     and a model panel does not have room for all of them open at once,
     and a reader who cannot put one away is reading the map through a
     letterbox. */
  .plat-panel > h2.fold { cursor: pointer; user-select: none; display: flex;
                          align-items: center; gap: 6px; }
  .plat-panel > h2.fold::before { content: '▾'; font-size: 9px; width: 8px;
                                  transition: transform .12s; }
  .plat-panel.collapsed > h2.fold::before { transform: rotate(-90deg); }
  .plat-panel.collapsed > *:not(h2) { display: none; }
  .plat-panel > h2.fold .count { margin-left: auto; font-weight: normal;
                                 font-size: 10px; opacity: .8; }
  #right-stack { position: absolute; top: 14px; right: 14px; z-index: 2;
                 display: flex; flex-direction: column; gap: 10px;
                 max-height: calc(100% - 28px); overflow-y: auto; }
  #right-stack .plat-panel { position: relative; inset: auto; flex: 0 0 auto;
                             max-height: none; }
  #controls { width: 270px; }
  #controls .grp { margin: 0 0 11px; }
  #controls .grp:last-child { margin-bottom: 0; }
  #controls label { display: block; font-size: 11px; letter-spacing: .05em;
                    text-transform: uppercase; color: __MUTED__; font-weight: 600;
                    margin: 0 0 4px; }
  #controls select, #controls input[type=range] { width: 100%; }
  #controls select { font: inherit; font-size: 12px; background: __SURFACE__;
                     color: __INK__; border: 1px solid __GRID__; border-radius: 5px;
                     padding: 4px 6px; }
  #controls input[type=range] { accent-color: __ACCENT__; margin: 2px 0 0; }
  .seg { display: flex; gap: 0; border: 1px solid __GRID__; border-radius: 6px;
         overflow: hidden; }
  .seg button { flex: 1 1 0; font: inherit; font-size: 11px; cursor: pointer;
                background: transparent; color: __MUTED__; border: 0;
                border-right: 1px solid __GRID__; padding: 5px 0; }
  .seg button:last-child { border-right: 0; }
  .seg button[aria-pressed="true"] { background: __ACCENT__; color: #fff; }
  .seg button:hover:not([aria-pressed="true"]) { color: __INK__; }
  .transport { display: flex; align-items: center; gap: 8px; }
  .transport button { font: inherit; font-size: 13px; cursor: pointer; width: 34px;
                      height: 28px; background: transparent; color: __INK__;
                      border: 1px solid __GRID__; border-radius: 6px; }
  .transport button:hover { border-color: __ACCENT__; }
  .transport .step { flex: 1; font-variant-numeric: tabular-nums; color: __MUTED__;
                     font-size: 12px; text-align: right; }
  #controls .hint { margin: 5px 0 0; font-size: 11px; color: __MUTED__; line-height: 1.35; }
  #controls .what { margin: 4px 0 0; font-size: 11.5px; color: __INK__; line-height: 1.4;
                    opacity: .78; }
  /* Which steps are worth looking at, before looking at any of them. */
  #timeline { position: relative; height: 26px; margin: 2px 0 1px;
              border-bottom: 1px solid __GRID__; cursor: pointer; }
  #timeline .bar { position: absolute; bottom: 0; background: __ACCENT__;
                   border-radius: 1px 1px 0 0; transform: scaleX(.72);
                   transform-origin: center bottom; }
  #timeline .bar.now { background: __INK__; transform: scaleX(1); }
  #timeline .bar:hover { transform: scaleX(1); }
  /* What has accumulated by the step on screen - the quantity the stack is
     a picture of, which the stack itself cannot be read for. */
  #cumulative { position: relative; height: 34px; margin: 9px 0 2px; }
  #cumulative svg { display: block; width: 100%; height: 34px; }
  #controls .seg { margin-top: 7px; }

  #readout { width: 272px; display: none; flex: 0 1 auto; overflow-y: auto; }
  #readout.on { display: block; }
  #readout h2 { margin: 0 0 2px; font-size: 13px; }
  #readout .sub { font-size: 11px; color: __MUTED__; margin: 0 0 8px; }
  #readout .now { font-variant-numeric: tabular-nums; font-size: 19px; margin: 0 0 1px; }
  #readout .stats { font-size: 11px; color: __MUTED__; font-variant-numeric: tabular-nums;
                    margin: 0 0 7px; }
  #readout svg { display: block; width: 100%; height: 56px; }
  #readout .axis { display: flex; justify-content: space-between; margin: 2px 0 0;
                   font-size: 10px; color: __MUTED__; font-variant-numeric: tabular-nums; }
  #readout h3 { margin: 11px 0 5px; font-size: 10.5px; letter-spacing: .05em;
                text-transform: uppercase; color: __MUTED__; font-weight: 600; }
  #readout .cmp { display: flex; align-items: center; gap: 7px; margin: 3px 0;
                  font-size: 11.5px; }
  #readout .cmp .k { flex: 1 1 auto; color: __MUTED__; white-space: nowrap;
                     overflow: hidden; text-overflow: ellipsis; }
  #readout .cmp .v { font-variant-numeric: tabular-nums; min-width: 44px;
                     text-align: right; }
  #readout .cmp .track { flex: 0 0 46px; height: 4px; border-radius: 2px;
                         background: __GRID__; overflow: hidden; }
  #readout .cmp .track i { display: block; height: 100%; background: __ACCENT__; }
  #readout .cmp .delta { font-variant-numeric: tabular-nums; font-size: 10.5px;
                         min-width: 46px; text-align: right; }
  #readout .cmp .delta.over { color: #d03b3b; }
  #readout .cmp .delta.under { color: #0ca30c; }
  #readout .cmp .delta.same { color: __MUTED__; }
  #readout .muted a { color: __ACCENT__; }
  #readout .kit { display: flex; flex-wrap: wrap; gap: 4px; margin: 2px 0 4px; }
  #readout .kit button { display: inline-flex; align-items: center; gap: 5px;
                         padding: 2px 7px 2px 4px; border: 1px solid __GRID__;
                         border-radius: 999px; background: none; color: inherit;
                         font: inherit; font-size: 11px; cursor: pointer; }
  #readout .kit button:hover { border-color: __ACCENT__; }
  #readout .kit button.on { border-color: __ACCENT__;
                            background: color-mix(in srgb, __ACCENT__ 14%, transparent); }
  #readout .kit svg { width: 16px; height: 16px; }
  #readout .muted { margin: 4px 0 0; font-size: 10.5px; color: __MUTED__;
                    line-height: 1.35; }
  #readout .close { position: absolute; top: 8px; right: 10px; cursor: pointer;
                    background: none; border: 0; color: __MUTED__; font-size: 15px;
                    line-height: 1; padding: 2px 4px; }
  #readout .close:hover { color: __INK__; }
  .deck-tooltip {
    font: 12px/1.4 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
    background: __SURFACE__ !important; color: __INK__ !important;
    border: 1px solid __GRID__ !important; border-radius: 8px !important;
    padding: 7px 9px !important;
  }
  @media (max-width: 720px), (max-height: 620px) {
    /* The panel cannot be allowed to become the page. Prose hints are the
       bulk of its height and are the part a small screen can spare; every
       hint carrying a live number keeps its place. */
    #controls { width: auto; left: 14px; right: 14px; top: auto; bottom: 14px;
                max-height: 46vh; }
    #controls .hint { display: none; }
    #controls .hint#thr-val, #controls .hint#coarse-note { display: block; }
    #left-stack { right: 14px; bottom: 14px; max-height: 40vh; }
    #readout { width: auto; }
    #legend { display: none; }
    #title { max-width: none; right: 14px; }
    #title p { display: none; }
    /* Both panels anchor to the bottom edge, so with a feature pinned they
       land on top of each other and the readout - the thing just asked for -
       is the one that ends up behind. The heights are pinned rather than
       measured so the stacking is arithmetic instead of a guess. */
    body.pinned #controls { max-height: 30vh; }
    body.pinned #left-stack { bottom: calc(30vh + 24px); max-height: 38vh; }
  }
</style>
</head>
<body>
<div id="map"></div>
<div class="plat-panel" id="title">
  <h1>__TITLE__</h1>
  __SUBTITLE__
</div>
<div class="plat-panel" id="statusbar"><span id="scalebar"><i></i><b></b></span>
<span id="coords">&nbsp;</span></div>
<div id="left-stack">__READOUT_HTML__
__MATH_HTML__
__EQUIPMENT_HTML__
__LEGEND_HTML__</div>
<div id="right-stack">__CONTROLS_HTML__
__COMPUTE_HTML__</div>
<script>
// The caller's model, in its own tag and ahead of the viewer's. Ahead,
// because the viewer only shows the run button if platCompute is already
// defined - checking for a function that a later tag has not evaluated
// yet leaves the panel hidden on a page that has one. Its own tag,
// because a syntax error in a model should not take the viewer with it.
__COMPUTE_JS__
</script>
<script>
const SPEC = __SPEC__;
const RAMPS = __RAMPS__;

// Base64 -> typed array. The whole point of the wire format: one allocation
// per attribute instead of one object per feature.
// Every dtype the Python side can emit. A missing entry does not degrade,
// it throws on the first unpack and the canvas never appears, so
// test_dtypes_the_python_side_emits_are_all_known pins this to encode().
const DTYPES = {
  uint8: Uint8Array, uint16: Uint16Array, uint32: Uint32Array,
  int16: Int16Array, int32: Int32Array,
  float32: Float32Array, float64: Float64Array,
};
function unpack(payload) {
  const bin = atob(payload.b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new DTYPES[payload.dtype](bytes.buffer);
}

// ---------------------------------------------------------------- color
// A 256-entry lookup built once per ramp. Values arrive quantized to one
// byte, so the ramp can be evaluated by index rather than by interpolating
// per feature per frame - which is what makes recoloring a whole volume
// free enough to put on a dropdown.
const LUT = {};
function lutFor(name) {
  if (LUT[name]) return LUT[name];
  const stops = RAMPS[name].map(h => [
    parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16),
  ]);
  const out = new Uint8Array(256 * 3);
  for (let i = 0; i < 256; i++) {
    const t = i <= 1 ? 0 : (i - 1) / (QUANT - 1);
    const pos = t * (stops.length - 1);
    const k = Math.min(Math.floor(pos), stops.length - 2);
    const f = pos - k;
    for (let c = 0; c < 3; c++) {
      out[i * 3 + c] = Math.round(stops[k][c] * (1 - f) + stops[k + 1][c] * f);
    }
  }
  LUT[name] = out;
  return out;
}
const QUANT = SPEC.quantLevels;

function decode(code, domain) {
  return domain[0] + (code - 1) / (QUANT - 1) * (domain[1] - domain[0]);
}
// Values arrive quantized, so printing more digits than the step carries
// invents precision. A 0-to-1 field in 254 levels resolves 0.004, and
// writing "0.850" against that claims three decimals the number does not
// have - two cells a thousandth apart are the same byte and always print
// the same string anyway. Digits are chosen from the step instead.
function digitsFor(domain) {
  const step = (domain[1] - domain[0]) / (QUANT - 1);
  if (!(step > 0) || !isFinite(step)) return 3;
  return Math.min(6, Math.max(0, Math.ceil(-Math.log10(step))));
}
// A running total is a different kind of number from a reading: it grows
// without bound, nobody compares it to a ramp, and exponential notation on
// a quantity that is literally a count reads as an error. Thousands
// separators, and precision that falls away as the number grows.
function fmtTotal(v) {
  if (!isFinite(v)) return '--';
  const a = Math.abs(v);
  const digits = a >= 1000 ? 0 : a >= 10 ? 1 : 2;
  return v.toLocaleString(undefined, {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  });
}

function fmt(v, domain) {
  if (!isFinite(v)) return '--';
  const a = Math.abs(v);
  if (a >= 1000) return v.toExponential(2);
  const d = domain ? digitsFor(domain) : (a >= 100 ? 1 : a >= 1 ? 2 : 3);
  if (a > 0 && a < Math.pow(10, -d)) return v.toExponential(1);
  return v.toFixed(d);
}

// Set by wire(); the readout needs to switch geometry when it jumps to a
// feature that is not currently on screen.
let setGeometryExternal = () => {};
let hashLock = false;

function nativeLevel(c) {
  return Math.max(0, c.levels.length - 1);
}

// ---------------------------------------------------------------- state
const CUBES = SPEC.layers.filter(s => s.kind === 'cube');
// Geometry and identity live once in SPEC.networks; a model carries its
// values and a reference. Merged by reference rather than copied, so six
// models share one set of routes rather than six.
CUBES.forEach(c => {
  if (c.network && c.network.ref && SPEC.networks[c.network.ref]) {
    Object.assign(c.network, SPEC.networks[c.network.ref]);
  }
});
const STATIC = SPEC.layers.filter(s => s.kind !== 'cube');
const S = {
  model: 0,
  // Levels ship coarsest first and the finest *grid* is the one the model
  // ran at, which is where the view opens. Coarsening answers a question
  // the reader has not asked yet, and a corridor - which is appended after
  // the resolution ladder - answers a different question entirely.
  level: CUBES.length ? nativeLevel(CUBES[0]) : 0,
  // Snap the cells to the line. Not a resolution and not a geometry: the
  // same model at the same granularity, over the cells the conductor
  // passes through instead of over every cell in the country.
  snap: false,
  geometry: 'hex',
  // 'cube' stacks the steps in 3-D; 'flat' is an ordinary map of the step
  // in focus. A volume answers "when did this happen"; a flat map answers
  // "where is it now", and a viewer that only does the first is a worse
  // GIS than one that does both.
  view: 'cube',
  ramp: SPEC.defaultRamp,
  t: 0,
  // How much of the stack is standing at step t.
  //
  //   build  steps 0..t, with t on top. The default, and the one that
  //          answers the question the altitude axis poses: a slice in the
  //          middle of a finished stack is behind every later slice, so
  //          scrubbing to it shows you the ones above it instead. Letting
  //          the volume accrete puts the step in focus at the top where
  //          nothing can occlude it, and makes playback read as the storm
  //          arriving rather than as a highlight moving through a solid.
  //   one    only step t.
  //   all    the finished volume, with t picked out.
  stackMode: 'build',
  playing: false,
  fps: 4,
  threshold: CUBES.length ? CUBES[0].threshold : 0,
  pinned: null,
  badges: new Set(),
};
function cube() { return CUBES[S.model]; }
// Grid cells, or the corridor's, depending on the toggle. Indexed the
// same way so every control downstream is unchanged.
function activeLevels() {
  const c = cube();
  const corr = c.corridorLevels || [];
  return S.snap && corr.length ? corr : c.levels;
}

function rawLevel() {
  const list = activeLevels();
  return list[Math.min(S.level, list.length - 1)];
}

// Cache key for the cell set in view. A corridor and a grid can share a
// resolution while being different sets of cells, so anything cached per
// level has to key on the geometry, not the number on the dropdown.
function levelKey() {
  const r = rawLevel();
  return r.grid || r.resolution;
}

function level() {
  // A level carries its values; its geometry lives once in SPEC.grids and
  // is shared by every model drawn on the same cells.
  const lv = rawLevel();
  return lv.grid ? Object.assign({}, SPEC.grids[lv.grid], lv) : lv;
}
function nTimes() { return cube().times.length; }

// Threshold arrives as a fraction of the domain and has to become a byte to
// compare against the codes. Below this the feature is not drawn at all -
// the control exists because that decision changes what the map claims
// exists, and a reader should be able to move it rather than trust it.
function thresholdCode() {
  return 1 + Math.round(S.threshold * (QUANT - 1));
}

// --------------------------------------------------- occupancy, per level
// Dense codes in, draw records out. Rebuilt when the model, the level or the
// threshold changes - never per animation frame, which is why playback stays
// smooth on a volume the size of a county.
const RECORD_CACHE = {};
function records() {
  const lv = level();
  const raw = rawLevel();
  // Keyed by the geometry digest, not the resolution: a corridor and a grid
  // meet at the same r7 but are different cell sets, and serving one set's
  // records against the other's geometry indexes past the end of it.
  const key = `${cube().id}/${levelKey()}/${thresholdCode()}`;
  if (RECORD_CACHE[key]) return RECORD_CACHE[key];
  const codes = raw.codesArray || (raw.codesArray = unpack(raw.codes));
  const n = lv.nCells, T = cube().times.length, cut = thresholdCode();
  const cellIdx = [], timeIdx = [], code = [];
  const offsets = new Int32Array(T + 1);
  for (let t = 0; t < T; t++) {
    offsets[t] = cellIdx.length;
    const base = t * n;
    for (let c = 0; c < n; c++) {
      const v = codes[base + c];
      if (v >= cut) { cellIdx.push(c); timeIdx.push(t); code.push(v); }
    }
  }
  offsets[T] = cellIdx.length;
  const rec = {
    cell: Uint32Array.from(cellIdx), time: Uint16Array.from(timeIdx),
    code: Uint8Array.from(code), offsets,
  };
  RECORD_CACHE[key] = rec;
  return rec;
}

function netRecords(which) {
  const net = cube().network;
  if (!net) return null;
  const key = `${cube().id}/${which}/${thresholdCode()}`;
  if (RECORD_CACHE[key]) return RECORD_CACHE[key];
  const payload = which === 'point' ? net.pointCodes : net.segmentCodes;
  const arr = payload.array || (payload.array = unpack(payload));
  const n = which === 'point' ? net.nPoints : net.nSegments;
  const T = cube().times.length, cut = thresholdCode();
  const idx = [], time = [], code = [];
  const offsets = new Int32Array(T + 1);
  for (let t = 0; t < T; t++) {
    offsets[t] = idx.length;
    for (let i = 0; i < n; i++) {
      const v = arr[t * n + i];
      if (v >= cut) { idx.push(i); time.push(t); code.push(v); }
    }
  }
  offsets[T] = idx.length;
  const rec = {
    cell: Uint32Array.from(idx), time: Uint16Array.from(time),
    code: Uint8Array.from(code), offsets,
  };
  RECORD_CACHE[key] = rec;
  return rec;
}

// ---------------------------------------------------------------- layers
function altitude(t) {
  // Flat means flat: an altitude in a 2-D view is a number the reader
  // cannot see and the camera has to fight.
  if (S.view === 'flat') return 0;
  return cube().baseAltitude + t * cube().sliceHeight;
}

function colorOf(code, faded) {
  const l = lutFor(S.ramp);
  const a = Math.round(cube().alpha * (faded ? SPEC.fade : 1));
  return [l[code * 3], l[code * 3 + 1], l[code * 3 + 2], a];
}

function hexLayers(rec, range, faded, idSuffix) {
  const lv = level();
  const grid = SPEC.grids[rawLevel().grid];
  const rings = grid.ringsArray || (grid.ringsArray = unpack(grid.rings));
  const stride = grid.ringLength * 2;
  const [from, to] = range;
  if (to <= from) return [];
  return [new deck.SolidPolygonLayer({
    id: `${cube().id}-hex-${idSuffix}`,
    data: {length: to - from},
    getPolygon: (_, {index}) => {
      const i = from + index;
      const base = rec.cell[i] * stride;
      const z = altitude(rec.time[i]);
      const ring = [];
      for (let v = 0; v < lv.ringLength; v++) {
        ring.push([rings[base + v * 2], rings[base + v * 2 + 1], z]);
      }
      return ring;
    },
    getFillColor: (_, {index}) => colorOf(rec.code[from + index], faded),
    filled: true, extruded: false, wireframe: false, _full3d: true,
    // The dimmed stack picks too. A reader watching the animation sees a
    // hot cell and clicks it; requiring them to hit the one bright slice
    // would make the history unreachable for every step but the current
    // one. The focused slice is drawn after the context, so where the two
    // overlap the brighter one still wins the pick.
    pickable: true,
    updateTriggers: {getFillColor: [S.ramp, faded, cube().id, S.level]},
  })];
}

// Relative width to a drawing factor. A zero-width asset is still an
// asset and still has to be clickable, so the ramp runs from half size
// rather than from nothing - the contrast carries the voltage, it does
// not have to carry it alone.
function widthFactor(arr, i) {
  if (!arr) return 1;
  const w = arr[i];
  return w === undefined ? 1 : 0.5 + 0.5 * w;
}

function pointLayers(rec, range, faded, idSuffix) {
  const net = cube().network;
  // Only the step in focus is drawn as structures. The dimmed stack
  // behind it is context - thousands of repeats of the same assets at
  // thirteen altitudes - and drawing a legible symbol for every one of
  // them would bury the step being read under its own history.
  if (!faded && hasSymbols()) return structureLayers(rec, range, idSuffix);
  const lon = net.lonArray || (net.lonArray = unpack(net.pointLon));
  const lat = net.latArray || (net.latArray = unpack(net.pointLat));
  const [from, to] = range;
  if (to <= from) return [];
  return [new deck.ScatterplotLayer({
    id: `${cube().id}-pt-${idSuffix}`,
    data: {length: to - from},
    getPosition: (_, {index}) => {
      const i = from + index;
      return [lon[rec.cell[i]], lat[rec.cell[i]], altitude(rec.time[i])];
    },
    getFillColor: (_, {index}) => colorOf(rec.code[from + index], faded),
    getRadius: (_, {index}) =>
      SPEC.pointRadius * widthFactor(net.pointWidth, rec.cell[from + index]),
    radiusMinPixels: faded ? 1.2 : 2.4, radiusMaxPixels: 22,
    stroked: false, billboard: true,
    // The dimmed stack picks too. A reader watching the animation sees a
    // hot cell and clicks it; requiring them to hit the one bright slice
    // would make the history unreachable for every step but the current
    // one. The focused slice is drawn after the context, so where the two
    // overlap the brighter one still wins the pick.
    pickable: true,
    updateTriggers: {
      getFillColor: [S.ramp, faded, cube().id],
      getPosition: [cube().id], getRadius: [cube().id],
    },
  })];
}

// Selecting a region asks the model about it. plat does not know what a
// corridor means, so the question goes back to whoever defined one.
function selectBand(i) {
  COMPUTE.selected = COMPUTE.selected === i ? null : i;
  const panel = document.getElementById('compute-select');
  if (panel) {
    if (COMPUTE.selected === null || typeof platComputeSelect !== 'function') {
      panel.innerHTML = '';
      panel.classList.remove('on');
    } else {
      let r = null;
      try {
        r = platComputeSelect(COMPUTE.selected, computeCtx());
      } catch (err) {
        r = {title: 'selection failed', groups: [{rows: [['error', String(err.message || err)]]}]};
      }
      panel.innerHTML = r ? renderSelection(r) : '';
      panel.classList.toggle('on', !!r);
      if (r) panel.scrollIntoView({block: 'nearest', behavior: 'smooth'});
    }
  }
  draw();
}

function renderSelection(r) {
  const groups = (r.groups || []).map(g => {
    const rows = (g.rows || []).map(([k, v, note]) =>
      `<div class="srow"><span>${k}</span><span>${v}</span></div>` +
      (note ? `<p class="gnote">${note}</p>` : '')).join('');
    return (g.title ? `<h3>${g.title}</h3>` : '') + rows;
  }).join('');
  return `<h2>${r.title || 'selection'}</h2>` +
    (r.sub ? `<p class="sub">${r.sub}</p>` : '') + groups;
}

// A model that only returns a headline is asking to be believed. The
// report is where it shows the distribution behind the headline.
function renderReport(res) {
  const el = document.getElementById('compute-report');
  if (!el) return;
  // Undocked windows belong to figures that are about to be destroyed.
  document.querySelectorAll('.fig-window .fig-close').forEach(b => b.click());
  for (const k of Object.keys(FIGS)) delete FIGS[k];
  if (!res || !res.report || !res.report.length) { el.innerHTML = ''; return; }
  el.innerHTML = res.report.map(g => {
    // A note that opens with a tag is a figure rather than a sentence,
    // so it is placed as markup instead of being read as prose.
    const rows = (g.rows || []).map(([k, v, note]) => {
      const head = (k || v)
        ? `<div class="srow"><span>${k}</span><span>${v}</span></div>` : '';
      if (!note) return head;
      // Three kinds of note: a figure spec, raw markup, or prose.
      if (typeof note === 'object' && note.fig) return head + figureHTML(note);
      return head + (String(note).trimStart().startsWith('<')
        ? `<div class="gfig">${note}</div>`
        : `<p class="gnote">${note}</p>`);
    }).join('');
    return (g.title ? `<h3>${g.title}</h3>` : '') +
      (g.note ? `<p class="gnote lead">${g.note}</p>` : '') + rows;
  }).join('');
  wireFigures(el);
}

function renderComputeOut(res, ms) {
  const out = document.getElementById('compute-out');
  if (!out) return;
  const rows = (res.summary || []).map(
    ([k, v]) => `<div class="srow"><span>${k}</span><span>${v}</span></div>`).join('');
  const keys = (res.bands || []).map(b => {
    const c = b.line || b.fill || [0, 0, 0, 255];
    return '<div class="bandkey">' +
      `<i style="background:rgba(${c[0]},${c[1]},${c[2]},${(c[3] ?? 255) / 255})"></i>` +
      `<span>${b.label}</span></div>`;
  }).join('');
  out.innerHTML = rows + keys;
}

// Panels fold by clicking their heading. Which ones start folded is a
// judgement about what a reader needs first, not a preference worth
// persisting - a map that remembers a collapsed control from last week
// opens looking broken.
function wireFolds() {
  document.querySelectorAll('.plat-panel').forEach(panel => {
    const h = panel.querySelector(':scope > h2');
    if (!h || h.classList.contains('fold')) return;
    h.classList.add('fold');
    h.setAttribute('role', 'button');
    h.setAttribute('tabindex', '0');
    const set = (open) => {
      panel.classList.toggle('collapsed', !open);
      h.setAttribute('aria-expanded', String(open));
    };
    const toggle = () => set(panel.classList.contains('collapsed'));
    h.addEventListener('click', toggle);
    h.addEventListener('keydown', ev => {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggle(); }
    });
    set(panel.dataset.fold !== 'closed');
  });
}

function toggleBadge(key) {
  if (!key) return;
  if (S.badges.has(key)) S.badges.delete(key);
  else S.badges.add(key);
  syncEquipment();
  draw();
  renderReadout();
}

// Counts are of *structures*, not of items: the question the key answers
// is "which assets hold one of these", and a yard with forty breakers is
// one place to go and look.
function syncEquipment() {
  const panel = document.getElementById('equipment');
  if (!panel) return;
  const net = cube().network;
  const lists = (net && net.pointBadges) || [];
  const tally = {};
  for (const keys of lists) for (const k of (keys || [])) tally[k] = (tally[k] || 0) + 1;
  panel.querySelectorAll('[data-badge]').forEach(b => {
    const k = b.dataset.badge;
    b.setAttribute('aria-pressed', String(S.badges.has(k)));
    const slot = b.querySelector(`[data-count="${k}"]`);
    if (slot) {
      // Once a model has run, the count a reader wants is not how many
      // assets hold this equipment but how much is riding on them.
      const extra = COMPUTE.badgeRows && COMPUTE.badgeRows[k];
      slot.textContent = extra || (tally[k] || 0).toLocaleString();
      slot.title = extra ? `${(tally[k] || 0).toLocaleString()} assets` : '';
    }
    b.disabled = !tally[k];
    b.style.opacity = tally[k] ? '' : '.45';
  });
  const note = document.getElementById('equip-note');
  const clear = document.getElementById('equip-clear');
  if (note && clear) {
    const n = S.badges.size;
    let sites = 0;
    for (const keys of lists) if ((keys || []).some(k => S.badges.has(k))) sites++;
    note.firstChild.textContent = n === 0
      ? 'Click a class to highlight the structures holding it. '
      : `${sites.toLocaleString()} structure${sites === 1 ? '' : 's'} ringed. `;
    clear.hidden = n === 0;
  }
}

// ------------------------------------------------------------- figures
// A chart in a side panel is a thumbnail of an argument. These undock
// into a window the reader can size and move, and the three-dimensional
// ones can be turned, because a point cloud seen from one angle is a
// scatter plot with a third of its information hidden behind itself.
const FIGS = {};
let FIG_N = 0;

function figureHTML(spec) {
  const id = 'fig' + (++FIG_N);
  const r0 = spec.fig === 'surface' ? {rx: -0.62, ry: 0.62}
    : {rx: -0.38, ry: 0.72};
  FIGS[id] = {spec, rx: r0.rx, ry: r0.ry, sel: null};
  const h = spec.height || 180;
  return '<div class="plat-fig" data-fig="' + id + '">' +
    '<div class="fig-head"><span>' + (spec.title || '') + '</span>' +
    '<button type="button" class="fig-pop" data-pop="' + id + '" ' +
    'title="open in a window">&#10530;</button></div>' +
    '<canvas data-canvas="' + id + '" style="height:' + h + 'px"></canvas>' +
    '<p class="fig-foot" data-foot="' + id + '"></p></div>';
}

function figColors() {
  return {
    ink: SPEC.badgeInk, muted: SPEC.muted, accent: SPEC.accent,
    face: SPEC.badgeFace,
    grid: 'rgba(' + SPEC.mutedRGB.slice(0, 3).join(',') + ',.22)',
    warm: 'rgb(214,69,38)', cool: 'rgb(42,120,214)',
  };
}

function drawFigure(id) {
  const st = FIGS[id];
  if (!st) return;
  const cv = document.querySelector('[data-canvas="' + id + '"]');
  if (!cv || !cv.clientWidth) return;
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  cv.width = Math.round(w * dpr);
  cv.height = Math.round(h * dpr);
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  g.font = '9px -apple-system, system-ui, sans-serif';
  const kind = st.sel ? 'pairCopula' : st.spec.fig;
  const fn = DRAW[kind];
  if (fn) fn(g, w, h, st);
  const foot = document.querySelector('[data-foot="' + id + '"]');
  if (foot) foot.textContent = st.note || st.spec.foot || '';
}

// A unit cube, rotated and projected. Mild perspective rather than none,
// because an orthographic cube reads as a flat hexagon until it moves.
function project3(p, st, w, h) {
  // A surface uses less of the unit cube than a point cloud does, so it
  // is drawn larger or it floats in a mostly empty panel.
  const s = Math.min(w, h) * (st.spec && st.spec.fig === 'surface' ? 0.92 : 0.62);
  const cx = Math.cos(st.rx), sx = Math.sin(st.rx);
  const cy = Math.cos(st.ry), sy = Math.sin(st.ry);
  const x = p[0] - 0.5, y = p[1] - 0.5, z = p[2] - 0.5;
  const X = x * cy + z * sy;
  let Z = -x * sy + z * cy;
  const Y = y * cx - Z * sx;
  Z = y * sx + Z * cx;
  const k = 1 / (1 + Z * 0.5);
  return [w / 2 + X * s * k, h / 2 - Y * s * k, Z];
}

const CUBE_EDGES = [
  [0, 1], [1, 3], [3, 2], [2, 0], [4, 5], [5, 7], [7, 6], [6, 4],
  [0, 4], [1, 5], [2, 6], [3, 7],
];
const CUBE_PTS = [
  [0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0],
  [0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1],
];

const DRAW = {};

// Three perils at once. The corner box is the region where all three sit
// in their worst decile - the joint exceedance a two-way plot cannot
// show, and the one that decides whether capital is diversified.
DRAW.scatter3d = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const q = d.q || 0.1;
  g.strokeStyle = c.grid;
  g.lineWidth = 1;
  for (const [a, b] of CUBE_EDGES) {
    const p = project3(CUBE_PTS[a], st, w, h);
    const r = project3(CUBE_PTS[b], st, w, h);
    g.beginPath(); g.moveTo(p[0], p[1]); g.lineTo(r[0], r[1]); g.stroke();
  }
  const lo = 1 - q;
  const corner = [
    [lo, lo, lo], [1, lo, lo], [lo, 1, lo], [1, 1, lo],
    [lo, lo, 1], [1, lo, 1], [lo, 1, 1], [1, 1, 1],
  ];
  g.strokeStyle = c.warm;
  g.globalAlpha = 0.75;
  for (const [a, b] of CUBE_EDGES) {
    const p = project3(corner[a], st, w, h);
    const r = project3(corner[b], st, w, h);
    g.beginPath(); g.moveTo(p[0], p[1]); g.lineTo(r[0], r[1]); g.stroke();
  }
  g.globalAlpha = 1;
  const pts = d.pts.map(p => {
    const q3 = project3(p, st, w, h);
    const hot = p[0] > lo && p[1] > lo && p[2] > lo;
    return [q3[0], q3[1], q3[2], hot];
  });
  pts.sort((a, b) => b[2] - a[2]);
  for (const p of pts) {
    g.fillStyle = p[3] ? c.warm : c.muted;
    g.globalAlpha = p[3] ? 0.95 : 0.3;
    g.beginPath();
    g.arc(p[0], p[1], p[3] ? 2.1 : 1.2, 0, 6.2832);
    g.fill();
  }
  g.globalAlpha = 1;
  g.fillStyle = c.muted;
  (d.labels || []).forEach((lab, i) => {
    const axis = [[1, 0, 0], [0, 1, 0], [0, 0, 1]][i].map(v => v ? 1.12 : -0.08);
    const p = project3(axis, st, w, h);
    g.fillText(lab, p[0] - 8, p[1]);
  });
  st.note = 'drag to turn · ' + d.pts.length.toLocaleString() + ' simulated years';
};

// Rank against rank, with the joint-exceedance corner shaded. Its area
// is the probability, which is the point of drawing it rather than
// quoting a coefficient.
function copulaPanel(g, w, h, pts, labels, q, c, tau) {
  const m = 20, X = w - m - 6, Y = h - m - 6;
  // Binned density, not a dot per year. A copula of two thousand points
  // drawn as dots is a grey fog whatever the dependence is; binning
  // makes the corners legible, which is the whole reason to look.
  // Few bins and then smoothed. Two thousand points over six hundred
  // bins is three points a bin, so an unsmoothed density is a
  // checkerboard of sampling error at roughly fifty per cent a cell -
  // which swamps the few per cent of real dependence it is there to
  // show. A 3x3 kernel raises the effective count per cell an order of
  // magnitude and leaves real structure standing.
  const nb = 12;
  const raw = new Float64Array(nb * nb);
  for (const p of pts) {
    const i = Math.min(nb - 1, Math.floor(p[0] * nb));
    const j = Math.min(nb - 1, Math.floor(p[1] * nb));
    raw[j * nb + i] += 1;
  }
  const bins = new Float64Array(nb * nb);
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      let acc = 0, cnt = 0;
      for (let dj = -1; dj <= 1; dj++) {
        for (let di = -1; di <= 1; di++) {
          const jj = j + dj, ii = i + di;
          if (jj < 0 || ii < 0 || jj >= nb || ii >= nb) continue;
          acc += raw[jj * nb + ii];
          cnt++;
        }
      }
      bins[j * nb + i] = acc / cnt;
    }
  }
  // Against the uniform, because the question is never "where are the
  // points" but "where are there more than independence would put".
  const expect = pts.length / (nb * nb);
  // A fixed scale, not the brightest cell: auto-scaling to the noisiest
  // bin makes every panel look equally dependent.
  const mx = 0.35;
  const bw = (X - m) / nb, bh = (Y - 6) / nb;
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      const r = bins[j * nb + i] / expect - 1;
      const a = Math.min(1, Math.abs(r) / mx);
      if (a < 0.04) continue;
      g.fillStyle = (r >= 0 ? 'rgba(42,120,214,' : 'rgba(214,69,38,')
        + (0.08 + 0.72 * a).toFixed(3) + ')';
      g.fillRect(m + i * bw, Y - (j + 1) * bh, bw + 0.5, bh + 0.5);
    }
  }
  g.strokeStyle = c.grid;
  g.strokeRect(m, 6, X - m, Y - 6);
  const cw = (X - m) * q, ch = (Y - 6) * q;
  g.strokeStyle = c.warm;
  g.lineWidth = 1.4;
  g.strokeRect(X - cw, 6, cw, ch);
  g.lineWidth = 1;
  g.fillStyle = c.muted;
  g.fillText(labels[0], m, h - 6);
  g.save();
  g.translate(10, Y);
  g.rotate(-Math.PI / 2);
  g.fillText(labels[1], 0, 0);
  g.restore();
  if (tau !== undefined) {
    g.fillStyle = c.ink;
    g.fillText('tau ' + tau.toFixed(2), m + 4, 18);
  }
  g.fillStyle = c.muted;
  g.fillText('±35% against independence, smoothed', m, h - 16);
}

DRAW.copula = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  copulaPanel(g, w, h, d.pts, d.labels, d.q || 0.1, c, d.tau);
  st.note = d.foot || '';
};

DRAW.pairCopula = (g, w, h, st) => {
  const d = st.spec.data;
  const key = st.sel.join(',');
  const pr = d.pairs[key];
  if (!pr) { st.sel = null; drawFigure(st.id); return; }
  // The same surface the headline pair gets. A drill-down that answered
  // in a different visual language would make the two incomparable.
  const sub = {
    spec: {fig: 'surface', wire: st.spec.wire, data: {
      pts: pr.pts, q: d.q || 0.1, nb: 12, tau: pr.tau,
      labels: [d.labels[st.sel[0]].split(' ')[0],
               d.labels[st.sel[1]].split(' ')[0]],
    }},
    rx: st.rx, ry: st.ry, grid: st.pairGrid,
  };
  DRAW.surface(g, w, h, sub);
  st.pairGrid = sub.grid;
  st.note = sub.note + ' · click to go back';
};

// The matrix. Labels in a gutter rather than over the cells, which is
// what the first version got wrong.
DRAW.matrix = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const n = d.labels.length;
  const gut = 52, top = 13;
  const cell = Math.min((w - gut - 4) / n, (h - top - 6) / n);
  st.geom = {gut, top, cell, n};
  for (let i = 0; i < n; i++) {
    const short = d.labels[i].split(' ')[0];
    g.fillStyle = c.muted;
    g.textAlign = 'right';
    g.fillText(short, gut - 5, top + cell * i + cell / 2 + 3);
    g.textAlign = 'center';
    g.fillText(short, gut + cell * i + cell / 2, top - 3);
    g.textAlign = 'left';
    for (let j = 0; j < n; j++) {
      const v = d.m[i][j];
      const mag = Math.min(1, Math.abs(v) / (d.scale || 1));
      g.fillStyle = i === j ? 'rgba(130,130,130,.18)'
        : (v >= 0 ? 'rgba(42,120,214,' : 'rgba(214,69,38,')
          + (0.10 + 0.78 * mag).toFixed(2) + ')';
      g.fillRect(gut + cell * j, top + cell * i, cell - 1.5, cell - 1.5);
      if (i !== j) {
        g.fillStyle = c.ink;
        g.textAlign = 'center';
        g.fillText(v.toFixed(2), gut + cell * j + cell / 2,
                   top + cell * i + cell / 2 + 3);
        g.textAlign = 'left';
      }
    }
  }
  st.note = d.pairs ? 'click a cell for that pair’s copula' : '';
};

// Axes for the ordinary charts. Log where the data spans decades,
// because a loss curve on linear axes is a vertical line and a floor.
function axes(g, w, h, c, opts) {
  const m = {l: 42, r: 8, t: 10, b: 20};
  g.strokeStyle = c.grid;
  g.lineWidth = 1;
  g.beginPath();
  g.moveTo(m.l, m.t); g.lineTo(m.l, h - m.b); g.lineTo(w - m.r, h - m.b);
  g.stroke();
  g.fillStyle = c.muted;
  g.textAlign = 'right';
  g.fillText(opts.ylab || '', m.l - 4, m.t + 6);
  g.textAlign = 'center';
  g.fillText(opts.xlab || '', (m.l + w - m.r) / 2, h - 4);
  g.textAlign = 'left';
  return m;
}

DRAW.curve = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const m = axes(g, w, h, c, d);
  const tx = v => d.logx ? Math.log10(Math.max(v, 1e-9)) : v;
  const ty = v => d.logy ? Math.log10(Math.max(v, 1e-9)) : v;
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const s of d.series) {
    for (const p of s.pts) {
      x0 = Math.min(x0, tx(p[0])); x1 = Math.max(x1, tx(p[0]));
      y0 = Math.min(y0, ty(p[1])); y1 = Math.max(y1, ty(p[1]));
    }
  }
  if (d.y0 !== undefined) y0 = ty(d.y0);
  const sx = v => m.l + (tx(v) - x0) / Math.max(x1 - x0, 1e-9) * (w - m.l - m.r);
  const sy = v => h - m.b - (ty(v) - y0) / Math.max(y1 - y0, 1e-9) * (h - m.t - m.b);
  (d.marks || []).forEach(mk => {
    g.strokeStyle = c.warm;
    g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(sx(mk.x), m.t); g.lineTo(sx(mk.x), h - m.b); g.stroke();
    g.setLineDash([]);
    g.fillStyle = c.warm;
    g.fillText(mk.label, sx(mk.x) + 3, m.t + 8);
  });
  d.series.forEach((s, i) => {
    g.strokeStyle = s.color || (i ? c.warm : c.cool);
    g.lineWidth = 1.8;
    g.beginPath();
    s.pts.forEach((p, k) => {
      const X = sx(p[0]), Y = sy(p[1]);
      if (k) g.lineTo(X, Y); else g.moveTo(X, Y);
    });
    g.stroke();
    if (s.name) {
      g.fillStyle = g.strokeStyle;
      g.fillText(s.name, m.l + 4, m.t + 8 + i * 11);
    }
  });
  g.fillStyle = c.muted;
  g.textAlign = 'right';
  g.fillText(d.fmt ? d.fmt(d.logy ? Math.pow(10, y1) : y1) : '', m.l - 4, m.t + 6);
  g.fillText(d.fmt ? d.fmt(d.logy ? Math.pow(10, y0) : y0) : '', m.l - 4, h - m.b);
  g.textAlign = 'left';
  st.note = d.foot || '';
};

DRAW.lorenz = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const m = axes(g, w, h, c, {xlab: d.xlab, ylab: d.ylab});
  const sx = v => m.l + v * (w - m.l - m.r);
  const sy = v => h - m.b - v * (h - m.t - m.b);
  g.strokeStyle = c.grid;
  g.setLineDash([3, 3]);
  g.beginPath(); g.moveTo(sx(0), sy(0)); g.lineTo(sx(1), sy(1)); g.stroke();
  g.setLineDash([]);
  g.strokeStyle = c.cool;
  g.lineWidth = 1.9;
  g.beginPath();
  d.pts.forEach((p, k) => {
    if (k) g.lineTo(sx(p[0]), sy(p[1])); else g.moveTo(sx(p[0]), sy(p[1]));
  });
  g.stroke();
  g.fillStyle = 'rgba(42,120,214,.10)';
  g.beginPath();
  g.moveTo(sx(0), sy(0));
  d.pts.forEach(p => g.lineTo(sx(p[0]), sy(p[1])));
  g.lineTo(sx(1), sy(0));
  g.fill();
  st.note = d.foot || '';
};

DRAW.waterfall = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const m = {l: 64, r: 8, t: 8, b: 16};
  const bars = d.bars;
  const max = Math.max(...bars.map(b => b.value), d.total || 0);
  const bh = Math.min(16, (h - m.t - m.b) / bars.length - 3);
  bars.forEach((b, i) => {
    const y = m.t + i * (bh + 3);
    const len = (b.value / Math.max(max, 1e-9)) * (w - m.l - m.r);
    g.fillStyle = b.color || c.cool;
    g.globalAlpha = 0.85;
    g.fillRect(m.l, y, Math.max(len, 1), bh);
    g.globalAlpha = 1;
    g.fillStyle = c.muted;
    g.textAlign = 'right';
    g.fillText(b.name.split(' ')[0], m.l - 5, y + bh - 3);
    g.textAlign = 'left';
    g.fillStyle = c.ink;
    g.fillText(b.label || '', m.l + len + 4, y + bh - 3);
  });
  st.note = d.foot || '';
};

// The copula density as a surface, which is what a copula actually is.
// Height is c(u,v), so the volume under any patch of it is the
// probability of landing in that patch - the tail corner is shaded and
// its volume printed, because that number is the reason to look.
function copulaGrid(pts, nb) {
  const raw = new Float64Array(nb * nb);
  for (const p of pts) {
    const i = Math.min(nb - 1, Math.floor(p[0] * nb));
    const j = Math.min(nb - 1, Math.floor(p[1] * nb));
    raw[j * nb + i] += 1;
  }
  const expect = pts.length / (nb * nb);
  const sm = new Float64Array(nb * nb);
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      let acc = 0, cnt = 0;
      for (let dj = -1; dj <= 1; dj++) {
        for (let di = -1; di <= 1; di++) {
          const jj = j + dj, ii = i + di;
          if (jj < 0 || ii < 0 || jj >= nb || ii >= nb) continue;
          acc += raw[jj * nb + ii];
          cnt++;
        }
      }
      // 1.0 is independence, by construction: a uniform copula has
      // density one everywhere, so the surface is flat at that height
      // and every departure is readable as a multiple of it.
      sm[j * nb + i] = acc / cnt / expect;
    }
  }
  return sm;
}

DRAW.surface = (g, w, h, st) => {
  const c = figColors();
  const d = st.spec.data;
  const nb = d.nb || 14;
  const grid = st.grid || (st.grid = copulaGrid(d.pts, nb));
  const q = d.q || 0.1;
  let mx = 0;
  for (let k = 0; k < grid.length; k++) mx = Math.max(mx, grid[k]);
  mx = Math.max(mx, 1.4);
  // Centred on the cube's own middle, so the surface sits in the frame
  // rather than hanging off the bottom of it.
  const zOf = v => 0.18 + 0.64 * (v / mx);

  // Vertex heights, averaged from the cells that meet at each corner,
  // so the surface is a terrain rather than a staircase.
  const nv = nb + 1;
  const hv = new Float64Array(nv * nv);
  for (let j = 0; j < nv; j++) {
    for (let i = 0; i < nv; i++) {
      let acc = 0, cnt = 0;
      for (const [dj, di] of [[-1, -1], [-1, 0], [0, -1], [0, 0]]) {
        const jj = j + dj, ii = i + di;
        if (jj < 0 || ii < 0 || jj >= nb || ii >= nb) continue;
        acc += grid[jj * nb + ii];
        cnt++;
      }
      hv[j * nv + i] = cnt ? acc / cnt : 1;
    }
  }

  const P = (u, v, z) => project3([u, z, v], st, w, h);

  // The floor, so the surface has something to stand on and the corner
  // footprint is visible under it.
  g.strokeStyle = c.grid;
  g.lineWidth = 1;
  const floor = [[0, 0], [1, 0], [1, 1], [0, 1]];
  g.beginPath();
  floor.forEach((p, k) => {
    const r = P(p[0], p[1], 0);
    if (k) g.lineTo(r[0], r[1]); else g.moveTo(r[0], r[1]);
  });
  g.closePath();
  g.stroke();
  g.fillStyle = 'rgba(214,69,38,.12)';
  g.strokeStyle = c.warm;
  g.beginPath();
  [[1 - q, 1 - q], [1, 1 - q], [1, 1], [1 - q, 1]].forEach((p, k) => {
    const r = P(p[0], p[1], 0);
    if (k) g.lineTo(r[0], r[1]); else g.moveTo(r[0], r[1]);
  });
  g.closePath();
  g.fill();
  g.stroke();

  // Quads, painted back to front. No depth buffer here, so the order is
  // the only thing stopping the far side of the surface drawing over
  // the near side.
  const quads = [];
  for (let j = 0; j < nb; j++) {
    for (let i = 0; i < nb; i++) {
      const pts = [
        P(i / nb, j / nb, zOf(hv[j * nv + i])),
        P((i + 1) / nb, j / nb, zOf(hv[j * nv + i + 1])),
        P((i + 1) / nb, (j + 1) / nb, zOf(hv[(j + 1) * nv + i + 1])),
        P(i / nb, (j + 1) / nb, zOf(hv[(j + 1) * nv + i])),
      ];
      const depth = (pts[0][2] + pts[1][2] + pts[2][2] + pts[3][2]) / 4;
      const v = grid[j * nb + i];
      const tail = (i + 0.5) / nb > 1 - q && (j + 0.5) / nb > 1 - q;
      quads.push({pts, depth, v, tail});
    }
  }
  quads.sort((a, b) => b.depth - a.depth);
  for (const qd of quads) {
    // Sequential, not diverging: denser is darker. A reader should not
    // have to learn that red means less.
    const t = Math.min(1, Math.max(0, (qd.v - 0.4) / Math.max(mx - 0.4, 0.2)));
    qd.pts.forEach(() => {});
    g.fillStyle = qd.tail
      ? `rgba(214,69,38,${(0.25 + 0.65 * t).toFixed(3)})`
      : `rgba(42,120,214,${(0.10 + 0.72 * t).toFixed(3)})`;
    g.strokeStyle = `rgba(255,255,255,${st.spec.wire === false ? 0 : 0.35})`;
    g.beginPath();
    qd.pts.forEach((p, k) => { if (k) g.lineTo(p[0], p[1]); else g.moveTo(p[0], p[1]); });
    g.closePath();
    g.fill();
    g.stroke();
  }

  g.fillStyle = c.muted;
  g.fillText(d.labels[0], ...P(1.14, 0, 0).slice(0, 2));
  g.fillText(d.labels[1], ...P(0, 1.14, 0).slice(0, 2));
  if (d.tau !== undefined) {
    g.fillStyle = c.ink;
    g.fillText('tau ' + d.tau.toFixed(2), 8, 12);
  }
  // The volume under the shaded corner is its probability, and that is
  // the whole claim of the picture.
  let vol = 0;
  for (const qd of quads) if (qd.tail) vol += qd.v / (nb * nb);
  st.note = 'drag to turn · height 1 is independence · shaded corner holds '
    + (100 * vol).toFixed(1) + '% of years, against ' + (100 * q * q).toFixed(1)
    + '% under independence';
};

// Undocking. A figure in a 19-rem column is a thumbnail; the same figure
// in a window the reader has dragged wide is a chart.
function popFigure(id) {
  const node = document.querySelector('[data-fig="' + id + '"]');
  if (!node || node.closest('.fig-window')) return;
  const home = document.createElement('span');
  home.className = 'fig-home';
  home.dataset.home = id;
  node.parentNode.insertBefore(home, node);
  const win = document.createElement('div');
  win.className = 'plat-panel fig-window';
  win.dataset.win = id;
  const bar = document.createElement('div');
  bar.className = 'fig-bar';
  bar.innerHTML = '<span>drag to move, corner to size</span>' +
    '<button type="button" class="fig-close">&times;</button>';
  win.appendChild(bar);
  win.appendChild(node);
  document.body.appendChild(win);
  const cv = node.querySelector('canvas');
  if (cv) cv.style.height = '';
  let dx = 0, dy = 0, moving = false;
  bar.addEventListener('pointerdown', ev => {
    if (ev.target.closest('.fig-close')) return;
    moving = true;
    dx = ev.clientX - win.offsetLeft;
    dy = ev.clientY - win.offsetTop;
    bar.setPointerCapture(ev.pointerId);
  });
  bar.addEventListener('pointermove', ev => {
    if (!moving) return;
    win.style.left = Math.max(0, ev.clientX - dx) + 'px';
    win.style.top = Math.max(0, ev.clientY - dy) + 'px';
  });
  bar.addEventListener('pointerup', () => { moving = false; });
  bar.querySelector('.fig-close').addEventListener('click', () => {
    home.parentNode.insertBefore(node, home);
    home.remove();
    win.remove();
    if (cv) cv.style.height = (FIGS[id].spec.height || 180) + 'px';
    drawFigure(id);
  });
  if (window.ResizeObserver) {
    new ResizeObserver(() => drawFigure(id)).observe(win);
  }
  drawFigure(id);
}

function wireFigures(root) {
  (root || document).querySelectorAll('.plat-fig').forEach(node => {
    const id = node.dataset.fig;
    const st = FIGS[id];
    if (!st || st.wired) return;
    st.wired = true;
    st.id = id;
    const cv = node.querySelector('canvas');
    const pop = node.querySelector('.fig-pop');
    if (pop) pop.addEventListener('click', () => popFigure(id));
    const spins = st.spec.fig === 'scatter3d' || st.spec.fig === 'surface'
      || (st.spec.fig === 'matrix' && st.spec.data.pairs);
    if (cv && spins) {
      let last = null;
      cv.style.cursor = 'grab';
      cv.addEventListener('pointerdown', ev => {
        last = [ev.clientX, ev.clientY];
        cv.setPointerCapture(ev.pointerId);
        cv.style.cursor = 'grabbing';
      });
      cv.addEventListener('pointermove', ev => {
        if (!last) return;
        st.ry += (ev.clientX - last[0]) * 0.011;
        st.rx += (ev.clientY - last[1]) * 0.011;
        st.rx = Math.max(-1.4, Math.min(1.4, st.rx));
        last = [ev.clientX, ev.clientY];
        drawFigure(id);
      });
      const stop = () => { last = null; cv.style.cursor = 'grab'; };
      cv.addEventListener('pointerup', stop);
      cv.addEventListener('pointerleave', stop);
    }
    if (cv && st.spec.fig === 'matrix' && st.spec.data.pairs) {
      cv.style.cursor = 'pointer';
      cv.addEventListener('click', ev => {
        if (st.sel) { st.sel = null; st.pairGrid = null; drawFigure(id); return; }
        const r = cv.getBoundingClientRect();
        const gm = st.geom;
        if (!gm) return;
        const j = Math.floor((ev.clientX - r.left - gm.gut) / gm.cell);
        const i = Math.floor((ev.clientY - r.top - gm.top) / gm.cell);
        if (i < 0 || j < 0 || i >= gm.n || j >= gm.n || i === j) return;
        const a = Math.min(i, j), b = Math.max(i, j);
        if (st.spec.data.pairs[a + ',' + b]) {
          st.sel = [a, b];
          st.pairGrid = null;
          drawFigure(id);
        }
      });
    }
    drawFigure(id);
  });
}

// ---------------------------------------------------- structures and kit
// Two different questions, deliberately kept apart. A *symbol* says what
// an asset is - a tower, a dead-end portal, a switching station - and is
// drawn on the map, because that is the network. A *badge* says what is
// standing inside it, and is drawn in the dossier and in the key, because
// a switchyard's contents are a list rather than a place.
const GLYPHS = {};
function glyphIcon(catalog, key, variant) {
  const cacheKey = `${variant}/${key}`;
  if (GLYPHS[cacheKey]) return GLYPHS[cacheKey];
  const spec = (catalog || {})[key];
  if (!spec) return null;
  // The halo is drawn as a fat stroke of the page's own surface under the
  // glyph. Without it a pale structure on a pale basemap is a rumour, and
  // tinting the glyph by hazard means its own color cannot be relied on
  // to separate it from the ground.
  const halo = variant === 'halo';
  const stroke = halo ? SPEC.badgeFace : '#000';
  const width = halo ? 5.2 : 1.9;
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="48" height="48">' +
    `<path d="${spec.symbol}" fill="none" stroke="${stroke}" stroke-width="${width}" ` +
    'stroke-linecap="round" stroke-linejoin="round"/></svg>';
  const icon = {
    url: 'data:image/svg+xml;base64,' + btoa(svg),
    width: 48, height: 48, anchorX: 24, anchorY: 24,
    // A masked icon takes its color from getColor, which is how a
    // structure can carry its hazard value and still be a structure.
    mask: !halo,
  };
  GLYPHS[cacheKey] = icon;
  return icon;
}

function hasSymbols() {
  const net = cube().network;
  return !!(net && net.symbols && net.pointSymbols);
}

// Which structures to draw at the focused step: everything above the
// floor, plus everything holding equipment whatever the floor says. A
// substation does not stop holding its transformers on a quiet day, and
// an asset you cannot see is an asset you cannot click.
function structureRows(rec, range) {
  const net = cube().network;
  const [from, to] = range;
  const code = new Map();
  for (let i = from; i < to; i++) code.set(rec.cell[i], rec.code[i]);
  const kit = net.pointBadges || [];
  for (let i = 0; i < kit.length; i++) {
    if ((kit[i] || []).length && !code.has(i)) code.set(i, 0);
  }
  // Same rule for anything a model has flagged. An asset does not stop
  // being the one at risk because today's hazard happens to sit under
  // the floor - that is exactly the day somebody needs to find it.
  if (COMPUTE.points) {
    for (const i of COMPUTE.points) if (!code.has(i)) code.set(i, 0);
  }
  const rows = [];
  for (const [i, c] of code) {
    const keys = kit[i] || [];
    // Two ways a structure can be picked out: by the equipment key, and
    // by the model having flagged it. Both mean "look here", so they
    // share the emphasis rather than competing for it.
    const flagged = COMPUTE.points && COMPUTE.points.has(i);
    const picked = S.badges.size === 0
      ? (COMPUTE.points ? (flagged ? 'on' : 'dim') : 'base')
      : keys.some(k => S.badges.has(k)) ? 'on' : 'dim';
    rows.push({i, code: c, key: net.pointSymbols[i], picked});
  }
  // Picked last, so a highlighted structure is never behind a dimmed one.
  const order = {dim: 0, base: 1, on: 2};
  rows.sort((a, b) => order[a.picked] - order[b.picked]);
  return rows;
}

function structureLayers(rec, range, idSuffix) {
  const net = cube().network;
  const lon = net.lonArray || (net.lonArray = unpack(net.pointLon));
  const lat = net.latArray || (net.latArray = unpack(net.pointLat));
  const rows = structureRows(rec, range);
  if (!rows.length) return [];
  const z = altitude(S.t);
  const pos = d => [lon[d.i], lat[d.i], z];
  // Sized in metres so the symbol resolves with the camera: a dot at the
  // scale of a country, a drawing of a structure once you are close
  // enough for the difference between them to mean anything.
  // The caller says how big each kind of thing is, because a switchyard
  // and a tower differ by a factor of five and only the caller knows by
  // how much. These are legibility sizes, not footprints: a lattice tower
  // is twenty metres across and would be invisible drawn to scale.
  const metres = d => ((net.symbols[d.key] || {}).sizeM || 260) *
                      widthFactor(net.pointWidth, d.i) *
                      (d.picked === 'on' ? 1.6 : d.picked === 'dim' ? 0.85 : 1);
  const trigger = [S.ramp, S.t, S.view, cube().id, [...S.badges].join(',')];
  const common = {
    data: rows, getPosition: pos, getSize: metres,
    sizeUnits: 'meters', sizeMinPixels: 2.6, sizeMaxPixels: 34,
    billboard: true,
    updateTriggers: {getPosition: trigger, getSize: trigger, getIcon: trigger,
                     getColor: trigger},
  };
  const out = [];
  // A ring under the picked structures. The symbol alone cannot carry the
  // selection, because the thing being selected is not the glyph - two
  // sites with identical towers can differ in what is inside them.
  const picked = rows.filter(d => d.picked === 'on');
  if (picked.length) {
    out.push(new deck.ScatterplotLayer({
      id: `${cube().id}-pt-${idSuffix}-ring`,
      data: picked,
      getPosition: pos,
      getRadius: d => metres(d) * 0.78,
      radiusUnits: 'meters', radiusMinPixels: 6, radiusMaxPixels: 34,
      stroked: true, filled: false, getLineWidth: 2.2, lineWidthUnits: 'pixels',
      getLineColor: SPEC.accentRGB,
      pickable: false,
      updateTriggers: {getPosition: trigger, getRadius: trigger},
    }));
  }
  out.push(new deck.IconLayer(Object.assign({}, common, {
    id: `${cube().id}-pt-${idSuffix}-halo`,
    getIcon: d => glyphIcon(net.symbols, d.key, 'halo'),
    getColor: [255, 255, 255, 255],
    pickable: false,
  })));
  out.push(new deck.IconLayer(Object.assign({}, common, {
    id: `${cube().id}-pt-${idSuffix}`,
    getIcon: d => glyphIcon(net.symbols, d.key, 'ink'),
    // Below the floor the structure is still there and still clickable,
    // but it has no value to report, so it is drawn in ink rather than
    // given a color it has not earned.
    getColor: d => d.code === 0 ? SPEC.mutedRGB : colorOf(d.code, d.picked === 'dim'),
    pickable: true,
  })));
  return out;
}

// ------------------------------------------------------------- the model
// A page that carries its inputs can carry the model too. The caller
// supplies platCompute(ctx, params); everything here is the harness -
// the data handed in, the polygons handed back, and the honesty that a
// result on screen came from the knobs currently on screen.
const COMPUTE = {bands: [], assets: null, params: {}, stale: true};

function computeCtx() {
  const c = cube();
  return {
    // Every model's codes, dequantized on demand rather than up front.
    models: CUBES.map(x => x.name),
    times: c.times,
    // The step on the clock, so a model can report "here, now" alongside
    // whatever it computes over the whole window.
    t: S.t,
    modelIndex: S.model,
    // Cells of the level currently on screen, and a reader for any model.
    cells: level().cells,
    nCells: level().nCells,
    codesFor: (modelIdx, kind) => codesFor(kind || 'hex', modelIdx, S.level),
    decode: (code, modelIdx) => {
      const m = CUBES[modelIdx === undefined ? S.model : modelIdx];
      return decode(code, m.domain);
    },
    domainOf: i => CUBES[i].domain,
    network: c.network,
    level: level(),
    h3: window.h3,
    QUANT,
  };
}

// A set of cell ids becomes one region. Dissolving matters: a corridor
// drawn as six thousand separate hexagons reads as a texture, and the
// thing being communicated is an area with an edge.
function dissolve(cells) {
  if (!window.h3 || !cells || !cells.length) return [];
  try {
    const multi = h3.cellsToMultiPolygon(cells, true);
    return multi.map(poly => poly.map(ring => ring.map(p => [p[0], p[1]])));
  } catch (err) {
    return [];
  }
}

function computeLayers() {
  if (!COMPUTE.bands.length) return [];
  const z = S.view === 'flat' ? 0 : altitude(S.t) + 40;
  const out = [];
  COMPUTE.bands.forEach((band, i) => {
    if (!band.rings || !band.rings.length) return;
    out.push(new deck.PolygonLayer({
      id: `compute-band-${i}`,
      // Each ring carries which band it belongs to, so a click on a
      // shape can be answered about the set it came from rather than
      // about the ring the pointer happened to land in.
      data: band.rings.map(r => ({ring: r, band: i})),
      getPolygon: d => d.ring,
      // Filled faintly and outlined firmly: the edge is the claim, the
      // fill is only there to say which side of it you are on.
      filled: true, stroked: true,
      getFillColor: COMPUTE.selected === i
        ? [band.line[0], band.line[1], band.line[2], 90]
        : band.fill,
      getLineColor: band.line,
      getLineWidth: COMPUTE.selected === i ? 4.0 : 2.2, lineWidthUnits: 'pixels',
      getElevation: 0, extruded: false,
      parameters: {depthTest: false},
      // A corridor nobody can interrogate is a picture of an answer.
      pickable: true,
      positionFormat: 'XY',
      updateTriggers: {
        getFillColor: [i, COMPUTE.selected],
        getLineWidth: [i, COMPUTE.selected],
        getPolygon: [COMPUTE.stamp],
      },
      getPolygonOffset: () => [0, -2000],
    }));
  });
  return out;
}

function rasterSlices(faded, idSuffix, from, to) {
  const c = cube();
  if (!c.raster) return [];
  const spec = Object.assign({}, c.raster, {
    id: c.id + '-ras', alpha: c.alpha, visible: true, floorCode: thresholdCode(),
    domain: c.domain, unit: c.unit, name: c.name,
  });
  // The cube's raster shares the model's codes layout, so the cache key
  // has to include the step, which rasterImage already does.
  const lo = from === undefined ? 0 : from;
  const hi = to === undefined ? nTimes() - 1 : to;
  const out = [];
  for (let t = lo; t <= hi; t++) {
    out.push(rasterLayer(spec, t, `${c.id}-ras-${idSuffix}-${t}`, altitude(t), faded));
  }
  return out;
}

function pathLayers(rec, range, faded, idSuffix) {
  const net = cube().network;
  const [from, to] = range;
  if (to <= from) return [];
  return [new deck.PathLayer({
    id: `${cube().id}-sp-${idSuffix}`,
    data: {length: to - from},
    getPath: (_, {index}) => {
      const i = from + index;
      const z = altitude(rec.time[i]);
      return net.segments[rec.cell[i]].map(p => [p[0], p[1], z]);
    },
    getColor: (_, {index}) => colorOf(rec.code[from + index], faded),
    getWidth: (_, {index}) =>
      SPEC.spanWidth * widthFactor(net.segmentWidth, rec.cell[from + index]),
    widthMinPixels: faded ? 1 : 2.2, widthMaxPixels: 14,
    capRounded: true, jointRounded: true,
    // The dimmed stack picks too. A reader watching the animation sees a
    // hot cell and clicks it; requiring them to hit the one bright slice
    // would make the history unreachable for every step but the current
    // one. The focused slice is drawn after the context, so where the two
    // overlap the brighter one still wins the pick.
    pickable: true,
    updateTriggers: {
      getColor: [S.ramp, faded, cube().id],
      getPath: [cube().id], getWidth: [cube().id],
    },
  })];
}

// The volume is drawn twice: once as the whole stack, dimmed, and once as
// the step in focus. The split is what keeps playback cheap - the dimmed
// stack is rebuilt only when the data behind it changes, and each frame
// touches the one slice instead of all of them.
function buildCubeLayers() {
  if (!CUBES.length) return [];
  const T = nTimes();
  const out = [];
  const wants = {
    hex: S.geometry === 'hex' || S.geometry === 'both',
    net: (S.geometry === 'network' || S.geometry === 'both') && !!cube().network,
    ras: S.geometry === 'raster' && !!cube().raster,
  };
  // A flat map is one step by definition: stacking is what the third
  // dimension was for.
  const mode = S.view === 'flat' ? 'one' : S.stackMode;
  const kinds = [];
  if (wants.hex) kinds.push(['hex', records(), hexLayers]);
  if (wants.net) {
    kinds.push(['pt', netRecords('point'), pointLayers]);
    kinds.push(['sp', netRecords('segment'), pathLayers]);
  }
  if (wants.ras) {
    // A raster is a texture, not a record list, so it does not go through
    // the record machinery the vector kinds share.
    if (mode === 'one') out.push(...rasterSlices(false, 'now', S.t, S.t));
    else if (mode === 'build') {
      if (S.t > 0) out.push(...rasterSlices(true, 'ctx', 0, S.t - 1));
      out.push(...rasterSlices(false, 'now', S.t, S.t));
    } else {
      out.push(...rasterSlices(true, 'ctx', 0, T - 1));
      out.push(...rasterSlices(false, 'now', S.t, S.t));
    }
  }
  for (const [, rec, make] of kinds) {
    if (!rec) continue;
    const here = [rec.offsets[S.t], rec.offsets[S.t + 1]];
    if (mode === 'one') {
      out.push(...make(rec, here, false, 'now'));
    } else if (mode === 'build') {
      // Everything up to and including now, and nothing after it. The
      // order matters: context first, so the step in focus is drawn last
      // and wins the pick where they overlap.
      if (here[0] > 0) out.push(...make(rec, [0, here[0]], true, 'ctx'));
      out.push(...make(rec, here, false, 'now'));
    } else {
      out.push(...make(rec, [0, rec.cell.length], true, 'ctx'));
      out.push(...make(rec, here, false, 'now'));
    }
  }
  return out;
}

// A raster becomes a texture the GPU can sample, built here from the same
// bytes everything else uses. Cached per (layer, ramp, floor, step) because
// rebuilding an ImageData on every frame of playback would cost more than
// the whole rest of the draw.
const RASTER_CACHE = {};
function rasterImage(spec, step) {
  const cut = spec.floorCode === undefined ? 1 : spec.floorCode;
  const key = `${spec.id}/${S.ramp}/${cut}/${step}`;
  if (RASTER_CACHE[key]) return RASTER_CACHE[key];
  const codes = spec.codesArray || (spec.codesArray = unpack(spec.codes));
  const {rows, cols} = spec;
  const lut = lutFor(S.ramp);
  const px = new Uint8ClampedArray(rows * cols * 4);
  const base = step * rows * cols;
  for (let i = 0; i < rows * cols; i++) {
    const v = codes[base + i];
    // Zero is absent and below the floor is withheld; both are transparent
    // rather than drawn at the bottom of the ramp, which would put a solid
    // sheet of pale color over everything the raster does not cover.
    if (v === 0 || v < cut) { px[i * 4 + 3] = 0; continue; }
    px[i * 4] = lut[v * 3];
    px[i * 4 + 1] = lut[v * 3 + 1];
    px[i * 4 + 2] = lut[v * 3 + 2];
    px[i * 4 + 3] = spec.alpha;
  }
  const canvas = document.createElement('canvas');
  canvas.width = cols; canvas.height = rows;
  canvas.getContext('2d').putImageData(new ImageData(px, cols, rows), 0, 0);
  RASTER_CACHE[key] = canvas;
  return canvas;
}

function rasterLayer(spec, step, id, altitude, faded) {
  const [w, s, e, n] = spec.bbox;
  const z = altitude || 0;
  return new deck.BitmapLayer({
    id: id,
    image: rasterImage(spec, step),
    // Four corners rather than a box, so the image can float at an
    // altitude in the cube instead of only lying on the ground.
    bounds: [[w, s, z], [w, n, z], [e, n, z], [e, s, z]],
    opacity: faded ? SPEC.fade : 1,
    textureParameters: spec.smooth ? undefined : {
      minFilter: 'nearest', magFilter: 'nearest',
    },
    pickable: !faded,
    visible: spec.visible,
    updateTriggers: {image: [S.ramp, step, spec.floorCode]},
  });
}

function buildStatic(spec) {
  const {H3HexagonLayer, ScatterplotLayer, PathLayer} = deck;
  if (spec.kind === 'raster') {
    return rasterLayer(spec, 0, spec.id, 0, false);
  }
  if (spec.kind === 'hex') {
    const colors = unpack(spec.colors);
    const values = unpack(spec.values);
    return new H3HexagonLayer({
      id: spec.id,
      data: {length: spec.hexes.length},
      getHexagon: (_, {index}) => spec.hexes[index],
      getFillColor: (_, {index}) => [
        colors[index * 4], colors[index * 4 + 1],
        colors[index * 4 + 2], colors[index * 4 + 3],
      ],
      getElevation: (_, {index}) => (spec.elevation ? values[index] : 0),
      extruded: spec.elevation,
      elevationScale: spec.elevationScale,
      stroked: spec.stroke,
      getLineColor: [255, 255, 255, 40],
      lineWidthMinPixels: 0.5,
      pickable: spec.pickable,
      visible: spec.visible,
      updateTriggers: {getFillColor: spec.id, getElevation: spec.id},
    });
  }
  if (spec.kind === 'point') {
    const pos = unpack(spec.positions);
    const radii = unpack(spec.radii);
    const pointColors = spec.colors ? unpack(spec.colors) : null;
    return new ScatterplotLayer({
      id: spec.id,
      data: {length: radii.length},
      getPosition: (_, {index}) => [pos[index * 2], pos[index * 2 + 1]],
      getRadius: (_, {index}) => radii[index],
      getFillColor: pointColors
        ? (_, {index}) => [
            pointColors[index * 4], pointColors[index * 4 + 1],
            pointColors[index * 4 + 2], pointColors[index * 4 + 3],
          ]
        : spec.color,
      updateTriggers: {getFillColor: spec.id},
      radiusMinPixels: 2,
      radiusMaxPixels: 60,
      stroked: true,
      getLineColor: [255, 255, 255, 120],
      lineWidthMinPixels: 0.6,
      pickable: spec.pickable,
      visible: spec.visible,
    });
  }
  if (spec.kind === 'path') {
    return new PathLayer({
      id: spec.id,
      data: spec.paths,
      getPath: d => d,
      getColor: spec.color,
      getWidth: spec.width,
      widthMinPixels: 1.5,
      capRounded: true,
      jointRounded: true,
      pickable: spec.pickable,
      visible: spec.visible,
    });
  }
  throw new Error('unknown layer kind: ' + spec.kind);
}

// The view state Python computed is an estimate made without knowing the
// window it would open in. deck.gl's own viewport math does know, so the
// frame is recomputed here against the real canvas and the estimate is only
// a fallback for the case where that fails.
function fitView() {
  const base = Object.assign({}, SPEC.view);
  // A flat map is flat. Fitting with the cube's tilt and then flattening
  // afterwards leaves the reader looking at a 2-D map through a 3-D lens.
  if (S.view === 'flat') { base.pitch = 0; base.bearing = 0; }
  if (!SPEC.bounds || !deck.WebMercatorViewport) return base;
  const el = document.getElementById('map');
  const width = el.clientWidth || window.innerWidth;
  const height = el.clientHeight || window.innerHeight;
  if (!width || !height) return base;
  try {
    const [w, s, e, n] = SPEC.bounds;
    // Room for the lean, taken symmetrically so the footprint stays centered.
    const pad = SPEC.lean || 0;
    const fitted = new deck.WebMercatorViewport({width, height}).fitBounds(
      [[w - pad / 2, s - pad / 2], [e + pad / 2, n + pad / 2]],
      {padding: Math.min(60, Math.floor(Math.min(width, height) * 0.08))}
    );
    return Object.assign(base, {
      longitude: fitted.longitude, latitude: fitted.latitude,
      zoom: Math.min(fitted.zoom, 15),
    });
  } catch (err) {
    return base;
  }
}

// Read before the first camera: a link that asks for a flat map has to get
// one, and a view state built from the default and corrected afterwards is
// a frame of the wrong thing plus a jump.
hashLock = true;
const RESTORED = readHash();
hashLock = false;
let VIEW = fitView();
const DECK = new deck.DeckGL({
  container: 'map',
  mapStyle: SPEC.basemap,
  initialViewState: VIEW,
  controller: true,
  // Clicks are aimed by hand, and half the things worth clicking here are
  // thin: a span is two pixels wide and a risk corridor can be narrower
  // than a fingertip. At deck's default radius of zero, picking one is a
  // test of aim rather than of intent - DECK.pickObject at radius 0
  // returned nothing on a corridor the cursor was visibly inside.
  pickingRadius: 5,
  layers: [],
  onClick: info => { onPick(info); },
  onViewStateChange: ({viewState}) => {
    // Remembered, not just measured. Changing the basemap re-seats
    // maplibre and deck re-applies initialViewState, so without this the
    // reader's pan and zoom are thrown away every time they change what is
    // underneath the data.
    VIEW = viewState;
    renderScale(viewState);
  },
  onHover: info => {
    const el = document.getElementById('coords');
    if (!el) return;
    const c = info && info.coordinate;
    el.textContent = c
      ? `${Math.abs(c[1]).toFixed(5)}°${c[1] >= 0 ? 'N' : 'S'}  ` +
        `${Math.abs(c[0]).toFixed(5)}°${c[0] >= 0 ? 'E' : 'W'}`
      : '\u00a0';
  },
  getTooltip: info => {
    const {layer, index} = info;
    if (index < 0 || !layer) return null;
    const rspec = SPEC.layers.find(s => s.id === layer.id && s.kind === 'raster');
    if (rspec) {
      const codes = rspec.codesArray || (rspec.codesArray = unpack(rspec.codes));
      // BitmapLayer reports where in the image the cursor is, in [0, 1]
      // from the top-left, which is the only way to get back to a cell.
      const uv = (info && info.bitmap && info.bitmap.uv) || null;
      if (!uv) return null;
      const col = Math.min(rspec.cols - 1, Math.floor(uv[0] * rspec.cols));
      const row = Math.min(rspec.rows - 1, Math.floor(uv[1] * rspec.rows));
      const code = codes[row * rspec.cols + col];
      if (code === 0) return null;
      const v = rspec.domain[0] + (code - 1) / (QUANT - 1) * (rspec.domain[1] - rspec.domain[0]);
      return {html: `<b>${rspec.name}</b><br/>${fmt(v, rspec.domain)} ${rspec.unit || ''}` +
                    `<br/><span style="opacity:.65">${rspec.pixelSizeM[0]} by ` +
                    `${rspec.pixelSizeM[1]} m pixel</span>`};
    }
    const spec = SPEC.layers.find(s => s.id === layer.id);
    if (spec && spec.values) {
      const v = unpack(spec.values)[index];
      return {html: `<b>${spec.name}</b><br/>${v.toFixed(3)} ${spec.unit || ''}`};
    }
    const hit = resolve(layer.id, index);
    if (!hit) return null;
    return {html: `<b>${hit.label}</b><br/>${fmt(hit.value, cube().domain)} ` +
                  `${cube().unit || ''}` +
                  `<br/><span style="opacity:.65">click for its history</span>`};
  },
});

// A scale bar has to be computed from the camera, not drawn once: zoom
// changes what a pixel is worth, and a bar that does not follow is worse
// than none. The rounding is to 1/2/5 so the number is readable rather
// than exact-and-ugly.
function niceDistance(m) {
  const pow = Math.pow(10, Math.floor(Math.log10(m)));
  const n = m / pow;
  return (n >= 5 ? 5 : n >= 2 ? 2 : 1) * pow;
}

function renderScale(vs) {
  const bar = document.getElementById('scalebar');
  if (!bar || !vs) return;
  // Meters per pixel in Web Mercator at this latitude and zoom.
  const mpp = 156543.03392 * Math.cos((vs.latitude * Math.PI) / 180) /
              Math.pow(2, vs.zoom);
  const target = niceDistance(mpp * 110);
  const px = Math.max(24, Math.round(target / mpp));
  const label = target >= 1000 ? `${(target / 1000).toLocaleString()} km`
                               : `${Math.round(target)} m`;
  bar.querySelector('i').style.width = px + 'px';
  bar.querySelector('b').textContent = label;
}

function draw() {
  // A stand-in steps aside once the thing it stood in for is drawn.
  const showsNetwork = CUBES.length && !!cube().network &&
                       (S.geometry === 'network' || S.geometry === 'both');
  const statics = STATIC.filter(spec => !(spec.standIn && showsNetwork));
  DECK.setProps({
    layers: [...statics.map(buildStatic), ...buildCubeLayers(), ...computeLayers()],
  });
}

// --------------------------------------------------------------- picking
// A picked index is an offset into whichever record array drew it, so the
// element it belongs to has to be recovered before anything can be said
// about it. Doing that here keeps every readout honest about which feature
// it is describing.
function resolve(layerId, index) {
  // A page can carry no cube at all - a plain choropleth, a point map - and
  // the tooltip still runs over whatever is there. Without this guard that
  // path dereferences an undefined cube and the whole handler throws, which
  // took out picking on every non-cube map the renderer produces.
  if (!CUBES.length) return null;
  const c = cube();
  if (!layerId.startsWith(c.id + '-')) return null;
  const rest = layerId.slice(c.id.length + 1);
  const [kind, suffix] = rest.split('-');
  const rec = kind === 'hex' ? records()
            : kind === 'pt' ? netRecords('point')
            : kind === 'sp' ? netRecords('segment') : null;
  if (!rec) return null;
  const from = suffix === 'now' ? rec.offsets[S.t] : 0;
  const i = from + index;
  if (i >= rec.cell.length) return null;
  const el = rec.cell[i];
  return {kind, element: el, value: decode(rec.code[i], c.domain), time: rec.time[i],
          label: labelFor(kind, el)};
}

function labelFor(kind, el) {
  if (!CUBES.length) return '';
  const c = cube();
  if (kind === 'hex') return `${level().cells[el]} · r${level().resolution}`;
  const net = c.network;
  if (kind === 'pt') {
    return (net && net.pointLabels && net.pointLabels[el]) || `structure ${el}`;
  }
  return (net && net.segmentLabels && net.segmentLabels[el]) || `span ${el}`;
}

// The series behind one element, for the readout. Reading it from the same
// codes the geometry was drawn from is deliberate: the chart and the cell
// cannot disagree, because there is only one array.
function seriesFor(kind, el) {
  const c = cube(), T = c.times.length;
  let arr, n;
  if (kind === 'hex') {
    const raw = rawLevel();
    arr = raw.codesArray || (raw.codesArray = unpack(raw.codes));
    n = raw.nCells;
  } else if (kind === 'pt') {
    arr = c.network.pointCodes.array || (c.network.pointCodes.array = unpack(c.network.pointCodes));
    n = c.network.nPoints;
  } else {
    arr = c.network.segmentCodes.array ||
          (c.network.segmentCodes.array = unpack(c.network.segmentCodes));
    n = c.network.nSegments;
  }
  const out = new Float64Array(T);
  for (let t = 0; t < T; t++) {
    const code = arr[t * n + el];
    out[t] = code === 0 ? NaN : decode(code, c.domain);
  }
  return out;
}

// ------------------------------------------------- what is where, and when
// Counts per step, cached per (model, level, floor). The transport strip
// draws from this, and it is the cheapest useful thing a cube can tell you:
// which steps are worth looking at, before you look at any of them.
const ACTIVITY = {};
function activity() {
  const key = `${cube().id}/${levelKey()}/${thresholdCode()}`;
  if (ACTIVITY[key]) return ACTIVITY[key];
  const rec = records(), T = nTimes(), n = level().nCells;
  const counts = new Float64Array(T);
  for (let t = 0; t < T; t++) counts[t] = (rec.offsets[t + 1] - rec.offsets[t]) / n;
  const peak = Math.max(...counts, 1e-9);
  const out = {share: counts, peak};
  ACTIVITY[key] = out;
  return out;
}

// What the stack has accumulated by each step.
//
// The volume is a picture of a quantity nobody can read off it: thirteen
// translucent slices do not add up by eye, and the one number an operator
// wants from a storm - how much has landed so far - is exactly the one the
// geometry hides. Summed over the drawn cells, so it answers for what is on
// screen rather than for the whole array, and reported as a share of the
// final total so "we are two thirds of the way through this" is readable
// without knowing the units.
const CUMULATIVE = {};
function cumulative() {
  const c = cube();
  const key = `${c.id}/${levelKey()}/${thresholdCode()}/${S.geometry}`;
  if (CUMULATIVE[key]) return CUMULATIVE[key];
  // In the network view, sum over whichever asset kind this model can
  // actually reach. Frost heave reaches towers and not conductors, so
  // summing spans reported "0% of the window" for a model that was in
  // fact running everywhere it applies.
  let rec = records(), over = 'drawn cells';
  if (S.geometry === 'network') {
    const spans = netRecords('segment');
    const pts = netRecords('point');
    const spanHas = spans && spans.cell.length > 0;
    rec = spanHas ? spans : pts;
    over = spanHas ? 'spans' : 'structures';
  } else if (S.geometry === 'raster') {
    over = 'drawn cells';
  }
  const T = nTimes();
  const per = new Float64Array(T);
  if (rec) {
    for (let t = 0; t < T; t++) {
      let sum = 0;
      for (let i = rec.offsets[t]; i < rec.offsets[t + 1]; i++) {
        sum += decode(rec.code[i], c.domain);
      }
      per[t] = sum;
    }
  }
  const cum = new Float64Array(T);
  let running = 0;
  for (let t = 0; t < T; t++) { running += per[t]; cum[t] = running; }
  const out = {per, cum, total: running || 1e-9, over};
  CUMULATIVE[key] = out;
  return out;
}

function renderCumulative() {
  const host = document.getElementById('cumulative');
  const label = document.getElementById('cum-val');
  if (!host) return;
  const c = cube();
  const {cum, total, over} = cumulative();
  const T = cum.length;
  const W = 240, H = 34, PAD = 2;
  const x = i => (T === 1 ? W / 2 : (i / (T - 1)) * W);
  const y = v => H - PAD - (v / total) * (H - 2 * PAD);

  // Drawn only as far as the stack stands, so the chart accretes with it.
  const upto = S.stackMode === 'all' ? T - 1 : S.t;
  let line = '', area = `M0 ${H} `;
  for (let i = 0; i <= upto; i++) {
    line += (i ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(cum[i]).toFixed(1) + ' ';
    area += `L${x(i).toFixed(1)} ${y(cum[i]).toFixed(1)} `;
  }
  area += `L${x(upto).toFixed(1)} ${H} Z`;
  const ghost = `M${x(0).toFixed(1)} ${y(cum[0]).toFixed(1)} ` +
    Array.from({length: T}, (_, i) => `L${x(i).toFixed(1)} ${y(cum[i]).toFixed(1)}`).join(' ');

  host.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img">
    <path d="${ghost}" fill="none" stroke="${SPEC.muted}" stroke-width="1"
          stroke-dasharray="2 3" opacity=".55" vector-effect="non-scaling-stroke"/>
    <path d="${area}" fill="${SPEC.accent}" opacity=".18"/>
    <path d="${line}" fill="none" stroke="${SPEC.accent}" stroke-width="1.8"
          stroke-linejoin="round" vector-effect="non-scaling-stroke"/>
    <circle cx="${x(upto).toFixed(1)}" cy="${y(cum[upto]).toFixed(1)}" r="2.8"
            fill="${SPEC.accent}"/>
  </svg>`;
  if (label) {
    const share = cum[upto] / total;
    label.textContent = `${fmtTotal(cum[upto])}${c.unit ? ' ' + c.unit : ''} accumulated · ` +
      `${(share * 100).toFixed(0)}% of the window · over ${over}`;
  }
}

function renderTimeline() {
  const host = document.getElementById('timeline');
  if (!host) return;
  const {share, peak} = activity();
  const T = share.length;
  const w = 100 / T;
  const bars = [];
  for (let t = 0; t < T; t++) {
    const h = Math.max(2, (share[t] / peak) * 100);
    const on = S.stackMode === 'all' ? true
             : S.stackMode === 'one' ? t === S.t : t <= S.t;
    bars.push(
      `<span class="bar${t === S.t ? ' now' : ''}" data-step="${t}" ` +
      `title="${cube().times[t]} · ${(share[t] * 100).toFixed(1)}% of cells above the floor" ` +
      `style="left:${t * w}%;width:${w}%;height:${h}%;opacity:${on ? 1 : 0.45}"></span>`);
  }
  host.innerHTML = bars.join('');
}

// ------------------------------------------------------ the pinned feature
// Everything known about one element, gathered once. The readout is the
// only place a reader gets a number rather than a color, so it is worth
// more than a value: the series it sits in, how it ranks against every
// other feature, what the other models say about the same place, and - for
// an asset - the number the grid would have handed it instead.
function dossier(kind, element) {
  const c = cube();
  const series = seriesFor(kind, element);
  const finite = Array.from(series).filter(isFinite);
  const cut = c.domain[0] + S.threshold * (c.domain[1] - c.domain[0]);
  const peakIdx = series.indexOf(Math.max(...finite));

  // Rank among peers of the same kind at this step, which turns a number
  // nobody can calibrate into a position in a population.
  const n = kind === 'hex' ? level().nCells
          : kind === 'pt' ? c.network.nPoints : c.network.nSegments;
  const arr = codesFor(kind);
  const mine = arr[S.t * n + element];
  let above = 0, present = 0;
  for (let i = 0; i < n; i++) {
    const v = arr[S.t * n + i];
    if (v === 0) continue;
    present++;
    if (v > mine) above++;
  }

  // The same place under every other model, at this step.
  const others = CUBES.map((other, i) => {
    if (i === S.model) return null;
    const on = other.levels[Math.min(S.level, other.levels.length - 1)];
    const width = kind === 'hex' ? on.nCells
                : kind === 'pt' ? (other.network ? other.network.nPoints : 0)
                : (other.network ? other.network.nSegments : 0);
    if (!width || element >= width) return null;
    const a = codesFor(kind, i, Math.min(S.level, other.levels.length - 1));
    if (!a) return null;
    const code = a[Math.min(S.t, other.times.length - 1) * width + element];
    return {name: other.name, value: code === 0 ? NaN : decode(code, other.domain),
            frac: code === 0 ? 0 : (code - 1) / (QUANT - 1)};
  }).filter(Boolean);

  // What the grid says about the cell this asset sits in. The gap between
  // the two is the aggregation, per feature, rather than as a claim.
  let grid = null;
  if (kind !== 'hex' && c.network && c.network.containing) {
    const map = c.network.containing[rawLevel().grid];
    if (map) {
      const which = kind === 'pt' ? map.points : map.segments;
      const idx = which.array || (which.array = unpack(which));
      const cell = idx[element];
      if (cell !== map.miss) {
        const hexCodes = codesFor('hex');
        const code = hexCodes[S.t * level().nCells + cell];
        grid = {cell: level().cells[cell], resolution: level().resolution,
                value: code === 0 ? NaN : decode(code, c.domain)};
      }
    }
  }

  return {
    series, finite, cut, peakIdx, now: series[S.t],
    aboveFloor: finite.filter(v => v >= cut).length,
    rank: above + 1, of: present, others, grid,
  };
}

// Where the grid and the assets disagree most, right now. Without this the
// comparison is only checkable one feature at a time, and the typical
// feature agrees - which is the finding, but it leaves a reader with no way
// to reach the cases that do not. Computed over the span set at the current
// step and level, which is a few hundred lookups.
const WORST = {};
function worstGap() {
  const c = cube();
  if (!c.network || !c.network.containing) return null;
  const key = `${c.id}/${levelKey()}/${S.t}`;
  if (WORST[key] !== undefined) return WORST[key];
  const map = c.network.containing[rawLevel().grid];
  if (!map) { WORST[key] = null; return null; }
  const idx = map.segments.array || (map.segments.array = unpack(map.segments));
  const spans = codesFor('sp');
  const hexes = codesFor('hex');
  const nS = c.network.nSegments, nH = level().nCells;
  let best = null;
  for (let i = 0; i < nS; i++) {
    const cell = idx[i];
    if (cell === map.miss) continue;
    const a = spans[S.t * nS + i], g = hexes[S.t * nH + cell];
    if (a === 0 || g === 0) continue;
    const gap = Math.abs(g - a);
    if (!best || gap > best.gap) {
      best = {span: i, gap,
              asset: decode(a, c.domain), grid: decode(g, c.domain)};
    }
  }
  WORST[key] = best;
  return best;
}

function codesFor(kind, modelIdx, levelIdx) {
  const c = modelIdx === undefined ? cube() : CUBES[modelIdx];
  if (kind === 'hex') {
    const list = (S.snap && c.corridorLevels && c.corridorLevels.length)
      ? c.corridorLevels : c.levels;
    const raw = list[Math.min(levelIdx === undefined ? S.level : levelIdx, list.length - 1)];
    return raw.codesArray || (raw.codesArray = unpack(raw.codes));
  }
  if (!c.network) return null;
  const payload = kind === 'pt' ? c.network.pointCodes : c.network.segmentCodes;
  return payload.array || (payload.array = unpack(payload));
}

function onPick(info) {
  if (!info || info.index < 0 || !info.layer) { S.pinned = null; renderReadout(); return; }
  if (info.layer.id.startsWith('compute-band-') && info.object) {
    selectBand(info.object.band);
    return;
  }
  // A structure symbol is drawn from its own row list rather than from
  // the record stream, so it carries the point index on the object
  // instead of in the index.
  if (info.object && info.object.i !== undefined) {
    const el = info.object.i;
    S.pinned = {kind: 'pt', element: el, label: labelFor('pt', el)};
    draw();
    renderReadout();
    return;
  }
  const hit = resolve(info.layer.id, info.index);
  if (!hit) { S.pinned = null; renderReadout(); return; }
  // The click landed on one slice, so that is the moment being asked about.
  // Leaving the clock where it was reports a different step's number under
  // the feature the reader just pointed at, which is simply the wrong answer.
  S.pinned = {kind: hit.kind, element: hit.element, label: hit.label};
  if (hit.time !== S.t) { setPlaying(false); S.t = hit.time; syncTime(); }
  draw();
  renderReadout();
}

function sparkline(series, domain) {
  const T = series.length;
  const W = 240, H = 56;
  const finite = Array.from(series).filter(isFinite);
  const lo = Math.min(domain[0], ...finite);
  const hi = Math.max(domain[1], ...finite);
  const PAD = 4;  // room for the marker, so nothing has to spill outside
  const x = i => (T === 1 ? W / 2 : (i / (T - 1)) * W);
  const y = v => H - PAD - ((v - lo) / (hi - lo || 1)) * (H - 2 * PAD);
  let d = '', open = false;
  for (let i = 0; i < T; i++) {
    if (!isFinite(series[i])) { open = false; continue; }
    d += (open ? 'L' : 'M') + x(i).toFixed(1) + ' ' + y(series[i]).toFixed(1) + ' ';
    open = true;
  }
  const cut = S.threshold * (domain[1] - domain[0]) + domain[0];
  const cutY = y(cut).toFixed(1);
  const nowX = x(S.t).toFixed(1);
  const nowV = series[S.t];
  const dot = isFinite(nowV)
    ? `<circle cx="${nowX}" cy="${y(nowV).toFixed(1)}" r="3.1" fill="${SPEC.accent}"/>` : '';
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img">
    <line x1="0" y1="${cutY}" x2="${W}" y2="${cutY}" stroke="${SPEC.muted}"
          stroke-dasharray="3 3" stroke-width="1" opacity=".6"/>
    <line x1="${nowX}" y1="0" x2="${nowX}" y2="${H}" stroke="${SPEC.accent}"
          stroke-width="1" opacity=".35"/>
    <path d="${d}" fill="none" stroke="${SPEC.accent}" stroke-width="1.8"
          stroke-linejoin="round" vector-effect="non-scaling-stroke"/>
    ${dot}
  </svg>`;
}

// 1st, 2nd, 3rd, 4th - and 11th through 13th, which are the reason this
// is a function rather than a lookup on the last digit.
function ordinal(n) {
  const t = n % 100;
  if (t >= 11 && t <= 13) return `${n}th`;
  return `${n}${['th', 'st', 'nd', 'rd'][n % 10] || 'th'}`;
}

function renderReadout() {
  const el = document.getElementById('readout');
  if (!el) return;
  if (!S.pinned) {
    el.classList.remove('on');
    document.body.classList.remove('pinned');
    return;
  }
  const c = cube();
  const d = dossier(S.pinned.kind, S.pinned.element);
  const unit = c.unit ? ' ' + c.unit : '';
  const pct = d.of ? Math.round((1 - (d.rank - 1) / Math.max(d.of - 1, 1)) * 100) : null;

  // A difference smaller than one quantization step is not a difference
  // this page can report. Printing "+0.000" for it claims a measurement
  // where there is only a rounding.
  const step = (c.domain[1] - c.domain[0]) / (QUANT - 1);
  let gridRow = '';
  if (d.grid) {
    const diff = d.grid.value - d.now;
    const tiny = Math.abs(diff) < step;
    const worst = worstGap();
    gridRow =
      `<h3>grid against asset</h3>` +
      `<div class="cmp"><span class="k">cell ${d.grid.cell.slice(0, 8)}…` +
      ` · r${d.grid.resolution}</span>` +
      `<span class="v">${fmt(d.grid.value, c.domain)}</span>` +
      (tiny
        ? `<span class="delta same">same</span></div>` +
          `<p class="muted">Agreeing to within the byte this page ships. ` +
          `Coarsen the grid and watch it come apart.</p>`
        : `<span class="delta ${diff > 0 ? 'over' : 'under'}">` +
          `${diff > 0 ? '+' : ''}${fmt(diff, c.domain)}</span></div>` +
          `<p class="muted">What the grid would hand this asset at the ` +
          `resolution on screen.</p>`) +
      (worst && worst.span !== S.pinned.element && worst.gap > 1
        ? `<p class="muted">Worst on the network at this step: ` +
          `<a href="#" data-jump="${worst.span}">span ${worst.span}</a>, ` +
          `grid ${fmt(worst.grid, c.domain)} against ${fmt(worst.asset, c.domain)}.</p>`
        : '');
  }

  const otherRows = d.others.length
    ? `<h3>the same place, every other model</h3>` + d.others.map(o =>
        `<div class="cmp"><span class="k">${o.name}</span>` +
        `<span class="track"><i style="width:${Math.round(o.frac * 100)}%"></i></span>` +
        `<span class="v">${isFinite(o.value) ? fmt(o.value) : '--'}</span></div>`).join('')
    : '';

  // What stands at this asset. Drawn with the same glyphs as the key, so
  // a reader who has learned the symbol on the left recognizes it here.
  let kitRow = '';
  const net = c.network;
  if (S.pinned.kind === 'pt' && net && net.pointBadges && net.badges) {
    const keys = net.pointBadges[S.pinned.element] || [];
    if (keys.length) {
      kitRow = '<h3>equipment on site</h3><div class="kit">' + keys.map(k => {
        const spec = net.badges[k];
        if (!spec) return '';
        const on = S.badges.has(k) ? ' class="on"' : '';
        return `<button data-kit="${k}"${on} title="${spec.title || spec.label}">` +
          '<svg viewBox="0 0 24 24" aria-hidden="true">' +
          `<path d="${spec.symbol}" fill="none" stroke="currentColor" ` +
          'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>' +
          `<span>${spec.label}</span></button>`;
      }).join('') + '</div>';
    }
  }

  el.innerHTML =
    `<button class="close" aria-label="close">&times;</button>` +
    `<h2>${S.pinned.label}</h2>` +
    `<p class="sub">${c.name} · ${c.times[S.t]}</p>` +
    `<p class="now">${fmt(d.now, c.domain)}${unit}</p>` +
    `<p class="stats">` +
    (pct === null ? '' :
      `<b>${ordinal(pct)} percentile</b> of ${d.of.toLocaleString()} at this step · `) +
    `peak ${fmt(Math.max(...d.finite), c.domain)} on ${c.times[d.peakIdx]} · ` +
    `mean ${fmt(d.finite.reduce((a, b) => a + b, 0) / (d.finite.length || 1), c.domain)} · ` +
    `${d.aboveFloor} of ${d.series.length} steps above the floor</p>` +
    sparkline(d.series, c.domain) +
    `<p class="axis"><span>${c.times[0]}</span><span>${c.times[c.times.length - 1]}</span></p>` +
    kitRow + gridRow + otherRows;
  el.classList.add('on');
  // The symbols in the dossier are the same control as the ones in the
  // key: seeing a reactor here and wanting the others is one click, not a
  // trip back to the panel to find the row again.
  el.querySelectorAll('[data-kit]').forEach(b =>
    b.addEventListener('click', () => toggleBadge(b.dataset.kit)));
  document.body.classList.add('pinned');
  el.querySelector('.close').addEventListener('click', () => {
    S.pinned = null;
    renderReadout();
  });
  const jump = el.querySelector('[data-jump]');
  if (jump) jump.addEventListener('click', ev => {
    ev.preventDefault();
    const span = Number(jump.dataset.jump);
    S.pinned = {kind: 'sp', element: span, label: labelFor('sp', span)};
    if (S.geometry === 'hex') setGeometryExternal('network');
    renderReadout();
    draw();
  });
}

// ------------------------------------------------------------- transport
let timer = null;
function tick() {
  S.t = (S.t + 1) % nTimes();
  syncTime();
  draw();
  renderReadout();
  // Deliberately not writing the hash here: playback would rewrite the
  // address bar every frame, and the step it happened to stop on is not a
  // state anyone chose. Pausing records it.
}
function setPlaying(on) {
  S.playing = on;
  const stackBtn = document.getElementById('stack');
  syncStackButtons();
  const btn = document.getElementById('play');
  if (btn) {
    btn.textContent = on ? '\u23f8' : '\u25b6';
    btn.setAttribute('aria-label', on ? 'pause' : 'play');
  }
  if (timer) { clearInterval(timer); timer = null; }
  if (on) timer = setInterval(tick, 1000 / S.fps);
  draw();
  if (!on) writeHash();
}

function syncStackButtons() {
  document.querySelectorAll('#stack button').forEach(b =>
    b.setAttribute('aria-pressed', String(b.dataset.stack === S.stackMode)));
}

function syncTime() {
  renderTimeline();
  renderCumulative();
  const slider = document.getElementById('time');
  const label = document.getElementById('step');
  if (slider) {
    // Models are not required to share a time axis, and a slider whose
    // range belongs to whichever cube happened to be first would silently
    // cap or overrun every other one.
    slider.max = String(nTimes() - 1);
    slider.value = String(S.t);
  }
  if (label) {
    label.textContent = S.stackMode === 'all'
      ? cube().times[S.t] + ' · all ' + nTimes()
      : S.stackMode === 'one'
        ? cube().times[S.t]
        : cube().times[S.t] + ' · ' + (S.t + 1) + ' of ' + nTimes();
  }
}

function syncMath() {
  const el = document.getElementById('math-body');
  if (!el) return;
  el.innerHTML = cube().math || '<p class="hint">No derivation shipped for this model.</p>';
}

function syncWhat() {
  const el = document.getElementById('model-what');
  if (el) el.textContent = cube().description || '';
}

function syncLevel() {
  const sel = document.getElementById('level');
  if (!sel) return;
  const levels = activeLevels();
  const lastGrid = levels.length - 1;
  sel.innerHTML = levels
    .map((l, i) => `<option value="${i}">r${l.resolution} · ` +
                   `${l.nCells.toLocaleString()} cells` +
                   `${i === lastGrid && !S.snap ? ' · native' : ''}</option>`).join('');
  S.level = Math.min(S.level, levels.length - 1);
  sel.value = String(S.level);
  const note = document.getElementById('coarse-note');
  if (note) {
    if (S.snap) {
      note.textContent =
        'Cells snapped to the conductor, three across — ' +
        `${levels[S.level].nCells.toLocaleString()} of them at this size. ` +
        'A corridor covers a few per cent of the area, ' +
        'which is why it reaches sizes a grid over the whole of it cannot.';
    } else if (S.level === lastGrid) {
      note.textContent = 'The resolution the model ran at. No aggregation.';
    } else {
      note.textContent =
        `Rolled up from r${levels[lastGrid].resolution} by ${cube().coarsenHow}, so a ` +
        `cell reports the ` +
        `${cube().coarsenHow === 'max' ? 'worst of its children' : 'average over its children'}.`;
    }
  }
}

function syncThreshold() {
  const out = document.getElementById('thr-val');
  if (!out) return;
  const c = cube();
  const cut = c.domain[0] + S.threshold * (c.domain[1] - c.domain[0]);
  const rec = records();
  const total = c.times.length * level().nCells;
  out.textContent = `above ${fmt(cut, c.domain)}${c.unit ? ' ' + c.unit : ''} · ` +
                    `${rec.cell.length.toLocaleString()} of ${total.toLocaleString()} drawn`;
}

// A raster page has a baked legend in the markup, so recoloring the map
// without recoloring it would leave the reader decoding against the wrong
// scale - which is worse than having no chooser at all.
function syncStaticLegend() {
  const panel = document.getElementById('legend');
  if (!panel) return;
  const spec = SPEC.layers.find(l => l.kind === 'raster');
  if (!spec) return;
  const l = lutFor(S.ramp);
  panel.querySelectorAll('.row').forEach((row, i, rows) => {
    const frac = (rows.length - 1 - i) / Math.max(rows.length - 1, 1);
    const code = 1 + Math.round(frac * (QUANT - 1));
    const hex = '#' + [0, 1, 2].map(k => l[code * 3 + k].toString(16).padStart(2, '0')).join('');
    const sw = row.querySelector('.sw');
    if (sw) sw.style.background = hex;
  });
}

function syncLegend() {
  const box = document.getElementById('legend-rows');
  if (!box) return;
  const c = cube();
  const l = lutFor(S.ramp);
  const rows = [];
  for (let i = 4; i >= 0; i--) {
    const frac = i / 4;
    const code = 1 + Math.round(frac * (QUANT - 1));
    const hex = '#' + [0, 1, 2].map(k => l[code * 3 + k].toString(16).padStart(2, '0')).join('');
    rows.push(`<div class="row"><span class="sw" style="background:${hex}"></span>` +
              `<span class="lbl">${fmt(decode(code, c.domain), c.domain)} ` +
              `${c.unit || ''}</span></div>`);
  }
  box.innerHTML = `<h2>${c.name}</h2>` + rows.join('');
}

function syncAll() {
  syncWhat(); syncMath(); syncLevel(); syncStackButtons();
  syncTime(); syncThreshold(); syncLegend();
  renderTimeline(); renderCumulative(); syncEquipment(); renderReadout(); draw();
  writeHash();
}

// The whole view is eight numbers, so it fits in a fragment. A reader who
// finds something is otherwise unable to show it to anyone - they can send
// the page, not the thing they saw on it.
function writeHash() {
  if (hashLock) return;
  const p = [S.model, S.level, S.geometry, S.ramp, S.t,
             S.stackMode, Math.round(S.threshold * 1000), S.view,
             S.snap ? 1 : 0];
  const next = '#' + p.join(',');
  if (location.hash !== next) history.replaceState(null, '', next);
}

function readHash() {
  const raw = (location.hash || '').replace(/^#/, '');
  if (!raw) return false;
  const p = raw.split(',');
  if (p.length < 7) return false;
  const model = Number(p[0]);
  if (!(model >= 0 && model < CUBES.length)) return false;
  S.model = model;
  // Not clamped yet: the ceiling depends on the snap flag, which is read
  // below, and the corridor goes finer than the grid does. Clamping here
  // against the grid's count made a link to a snapped r8 come back as r7.
  S.level = Math.max(Number(p[1]) || 0, 0);
  if (['hex', 'network', 'both', 'raster'].includes(p[2])) S.geometry = p[2];
  if (RAMPS[p[3]]) S.ramp = p[3];
  S.t = Math.min(Math.max(Number(p[4]) || 0, 0), nTimes() - 1);
  // Links written before the third mode existed carry 1 for isolated and
  // 0 for the finished stack. They still have to land somewhere sensible.
  S.stackMode = ['build', 'one', 'all'].includes(p[5]) ? p[5]
              : p[5] === '1' ? 'one' : 'all';
  S.threshold = Math.min(Math.max((Number(p[6]) || 0) / 1000, 0), 1);
  if (S.geometry === 'raster' && !cube().raster) S.geometry = 'hex';
  if ((S.geometry === 'network' || S.geometry === 'both') && !cube().network) {
    S.geometry = 'hex';
  }
  if (['cube', 'flat'].includes(p[7])) S.view = p[7];
  S.snap = p[8] === '1' && !!(cube().corridorLevels || []).length;
  S.level = Math.min(S.level, activeLevels().length - 1);
  return true;
}

function resetView() {
  VIEW = Object.assign({}, fitView(), {
    pitch: S.view === 'flat' ? 0 : SPEC.view.pitch,
    bearing: S.view === 'flat' ? 0 : SPEC.view.bearing,
    transitionDuration: 420,
  });
  DECK.setProps({initialViewState: VIEW});
  renderScale(VIEW);
}

(function wire() {
  // Basemap and ramp are map furniture, not cube furniture, so they are
  // wired before the early return for a page that has no time axis.
  const basemapSel = document.getElementById('basemap');
  if (basemapSel) basemapSel.addEventListener('change', () => {
    DECK.setProps({
      mapStyle: SPEC.basemaps[basemapSel.value] || null,
      initialViewState: Object.assign({}, VIEW, {transitionDuration: 0}),
    });
    // maplibre repaints asynchronously; the scale bar is ours to keep.
    renderScale(VIEW);
  });
  const rampSel = document.getElementById('ramp');
  if (!CUBES.length) {
    if (rampSel) rampSel.addEventListener('change', () => {
      S.ramp = rampSel.value;
      syncStaticLegend();
      draw();
    });
    draw();
    renderScale(VIEW);
    return;
  }
  // A pinned feature is a question the reader asked - "what is happening
  // here" - and most controls do not invalidate it. Dropping it on every
  // change made the readout feel like it was fighting the panel, so it is
  // dropped only where the identifier it holds genuinely stops meaning
  // anything, and checked for range where it survives.
  function keepPin() {
    if (!S.pinned) return;
    const c = cube();
    const n = S.pinned.kind === 'hex' ? level().nCells
            : S.pinned.kind === 'pt' ? (c.network ? c.network.nPoints : 0)
            : (c.network ? c.network.nSegments : 0);
    if (S.pinned.element >= n) { S.pinned = null; return; }
    S.pinned.label = labelFor(S.pinned.kind, S.pinned.element);
  }

  const model = document.getElementById('model');
  if (model) model.addEventListener('change', () => {
    S.model = Number(model.value);
    if (S.snap && !(cube().corridorLevels || []).length) S.snap = false;
    S.level = Math.min(S.level, activeLevels().length - 1);
    S.t = Math.min(S.t, nTimes() - 1);
    // The models here share a grid and a network, so the same cell or span
    // under a different model is exactly the comparison worth keeping.
    keepPin();
    const ok = S.geometry === 'hex'
      || (S.geometry === 'raster' && cube().raster)
      || (S.geometry !== 'raster' && cube().network);
    if (!ok) setGeometry('hex');
    syncAll();
  });
  function setSnap(on) {
    if (S.snap === on) return;
    // Hold the cell size across the toggle where the other set has it, so
    // snapping is a change of extent and not secretly a change of scale.
    const want = (activeLevels()[S.level] || {}).resolution;
    S.snap = on;
    const list = activeLevels();
    const match = list.findIndex(l => l.resolution === want);
    S.level = match >= 0 ? match : Math.min(S.level, list.length - 1);
    if (S.pinned && S.pinned.kind === 'hex') S.pinned = null;
    document.querySelectorAll('#snap button').forEach(b =>
      b.setAttribute('aria-pressed', String((b.dataset.snap === '1') === on)));
    syncAll();
  }
  document.querySelectorAll('#snap button').forEach(b =>
    b.addEventListener('click', () => setSnap(b.dataset.snap === '1')));

  // ---------------------------------------------------------- the model
  const runBtn = document.getElementById('compute-run');
  if (runBtn && typeof platCompute === 'function') {
    document.body.classList.add('has-compute');
    const readParams = () => {
      const out = {};
      document.querySelectorAll('#compute [data-param]').forEach(el => {
        out[el.dataset.param] = Number(el.value);
        const o = document.getElementById('cpv-' + el.dataset.param);
        if (o) o.textContent = el.value;
      });
      return out;
    };
    const markStale = () => {
      COMPUTE.stale = true;
      const st = document.getElementById('compute-state');
      if (st && COMPUTE.bands.length) st.textContent = 'parameters changed';
    };
    document.querySelectorAll('#compute [data-param]').forEach(el => {
      el.addEventListener('input', () => { readParams(); markStale(); });
    });
    document.querySelectorAll('#compute [data-bit]').forEach(b => {
      b.addEventListener('click', () => {
        const key = b.dataset.bit;
        const hidden = document.querySelector(`#compute input[data-param="${key}"]`);
        if (!hidden) return;
        const bit = 1 << Number(b.dataset.value);
        let mask = Number(hidden.value) ^ bit;
        // Never empty. A model asked to run on nothing has no answer, and
        // silently re-running the previous set would be worse than
        // refusing the click.
        if (!mask) return;
        hidden.value = mask;
        b.setAttribute('aria-pressed', String(!!(mask & bit)));
        readParams();
        markStale();
        run();
      });
    });
    document.querySelectorAll('#compute [data-choice]').forEach(b => {
      b.addEventListener('click', () => {
        const key = b.dataset.choice;
        document.querySelectorAll(`#compute [data-choice="${key}"]`).forEach(o =>
          o.setAttribute('aria-pressed', String(o === b)));
        const hidden = document.querySelector(`#compute input[data-param="${key}"]`);
        if (hidden) hidden.value = b.dataset.value;
        readParams();
        markStale();
        // A discrete choice is a different question, not a nudge to the
        // same one, so it re-runs rather than waiting to be told again.
        run();
      });
    });
    const run = () => {
      const st = document.getElementById('compute-state');
      runBtn.disabled = true;
      if (st) st.textContent = 'running…';
      // Yield once so the disabled button and the label actually paint
      // before a synchronous model blocks the thread for a second.
      setTimeout(() => {
        const t0 = performance.now();
        let res = null, err = null;
        try {
          res = platCompute(computeCtx(), readParams());
        } catch (e) {
          err = e;
        }
        const ms = Math.round(performance.now() - t0);
        if (err) {
          if (st) st.textContent = 'failed';
          const out = document.getElementById('compute-out');
          if (out) out.innerHTML = `<p class="hint">${String(err.message || err)}</p>`;
          runBtn.disabled = false;
          return;
        }
        COMPUTE.bands = (res.bands || []).map(b => Object.assign({}, b, {
          rings: dissolve(b.cells),
        }));
        COMPUTE.assets = res.assets || null;
        COMPUTE.points = (res.assets && res.assets.points)
          ? new Set(res.assets.points) : null;
        COMPUTE.badgeRows = (res.assets && res.assets.badgeRows) || null;
        COMPUTE.stale = false;
        COMPUTE.stamp = (COMPUTE.stamp || 0) + 1;
        renderComputeOut(res, ms);
        renderReport(res);
        syncEquipment();
        if (st) st.textContent = `${ms} ms`;
        runBtn.disabled = false;
        draw();
      }, 16);
    };
    runBtn.addEventListener('click', run);
    const paramsBox = document.querySelector('#compute .params');
    const paramsHead = document.getElementById('compute-params-head');
    if (paramsBox && paramsHead) {
      paramsHead.addEventListener('click', () => {
        const open = paramsBox.style.display === 'none';
        paramsBox.style.display = open ? '' : 'none';
        paramsHead.setAttribute('aria-expanded', String(open));
      });
    }
    readParams();
    if (SPEC.computeAuto) run();
  }

  document.querySelectorAll('#equipment [data-badge]').forEach(b =>
    b.addEventListener('click', () => toggleBadge(b.dataset.badge)));
  const equipClear = document.getElementById('equip-clear');
  if (equipClear) equipClear.addEventListener('click', () => {
    S.badges.clear();
    syncEquipment();
    draw();
    renderReadout();
  });
  syncEquipment();

  const lvl = document.getElementById('level');
  if (lvl) lvl.addEventListener('change', () => {
    S.level = Number(lvl.value);
    // A hex index is resolution-specific: cell 400 at r9 and cell 400 at r8
    // are unrelated, and silently renaming one to the other would be a lie
    // about which feature is being described. Structures and spans are not
    // indexed by the grid and survive.
    if (S.pinned && S.pinned.kind === 'hex') S.pinned = null;
    keepPin();
    syncAll();
  });
  const ramp = document.getElementById('ramp');
  if (ramp) ramp.addEventListener('change', () => {
    S.ramp = ramp.value; syncLegend(); draw(); writeHash();
  });

  setGeometryExternal = function setGeometry(g) {
    S.geometry = g;
    const shows = k => (k === 'hex' ? (g === 'hex' || g === 'both')
                                    : (g === 'network' || g === 'both'));
    if (S.pinned && !shows(S.pinned.kind)) S.pinned = null;
    document.querySelectorAll('#geometry button').forEach(b =>
      b.setAttribute('aria-pressed', String(b.dataset.geometry === g)));
    syncAll();
  };
  const setGeometry = setGeometryExternal;
  document.querySelectorAll('#geometry button').forEach(b =>
    b.addEventListener('click', () => setGeometry(b.dataset.geometry)));

  function setView(v) {
    if (S.view === v) return;
    S.view = v;
    document.querySelectorAll('#view button').forEach(b =>
      b.setAttribute('aria-pressed', String(b.dataset.view === v)));
    // Flat means the camera flattens too, or the reader is looking at a
    // 2-D map through a 3-D lens and every cell is a trapezoid.
    resetView();
    syncAll();
  }
  document.querySelectorAll('#view button').forEach(b =>
    b.addEventListener('click', () => setView(b.dataset.view)));

  const basemap = basemapSel;

  const time = document.getElementById('time');
  if (time) {
    time.max = String(nTimes() - 1);
    time.addEventListener('input', () => {
      S.t = Number(time.value);
      setPlaying(false);
      syncTime(); draw(); renderReadout(); writeHash();
    });
  }
  const play = document.getElementById('play');
  if (play) play.addEventListener('click', () => setPlaying(!S.playing));
  const speed = document.getElementById('speed');
  if (speed) speed.addEventListener('input', () => {
    S.fps = Number(speed.value);
    document.getElementById('speed-val').textContent = S.fps + ' steps/s';
    if (S.playing) setPlaying(true);
  });
  function syncStack() { syncStackButtons(); }
  document.querySelectorAll('#stack button').forEach(b =>
    b.addEventListener('click', () => {
      S.stackMode = b.dataset.stack;
      syncStackButtons(); syncTime(); renderTimeline(); renderCumulative();
      draw(); writeHash();
    }));
  syncStack();

  const strip = document.getElementById('timeline');
  if (strip) strip.addEventListener('click', e => {
    const bar = e.target.closest('.bar');
    if (!bar) return;
    setPlaying(false);
    S.t = Number(bar.dataset.step);
    syncTime(); draw(); renderReadout(); writeHash();
  });

  const thr = document.getElementById('threshold');
  if (thr) thr.addEventListener('input', () => {
    S.threshold = Number(thr.value) / 1000;
    // The readout counts steps above the floor, so moving the floor without
    // redrawing it leaves a number on screen that is simply wrong.
    syncThreshold(); draw(); renderReadout(); writeHash();
  });
  document.addEventListener('keydown', e => {
    if (e.target && /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    if (e.key === 'r' || e.key === 'R') { resetView(); return; }
    if (e.key === ' ') { e.preventDefault(); setPlaying(!S.playing); }
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      setPlaying(false);
      const d = e.key === 'ArrowRight' ? 1 : -1;
      S.t = Math.min(Math.max(S.t + d, 0), nTimes() - 1);
      syncTime(); draw(); renderReadout(); writeHash();
    }
  });

  // State was read before the camera was built; this is only the DOM
  // catching up with it.
  if (RESTORED) {
    if (model) model.value = String(S.model);
    if (ramp) ramp.value = S.ramp;
    if (thr) thr.value = String(Math.round(S.threshold * 1000));
    document.querySelectorAll('#geometry button').forEach(b =>
      b.setAttribute('aria-pressed', String(b.dataset.geometry === S.geometry)));
    document.querySelectorAll('#view button').forEach(b =>
      b.setAttribute('aria-pressed', String(b.dataset.view === S.view)));
    document.querySelectorAll('#snap button').forEach(b =>
      b.setAttribute('aria-pressed', String((b.dataset.snap === '1') === S.snap)));
    syncStackButtons();
  }
  syncAll();
  renderScale(VIEW);
  wireFolds();
})();
</script>
</body>
</html>
"""


def _view_state(
    bounds: tuple[float, float, float, float] | None,
    *,
    pitch: float = 0.0,
    altitude_m: float = 0.0,
) -> dict[str, Any]:
    """Frame the data. A map that opens on the wrong continent reads as broken.

    ``pitch`` is tilted for a space-time cube, because a stack of slices seen
    from directly overhead is indistinguishable from a single map.

    ``altitude_m`` is the height of the tallest thing being drawn. A cube is
    not flat, and under a tilted camera its height takes up horizontal room:
    a stack standing 15 km tall reaches about ``15 * tan(52 deg)`` = 19 km
    across the screen, which on a 14 km circuit is more than the footprint
    itself. Fitting to the footprint alone therefore frames the bottom slice
    correctly and runs the top of the volume off the edge of the window.
    """
    if bounds is None:
        return {"longitude": -98.0, "latitude": 39.5, "zoom": 3.2, "pitch": pitch, "bearing": 0}
    west, south, east, north = bounds
    import math

    bearing = -22.0 if pitch else 0.0
    span = max(east - west, north - south, 1e-4)
    lean_deg = 0.0
    if altitude_m > 0 and pitch > 0:
        # Degrees of latitude the stack leans across at this tilt.
        lean_deg = altitude_m * math.tan(math.radians(pitch)) / 111_320.0
        span += lean_deg
    # Web Mercator doubles scale per zoom level, so fitting a span is
    # logarithmic in it - but the constant is not free, and the previous
    # version dropped it. At zoom z the whole world is 256 * 2**z pixels
    # wide, so a viewport of W pixels shows 360 * W / (256 * 2**z) degrees.
    # Omitting W assumes a 256 pixel window and under-zooms every map by
    # log2(W / 256) - about three and a half levels on a laptop, which is
    # how a 14 km circuit came out framed inside a 150 km view.
    #
    # The viewport is not knowable when a static page is written, so it is
    # assumed. VIEWPORT_PX is deliberately on the small side: guessing
    # narrow zooms out and shows context, guessing wide crops the data, and
    # only one of those is recoverable by the reader.
    zoom = math.log2(360.0 * VIEWPORT_PX / (256.0 * span))
    # Half a level of margin so the outermost features are never flush
    # against the viewport edge.
    zoom = max(1.0, min(15.0, zoom - 0.5))
    # The camera looks at the center of the ground footprint. Nudging it
    # along the lean to "recenter the volume" was tried and is wrong: under
    # a 52 degree pitch the near edge of the screen sits far closer to the
    # camera than the center does, so moving the target toward the far field
    # drops the data into the magnified near field and the view ends up
    # inside the cube. The lean is paid for in the span above, which zooms
    # out symmetrically, and that is the whole of the correction.
    lon_c, lat_c = (west + east) / 2, (south + north) / 2
    return {
        "longitude": lon_c,
        "latitude": lat_c,
        "zoom": round(zoom, 2),
        "pitch": pitch,
        "bearing": bearing,
    }


def _lean_degrees(cube_layers: list[Layer], pitch: float) -> float:
    """Degrees of latitude the tallest cube leans across at ``pitch``.

    A cube is not flat, and under a tilted camera its height takes up
    horizontal room. Fitting to the ground footprint alone frames the bottom
    slice correctly and runs the top of the volume off the edge.
    """
    import math

    if not cube_layers:
        return 0.0
    tallest = max(
        lay.base_altitude_m + lay.slice_height_m * (lay.frame.n_times - 1) for lay in cube_layers
    )
    return tallest * math.tan(math.radians(pitch)) / 111_320.0


def _layer_spec(
    layer: Layer,
    grids: dict[str, dict[str, Any]] | None = None,
    networks: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    base = {
        "id": _slug(layer.name),
        "name": layer.name,
        "visible": layer.visible,
        "pickable": layer.pickable,
    }
    if isinstance(layer, HexLayer):
        payload = layer.frame.to_gpu_payload(layer.colors())
        return {
            **base,
            "kind": "hex",
            **payload,
            "elevation": layer.elevation,
            "elevationScale": layer.elevation_scale,
            "stroke": layer.stroke,
        }
    if isinstance(layer, CubeLayer):
        import h3
        import numpy as np

        from plat.data import QUANTIZE_LEVELS, encode, quantize

        # Values rather than colors, one byte each. Shipping the ramp applied
        # would freeze three choices into the file - the palette, the
        # threshold and the resolution - and each of those is a question the
        # reader is better placed to answer than the author. A byte per
        # (time, cell) is also smaller than a pre-colored record by an order
        # of magnitude, which is what makes several resolutions affordable
        # in one page rather than a reason to pick one and defend it.
        domain = tuple(float(x) for x in layer.scale.domain)
        # Ring geometry and cell ids belong to the resolution, not to the
        # model drawn on it. Six models over one grid shipped six identical
        # copies of both, which on the circuit this was built for was 1.2 MB
        # of the 2.5 MB page. They are interned here and referenced by
        # digest instead, so a seventh model costs its values and nothing
        # else.
        import hashlib

        registry = grids if grids is not None else {}
        levels = []
        for resolution, frame in layer.levels():
            ids = [str(c) for c in frame.cells]
            key = hashlib.sha1("\u0000".join(ids).encode()).hexdigest()[:16]
            if key not in registry:
                rings = frame.boundaries()
                registry[key] = {
                    "resolution": int(resolution),
                    "nCells": int(frame.n_cells),
                    "cells": ids,
                    "rings": encode(rings.reshape(len(rings), -1), "float32"),
                    "ringLength": int(rings.shape[1]),
                }
            levels.append(
                {
                    "resolution": int(resolution),
                    "nCells": int(frame.n_cells),
                    "grid": key,
                    "codes": encode(quantize(frame.values, domain).ravel(), "uint8"),
                }
            )
        corridor_levels = []
        for res, cf in sorted((layer.corridors or {}).items()):
            ids = [str(c) for c in cf.cells]
            key = hashlib.sha1("\u0000".join(ids).encode()).hexdigest()[:16]
            if key not in registry:
                rings = cf.boundaries()
                registry[key] = {
                    "resolution": int(res),
                    "nCells": int(cf.n_cells),
                    "cells": ids,
                    "rings": encode(rings.reshape(len(rings), -1), "float32"),
                    "ringLength": int(rings.shape[1]),
                }
            corridor_levels.append(
                {
                    "resolution": int(res),
                    "nCells": int(cf.n_cells),
                    "grid": key,
                    "codes": encode(quantize(cf.values, domain).ravel(), "uint8"),
                }
            )

        network = None
        if layer.network is not None:
            net = layer.network
            # Which grid cell contains each asset, per resolution. This is
            # what lets a reader click one span and see both numbers - its
            # own, and the one the grid would have handed it - instead of
            # taking the page's word for what the aggregation costs. The
            # sentinel is the cell count, meaning "off the grid", because
            # an asset outside the covered area has no cell rather than
            # cell zero.
            mids = net.midpoints()
            containing = {}
            # Keyed by the cell set rather than by resolution, because a
            # corridor and a grid can share a resolution and hold entirely
            # different cells - looking one up by "r8" would hand an asset
            # an index into the wrong array.
            cellsets = [(lv["grid"], lv["resolution"]) for lv in levels + corridor_levels]
            for key, resolution in cellsets:
                if key in containing:
                    continue
                index = {c: i for i, c in enumerate(registry[key]["cells"])}
                miss = registry[key]["nCells"]

                def lookup(lon, lat, index=index, miss=miss, resolution=resolution):
                    try:
                        return index.get(
                            h3.latlng_to_cell(float(lat), float(lon), resolution), miss
                        )
                    except Exception:
                        return miss

                containing[key] = {
                    "points": encode(
                        np.asarray(
                            [
                                lookup(lo, la)
                                for lo, la in zip(net.point_lon, net.point_lat, strict=True)
                            ],
                            dtype=np.uint32,
                        ),
                        "uint32",
                    ),
                    "segments": encode(
                        np.asarray([lookup(m[0], m[1]) for m in mids], dtype=np.uint32),
                        "uint32",
                    ),
                    "miss": int(miss),
                }
            # Geometry, identity and the cell lookup belong to the network,
            # not to the model drawn on it. Six models over one circuit were
            # shipping six copies of the routes, the labels and the
            # containing-cell maps - 637 KB of a 1.73 MB page, against
            # 109 KB of actual values. Interned by digest, like the grids.
            shared = {
                "nPoints": net.n_points,
                "nSegments": net.n_segments,
                "pointLon": encode(net.point_lon.astype("float32"), "float32"),
                "pointLat": encode(net.point_lat.astype("float32"), "float32"),
                "segments": [s.tolist() for s in net.segments],
                "pointLabels": None
                if net.point_labels is None
                else [str(x) for x in net.point_labels],
                "segmentLabels": None
                if net.segment_labels is None
                else [str(x) for x in net.segment_labels],
                # Widths and badges describe the asset, not the model on it,
                # so they intern with the geometry rather than shipping once
                # per hazard.
                "pointWidth": None
                if net.point_width is None
                else [round(float(x), 3) for x in net.point_width],
                "segmentWidth": None
                if net.segment_width is None
                else [round(float(x), 3) for x in net.segment_width],
                "badges": net.badges or None,
                # ``size_m`` is the caller's spelling; the viewer reads
                # ``sizeM`` like every other number on the wire.
                "symbols": None
                if not net.symbols
                else {
                    k: {
                        **{kk: vv for kk, vv in spec.items() if kk != "size_m"},
                        **({"sizeM": spec["size_m"]} if spec.get("size_m") else {}),
                    }
                    for k, spec in net.symbols.items()
                },
                "pointSymbols": None if net.point_symbols is None else list(net.point_symbols),
                "pointBadges": None
                if net.point_badges is None
                else [list(b) for b in net.point_badges],
                "containing": containing,
            }
            registry_n = networks if networks is not None else {}
            nkey = hashlib.sha1(
                json.dumps(
                    [
                        shared["nPoints"],
                        shared["nSegments"],
                        shared["pointLon"]["b64"],
                        shared["pointLat"]["b64"],
                        shared["pointLabels"],
                        shared["segmentLabels"],
                        shared["pointWidth"],
                        shared["segmentWidth"],
                        shared["pointBadges"],
                        sorted(shared["badges"] or {}),
                        shared["pointSymbols"],
                        sorted(shared["symbols"] or {}),
                    ],
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()[:16]
            registry_n.setdefault(nkey, shared)
            network = {
                "ref": nkey,
                "nPoints": net.n_points,
                "nSegments": net.n_segments,
                "pointCodes": encode(quantize(net.point_values, domain).ravel(), "uint8"),
                "segmentCodes": encode(quantize(net.segment_values, domain).ravel(), "uint8"),
            }
        raster = None
        if layer.raster is not None:
            raster = {
                "rows": layer.raster.rows,
                "cols": layer.raster.cols,
                "bbox": list(layer.raster.bounds()),
                "codes": encode(quantize(layer.raster.values, domain).ravel(), "uint8"),
                "smooth": False,
                "pixelSizeM": [round(v, 1) for v in layer.raster.pixel_size_m()],
            }
        span = domain[1] - domain[0]
        return {
            **base,
            "kind": "cube",
            "unit": layer.unit,
            "description": layer.description,
            "math": layer.math,
            "levels": levels,
            "corridorLevels": corridor_levels,
            "network": network,
            "raster": raster,
            "domain": list(domain),
            "times": [str(t) for t in layer.frame.times],
            "sliceHeight": layer.slice_height_m,
            "baseAltitude": layer.base_altitude_m,
            "alpha": int(layer.opacity * 255),
            "coarsenHow": layer.coarsen_how,
            # The layer's threshold becomes the control's starting position
            # rather than a filter already applied to the payload, so a
            # reader can lower it and see what the default hid.
            "threshold": 0.0
            if span <= 0
            else max(0.0, min(1.0, (layer.threshold - domain[0]) / span)),
            "quantLevels": QUANTIZE_LEVELS,
        }
    if isinstance(layer, RasterLayer):
        from plat.data import QUANTIZE_LEVELS, encode, quantize

        # Values, not pixels. A pre-colored raster cannot be recolored,
        # rethresholded, or read for a number under the cursor, and the
        # image the GPU wants is cheap to build in the browser from one
        # byte per cell. Row 0 is the northern edge, which is both the
        # platform's convention and the one BitmapLayer expects.
        domain = tuple(float(x) for x in layer.scale.domain)
        frame = layer.frame
        return {
            **base,
            "kind": "raster",
            "unit": layer.unit,
            "description": layer.description,
            "rows": frame.rows,
            "cols": frame.cols,
            "bbox": list(frame.bounds()),
            "domain": list(domain),
            "codes": encode(quantize(frame.values, domain).ravel(), "uint8"),
            "times": None if frame.times is None else [str(t) for t in frame.times],
            "smooth": layer.smooth,
            "alpha": int(layer.opacity * 255),
            "pixelSizeM": [round(v, 1) for v in frame.pixel_size_m()],
            "quantLevels": QUANTIZE_LEVELS,
        }
    if isinstance(layer, PointLayer):
        from plat.data import encode

        point_colors = layer.colors()

        return {
            **base,
            "kind": "point",
            "positions": encode(layer.frame.positions(), "float32"),
            "radii": encode(layer.radii(), "float32"),
            "values": encode(layer.frame.values, "float32")
            if layer.frame.values is not None
            else None,
            "color": list(hex_to_rgba(layer.color, int(layer.opacity * 255))),
            "colors": encode(point_colors, "uint8") if point_colors is not None else None,
        }
    if isinstance(layer, PathLayer):
        return {
            **base,
            "kind": "path",
            "paths": [p.tolist() for p in layer.frame.paths],
            "color": list(hex_to_rgba(layer.color, int(layer.opacity * 255))),
            "width": layer.width_m,
            "standIn": bool(layer.stands_in_for_network),
            "values": None,
        }
    raise TypeError(f"deck renderer cannot draw {type(layer).__name__}")


def _slug(name: str) -> str:
    return name.lower().replace(" ", "-")


def _controls_html(layers: list[Layer]) -> str:
    """The panel. Only drawn when there is a time axis to move through.

    Every control here exposes a decision the renderer would otherwise make
    silently and permanently: which resolution the data is read at, what
    counts as present, which ramp carries magnitude, and whether the thing
    being looked at is the ground or the network strung across it. A static
    export has to answer all four for the reader. A viewer can ask.
    """
    cubes = [lay for lay in layers if isinstance(lay, CubeLayer)]
    if not cubes:
        # No time axis, but a basemap is not a cube feature. A map with no
        # way to change what is underneath it forces the author's choice of
        # reference on every reader, and the reference is half of what a
        # shaded field gets judged against.
        rasters = [lay for lay in layers if isinstance(lay, RasterLayer)]
        shaded = [lay for lay in layers if isinstance(lay, (HexLayer, RasterLayer))]
        # A ramp chooser is only offered where it would work on everything
        # shaded. HexLayer ships colors already applied, so on a mixed page
        # the control would silently recolor half the map.
        ramp_group = ""
        if rasters and len(rasters) == len(shaded):
            options = "".join(f'<option value="{n}">{n}</option>' for n in _RAMP_NAMES)
            ramp_group = (
                '<div class="grp"><label for="ramp">color</label>'
                f'<select id="ramp">{options}</select></div>'
            )
        return (
            '<div class="plat-panel" id="controls">'
            "<h2>map</h2>" + ramp_group + '<div class="grp">'
            '<label for="basemap">basemap</label>'
            '<select id="basemap">'
            '<option value="muted">muted</option>'
            '<option value="detailed">detailed</option>'
            '<option value="none">none</option>'
            "</select></div></div>"
        )
    models = "".join(f'<option value="{i}">{c.name}</option>' for i, c in enumerate(cubes))
    model_group = (
        f'<div class="grp"><label for="model">model</label>'
        f'<select id="model">{models}</select></div>'
        if len(cubes) > 1
        else ""
    )
    has_corridor = any(getattr(c, "corridors", None) for c in cubes)
    snap_group = (
        '<div class="seg" id="snap" role="group" aria-label="cell extent">'
        '<button data-snap="0" aria-pressed="true">whole area</button>'
        '<button data-snap="1" aria-pressed="false">snap to line</button>'
        "</div>"
        if has_corridor
        else ""
    )
    has_net = any(c.network is not None for c in cubes)
    has_raster = any(c.raster is not None for c in cubes)
    geometry = ""
    if has_net or has_raster:
        buttons = ['<button data-geometry="hex" aria-pressed="true">hexes</button>']
        if has_raster:
            buttons.append('<button data-geometry="raster" aria-pressed="false">raster</button>')
        if has_net:
            buttons.append('<button data-geometry="network" aria-pressed="false">network</button>')
            buttons.append('<button data-geometry="both" aria-pressed="false">both</button>')
        geometry = (
            '<div class="grp"><label>geometry</label>'
            '<div class="seg" id="geometry" role="group" aria-label="geometry">'
            + "".join(buttons)
            + "</div>"
            + (
                '<p class="hint">The same model on three geometries: H3 cells, '
                "a regular raster where every pixel is the same size, and the "
                "network it was run at. The grid and the assets agree at native "
                "resolution and come apart as you coarsen, which is what the "
                "aggregation costs.</p></div>"
                if has_raster
                else '<p class="hint">The same model, run at the structures and '
                "along the spans instead of on the grid. At the resolution the "
                "model ran at the two agree closely. They come apart as you "
                "coarsen, and that gap is what the aggregation costs.</p></div>"
            )
        )
    ramp_options = "".join(f'<option value="{name}">{name}</option>' for name in _RAMP_NAMES)
    return (
        '<div class="plat-panel" id="controls">'
        "<h2>space-time cube</h2>" + model_group + '<p class="what" id="model-what"></p>'
        '<div class="grp"><label>view</label>'
        '<div class="seg" id="view" role="group" aria-label="view">'
        '<button data-view="cube" aria-pressed="true">cube</button>'
        '<button data-view="flat" aria-pressed="false">flat map</button>'
        "</div>"
        '<p class="hint">A volume answers when something happened. A flat map '
        "answers where it is now.</p></div>"
        '<div class="grp"><label for="level">resolution</label>'
        '<select id="level"></select>'
        + snap_group
        + '<p class="hint" id="coarse-note"></p></div>'
        + geometry
        + '<div class="grp"><label>time</label>'
        '<div id="timeline" title="share of cells above the floor, by step"></div>'
        '<div class="transport">'
        '<button id="play" aria-label="play">&#9654;</button>'
        '<span class="step" id="step"></span></div>'
        '<div class="seg" id="stack" role="group" aria-label="how much of the stack">'
        '<button data-stack="build" aria-pressed="true">build up</button>'
        '<button data-stack="one" aria-pressed="false">one step</button>'
        '<button data-stack="all" aria-pressed="false">all</button>'
        "</div>"
        '<p class="hint">Building up puts the step in focus on top of the stack, '
        "where nothing is drawn above it. A slice in the middle of a finished "
        "volume is behind every later one.</p>"
        '<div id="cumulative" title="accumulated to this step"></div>'
        '<p class="hint" id="cum-val"></p>'
        '<input type="range" id="time" min="0" value="0" step="1" aria-label="time step">'
        '<input type="range" id="speed" min="1" max="16" value="4" step="1" '
        'aria-label="playback speed">'
        '<p class="hint"><span id="speed-val">4 steps/s</span> · space plays, '
        "arrows step, <kbd>r</kbd> refits the view</p></div>"
        '<div class="grp"><label for="threshold">floor</label>'
        '<input type="range" id="threshold" min="0" max="1000" value="0" step="1" '
        'aria-label="value floor">'
        '<p class="hint" id="thr-val"></p>'
        '<p class="hint">A cube is mostly empty, and the floor is what makes it '
        "render at all. It is a control rather than a constant because it "
        "decides what the map claims exists.</p></div>"
        '<div class="grp"><label for="ramp">color</label>'
        f'<select id="ramp">{ramp_options}</select></div>'
        '<div class="grp"><label for="basemap">basemap</label>'
        '<select id="basemap">'
        '<option value="muted">muted</option>'
        '<option value="detailed">detailed</option>'
        '<option value="none">none</option>'
        "</select></div>"
        "</div>"
    )


def _readout_html(layers: list[Layer]) -> str:
    """Where a clicked feature reports its own history."""
    if not any(isinstance(lay, CubeLayer) for lay in layers):
        return ""
    return '<div class="plat-panel" id="readout"></div>'


def _math_html(layers: list[Layer]) -> str:
    """A home for whatever mathematics the models brought with them."""
    cubes = [lay for lay in layers if isinstance(lay, CubeLayer)]
    if not any(c.math for c in cubes):
        return ""
    return (
        '<div class="plat-panel" id="mathbox" data-fold="closed">'
        '<h2>mathematics</h2><div id="math-body"></div></div>'
    )


def _equipment_html(layers: list[Layer]) -> str:
    """The key for what resides at an asset, and the control for finding it.

    A legend that only names things is a lookup table. This one is also how
    a reader asks "where are the reactors" - the question an engineer
    actually arrives with - so each row is a button and the map answers by
    pulling those sites forward rather than by hiding the rest.
    """
    cubes = [lay for lay in layers if isinstance(lay, CubeLayer)]
    catalog: dict[str, dict] = {}
    for cube in cubes:
        net = cube.network
        if net is not None and net.badges and net.point_badges:
            for key, spec in net.badges.items():
                catalog.setdefault(key, spec)
    if not catalog:
        return ""
    rows = []
    for key, spec in catalog.items():
        title = str(spec.get("title") or spec["label"]).replace('"', "&quot;")
        rows.append(
            f'<button data-badge="{key}" aria-pressed="false" title="{title}">'
            '<svg viewBox="0 0 24 24" aria-hidden="true">'
            f'<path d="{spec["symbol"]}" fill="none" stroke="currentColor" '
            'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>'
            "</svg>"
            f'<span>{spec["label"]}</span><span class="n" data-count="{key}"></span>'
            "</button>"
        )
    return (
        '<div class="plat-panel" id="equipment" data-fold="closed">'
        "<h2>equipment</h2>"
        f'<div class="rows">{"".join(rows)}</div>'
        '<p class="foot" id="equip-note">Click a row to pull the assets holding it '
        'forward. <button type="button" id="equip-clear">clear</button></p>'
        "</div>"
    )


def _compute_html(compute: Compute | None) -> str:
    """The model panel: its knobs, its button, and where its answer lands."""
    if compute is None:
        return ""
    rows = []
    for p in compute.params:
        hint = f'<span class="ph">{p.hint}</span>' if p.hint else ""
        if p.choices and p.multi:
            mask = int(p.value)
            buttons = "".join(
                f'<button type="button" data-bit="{p.key}" data-value="{i}" '
                f'aria-pressed="{str(bool(mask >> i & 1)).lower()}">{name}</button>'
                for i, name in enumerate(p.choices)
            )
            rows.append(
                f'<div class="prow"><label>{p.label}</label>'
                f'<input type="hidden" data-param="{p.key}" value="{mask}">'
                f'<div class="seg multi">{buttons}</div>{hint}</div>'
            )
            continue
        if p.choices:
            buttons = "".join(
                f'<button type="button" data-choice="{p.key}" data-value="{i}" '
                f'aria-pressed="{str(i == int(p.value)).lower()}">{name}</button>'
                for i, name in enumerate(p.choices)
            )
            rows.append(
                f'<div class="prow"><label>{p.label}</label>'
                f'<input type="hidden" data-param="{p.key}" value="{int(p.value)}">'
                f'<div class="seg choice">{buttons}</div>{hint}</div>'
            )
            continue
        rows.append(
            f'<div class="prow"><label for="cp-{p.key}">{p.label}</label>'
            f'<input type="range" id="cp-{p.key}" data-param="{p.key}" '
            f'min="{p.low}" max="{p.high}" step="{p.step}" value="{p.value}">'
            f'<output id="cpv-{p.key}">{p.value:g}{p.unit}</output>{hint}</div>'
        )
    note = f'<p class="hint">{compute.note}</p>' if compute.note else ""
    return (
        '<div class="plat-panel" id="compute">'
        f"<h2>{compute.title}</h2>"
        '<h3 id="compute-params-head" role="button" tabindex="0" '
        'aria-expanded="true">parameters</h3>'
        f'<div class="params">{"".join(rows)}</div>'
        f'<button type="button" id="compute-run">{compute.button}</button>'
        '<span id="compute-state"></span>'
        f"{note}"
        '<div id="compute-out"></div>'
        '<div id="compute-report"></div>'
        '<div id="compute-select"></div>'
        "</div>"
    )


def _legend_html(legends: list[Legend], mode: str, has_cube: bool = False) -> str:
    """Static stops for fixed layers; a live container when a cube is present.

    A cube's legend cannot be baked, because the ramp and the model it
    describes are both chosen after the file is written. Leaving the panel
    out instead would be worse than a stale legend: a choropleth without one
    is decoration, and that is as true of a volume as of a map.
    """
    rows = []
    for legend in legends:
        rows.append(f"<h2>{legend.title}</h2>")
        for value, color in legend.stops:
            label = f"{value:,.3g} {legend.unit}".strip()
            rows.append(
                f'<div class="row"><span class="sw" style="background:{color}"></span>'
                f'<span class="lbl">{label}</span></div>'
            )
    if has_cube:
        rows.append('<div id="legend-rows"></div>')
    if not rows:
        return ""
    return '<div class="plat-panel" id="legend">' + "".join(rows) + "</div>"


def render(
    layers: list[Layer],
    *,
    title: str,
    subtitle: str = "",
    mode: str = "light",
    basemap: str = "auto",
    bounds: tuple[float, float, float, float] | None = None,
    legends: list[Legend] | None = None,
    compute: Compute | None = None,
) -> str:
    """Return a complete HTML document."""
    if mode not in ("light", "dark"):
        raise ValueError("mode must be 'light' or 'dark'")
    style = BASEMAPS[mode] if basemap == "auto" else BASEMAPS.get(basemap, basemap)

    grids: dict[str, dict[str, Any]] = {}
    networks: dict[str, dict[str, Any]] = {}
    cube_layers = [lay for lay in layers if isinstance(lay, CubeLayer)]

    # The catalog's own order is the priority order: the caller built it
    # deliberately, and inventing a second ranking here would mean guessing
    # at a discipline this module does not have.
    badge_order: list[str] = []
    for lay in cube_layers:
        net = getattr(lay, "network", None)
        for key in (getattr(net, "badges", None) or {}) if net else ():
            if key not in badge_order:
                badge_order.append(key)

    spec = {
        "layers": [_layer_spec(layer, grids, networks) for layer in layers],
        "grids": grids,
        "networks": networks,
        # A cube seen from overhead is just a map, so tilt when one is present.
        "view": _view_state(
            bounds,
            pitch=52.0 if cube_layers else 0.0,
            altitude_m=max(
                (
                    lay.base_altitude_m + lay.slice_height_m * (lay.frame.n_times - 1)
                    for lay in cube_layers
                ),
                default=0.0,
            ),
        ),
        "basemap": style,
        "basemaps": {k: v[mode] for k, v in VIEWER_BASEMAPS.items()},
        # The estimate above is a fallback. Fitting a bounding box needs the
        # viewport, which Python does not have and the browser does, so the
        # page refits on load - see fitView().
        "bounds": list(bounds) if bounds else None,
        # Degrees the tallest stack leans across under the tilt, for the
        # refit to leave room for.
        "lean": _lean_degrees(cube_layers, 52.0) if cube_layers else 0.0,
        # A dimmed slice has to stay legible as context without competing
        # with the one in focus; below about a tenth it reads as absent and
        # the cube stops being a cube.
        "fade": 0.14,
        "defaultRamp": _RAMP_NAMES[0],
        "accent": CATEGORICAL[mode][0],
        "muted": INK_MUTED[mode],
        "quantLevels": QUANTIZE_LEVELS,
        "pointRadius": 38.0,
        "spanWidth": 26.0,
        # A single-line symbol is read as a drawing, not as a data point,
        # so it is drawn in ink on the page's own surface rather than in
        # the ramp - otherwise the glyph competes with the hazard color it
        # is sitting on top of.
        "badgeInk": INK[mode],
        "badgeDim": INK_MUTED[mode],
        "badgeFace": SURFACE[mode],
        "badgeOnFace": CATEGORICAL[mode][0],
        "badgeOrder": badge_order,
        "computeAuto": bool(compute.auto_run) if compute else False,
        "accentRGB": list(hex_to_rgba(CATEGORICAL[mode][0])),
        "mutedRGB": list(hex_to_rgba(INK_MUTED[mode], 215)),
    }
    available = ramps(mode)
    ramp_payload = {name: list(available[name]) for name in _RAMP_NAMES}
    grid = "#e1e0d9" if mode == "light" else "#2c2c2a"
    subtitle_html = f"<p>{subtitle}</p>" if subtitle else ""

    return (
        _TEMPLATE.replace("__TITLE__", title)
        .replace("__SUBTITLE__", subtitle_html)
        .replace("__DECK__", DECK_VERSION)
        .replace("__H3__", H3_VERSION)
        .replace("__MAPLIBRE__", MAPLIBRE_VERSION)
        .replace("__SURFACE__", SURFACE[mode])
        .replace("__INK__", INK[mode])
        .replace("__MUTED__", INK_MUTED[mode])
        .replace("__GRID__", grid)
        .replace(
            "__LEGEND_HTML__",
            _legend_html(
                legends or [], mode, has_cube=any(isinstance(lay, CubeLayer) for lay in layers)
            ),
        )
        .replace("__CONTROLS_HTML__", _controls_html(layers))
        .replace("__READOUT_HTML__", _readout_html(layers))
        .replace("__EQUIPMENT_HTML__", _equipment_html(layers))
        .replace("__MATH_HTML__", _math_html(layers))
        .replace("__COMPUTE_HTML__", _compute_html(compute))
        .replace("__COMPUTE_JS__", compute.source if compute else "")
        .replace("__ACCENT__", CATEGORICAL[mode][0])
        .replace("__RAMPS__", json.dumps(ramp_payload, separators=(",", ":")))
        .replace("__SPEC__", json.dumps(spec, separators=(",", ":")))
    )
