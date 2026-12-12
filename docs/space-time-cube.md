# The space-time cube

A map answers *where*. Most of what gets drawn on one answers *where and
when*: a hazard index per cell per day, a price surface by hour, a forecast
by lead time. Flattening the time axis to fit a map is the step that makes a
product look authoritative and act useless, because the two questions an
operator actually has — when does this start, and is it still getting worse —
are both in the axis that was thrown away.

`CubeLayer` keeps it. Each time step becomes a translucent slice at its own
altitude and the stack is the volume.

```python
import plat

frame = plat.CubeFrame(cells, days, values)     # values is (n_times, n_cells)
cube = plat.CubeLayer(name="Galloping onset", frame=frame,
                      threshold=0.22, slice_height_m=1150.0)

m = plat.Map(title="Space-time cube", mode="dark")
m.add(cube, legend="onset")
m.save("cube.html")
```

The page opens tilted. A stack of slices seen from directly overhead is
indistinguishable from a single map, so `_view_state` pitches the camera to
52° and swings the bearing whenever a cube is present. There is nothing to
configure: a cube that opens flat is a bug, not a preference.

## The threshold is load-bearing

A full cube is `n_cells × n_times` polygons. The six models on the reference
page come to 154,000 at H3 resolution 9, which is a five-megabyte page and a
renderer that stutters. `threshold` drops cells whose value does not clear
it, per slice, and for a field that is mostly quiet most of the time that is
the difference between a cube that loads and one that does not.

Because the reduction decides what you see, `summary()` reports it rather
than leaving it implicit:

```python
>>> cube.summary()
{'type': 'cube', 'name': 'Galloping onset', 'cells': 478, 'times': 13,
 'drawn': 2493, 'dropped_by_threshold': 3721, 'occupancy': 0.4012, ...}
```

An occupancy near 1.0 means the threshold is doing nothing and the page will
be heavy. Near 0.0 means it is doing too much and the volume is mostly
empty. Neither is wrong; both are worth knowing before publishing.

## Resolution is a control, not a decision

The cost of a volume grows with cells *times* steps *times* models, which
used to mean picking one H3 resolution at build time and defending it. It
no longer does. Pass `resolutions` and the page ships several and lets the
reader move between them:

```python
plat.CubeLayer(
    name="Galloping onset",
    frame=plat.CubeFrame(cells_r9, days, values),
    resolutions=(7, 8),      # coarsest first; the frame's own r9 is always included
    coarsen_how="max",
)
```

Each level costs about a seventh of the one below it, so three levels are
roughly 1.16x the finest alone — cheap enough that there is no reason to
choose for the reader.

**`coarsen_how` is a claim, not a detail.** A parent cell has to report
*something* about its seven children, and the two defensible answers give
different pictures. `"max"` reports the hottest child, which is the
worst-case question a hazard asks and the only rule under which a cell that
looks quiet at r7 is genuinely quiet at r9. `"mean"` reports the average,
which is what a density or a rate wants and which hides one hot cell inside
six calm ones. The viewer names which one ran, because a reader who changes
resolution and watches the numbers move is owed the rule that moved them.

## The grid is not the asset

A grid can only tell you the hazard at your structures by handing each one
the number of whatever cell contains it. `NetworkCubeFrame` carries the
same model run at the structures and along the spans instead, and the
viewer toggles between them:

```python
plat.CubeLayer(
    name="Galloping onset",
    frame=grid_frame,
    network=plat.NetworkCubeFrame(
        bus_lon, bus_lat, values_at_structures,
        segments, values_along_spans, days,
    ),
)
```

How much the two differ is a measured quantity, not a rhetorical one. On
the distribution circuit this was built against, they agree to within about
0.2% of the model's range at the resolution the model ran at: the forcing
varies over terrain smoother than a 330 m hexagon, so a structure inside a
cell sees very nearly the cell's own conditions. Coarsen two levels and the
same comparison reaches **0.94 on a 0-to-1 onset scale** — a cell reporting
an onset no structure inside it experiences.

So the network view earns its place twice. It gives every structure and
span its own series, which is what ranking assets requires and what a cell
index cannot provide. And held against the grid while the resolution
changes, it shows what the aggregation costs rather than asserting that it
is small.

## Three geometries for one model

A model can carry up to three representations of itself, and the viewer
switches between them with the camera, the clock and the floor held fixed:

| geometry | what it is | what it is good at |
|---|---|---|
| hexes | H3 cells at any shipped resolution | neighborhood structure, roll-up |
| raster | a regular grid, equal-area pixels | comparing area without a projection argument |
| network | the structures and spans themselves | ranking assets, per-asset history |

**A raster is not a worse hexagon.** It is what a model that solves on a
grid actually produces, and converting it to cells to draw it throws away
the property it has that a vector layer does not: every pixel covers the
same ground, so area is comparable across the whole image without anyone
having to argue about the projection.

```python
plat.CubeLayer(
    name="Galloping onset",
    frame=grid_frame,                     # H3
    raster=plat.RasterFrame(              # the same model on a regular grid
        values,                           # (n_times, rows, cols), row 0 north
        west, south, east, north, times=days,
    ),
    network=plat.NetworkCubeFrame(...),   # the same model at the assets
)
```

`RasterFrame` is deliberately the same shape as `hazard_platform`'s
`RasterWindow`: values indexed `[row, col]` with **row 0 on the northern
edge**, plus a lat/lon box. A raster from the platform, from a GeoTIFF read
or from `xarray` drops in without a reshape, and the one convention worth
getting wrong is stated once rather than in every caller.

It ships as values, not pixels, for the same reason the cube does — the
browser builds the texture from one byte per cell and the current ramp, so
a raster recolors, rethresholds and reads for a number under the cursor
like everything else. Non-finite cells are transparent rather than drawn
at the bottom of the ramp, which is the raster form of the distinction the
quantizer reserves zero for: *no data here* is not *a low value here*.

`pixel_size_m()` is reported in the summary and in the tooltip, because the
first thing a reader needs about a raster is whether they are looking at a
measurement or at an interpolation. Bilinear smoothing is off by default
for the same reason: a smoothed raster reads as higher resolution than it
is.

A standalone `RasterLayer` works without any cube, for a field that does
not move.

## Cube or flat map

A volume answers *when did this happen*. A flat map answers *where is it
now*. A viewer that only does the first is a worse GIS than one that does
both, so the view toggle collapses the stack to the step in focus and
flattens the camera with it — a 2-D map seen through a 3-D lens turns every
cell into a trapezoid.

Everything else keeps working across the switch: the same geometries, the
same floor, the same ramp, the same click target.

## Scale, position, basemap

Three things a GIS is expected to answer without being asked, and that a
pretty map most often omits.

The **scale bar** is recomputed from the camera on every view change —
meters per pixel in Web Mercator at the current latitude and zoom, rounded
to a 1/2/5 step so the number is readable. A bar that does not follow the
camera is worse than none.

The **coordinate readout** gives the position under the cursor.

The **basemap** chooser offers *muted* (the default, designed per surface),
*detailed* (roads and place names, which is what anyone doing something
operational asks for first) and *none* — which matters more than it
sounds. A field whose own structure is the subject is judged against
whatever is underneath it, and sometimes the honest background is nothing.

## Several models, one view

Pass more than one `CubeLayer` and the panel grows a selector. Only the
chosen volume draws, because two cubes occupy the same altitudes and
stacking them produces mud rather than a comparison. Switching between them
with the grid, window and camera held fixed is the comparison worth having:
the shapes differ, and the units do not have to agree for that to be
legible.

Normalizing each model to its own range before building the frame is usually
right for exactly that reason. What is being compared is where and when each
one lights up, not whose number is larger.

## Transport, floor and color

The panel carries the time axis as a slider, a **play** control that steps
through the series, a **stack** toggle, a **floor**, and a ramp chooser.
Space plays and pauses; the arrow keys step.

### How much of the stack is standing

Three amounts, and the default is the one that fixes a problem the altitude
axis creates.

**build up** — steps 0 to *t*, with *t* on top. A slice in the middle of a
finished volume has every later slice drawn above it, so scrubbing to it
shows the reader the ones on top instead of the one they asked for. Letting
the stack accrete puts the step in focus at the summit, where nothing can be
in front of it, and makes playback read as the storm arriving rather than as
a highlight sliding through a solid. Steps after *t* are not drawn at all.

**one step** — only *t*.

**all** — the finished volume with *t* picked out, which is the old
behavior and still the right one for judging the shape of the whole window
at once.

In every mode the step in focus draws at full strength and the rest fade to
14% rather than vanishing, so a moment keeps whatever volume it sits in.

### What has accumulated

A volume is a picture of a quantity nobody can read off it. Thirteen
translucent slices do not add up by eye, and *how much has landed so far*
is exactly the number an operator wants from a storm.

So under the transport there is a running total, summed over the cells
actually drawn — the floor and the resolution on screen, not the whole
array — and charted as it accretes with the stack. A dashed ghost shows the
rest of the window, so the reader can see both where they are and how much
is still to come, and the share is reported alongside the figure because
"two thirds of the way through this" is readable without knowing the units.

Switching to the network sums over spans instead of cells, and says so.

The **floor** is the old `threshold`, promoted from a constant to a
control. It decides what the map claims exists, and a reader should be able
to lower it and see what the default hid. The panel reports what it is
currently hiding, in cells and in data units.

The **ramp** chooser offers every scale in [palette.py](../src/plat/palette.py),
each measured for L\* step uniformity before being offered — one popular
candidate is excluded on that measurement and the note beside `RAMPS` says
which and why.

## Clicking a feature

Any hexagon, structure or span opens a dossier on itself, which is the only
place in the viewer a reader gets a number rather than a color.

**Its own series** — value at the step in focus, peak and when it happened,
mean, how many steps clear the floor, and a sparkline with the floor drawn
across it and the current step marked. Read from the same array the geometry
was drawn from, so the chart and the cell cannot disagree.

**Where it ranks** — percentile against every other feature of its kind at
this step. A hazard index nobody can calibrate becomes a position in a
population, which is the form the question is usually asked in: is this one
of the bad ones.

**The same place under every other model** — a compact row per model, so
the cross-model comparison the selector otherwise makes you do from memory
is just there. A span high in galloping and low in wet snow is a different
maintenance problem from one high in both.

**The grid against the asset** — for a structure or span, the value the
grid would have handed it at the resolution on screen, and the gap. Where
the gap is smaller than one quantization step the readout says *same*
rather than printing a zero it cannot stand behind.

Because the typical asset agrees with its cell, the readout also names the
**worst disagreement anywhere on the network at this step**, as a link that
pins it. Without that the comparison is only checkable one feature at a
time, and the reader would have to go hunting for the cases that make the
point.

Clicking also moves the clock to the slice that was clicked, because that
is the moment being asked about.

## Finding the step worth looking at

Above the transport is a strip of bars, one per step, each the share of
cells above the floor at that step. It is the cheapest useful thing a cube
can say — *which moments matter* — and it answers before the reader has
scrubbed through anything. Clicking a bar goes to that step.

## Sharing what you found

The view is eight numbers, so it lives in the URL fragment: model,
resolution, geometry, ramp, step, stacked or isolated, and floor. Every
control writes it and the page reads it before the first paint, so a link
lands on the state it was taken from.

Playback deliberately does not write it. Rewriting the address bar sixteen
times a second is not useful, and the step an animation happened to stop on
is not a state anyone chose. Pausing records it.

## Wire format

The page ships **values, not colors**. Each (time, cell) pair is one byte
against a declared domain, with zero reserved for "absent" so an empty cell
is distinguishable from a quiet one — otherwise an empty cube draws a solid
floor in the lowest color of the ramp.

That choice is what makes the controls possible. A pre-colored payload
freezes the palette, the floor and the resolution into the file; a
quantized one leaves all three open and is an order of magnitude smaller
besides. The cost is quantization to one part in 254 of the domain, which
is half a step — invisible in a ramp, and stated in the readout rather than
hidden, since clicking a cell returns a number.

Ring geometry and cell ids belong to the **resolution**, not the model, so
they are interned once and referenced by digest. Six models over one grid
were shipping six identical copies, which was 1.2 MB of a 2.5 MB page. A
seventh model now costs its values and nothing else.

H3 has twelve pentagons. `CubeFrame.boundaries()` pads a five-vertex ring by
repeating its last vertex, so the buffer stays rectangular and the GPU sees
a degenerate edge instead of a ragged array.

## Framing

A cube is not flat, and under a tilted camera its height takes up
horizontal room: a stack standing 10 km tall leans about `10 * tan(52°)`
across the screen, which on a 14 km circuit is most of the footprint again.
The page therefore refits itself on load using deck.gl's own viewport math,
with room left for the lean. The Python-side estimate is a fallback,
because the browser knows the size of the window and Python does not.

## Limits

**Slices do not depth-sort perfectly.** They are translucent flat polygons
and deck.gl draws them in buffer order, so a steep camera angle can show a
lower slice through an upper one. Raising `slice_height_m` separates them;
lowering it makes the stack read as a solid volume. Pick by which question
is being asked.

**There is no Leaflet fallback.** A space-time cube is a 3-D object and the
Leaflet path does not do altitude at all, which is also true of
`HexLayer(elevation=True)` and documented alongside it in
[renderers.md](renderers.md). Requesting `renderer="folium"` with a cube
raises rather than silently drawing a flat map.

**The altitude axis is not georeferenced.** Slice altitude is a display
quantity in meters of map height, chosen so the stack is legible. It is not
a measurement of anything, and a reader who reads it as elevation is being
misled — which is why the scrubber labels every step with its own time value
rather than its height.
