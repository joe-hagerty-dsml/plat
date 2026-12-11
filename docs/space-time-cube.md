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

## Coarsen the cube, not the map

The cost grows with cells *times* steps *times* models, so the resolution
that is right for a map is usually one step too fine for a volume. Rolling
up one H3 resolution divides the cell count by seven and generally reads
better, because the cube's job is to show where and when a model fires and
the detail view is the map beside it.

```python
parents = [h3.cell_to_parent(c, 8) for c in cells_r9]
```

## Several models, one view

Pass more than one `CubeLayer` and the panel grows a selector. Only the
chosen volume draws, because two cubes occupy the same altitudes and
stacking them produces mud rather than a comparison. Switching between them
with the grid, window and camera held fixed is the comparison worth having:
the shapes differ, and the units do not have to agree for that to be
legible.

Normalising each model to its own range before building the frame is usually
right for exactly that reason. What is being compared is where and when each
one lights up, not whose number is larger.

## The scrubber

The panel carries a slider over the time axis and an **isolate step**
toggle. Isolating fades the other slices to 12% rather than hiding them, so
a single step keeps the volume it sits inside as context. Dragging the
slider isolates automatically, since that is what dragging it means.

## Wire format

Ring geometry is sent once for the whole cube as a `(n_cells, 7, 2)` array
of closed lon/lat rings, and each drawn slice costs a cell index, a time
index, an altitude and a colour. A slice therefore carries 14 bytes rather
than seven coordinate pairs, which is what keeps a six-model cube under a
megabyte.

H3 has twelve pentagons. `CubeFrame.boundaries()` pads a five-vertex ring by
repeating its last vertex, so the buffer stays rectangular and the GPU sees
a degenerate edge instead of a ragged array.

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
quantity in metres of map height, chosen so the stack is legible. It is not
a measurement of anything, and a reader who reads it as elevation is being
misled — which is why the scrubber labels every step with its own time value
rather than its height.
