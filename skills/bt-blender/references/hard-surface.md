# Hard-surface modelling: cuts, seams, bevels, normals, trims and decals

**Load this when** an asset is manufactured rather than grown: housings, panels, hatches, machinery, weapons,
props, vehicle bodywork details, architecture trim. Load it in particular when you must choose between mid-poly,
high-to-low baking and pure low-poly, when you cut panels, holes or vents into a surface, or when a part reads
blocky, pinched or soft in review.

**What it assumes.** The basics are in the Agent Reference's Blender guide (`references/unity-blender-cli.md`):
§8.4b (measure stations and form against the references), §8.4c (research before inventing a technique) and
§8.4d (the construction kit: lofts, lathes, tubes, cages, holding loops at 0.57 x the loop width, radius-sized
bevels, the Mirror, Boolean, Bevel, Weighted Normal stack, boolean hygiene). This file goes deeper and does not
repeat them.

**Helpers.** `scripts/blender/hard_surface_panels.py` (grid cage, inset recess, panel groove, round socket,
boolean cut with rim edges, mid-poly finish, normal transfer, edge-radius measurement) and
`scripts/blender/hard_surface_trims.py` (trim strips, quad-strip mapping, mesh decals); for rolled panels, the
construction kit's `design_line_cage` and `cage_audit` (section 3a). Every recipe below is a
complete script: save it and run `node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. The professional workflow

1. **Read the form language before anything else** (§8.4b step 0). Write it per part from the highlights:
   - a highlight that sweeps continuously across the part is a **roll**: estimate its radius;
   - a brightness step between flat areas is a **facet**;
   - a thin bright line along an edge is a small **bevel** on a hard edge.

   This decides the technique. The commonest failure is reading a rolled form as "hard surface" or "faceted":
   the part is then built from planes with weighted normals, its widths all MATCH, and it still reads blocky.
   Rolled, flowing panels follow section 3a: design lines first, then a sparse quad cage with a sharpness per
   line.
   In one production vehicle build, a shoulder the reference rolled over about 40 mm was modelled with a
   chine of radius about 0. Five rounds of width fixes followed before anyone measured the radius.
2. **Trace, then the whole silhouette.** `trace` the views' outlines and lay the blockout on them (SKILL.md
   step 2). A parity build also sets the views up with `blueprint`, picks the design lines and stamps the parts
   built on them (`parity.md` step 3). Check the whole silhouette in every view with `overlay-sheet` before any
   cut or bevel: a region of a view no part covers is a blockout error, not a detail to add later.
3. **Primary, secondary, tertiary.** Block the big masses, then the medium forms (panels, steps, housings), then
   the small details (bolts, vents, labels). Every edge and vertex should have a job. Small details go into
   textures, trims or decals unless they change the silhouette at play size (section 8).
4. **Choose the production route** (section 2) before the first cut. It decides whether cuts need clean
   quads (subdivision), whether booleans may stay as n-gons (mid-poly), and what the texture does.
5. **Cut on topology that is ready for the cut** (section 3), or use a boolean the route allows (section 4).
6. **Finish the edges and normals** (section 5), **then UVs, trims and decals** (section 6).
7. **Measure and gate** (section 9): the edge radii on sections, stations, the overlay sheet and IoU, qa-check, and a render at
   the in-game pixel height.

---

## 2. Choosing the route

| Route | What ships | Edges come from | Texturing | Choose it when | Web / BabylonJS notes |
|---|---|---|---|---|---|
| **Mid-poly** (bevel + custom normals, no bake) | The bevelled mesh itself | Geometric bevels; face-area weighted normals keep the flats flat | Tiling materials and trim sheets; baked masks (curvature, AO) at most | Props and environment pieces seen up close, large surfaces with tiling texture, fast iteration, many similar assets | Custom normals export as the glTF `NORMAL` attribute. Every hard edge and UV seam splits vertices, so put hard edges on UV seams (they are free there) |
| **Subdivision, applied** (the kit's cage route) | A cage on the design lines with creases and holding loops, subdivided and applied | Sharpness per line: creases, and holding-loop spacing for set radii (0.57 x the loop width) | Unique UVs (bt-unwrap) or trims | Rounded, flowing manufactured forms: moulded shells, rolled shoulders, blends and junctions (section 3a) | Level 2 on rolled panels that must read smooth, level 1 on small parts; check the triangle count after applying |
| **High-to-low bake** | A low poly with a baked normal map | The high poly's bevels, baked | Unique UVs, baked normal, AO, curvature | Hero pieces with a tight triangle budget and unique texture | One normal map per asset; export tangents (`export` does). Baking is bt-unwrap's job |
| **Pure low poly** | Flat or softly shaded low poly | Silhouette only; no bevels or a single chamfer | Palette atlas, vertex colour or hand-painted | Stylised, far-seen or mobile; see `art-style-and-genre.md` | Cheapest draw and memory, but flat shading costs vertices |

How studios mix them:
- Mid-poly with face-weighted normals, tiling materials and floating decals was the production method on
  space and sci-fi titles with enormous surface area. It avoids building every asset twice and frees UVs from
  splitting at every 90-degree edge, which raises texel density.
- High-to-low is still preferred for hard-surface hero pieces.
- A mid-poly base is often baked as well. Bevel weights are kept for the bake, and baked maps then drive edge
  wear masks.

---

## 3. Cuts that subdivide cleanly

A subdivision surface keeps a cut crisp only when loops hold it, and pinches when the cut ignores the
topology around it. The rules professionals work by:

| Rule | Why | How the helpers apply it |
|---|---|---|
| **Cuts land on existing loops.** Choose the cage's grid so every planned panel, hatch and hole starts and ends on grid lines. | A cut across faces leaves triangles and poles where the cage curves, and the surface ripples | `grid_plate(columns, rows)`; pick regions with `top_faces_in` |
| **A support ring around every cut.** Inset the region first so a quad ring separates it from the surrounding surface. | The holding loops of the cut then live on the ring, not on the big panel | `inset_recess(rim_width=...)`, `round_hole(rim_width=...)` |
| **Hole side count = the patch's boundary count.** A 2 x 2 patch gives an 8-sided hole, 4 x 4 gives 16. Rotate or re-grid until they match. | The ring between the square and the circle is then all quads; a mismatch forces triangles that pinch | `round_hole` projects the patch boundary onto the circle |
| **Six to eight spans per quarter for a visible round; four for background.** | Fewer spans facet the curve after subdivision | `steps` and grid density |
| **Ring width and wall depth at least twice the loop width.** A wall carries two loops (rim and floor). | The Bevel modifier's *Clamp Overlap* is **global**: one feature too tight for its loops shrinks the radius on every edge of the part (a 12 mm socket wall under 7 mm loops took all radii from 4.0 to 3.4 mm on Blender 5.3.0) | Loop width = radius / 0.57 (§8.4d); small features get a lower bevel weight (section 3 recipe) |
| **Poles (5+ edges) on flat areas only.** | A pole on a curve dents the subdivided surface | Keep cuts off the rolled zones |
| **Keep every face planar on faceted parts.** | A non-planar quad is triangulated along an arbitrary diagonal by the engine, and smooth normals then smear a fold across it (seen as warped, crumpled facets). A mirrored half can flip the diagonal. | Split strips so each quad is planar within about 1 mm, or triangulate on purpose along the crease |
| **A crisp element on a big rounded panel is a separate insert.** | Cutting it in forces loops across the whole panel | Model lamps, lenses and housings as separate meshes sunk 1 to 2 mm into the surface |

**Soft folds** read better as creases than as hard loops. Blender's crease saturates at 0.6 (section 3a), so use
0.3 to 0.5 for a soft fold and 0.6 for a defined one. Creases do not export, but they are applied with the
subdivision in Blender.

**Measure the radius you built.** Do not judge a holding-loop radius by eye or with a circle fit. A subdivided
edge is not a circular arc, so a circle fit depends on which points count as "off the flats". One 0.05 m corner
read anywhere from 0.038 to 0.086 m on Blender 5.3.0. Use the **equal-depth radius** instead. The distance d
from the sharp corner to the surface along the bisector gives r = d / (1 / sin(a / 2) - 1), which is 0.414 r
at 90 degrees. `panels.corner_radius_in_section` measures it, and returned 0.00399 m for loops sized to 0.004 m
at subdivision levels 1, 2 and 3.

**Read the clamp report.** `kit.subdivision_cage(..., holding_corner_radius=r)` returns a `holding_check`:
the loop width set, the width the bevel really got, the effective corner radius and any folded faces. It warns
when Clamp Overlap shrank the loops: an 8 mm slab in the same object took 4 mm loops to 2.28 mm everywhere
(measured 2.276 mm) on Blender 5.3.0. Split the thin feature into its own object or give it a lower bevel
weight; `clamp_overlap=False` keeps the full width but lets tight features fold.

### Recipe: a panel with a recessed hatch, a round socket and a panel line

This is the hard-surface test asset. Every edge rolls 4 mm, matching the radius measured on the reference.

```python
"""Hard-surface panel: hatch, socket and panel line cut into a grid cage, held by loops sized from the
measured edge radius, subdivided once, measured, unwrapped and saved as panel.blend."""
import json
import os
import sys

import bpy

import construction_kit as kit
import hard_surface_panels as panels

out_folder = sys.argv[sys.argv.index("--") + 1]
EDGE_RADIUS = 0.004             # every machined edge on the reference rolls 4 mm
PLATE_THICKNESS = 0.04

kit.clear_default_scene()
# A 1.0 x 0.4 m slab on a 0.1 m grid: every cut below starts and ends on a grid line, one cell from the rim.
plate = panels.grid_plate("Panel", 1.0, 0.4, PLATE_THICKNESS, columns=10, rows=4)
hatch = panels.inset_recess(plate, panels.top_faces_in(plate, (-0.4, -0.2), (-0.1, 0.1)), rim_width=0.02, depth=0.015)
# Ring width and wall depth are at least twice the loop width (0.004 / 0.57 = 7 mm), so the loops fit.
socket = panels.round_hole(plate, panels.top_faces_in(plate, (-0.1, 0.1), (-0.1, 0.1)), radius=0.03, depth=0.015,
                           rim_width=0.015)
groove = panels.panel_groove(plate, panels.top_faces_in(plate, (0.2, 0.3), (-0.1, 0.1)), width=0.008, depth=0.004)

# Holding loops on every edge sharper than 60 degrees (rims, floors, the slab's outline) at the full radius,
# and on the narrow groove at a quarter of it: bevel weight scales the loop width per edge, and a groove
# too narrow for full loops would clamp every radius on the part. Read the edges AFTER the last cut.
GROOVE_WEIGHT = 0.25
holding = {edge: 1.0 for edge in panels.outline_edges(plate)}
holding.update({edge: GROOVE_WEIGHT for edge in groove["lip_edges"] + groove["bottom_edges"]})
kit.subdivision_cage(plate, levels=1, holding_corner_radius=EDGE_RADIUS, holding_edges=holding)

# Prove the radius on sections through the evaluated mesh before applying anything.
hatch_rim = panels.corner_radius_in_section(plate, "X", -0.3, (0.08, PLATE_THICKNESS), window=0.02)
slab_edge = panels.corner_radius_in_section(plate, "X", -0.3, (0.2, PLATE_THICKNESS), window=0.02)

kit.apply_modifiers(plate)
kit.shade_smooth(plate)                      # every edge is rolled: no design lines, no angle splits
kit.smart_unwrap(plate)
plate.data.materials.append(bpy.data.materials.new("Panel_Paint"))
plate.data.calc_loop_triangles()

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "panel.blend"))
print(json.dumps({"socket_sides": socket["sides"], "groove_lip_edges": len(groove["lip_edges"]),
                  "hatch_rim_radius_m": round(hatch_rim, 5), "slab_edge_radius_m": round(slab_edge, 5),
                  "target_radius_m": EDGE_RADIUS, "triangles": len(plate.data.loop_triangles)}))
```

Then run `qa-check --model panel.blend`. It is clean on the web profile. Both radii come out at 0.0040 m.

---

## 3a. Rounded surfacing: the professional method

Rounded manufactured forms (bodywork, pods, cheeks, cowls, helmets, housings that roll) fail in one of two
ways, and professionals avoid both:

| Build | Reads as | Why |
|---|---|---|
| Planar solids, unions of boxes and wedges, small bevels | **Blocks** | Every face is a plane, so the highlight breaks at every plane change. No bevel width fixes it. |
| A subdivided cage that carries no design lines | **Blobs** ("a bar of soap") | Perfectly smooth, but no line has a sharpness, so nothing has character |
| SDF or remesh blends | Crumpled | Nobody controls where the edges go |
| **A sparse quad cage whose edges are the design lines, with a sharpness chosen per line** | **Professional** | Broad, softly curved panels between the lines; the character comes from where the sharpness sits |

### Rules

1. **Curves and outlines first, then the quad skin. Never start from cubes.** Name every line the reference
   shows (crisp edge, fold, highlight crest, seam, silhouette) and trace each as a 3D polyline from two views
   (plan x(y), side z(y)). The cage is the grid of quads between those lines, so every cage edge lies on a
   line and every line is an edge chain. Vehicle artists start from "an edge outline that works as a 3D
   blueprint" (Karol Miklas), CAD builders give "every curve on the surface its own guideline", and Blender
   car builds start from a single plane with Mirror and Subdivision. `kit.design_line_cage` builds this grid.
2. **Sparse and even.** About 6 to 12 vertices across a panel and 6 to 9 stations along it. If moving two or
   three vertices does not move a whole highlight, the cage is too dense: "the least amount of vertices makes
   it possible to easily create flowing reflections" (Ali Ismail). Neighbouring edges along a loop stay
   within 1.5 : 1 on rolled zones (`cage_audit` reports `max_edge_ratio`), or the highlight bunches.
3. **Flow follows the form, and lines connect.** Rows run along a roll and loops run round an arc, never
   across it. A crease or holding loop runs on to a boundary, an opening or another line; it never stops
   mid-panel. Bundle lines and route them to the next character line (Roman Nesuko).
4. **Sharpness per line, creases first, support loops last.** One global bevel width is the blocky look.

   | Line | Treatment |
   |---|---|
   | Crisp rim, lip, brow, the rim and floor of an opening | Crease 1.0 (`design_line_cage` also marks it sharp, and `sharp_edge` survives subdivision) |
   | A short, nearly straight fold | Crease 0.3 to 0.6 |
   | A shoulder that needs a set radius | Holding loops: a 2-segment, profile 1.0 bevel at d = r / 0.57 (`holding_corner_radius`); a smaller roll on the same part gets bevel weight r_small / r_large |
   | A fold that curves across many stations | Shape it with the cage (the angle between the rows) or with holding loops, not a crease |
   | Everything else | Smooth: no crease, no loop |

   Two measurements on Blender 5.3.0 change the usual advice:
   - **Creases saturate at 0.6.** Sources quote 0.6 to 0.8 for folds, but on the limit surface 0.6, 0.7 and
     0.8 gave the same nearly crisp edge: corner sag 0.054 m on a 1 m cube, against 0.081 m at 0.5, 0.152 m
     at 0.4, 0.238 m at 0.3 and 0.433 m uncreased, at levels 1, 2 and 3 alike. Use 0.6 for a defined fold line
     and 0.3 to 0.5 for a soft one.
   - **A crease on a curving line wobbles.** On a nine-station panel, crease 0.7 on a fold that bends at every
     station put a bump in the zebra at every station, and 0.4 still did. With the crease removed and holding
     loops on the panel's shoulder, the stripes ran clean.

   Small rims (sockets, slots) take creases, not loops: Clamp Overlap is global (section 3), so a small rim with
   loops shrinks every radius on the part.
5. **Poles only where it is flat.** A Catmull-Clark surface is curvature-continuous at valence-4 vertices
   but only tangent-continuous at a pole, so a pole on a roll a highlight crosses dents it. Put valence-3 and
   valence-5 vertices on flat crowns, behind openings or on hidden faces, a few per panel at most. Run
   `kit.cage_audit(cage)` before subdividing: `non_quads` 0, and check every listed pole's position. Caps are
   quad grids, never fans: `kit.loft` and `kit.curve_tube` cap with quads by default. A fan cap's pole has one
   edge per ring point, and holding loops on its thin spokes clamped 7.0 mm loops to 5.5 mm and gave 4,640
   triangles at level 2 on a 10-point pod cage. Put loops on a cap's rim only, never inside it.
6. **One continuous cage for surfaces that flow into each other.** A face, a cheek and a pod built as three
   cages that butt together read as separate curved scoops, however smooth each is. Built as one cage per
   side, laid out as stations × named lines, the cheek flows from the face into the pod's flank. "Make the
   mesh as one piece as much as possible and separate it after the shape is properly formed" (Nesuko).
   Separate only crisp inserts (a lens, a lamp housing), sunk 1 to 2 mm. Avoid cage builders that skin a
   parameter box: they put a pole on every box corner and force rows to run round the whole part, where a
   stations × lines grid lets rows end on openings.
7. **Openings are quad rings in the cage, made before subdividing.** Inset the faces inside the outline
   (`bmesh.ops.inset_region`, 5 to 8 mm) to make a support ring, delete or sink the inner faces, and crease
   the rim and floor 1.0. Use `use_even_offset=False` on tapered openings: an even-offset inset threw a spike
   through the skin at an acute corner. Never cut the subdivided panel; a late seam goes on the applied skin,
   with `panels.transfer_normals` from an uncut twin.
8. **Hit the traced outlines on the limit surface.** Subdivision shrinks convex cages (a pod cage came out
   9 % low before correction).
   - Catmull-Clark is affine invariant: an affine map of the cage maps the limit surface by the same map. So
     measure the subdivided extents, solve a scale and offset per axis that puts them on the reference's
     extents, and apply that to the cage. It is exact in one step.
   - For traced outlines, use per-station ring scaling: `subdivision_cage(shrink_targets=...)` solves every
     station together and normally converges in one round. Give whole widths on a mirrored part, never half
     widths.
   - For a silhouette, map each silhouette cage vertex to its limit point and slide it by target minus limit
     along the view direction only; repeat 3 to 5 times.
   - Correct after the creases are set: crisp lines shrink far less than rolls.
9. **Thin aero parts are sections, not subdivided slabs** (`vehicles.md` section 4).

### Game finishing

- **Judge at subdivision level 2, and ship level 2** on rolled panels. The chord error across a 12 mm roll is
  about 0.9 mm at level 1 and 0.23 mm at level 2. Level 1 is acceptable only when its zebra shows no kinks at
  play size.
- **Apply, then dissolve the flat zones only**: `bmesh.ops.dissolve_limit(angle_limit=math.radians(0.5),
  delimit={'SHARP', 'MATERIAL', 'SEAM'})` on the faces of socket floors, bulkheads and flat faces, never on a
  rolled panel.
- **Remove hidden faces**: the back of a panel resting on another part, an underside the camera never sees.
  On a pod and nose prototype they were the biggest saving found, an estimated 1,200 of 10,500 triangles.
- **Triangulate with Keep Normals** (Beauty), and export the normals: FBX with Unity Normals = Import, glTF
  with `NORMAL` present.
- **No weighted normals on rounded panels** (section 5): "there is no need for weighted normals, it keeps the
  original shape of the model" (Filipp Sparak). Sharp edges only on the crisp lines.
- **Density by faces per circle diameter**, as studios optimise a subdivision body for games: a roll needs
  about six spans per circle (OpenSubdiv), and the sagitta rule (§8.4d) gives the segments for its radius at
  the closest game view. Spend the triangles on the rolls; flat zones get almost none.

### Checks

- **Zebra in both directions** before applying (recipe step 4): Workbench with Blender's bundled
  `check_reflection_horizontal.exr` and `check_reflection_vertical.exr` matcaps works in `--background`. Read
  the stripes at every junction (Rhino's zebra rules): stripes that jump sideways mean a position break,
  stripes that line up but turn sharply mean a tangent break, and stripes that continue smoothly mean
  curvature continuity. Kinks are allowed only on the crisp lines; bunching or waving mid-panel means uneven
  spacing or a pole on a roll. Render at 1600 px or more: finer stripes alias into false waves. If it fails,
  edit the cage only and run it again.
- **Lit clay**: `review-render` clay sheet. Soft light shows the form that zebra cannot.
- **The holding check**: `holding_check["clamped"]` false and `folds` 0.
- **The shading ramp at the in-game camera**: the light-to-dark ramp across each roll is at least 15 px in the
  game's own frame. A ramp of 2 to 3 px reads as a facet however smooth the mesh is.
- **Stations for both size and form**: the shrink report converges and `measure-stations` shows no WRONG
  station; ortho and play views read as one sculpted surface.

### Pitfalls

| Pitfall | Fix |
|---|---|
| A fan cap on a cage | Quad caps (`cap_style="quad"`, the default) |
| A cage with no design lines (a blob), or only design lines (a block) | Every line gets a sharpness |
| One holding-loop width for every roll | Bevel weight per line; creases for small rims |
| Creases written on the cage but ignored | `subdivision_cage` honours every `crease_edge` above 0 and reports `creased_edges` |
| Fairing across a crisp line rounds it away | Fair along lines only; `design_line_cage` leaves crease-1.0 lines as traced |
| Cutting before the zebra passes bakes the waves in | Zebra on the uncut skin first, then cut |
| Mirror after subdivision leaves a crease at the centre line | Mirror first in the stack, with clipping |
| Weighted normals on a rolled panel turn it back into facets | None on rolled panels |
| Bevel or Solidify outward on a thin part adds bulk | Sections at absolute thickness, edges rounded inward |
| Knife-thin edges and bevels under 2 px alias and sparkle | A 2 to 3 mm trailing edge; bevels of at least 2 px in the game |
| Stripes finer than about 4 px alias into false waves | Render the zebra at 1600 px or more, or frame tighter |
| Shrink targets on a mirrored part given as half widths | Whole widths |
| A weld before export merges the mirror seam's split normals | `kit.weld(keep_normals=True)` |

### Recipe: a rolled panel from design lines, checked by zebra

```python
"""Rounded surfacing: half a nose panel traced as named design lines, skinned as a sparse quad cage with a
sharpness per line, audited, mirrored, subdivided twice with its stations corrected, zebra-checked in two
directions, then applied and shaded for the game. Saves nose_panel.blend and two zebra renders."""
import json
import os
import sys

import bpy
import numpy as np
from mathutils import Vector

import construction_kit as kit

out_folder = sys.argv[sys.argv.index("--") + 1]
SHOULDER_RADIUS = 0.008          # the reference rolls the outer shoulder over 8 mm
ZEBRA_PIXELS = (1600, 1000)      # stripes finer than about 4 px alias into false waves
CAMERA = (0.55, -0.75, 0.45)
LOOK_AT = (0.0, -0.05, 0.05)

kit.clear_default_scene()
# 1. Lines first. Stations run front (-Y) to rear, one at every change of the traced outlines; each line is
#    traced as a share of the plan half-width (top view) and of the crown height (side view).
stations = np.linspace(-0.30, 0.20, 9)
bulge = np.sin(np.pi * (stations + 0.36) / 0.62)
half_width = 0.06 + 0.06 * bulge
crown_height = 0.05 + 0.06 * bulge
shares = {"centre": (0.00, 1.00),        # the mirror seam
          "crown": (0.40, 0.97),         # the highlight crest
          "fold": (0.72, 0.86),          # the top turns into the flank: shaped by the cage, no crease
          "shoulder": (0.95, 0.58),      # the rolled outer shoulder: a set radius
          "flank": (1.00, 0.28),
          "foot": (0.97, 0.00)}          # open edge resting on the part below
lines = {name: np.column_stack((half_width * across, stations, crown_height * up))
         for name, (across, up) in shares.items()}

# 2. The skin: one quad row between neighbouring lines and a sharpness per line; soft lines are faired.
panel, groups = kit.design_line_cage(
    "NosePanel", lines, row_names=["lip"] + [f"station_{index}" for index in range(1, len(stations))],
    creases={"lip": 1.0},                # the crisp front lip
    holding={"shoulder": 1.0},           # holding loops sized from the measured radius
    fair_passes=1)
audit = groups["audit"]                  # before subdividing: all quads, no pole on a roll
assert audit["non_quads"] == 0 and not audit["poles"] and audit["max_edge_ratio"] < 1.5, audit

# 3. Mirror first, then loops, creases and subdivision; the stations are corrected on the limit surface
#    (the targets are whole mirrored widths, never half widths).
kit.mirror(panel, "X")
report = kit.subdivision_cage(panel, levels=2, holding_corner_radius=SHOULDER_RADIUS,
                              shrink_targets=[{"position": float(y), "width": 2.0 * float(w), "height": float(h)}
                                              for y, w, h in zip(stations[1:-1], half_width[1:-1], crown_height[1:-1])])
assert not report["holding_check"]["clamped"] and report["shrink"]["converged"], report


# 4. Zebra in both directions: Workbench with Blender's bundled stripe matcaps. Stripes must run on smoothly
#    across every rolled panel and may kink only on the crisp lines.
def zebra_render(direction, path):
    """Renders the scene with the check_reflection_<direction>.exr matcap; returns the stripe contrast."""
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y = ZEBRA_PIXELS
    scene.display.shading.light = "MATCAP"
    scene.display.shading.studio_light = f"check_reflection_{direction}.exr"
    scene.display.shading.color_type = "SINGLE"
    scene.view_settings.view_transform = "Standard"
    if scene.camera is None:
        camera = bpy.data.objects.new("ZebraCamera", bpy.data.cameras.new("ZebraCamera"))
        scene.collection.objects.link(camera)
        camera.location = CAMERA
        camera.rotation_euler = (Vector(LOOK_AT) - camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.camera = camera
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    red = np.array(bpy.data.images.load(path).pixels[:]).reshape(-1, 4)[:, 0]
    return round(float(red.std()), 3)


zebra = {direction: zebra_render(direction, os.path.join(out_folder, f"zebra_{direction}.png"))
         for direction in ("horizontal", "vertical")}

# 5. Game finishing: apply level 2, smooth shading with only the crisp lines sharp (sharp_edge survives the
#    subdivision), and no weighted normals on the rolled panel.
kit.apply_modifiers(panel)
sharp = panel.data.attributes["sharp_edge"].data
shading = kit.shade_smooth(panel, design_line_edges=[index for index, item in enumerate(sharp) if item.value])
panel.data.calc_loop_triangles()
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "nose_panel.blend"))
print(json.dumps({"cage_quads": audit["faces"], "poles": len(audit["poles"]), "max_edge_ratio": audit["max_edge_ratio"],
                  "creased_edges": report["creased_edges"], "loop_width_m": report["holding_check"]["effective_loop_width"],
                  "shrink_error_percent": report["shrink"]["final_max_error_percent"], "zebra_contrast": zebra,
                  "sharp_edges": shading["sharp_edges"], "triangles": len(panel.data.loop_triangles)}))
```

The cage is 40 quads with no pole and an edge ratio of 1.25; the stations converge to under 0.01 %, the
loops keep their full 14 mm width, and both zebra renders show stripes running on across the panel and
bunching only over the shoulder roll.

---

## 4. Booleans that stay clean

A boolean is an intermediate step, never the finished topology. The route decides what happens after it.

| Route | After the boolean | Never |
|---|---|---|
| Mid-poly | Merge coplanar slivers (`dissolve_limit` about 1 degree). Bevel the rim edges with 2 to 3 segments, hardened normals and face strength. Weighted normals on the flats only. N-gons on flat faces are fine. | Subdivide it |
| Subdivision | Cut only into a cage whose segment count matches the cutter (see the table in section 3). Merge the stray vertices into the cut's loops, add the support ring, then holding loops. Better still, skip the boolean: `inset_recess` and `round_hole` build the same cut on clean quads. | Subdivide raw boolean n-gons and triangles |
| High-to-low | Booleans live on the high poly only (with bevels after them, so the bevel follows the cut), then bake | Cut the low poly to match every high-poly detail |

**Mechanics** (`panels.boolean_cut`):
- All cutters go in **one** boolean (a collection operand). A chain of booleans leaves slivers between cuts.
- The volume must go down; the helper raises if it does not. MANIFOLD fails silently on a flipped face, so the
  helper recalculates cutter normals and checks the volume whatever the solver.
- The rim is found **by material**. Each cutter carries a second material into the cut (`material_mode =
  'TRANSFER'`), and the edges between target faces and cutter faces are the rim. The cutter faces then get the
  target material back.
- The **bevel goes after the boolean** in the stack, so it follows the new edges.

**Cut a rounded surface without wrecking its shading** with `panels.transfer_normals`. Keep an uncut copy,
cut the original, then copy the custom normals from the copy (Data Transfer: face-corner custom normals,
nearest corner and best matching face normal). The surface around the cut keeps shading as if it were whole.

### Recipe: a mid-poly housing with boolean ports, and a cut dome with transferred normals

```python
"""Mid-poly route: one boolean through a housing, rims found and bevelled with hardened normals, face-area
weighted normals on the flats; then a dome cut and re-shaded from its uncut twin. Saves housing.blend."""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix

import construction_kit as kit
import hard_surface_panels as panels

out_folder = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()


def mesh_object(name, edit_mesh, location):
    """Writes a bmesh into a new object at `location` and frees the bmesh."""
    mesh = bpy.data.meshes.new(name)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def port_cutter(name, radius, length, location):
    """A closed 16-sided cylinder lying along X: a cutter for a port through the housing's sides."""
    edit_mesh = bmesh.new()
    bmesh.ops.create_cone(edit_mesh, cap_ends=True, segments=16, radius1=radius, radius2=radius, depth=length,
                          matrix=Matrix.Rotation(math.pi / 2.0, 4, "Y"))
    return mesh_object(name, edit_mesh, location)


def closed_box(name, size, location):
    """A closed box of the given (x, y, z) size: the housing, or a cutter."""
    edit_mesh = bmesh.new()
    bmesh.ops.create_cube(edit_mesh, size=1.0)
    bmesh.ops.scale(edit_mesh, verts=edit_mesh.verts[:], vec=size)
    return mesh_object(name, edit_mesh, location)


# A faceted housing (rolled corners would make it a cage job) with two ports cut in ONE boolean.
housing = closed_box("Housing", (0.30, 0.40, 0.20), (0.0, 0.0, 0.10))
ports = [port_cutter(f"Port_{index}", 0.035, 0.5, (0.0, y, 0.10)) for index, y in enumerate((-0.09, 0.09))]
bpy.context.view_layer.update()
cut = panels.boolean_cut(housing, ports)                         # volume-checked, rim edges found by material
panels.mid_poly_finish(housing, bevel_width=0.003, segments=2)   # one bevel width for the whole asset
kit.apply_modifiers(housing)

# A rounded dome cut by a slot, re-shaded from its uncut twin so the shading flows around the slot.
sphere = bmesh.new()
bmesh.ops.create_uvsphere(sphere, u_segments=32, v_segments=16, radius=0.15)
dome = mesh_object("Dome", sphere, (0.6, 0.0, 0.15))
dome.data.materials.append(bpy.data.materials.new("Dome_Paint"))
dome.data.polygons.foreach_set("use_smooth", [True] * len(dome.data.polygons))
twin = dome.copy()
twin.data = dome.data.copy()
twin.name = "_DomeUncut"
bpy.context.scene.collection.objects.link(twin)
slot = closed_box("Slot", (0.12, 0.06, 0.03), (0.6, -0.15, 0.15))
bpy.context.view_layer.update()
dome_cut = panels.boolean_cut(dome, [slot])
panels.transfer_normals(dome, twin)
bpy.data.objects.remove(twin)

for part in (housing, dome):
    kit.smart_unwrap(part)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "housing.blend"))
print(json.dumps({"housing_rim_edges": len(cut["rim_edges"]), "housing_volume": [cut["volume_before"], cut["volume_after"]],
                  "dome_rim_edges": len(dome_cut["rim_edges"]), "dome_custom_normals": dome.data.has_custom_normals}))
```

---

## 5. Edges and normals: bevels, weighted normals, hardened normals

| Situation | Use | Settings | Why |
|---|---|---|---|
| Flat panels meeting at hard edges, seen up close | Geometric bevel + **face-area weighted normals** | Bevel: limit ANGLE 30 degrees or WEIGHT, 2 to 3 segments, harden normals, face strength *Affected*, outer miter Arc, clamp overlap. Then Weighted Normal: FACE_AREA, weight 50, keep sharp, face influence. | The big faces dominate each vertex normal, so they shade flat and the gradient lives inside the bevel. This allows low-segment bevels. |
| A rolled shoulder or any curved surface | **No** weighted normals. Smooth shading, real segments sized by the sagitta (§8.4d), or a subdivision cage | Smooth faces; sharp only on design lines | There is no flat face to dominate, so FWN turns every facet into a flat-lit plane |
| A part with both | FWN limited to the flat panels | `flat_vertex_group` in `mid_poly_finish`, or Corner Angle mode | Keeps the roll smooth and the panels flat |
| The engine ignores custom normals (some FBX paths, old viewers) | More bevel segments (about 4) | Watch for long thin triangles | Shading must come from geometry alone |
| Far-seen or tiny parts | Nothing, or one hard edge | — | Bevels under about 1 to 2 pixels alias and flicker on shiny materials |

**Rules that hold across the asset:**
- **One absolute bevel width per asset or kit**, not a fraction, so small and large parts get the same
  highlight. As a start, 0.5 to 2 % of the part's size (§8.4d). A rolled form is sized from its measured
  radius instead.
- **The stack order is Mirror, Boolean, Bevel, Weighted Normal, Triangulate.** Triangulate only for the bake
  or export copy, with keep custom normals on. Bake and export the same triangulation, or the normal map
  shows X-shaped smoothing errors.
- **Hard edge = UV seam on anything baked.** A hard edge inside a UV island gives a baked seam artefact. A UV
  seam already splits the vertex, so the hard edge costs nothing there.
- **Smooth by angle at about 30 degrees on a coarse faceted mesh** splits every facet hard. Use it only on
  genuinely faceted parts with enough segments.
- **Re-check the shading after decimation or welding** (`kit.weld` keeps split normals).
- **Don't over-bevel.** Bevelling every edge with 3 segments took one prop from about 3.5k to about 11k faces.

---

## 6. Panel lines, seams, trims and decals

### Panel lines and seams: geometry or texture?

The width a groove covers on screen decides it. Pixels per metre at distance d, with vertical field of view f
on a screen H pixels tall, is H / (2 d tan(f / 2)).

| On-screen width of the gap | Technique |
|---|---|
| 3 px or more, at the closest common view | **Geometry**: `panel_groove` (V groove from two insets) or an inset-and-extrude step, with holding loops on the lips if subdivided |
| 1 to 3 px | **Normal map** from a trim strip or a bake. The silhouette does not change, and the lighting carries the line |
| Under 1 px | **Texture only** (a dark line in base colour or AO), or nothing |
| Labels, warning stripes, vents, bolts, scuffs | **Mesh decals** from a decal atlas, floating just above the surface |

Example: at 1080 px, 60 degrees and 5 m, the density is 1080 / (2 x 5 x 0.577) = 187 px/m. A 6 mm gap is then
1.1 px wide, so it goes into the normal map. Wider gaps read as heavy armour plates; narrow ones as sheet
metal.

### Trim sheets

A trim sheet is one texture of horizontal strips, each tiling along U only: bevelled edges, seams, bolt rows,
rubber seals, vents. One trim material can serve a whole kit, and texel density stays constant.

| Decision | Professional practice |
|---|---|
| Layout | Horizontal strips. Heights in powers of two (16, 32, 64, 128, 256 px on a 1024 sheet), roughly doubling, with a miscellaneous row at the bottom. Strips that share grid lines let you swap materials (metal for wood) without touching UVs. |
| Padding | Keep a few pixels between strips (`trim_strips(padding_pixels=4)`) so mip levels do not bleed one strip into the next. Snapping UVs exactly to the pixel grid can still bleed. |
| Mapping | Model the bevel or edge as a quad row. V spans the strip exactly, and U runs along at the kit's texel density, so it may pass 1 (`map_quad_strip`). Straighten borders so the bevel width stays constant. |
| "45-degree bevel" strips | A normal map of a 45-degree bevel only works on 90-degree corners with hard-edge shading. Do not put a bevel trim on an edge that is already bevelled in geometry: the shading doubles. |
| Large areas | Pair the trim with a tiling material, and don't over-trim. |
| Density | Keep strips within about ±25 % of the kit's texel density. |

### Mesh decals

A decal is a separate quad, or a strip with feathered edges, hugging the surface and lifted along its normal
(`mesh_decal`). It never cuts topology.
- **Lift it** just enough that it never z-fights at the far end of the camera range. Depth precision falls
  with distance. 1 to 2 mm holds for props seen within about 20 m with a 0.1 m near plane. Too much lift and
  the decal visibly floats and "swims". Check it in the game camera.
- Decals cast no shadow and have no sort order of their own. They also misalign across LOD changes, so drop
  them from the lower LODs.
- **On the web, a decal is a draw.** Put all of an asset's decals in one decal atlas material and merge them
  into one mesh per asset. That costs one draw per asset, not one per decal. BabylonJS renders forward, so
  deferred-only decal techniques do not apply; use trims, bakes and mesh decals.
- Run qa-check with `--allow-floating <decal names>`. Decals float by design.

### Recipe: trim strips on a rail and a decal on a housing

```python
"""Trim sheet mapping: strips laid out on a 1024 sheet, one quad row of a rail mapped onto a strip at
512 px/m, and a mesh decal lifted 1.5 mm off a housing face. Saves trims.blend."""
import json
import os
import sys

import bpy

import construction_kit as kit
import hard_surface_trims as trims

out_folder = sys.argv[sys.argv.index("--") + 1]
TEXEL_DENSITY = 512.0           # the kit's density, px/m
TRIM_PIXELS = 1024

kit.clear_default_scene()
strips = trims.trim_strips([32, 64, 128, 256], texture_pixels=TRIM_PIXELS, padding_pixels=4)

rail = kit.loft("Rail", [(y, kit.rounded_section(0.20, 0.10, 0.02, 0.02, segments=2)) for y in (0.0, 0.5, 1.0)])
kit.smart_unwrap(rail)
side_row = [polygon.index for polygon in rail.data.polygons if polygon.normal.x > 0.99]   # one quad row, end to end
mapped = trims.map_quad_strip(rail, side_row, strips[1], pixels_per_metre=TEXEL_DENSITY, texture_pixels=TRIM_PIXELS)

rail.data.materials.append(bpy.data.materials.new("Kit_Trim"))          # the one trim material of the kit

housing = kit.loft("Housing", [(y, kit.rounded_section(0.30, 0.20, 0.03, 0.03, segments=3)) for y in (-0.2, 0.2)])
housing.location = (0.6, 0.0, 0.0)
housing.data.materials.append(bpy.data.materials.new("Housing_Paint"))
kit.smart_unwrap(housing)
bpy.context.view_layer.update()
top_face = max(housing.data.polygons, key=lambda polygon: polygon.normal.z * polygon.area).index
decal = trims.mesh_decal("Decal_Label", housing, top_face, 0.12, 0.05, offset=0.0015, uv_rect=(0.0, 0.75, 0.25, 1.0),
                         material=bpy.data.materials.new("Kit_Decals"))                    # one atlas for every decal

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "trims.blend"))
print(json.dumps({"strips": strips, "mapped": mapped,
                  "decal_lift_m": round(min(vertex.co.z for vertex in decal.data.vertices) - 0.20, 5)}))
```

---

## 7. Lessons from production reviews

These come from a hard-surface vehicle part judged against locked reference views over many review rounds.
They apply to any manufactured asset.

| Symptom in review | Real cause | Fix |
|---|---|---|
| "Blocky" although every station is MATCH | Rolled form built as facets: too few section vertices, FWN on curves, smooth-by-angle splitting the facets | Measure the corner radius, rebuild as a rounded loft or a cage with loops sized from it |
| Soft, crumpled facets on a faceted part | Non-planar quads triangulated arbitrarily; on the mirrored side the diagonal flips | Planar strips, deliberate triangulation along the creases |
| A crisp housing set into a rounded panel pinches the panel | The housing was cut into the panel's topology | A separate insert, sunk 1 to 2 mm, with its own crisp rim |
| A recess reads flat, with no depth | Same material and value as the face around it; a shallow socket | Deeper socket (several times the feature's height), a darker material inside, a brow that overhangs and catches a 2 mm bevel highlight |
| A highlight-width target cannot be reached | The game's lighting, not the geometry: a test at 1.5x the reference radius still lit the same narrow band | Prove the geometry by its section radius, record the check as lighting-limited, and don't keep inflating the radius |
| Parts bolted on to fix a failing silhouette ("primitive soup") | The underlying mass was the wrong size | Re-measure the stations and fix the mass; no new primitives after the blockout |

---

## 8. Budgets (web and BabylonJS first)

The figures marked *starting point* are working defaults, not studio-published numbers. Adjust them to the
asset's pixel height in the game.

| Item | Web / mobile | Desktop | Source or reason |
|---|---|---|---|
| Small prop (crate, lamp, valve) | 300-1,500 tris | 1-5k | *Starting point*; Arm's mobile demo ran 360-tri units and 3k-tri towers |
| Hero prop / large machine | 5-15k | 15-40k | *Starting point*; Arm's 11k-tri hero robot was alone on screen |
| Whole asset per glTF file (commerce guideline) | ≤ 150k tris, < 20 draws, 2K textures | ≤ 250k, < 100 draws | Khronos 3D Commerce publishing targets (per item, not per scene) |
| Triangle size | Keep triangles above about 10 px in area at play size | same | Arm: 1-10 px micro-triangles waste the GPU |
| Vertices per mesh | < 65,535 for 16-bit indices | same | Arm |
| Materials per asset | 1-2 (one atlas or trim material, plus glass or decal) | 2-4 | Each material is a draw per mesh per pass |
| Texel density | 256-512 px/m | 512-1024 px/m (first person 1024) | Maxon presets 2.56 / 5.12 / 10.24 px/cm; CryEngine aims at 512 px/m |
| Bevel | One absolute width per asset; 1-2 segments far, 2-3 near | 3-4 for visible rounds | Section 5 |

---

## 9. Verification checklist

```bash
node <skill>/scripts/bt-blender.mjs measure-stations --spec refs/spec.json --model asset.blend   # sizes, corner radii, shading continuity
node <skill>/scripts/bt-blender.mjs world-gate --spec refs/spec.json --model asset.blend         # IoU per view at world scale
node <skill>/scripts/bt-blender.mjs review-render --model asset.blend --out review --pixel-height 180
node <skill>/scripts/bt-blender.mjs qa-check --model asset.blend --allow-floating Decal_Label     # web profile
node <skill>/scripts/bt-blender.mjs assembly-check --model asset.blend --spec assembly.json       # inserts seated, no gaps
```

- [ ] The brief names each part's form language from the highlights (rolled, faceted, bevelled), with radii.
- [ ] The route (section 2) is written down, and the stack order is Mirror, Boolean, Bevel, Weighted Normal.
- [ ] The edge radii are measured on sections (`corner_radius_in_section`) and within 15 % of the reference.
- [ ] Rolled panels: the cage follows the named design lines, each with its sharpness; `cage_audit` shows all
      quads and no pole on a roll; the zebra runs on in both directions, kinking only on the crisp lines.
- [ ] measure-stations shows no station WRONG, and the dihedral across smooth edges is under 20 degrees on the
      rolled zones (`--max-dihedral`). Design lines only are sharp (`shade_smooth` returns the count).
- [ ] No weighted normals on curved surfaces. Hard edges sit on UV seams.
- [ ] Panel lines: geometry only where at least 3 px wide in the game; otherwise trim, normal map or texture.
- [ ] Decals lifted, on one atlas material, merged per asset, allowed to float in qa-check, and dropped from
      the low LODs.
- [ ] qa-check passes (z-fighting, floating, normals, UVs, materials). assembly-check shows inserts seated with
      no gaps.
- [ ] The review render at the in-game pixel height shows the cuts reading. Detail that doesn't read there is
      in the texture.

---

## Sources

- Blender Manual: Weighted Normal, Bevel, Boolean and Subdivision Surface modifiers —
  https://docs.blender.org/manual/en/latest/modeling/modifiers/normals/weighted_normal.html ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/bevel.html ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/booleans.html ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/subdivision_surface.html
- Pixar OpenSubdiv, "Modeling Tips" (quads, valence, spans per circle, crease sharpness) —
  https://graphics.pixar.com/opensubdiv/docs/mod_notes.html
- Marmoset, "Toolbag Baking Tutorial" (hard edges and UV splits, triangulation, cages, skew) —
  https://marmoset.co/posts/toolbag-baking-tutorial/
- 80.lv, Simon Péloquin, "Best Practices for Hard Surface Normal Map Baking" —
  https://80.lv/articles/best-practices-for-hard-surface-normal-map-baking
- 80.lv, Malte Resenberger-Loosmann, "Creating Assets Within the Mid Poly Workflow in UE5" —
  https://80.lv/articles/creating-assets-within-the-mid-poly-workflow-in-ue5/
- 80.lv, Ron Frölich, "Hard Surface Modeling Tips & Tricks" (weight-limited bevel, face strength, weighted
  normals stack) — https://80.lv/articles/hard-surface-modeling-tips-tricks-for-creating-a-vintage-quirky-looking-gun
- 80.lv, Trevor Crandall, "Hard Surface Modeling Tips and Tricks" —
  https://80.lv/articles/hard-surface-modeling-tips-and-tricks
- 80.lv, "James Brady: Tracker from Alien: Isolation" (face-weighted normals, second UV for unique detail) —
  https://80.lv/articles/james-brady-tracker-from-alien-isolation
- GDC Vault, Morten Olsen, "The Ultimate Trim: Texturing Techniques of Sunset Overdrive" (2015) —
  https://gdcvault.com/play/1022323/ ; layout study: https://80.lv/articles/001agt-ultimate-trim-animated-forcefield-material-study
- Epic Games, "Using Mesh Decals in Unreal Engine" — https://dev.epicgames.com/documentation/en-us/unreal-engine/using-mesh-decals-in-unreal-engine
- BeamNG documentation, "Making Edges Straight for Normal Bevels" —
  https://documentation.beamng.com/modding/vehicle/vehicle-art/uv-unwrapping/making-edges-straight/
- Roblox DevForum, "Trim Textures: 3D Modeling and Unwrapping Trim Sheets" — https://devforum.roblox.com/t/3171223
- Blender Artists, "Bevel best practice" — https://blenderartists.org/t/bevel-best-practice/1529225
- Polycount forum threads on subdivision support loops and segment matching (FrankPolygon) —
  https://polycount.com/discussion/221392/sketchbook-frank-polygon
- Android Developers / Arm, "Optimize geometry" — https://developer.android.com/games/optimize/geometry
- Khronos 3D Commerce, Realtime Asset Creation Guidelines, publishing targets —
  https://github.com/KhronosGroup/3DC-Asset-Creation
- Maxon Cinema 4D Help, "Texel Density" — https://help.maxon.net/c4d/en-us/Content/html/Texel_Density.html
- Khronos glTF 2.0 specification (normals, tangents) — https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html
- Ali Ismail (Ebal Studios), "Modeling Cars in Polygons" — https://www.carbodydesign.com/article/59531-modeling-cars-in-polygons/
- Sunstrike Studios, "3D Car Models for Games: Modeling Workflow, Topology & PBR Guide" —
  https://sunstrikestudios.com/en/blog/car_modeling_for_games/
- note, Roman Nesuko, "Car in Blender: Eunos Cosmo" — https://note.com/romannesuko/n/n9e507262bba6
- 80.lv, "Vehicle Production for Games" (Karol Miklas) — https://80.lv/articles/vehicle-production-for-games/
- BlenderNation, "Behind the Scenes: F1 Concept Car" (Volodymyr Borovkov) —
  https://www.blendernation.com/2020/11/02/behind-the-scenes-f1-2020-car/
- F1 Scratchbuild blog, "F1 car design in Catia V5 III" (guide curves before lofts) —
  http://f1scratchbuild.blogspot.com/2011/10/f1-car-design-in-catia-v5-iii.html
- 80.lv, "Creating a Sedan-Like 3D Car Using Unreal Engine 5" (Filipp Sparak) —
  https://80.lv/articles/creating-a-sedan-like-3d-car-using-unreal-engine-5
- Rhino 8 Help, "Zebra" — https://docs.mcneel.com/rhino/8/help/en-us/commands/zebra.htm
- Wikipedia, "Catmull–Clark subdivision surface" (continuity at extraordinary vertices) —
  https://en.wikipedia.org/wiki/Catmull%E2%80%93Clark_subdivision_surface
- Measurements marked "Blender 5.3.0" were made for this skill.
