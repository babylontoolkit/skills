# Vehicle modelling: references, stance, shells, wheels, pivots, interiors and LODs

**Load this when** the asset drives, flies, floats or rolls: cars, karts, buggies, trucks, motorbikes,
aircraft, boats, tanks, carts and machines with wheels or hinged parts. Load it for the blueprint setup, the
proportion and stance check, the body shell, wheels and tyres, the pivot hierarchy an engine animates,
cockpits, and LODs.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the basics:
§8.4b for measuring against the references, with the brief, the view-agreement check, stations and the
world-scale gate; §8.4d for the construction kit. `hard-surface.md` covers cuts, bevels, normals, trims and
decals on the body. This file goes deeper on what is specific to vehicles.

**Helpers.** `scripts/blender/vehicle_parts.py` provides:
- `wheel`, `wheel_profile`, `tread_lugs`, `radial_array` and `rolling_radius` for wheels;
- `mount_wheel` and `set_origin` for the pivot hierarchy;
- `pivot_report` and `stance_report` for the proof;
- `outline_kinks` and `stations_from_outlines` for the body;
- `lod_chain` for LODs.

Every recipe below is a complete script. Run it with
`node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. The professional workflow

1. **Collect real dimensions first.** Get the wheelbase, track, length, height and tyre size of the real or
   designed vehicle. Real dimensions beat any blueprint.
2. **Set up the references and the scale** (section 2). The wheelbase sets every view's scale. A parity build
   also checks the views agree (`view-consistency`) and settles the disagreements once.
3. **Trace before any geometry.** `trace` turns the views' outlines into world curves and the build reads its
   sizes from them (SKILL.md step 2). A parity build (`parity.md` step 3) adds the `blueprint` at world scale,
   the picked design lines (roof line, belt line, plan edge, flank crease) as world curves and a stamp on every
   part built on them (`require_traces`). If the body is split into parts, its `coverage-check` proves every
   region of the side, top and front views belongs to one.
4. **Block out the WHOLE silhouette first**: proxy masses on the traced curves plus four wheel cylinders at the
   real dimensions. A vehicle's nose is the whole wedge, its side flanks included, blocked against the side, top
   and front traces before any surfacing. Check the blockout with `overlay-sheet` (no large red or blue region in
   any view) and `stance_report` before any detail (section 3); a parity build gates it with `world-gate` too.
5. **Wheel arches and wheels first.** Arches and wheels are what the eye locks onto. Experienced vehicle artists
   start the body at the wheel wells and work outwards.
6. **Build the body shell** on the traced curves (section 4). Cut panel lines last.
7. **Model the wheels and the separate moving parts, and set every pivot** (sections 5 and 6).
8. **Add the interior to what the camera sees** (section 7), then **LODs** (section 8), then export.
9. **Check in orthographic views as well as perspective.** A body can look right in perspective and be wrong
   in ortho: the overlay sheet shows every view at once, every pass.

---

## 2. References and blueprint setup

| Decision | Professional practice |
|---|---|
| Scale anchor | The **wheelbase**, measured hub centre to hub centre in the side view, sets that view's pixels per metre. Lock the top view to the same wheelbase. Never re-estimate the scale per round. |
| View set | Cut each view (front, side, top, back) into its own image. Register it in `refs/spec.json` with `pixels_per_metre` and `origin_pixel`. Put the origin on the ground under the vehicle centre, with Y = 0 at mid-wheelbase or at the front axle, decided once. |
| Disagreeing views | Expect them. Practitioners report that nearly every blueprint they used had errors, and two views agreeing while the third is off is the norm. Pick one anchor view per axis (top for width and length, side for height and length), align the others to a fixed line such as the axle or a door shut line, and **write the decision in the brief**. |
| Photos | Photos settle disagreements, but lenses distort. Use long-lens shots near the axle height, and solve their cameras with `bt-unwrap --analyze` before measuring. |
| CAD or scans | When they exist, model over them. Blueprints are shape guides, not truth. |

**Length disagreements between views are a decision, not a tuning knob.** In one production build the top view
put the front overhang 0.13 m longer than the side view. The fix that held:
- sweep the disputed length;
- score each value on the WEAKER view's silhouette IoU and on the station grades together;
- pick the lowest value at which every station stays MATCH or CLOSE;
- record the split in the brief.

Pure silhouette maximisation chose a length at which the top view's stations went WRONG, because the part was
hidden under another part in that view.

---

## 3. Proportions and stance

Stance is mostly the tyre's relation to the arch and the track's relation to the body. Measure these on the
reference and on the model (`stance_report`) and grade them like stations.

| Number | What it controls | Typical real values | Stylised (cartoon cars, karts, toys) |
|---|---|---|---|
| Wheelbase / length | Cabin space, dynamic or static feel | Short overhangs ("a wheel at each corner") read sporty. Unequal front and rear overhangs read dynamic; equal ones read static | Short wheelbase, wheels pushed to the corners |
| Track / body width | Planted or tippy | Tyres flush with the arch lip on sporty cars | Wheels outside the body (open-wheel) |
| Wheel diameter / overall height | Toy or truck feel | About 0.45-0.55 on cars | Oversized wheels, 0.6 and above on karts and cartoon cars |
| Arch gap / wheel diameter | Ride height feel | 15-20 % on road cars, 8-12 % on track cars (vendor figures, unverified) | Near zero, or no arch at all |
| Ride height (body underside) | Stance and clearance | Road, sport and off-road differ by tens of millimetres | Exaggerated low, or comically high |
| Cabin position | Cab-rearward reads fast; cab-forward reads roomy | Small shifts change the stance | Oversized cabin or driver |
| Tumblehome and tuck-under | Lean-in of the glass; lower bodyside pulled in | More lean-in reads sportier; tuck-under shows the tyre | Exaggerated |

Fix the numbers in this order: wheels and wheelbase, then track, then overhangs, then ride height, then the
cabin. A wrong wheelbase makes every later station wrong.

---

## 4. The body shell

| Form | Build it with | Rules |
|---|---|---|
| Main shell, nose, tail, fuselage, hull | **Loft of rounded sections from traced outlines** (`stations_from_outlines` + `kit.loft`) | Read width from the top-view trace, top and bottom from the side-view trace, and corner radii from the front view. Interpolate linearly. Put a station at every kink of every outline (`outline_kinks`). |
| Arches, pods, cheeks, scoops, wing roots, bumpers blending into the body | **Subdivision cage on the design lines** (`kit.design_line_cage` + `kit.subdivision_cage`), one cage for everything that flows together | Edge loops run fully round the arch. Poles go on flat areas. Spacing stays even across highlights. A sharpness per line (see "Rounded bodywork" below). |
| Wings, spoilers, fins, endplates | **Planform x section**: trace the leading and trailing edges in the top view, then loft a NACA-like section defined as fractions of the local chord, with absolute thickness from the side view; endplates are filleted outlines extruded and rounded inward | Never a bevelled box, and never Solidify outwards from a traced line |
| Grilles, lamps, vents, badges | Separate inserts sunk 1-2 mm, or trims and decals | See `hard-surface.md` |

**One shell or panels?** Keep the body one connected shell ("model connected, cut apart later"). Separate only
what animates (doors, hood, flaps) or what needs its own material. Inner and outer panels that sit close
together share topology, or the inner one pokes through. Panel gaps follow the edge loops, and the loops follow
the character lines and highlights.

**Why lofted bodies come out fat**, and the rule that prevents each cause:

| Cause | What happened | Rule |
|---|---|---|
| A free table of section widths | Separate top and bottom half-widths per station put the flare of one view into the other; the plan width came out 38-48 % over | Derive every section from the traces. The plan view is an envelope: no vertex exceeds the plan half-width at its station (`stations_from_outlines` builds inside it) |
| Smooth interpolation between stations | Auto-Bézier handles and blended bridges overshoot a waist in the plan | Interpolate linearly, and add stations where the form changes |
| Uniform scaling of one template section | Scaling to the plan width also grew the height, so the rear third came out 16-18 % deep | Scale width and height independently (`rounded_section(width, height, ...)`) |
| Thickness added outside a traced line | Solidify offset outward, or flipped normals, made a wing tip 41 px thick against 20 | Model the outer surface on the line, and give thin parts absolute thickness inward |

### Rounded bodywork: the professional method

`hard-surface.md` section 3a gives the method in general: design lines first, a sparse quad cage between them, a
sharpness per line, poles only where it is flat, zebra in both directions. On a vehicle it works out like this.

1. **Name the lines from the reference views before any geometry.** For a nose, for example: the centre line
   (the mirror seam), the hood's shoulder and lip, the edge where the nose face meets the cheek, the valley of
   the cheek, the inner rim of a headlight pod, its crest, its outer shoulder, the foot where it meets the
   front wing, and the brow over the lamp. Give each its sharpness in the brief: crisp (crease 1.0), fold
   (0.3 to 0.6), roll with a radius (holding loops at r / 0.57), or smooth.
2. **One cage per side for everything that flows together.** The face, the cheeks and a headlight pod are one
   `design_line_cage`, mirrored, with stations along the length and the named lines across. Built as separate
   parts that butt together, the pods read as curved scoops stuck on the nose instead of sculpted wedges flowing
   into it, however smooth each part is: that was the main shortfall of an otherwise smooth prototype. Use 7 to 9
   stations, with one at every outline kink (`vehicle.outline_kinks`).
3. **Fair each line along its length** (`fair_passes`), never across a crisp line, then clamp it back to the
   traces. A tight roll magnifies every kink in its line.
4. **Openings in the cage**: the lamp socket under the brow and an intake slot under the lip are quad rings
   inset into the cage before subdividing, with their rims creased 1.0. The lamp and lens are separate inserts
   set back into the socket.
5. **Join the cage to a lofted body** by giving the cage's rear ring the loft's front-ring vertex count and
   bridging them (`bmesh.ops.bridge_loops`), or let a lip overhang the joint by 5 to 10 mm and sink the joint
   under it.
6. **Budget from the start.** A pod and nose prototype came out at 10,500 triangles against about 8,000, with
   these savings estimated:
   - open the faces nothing sees (pod rears, the nose underside), about 1,200;
   - set a short, straight fold with a crease instead of two holding lines, about 1,000;
   - make small inserts plain meshes, not cages, about 400.

**Thin aero parts are sections, not subdivided slabs.**
- **A wing is a section lofted along the span** (`kit.loft`, not subdivided). The section is NACA-like: a
  rounded leading edge of radius about 1.1019 t² of the chord, thickest at about 30 % chord, a 2 to 3 mm trailing
  edge (a knife edge aliases), 12 to 16 points. Take the absolute thickness from the side view and the chord
  from the top view, with a station at every planform kink. Taper the tips over two stations in the last
  1.5 × thickness of span (chord 0.85 then 0.6, thickness 0.8 then 0.5), and close them with quad caps (an even
  point count). The tip then reads round in plan and in front view without growing past the traced outline.
- **An endplate is a filleted outline extruded** symmetrically about its traced mid-plane to its absolute
  thickness, then rounded with a weight-limited bevel on the perimeter at width 0.45 × thickness, 3 segments,
  profile 0.5. A bevel cuts inward, so the round never makes the plate thicker, and a width under half the
  thickness keeps the two rounds apart.
- Junctions are hidden intersections: the wing runs 2 to 3 mm into the body and into the endplate. No boolean
  union.

### Recipe: a front wing and an endplate from sections

```python
"""Thin aero parts: a front wing lofted from a NACA-like section through span stations, its tips tapered over
two stations and closed with quad caps, and an endplate extruded from a filleted outline with an inward edge
round. Saves aero.blend and prints the measured sizes."""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

import construction_kit as kit

out_folder = sys.argv[sys.argv.index("--") + 1]
CHORD, THICKNESS, HALF_SPAN = 0.25, 0.03, 0.60   # absolute sizes from the top and side views
TRAILING_EDGE = 0.0025                           # 2-3 mm: a knife edge aliases
POINTS_PER_SIDE = 7                              # 16 section points: even, so the tips cap with quads
TIP_TAPER = ((0.85, 0.80), (0.60, 0.50))         # (chord, thickness) shares at the two tip stations
PLATE_THICKNESS = 0.007


def wing_section(chord, thickness):
    """Closed (x, z) section, leading edge at x = 0: the NACA 4-digit thickness form (leading-edge radius
    1.1019 t^2 of the chord, thickest at 30 % chord) opened to a blunt trailing edge."""
    ratio = thickness / chord

    def half_thickness(x):
        naca = 5.0 * ratio * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x ** 2 + 0.2843 * x ** 3 - 0.1015 * x ** 4)
        closing = 5.0 * ratio * (0.2969 - 0.1260 - 0.3516 + 0.2843 - 0.1015)
        return chord * (naca + x * (TRAILING_EDGE / (2.0 * chord) - closing))

    # Cosine spacing packs points into the leading edge. The upper side runs trailing edge to leading edge
    # (x = 0) and the lower side back on half steps, so the count stays even with one leading-edge point.
    upper = [(1.0 - math.cos(math.pi * index / POINTS_PER_SIDE)) / 2.0 for index in range(POINTS_PER_SIDE, -1, -1)]
    lower = [(1.0 - math.cos(math.pi * (index - 0.5) / (POINTS_PER_SIDE + 0.5))) / 2.0
             for index in range(1, POINTS_PER_SIDE + 2)]
    return [(x * chord, half_thickness(x)) for x in upper] + [(x * chord, -half_thickness(x)) for x in lower]


kit.clear_default_scene()
# Span stations: the tips round off over the last 1.5 x thickness in two stations (chord and thickness
# shrink about the section's middle), so they never grow past the traced tip outline.
tip_step = 1.5 * THICKNESS / 2.0
stations = []
for span in (-HALF_SPAN, -HALF_SPAN + tip_step, -HALF_SPAN + 2 * tip_step, -0.3, 0.0,
             0.3, HALF_SPAN - 2 * tip_step, HALF_SPAN - tip_step, HALF_SPAN):
    steps_from_tip = round((HALF_SPAN - abs(span)) / tip_step)
    chord_share, thickness_share = TIP_TAPER[1 - steps_from_tip] if steps_from_tip < 2 else (1.0, 1.0)
    chord = CHORD * chord_share
    section = kit.translate_section(wing_section(chord, THICKNESS * thickness_share), x=(CHORD - chord) / 2.0)
    stations.append((span, section))
wing = kit.loft("FrontWing", stations)           # quad caps close the tips
wing.data.transform(Matrix.Rotation(math.pi / 2.0, 4, "Z"))   # span along X, leading edge forward (-Y)
count = 2 * POINTS_PER_SIDE + 2                 # points per section; the first and last are the trailing edge
ring_vertices = len(stations) * count            # the loft's rings come first, the cap grids after them
trailing = [edge.index for edge in wing.data.edges
            if all(vertex < ring_vertices and vertex % count in (0, count - 1) for vertex in edge.vertices)]
caps = [edge.index for edge in wing.data.edges if edge.use_edge_sharp]
kit.shade_smooth(wing, design_line_edges=trailing + caps)     # smooth section, sharp trailing edge and tips


def filleted_outline(corners, radii, segments=4):
    """A closed 2D outline with each corner replaced by a circular fillet of its own radius."""
    corners = np.array(corners, dtype=np.float64)
    points = []
    for index, (corner, radius) in enumerate(zip(corners, radii)):
        previous, following = corners[index - 1], corners[(index + 1) % len(corners)]
        toward_previous = (previous - corner) / np.linalg.norm(previous - corner)
        toward_next = (following - corner) / np.linalg.norm(following - corner)
        half_angle = math.acos(float(np.clip(toward_previous @ toward_next, -1.0, 1.0))) / 2.0
        center = corner + (toward_previous + toward_next) / np.linalg.norm(toward_previous + toward_next) * radius / math.sin(half_angle)
        start = corner + toward_previous * radius / math.tan(half_angle)
        end = corner + toward_next * radius / math.tan(half_angle)
        start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
        end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
        sweep = (end_angle - start_angle + math.pi) % (2.0 * math.pi) - math.pi
        points += [center + radius * np.array([math.cos(start_angle + sweep * step / segments),
                                               math.sin(start_angle + sweep * step / segments)])
                   for step in range(segments + 1)]
    return points


# Endplate: the side-view trapezoid (y, z) with a generous top-front round, extruded symmetrically about its
# traced mid-plane, then rounded INWARD by a bevel of 0.45 x thickness, so the round never adds bulk.
outline = filleted_outline([(-0.10, 0.0), (0.16, 0.0), (0.16, 0.12), (-0.04, 0.16)], [0.003, 0.003, 0.003, 0.010])
edit_mesh = bmesh.new()
face = edit_mesh.faces.new([edit_mesh.verts.new((HALF_SPAN - PLATE_THICKNESS / 2.0, y, z)) for y, z in outline])
extruded = bmesh.ops.extrude_face_region(edit_mesh, geom=[face])
bmesh.ops.translate(edit_mesh, verts=[item for item in extruded["geom"] if isinstance(item, bmesh.types.BMVert)],
                    vec=(PLATE_THICKNESS, 0.0, 0.0))
bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
perimeter = {edge for face in edit_mesh.faces if len(face.verts) > 4 for edge in face.edges}
edit_mesh.edges.index_update()
perimeter_edges = [edge.index for edge in perimeter]
mesh = bpy.data.meshes.new("Endplate_L")
edit_mesh.to_mesh(mesh)
edit_mesh.free()
plate = bpy.data.objects.new("Endplate_L", mesh)
bpy.context.scene.collection.objects.link(plate)
kit.bevel_edges(plate, perimeter_edges, width=0.45 * PLATE_THICKNESS, segments=3, profile=0.5)
bpy.context.view_layer.update()

mid_span = kit.section_points(wing, 0.0, axis="X")              # (y, z) of the section at the centre line
tip = kit.section_points(wing, HALF_SPAN - 1e-4, axis="X")
plate_points = kit.world_vertices(plate)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "aero.blend"))
print(json.dumps({"wing_thickness_m": round(float(np.ptp(mid_span[:, 1])), 5),
                  "wing_chord_m": round(float(np.ptp(mid_span[:, 0])), 5),
                  "trailing_edge_m": round(float(np.ptp(mid_span[mid_span[:, 0] > mid_span[:, 0].max() - 1e-6][:, 1])), 5),
                  "tip_thickness_m": round(float(np.ptp(tip[:, 1])), 5), "wing_audit": kit.cage_audit(wing),
                  "plate_thickness_m": round(float(np.ptp(plate_points[:, 0])), 5),
                  "plate_length_m": round(float(np.ptp(plate_points[:, 1])), 5)}))
```

The wing measures 0.030 m thick and 0.250 m in chord at the centre line, with a 2.5 mm trailing edge and tips
at half thickness. The cage audit shows every face a quad, with only the eight valence-3 cap corners as poles.
The endplate stays exactly 7 mm thick after its inward round.

---

## 5. Wheels and tyres

| Decision | Practice |
|---|---|
| Construction | Lathe the whole wheel as one closed solid: rim face, sidewall, shoulders and tread (`wheel_profile` + `profile_spin`). Tread lugs are extruded out of the tyre's own crown faces (`tread_lugs`: every n-th face, so `steps` is a multiple of the lug count), which keeps the tyre one connected solid. Separate spokes, bolts and fan blades go round by a radial array (`radial_array`). |
| Sides around the axle | From the on-screen size: silhouette error = r (1 - cos(180 / n)), kept under a pixel at the closest view. War Thunder's edge count by wheel diameter: under 0.2 m 12; 0.2-0.3 m 16; 0.3-0.4 m 18; 0.4-0.5 m 24; 0.5-0.65 m 32; 0.65-0.9 m 36; 0.9-1.5 m 48. A 16-inch car wheel at hero distance uses about 36. |
| Tread | Geometric lugs only when they break the silhouette at play size (off-road, karts, big cartoon tyres). Otherwise use a normal map: tread is mostly hidden under the arch and repeats. |
| Sidewall text | Texture or decal, never geometry |
| Brake disc and caliper | The disc spins with the wheel. The caliper does NOT spin: it is its own object under the steering node (front) or the body (rear) |
| Mirroring | Avoid negative scale. Build the right-hand wheel as its own object (or reuse the same mesh rotated 180 degrees about Z, and handle the reversed spin sign in code). Negative scale breaks instancing in BabylonJS and flips winding. Camber is set in the engine, not modelled. |
| Hub height | Set it from `rolling_radius(wheel)`, tread included, so the tyre touches z = 0 exactly |
| Budget | Wheels count four times. Keep them lean: tens of percent of the vehicle's triangles at most. |

---

## 6. Separate parts and pivots for game engines

**The hierarchy.** Every node keeps an identity parent inverse, no scale, and its origin on its rotation axis:

```text
Body                    root: origin on the ground under the vehicle centre; faces -Y in Blender (+Z after export)
├── Steer_FL            empty at the front-left hub; steers about local Z (Y up after export)
│   ├── Wheel_FL        origin at the hub centre; spins about local X (the axle) only
│   └── Caliper_FL      does not spin; steers with the knuckle
├── Steer_FR ─ Wheel_FR
├── Wheel_RL            rear wheels hang from the body (or a suspension node), no steering node
├── Wheel_RR
└── Door_L, Hood ...    origin on the hinge line; rotate about the hinge axis only
```

| Engine | Forward | Up | Wheel requirements |
|---|---|---|---|
| glTF / BabylonJS | +Z | +Y | Each wheel a node, origin at the hub |
| Unity | +Z | +Y | WheelColliders are separate objects at the wheel positions, NOT children of the wheel meshes. The collider radius equals the mesh radius. Rear wheels steer 0. The Babylon Toolkit turns a chassis Rigidbody with two or more child WheelColliders into a Havok raycast vehicle (`RaycastWheel` per wheel). |
| Unreal (Chaos) | +X | +Z | Wheel bones accurately centred (an off-centre wheel wobbles, worst under motion blur); each wheel weighted to one bone only; at least a root plus 4 wheel bones; order FL, FR, BL, BR |

Blender's -Y forward and Z up export to glTF's +Z forward and Y up. The `export` tool's FBX preset gives Unity
the same.

**Naming.** End every corner part in its corner: `Wheel_FL`, `Steer_FL`, `Caliper_FL`. Use the same scheme
across LODs (`Wheel_FL_LOD1`). Studios use `wheel_front_left` or `F_L_wheelJNT`. Pick one scheme and never mix.

**Other moving parts:**
- Doors, hoods, flaps, control surfaces and landing gear get their origin on the hinge line (`set_origin`).
  They are exported in the neutral pose (closed, gear down) and animate about one local axis.
- Suspension travel is along the wheel root's down axis.
- Motorbike forks steer about the **rake** axis (about 20-45 degrees from vertical, often 24-28), not about Z,
  so tilt the steering node.

### Recipe: a vehicle with a lofted body, four lathed wheels, axles and steering pivots

This is the vehicle test asset. It is generic: a compact open-wheel buggy.

```python
"""Vehicle test asset: a body lofted from traced outlines, four lathed wheels with extruded tread lugs hung at
their hub centres (front wheels under steering nodes), axles tying them to the body. Saves vehicle.blend and
vehicle_assembly.json, and prints the pivot and stance reports."""
import json
import os
import sys

import bpy

import construction_kit as kit
import vehicle_parts as vehicle

out_folder = sys.argv[sys.argv.index("--") + 1]
FRONT_AXLE_Y, REAR_AXLE_Y = -0.72, 0.73          # wheelbase 1.45 m: the scale anchor of every view
TRACK = 1.10                                      # hub to hub across
WHEEL_RADIUS, WHEEL_WIDTH, RIM_RADIUS = 0.28, 0.22, 0.17
AXLE_RADIUS = 0.03
AXLE_REACH = 0.05                                 # how far each axle end runs into its hub

kit.clear_default_scene()
# Traced outlines, (y, value) in metres: top view half-width, side view top and bottom, front-view radii.
plan_half_width = [(-1.0, 0.30), (-0.75, 0.40), (0.0, 0.42), (0.85, 0.40), (1.1, 0.32)]
side_top = [(-1.0, 0.42), (-0.6, 0.55), (-0.2, 0.90), (0.6, 0.92), (1.1, 0.68)]
side_bottom = [(-1.0, 0.22), (1.1, 0.20)]
shoulder_radius = [(-1.0, 0.06), (1.1, 0.10)]
lower_radius = [(-1.0, 0.03), (1.1, 0.03)]
stations = vehicle.stations_from_outlines(vehicle.outline_kinks(plan_half_width, side_top, side_bottom),
                                          plan_half_width, side_top, side_bottom, shoulder_radius, lower_radius)
body = kit.loft("Body", stations)
body.data.materials.append(bpy.data.materials.new("Body_Paint"))

hub_height = None
for corner, (side, axle) in vehicle.CORNERS.items():
    wheel = vehicle.wheel(f"Wheel_{corner}", WHEEL_RADIUS, WHEEL_WIDTH, RIM_RADIUS, steps=48, tread_blocks=24)
    hub_height = hub_height or vehicle.rolling_radius(wheel)        # tread included: the tyre sits on z = 0
    hub_y = FRONT_AXLE_Y if axle == "front" else REAR_AXLE_Y
    vehicle.mount_wheel(wheel, body, (side * TRACK / 2.0, hub_y, hub_height), steer=(axle == "front"))

axle_material = bpy.data.materials.new("Axle_Metal")
for name, hub_y in (("Axle_Front", FRONT_AXLE_Y), ("Axle_Rear", REAR_AXLE_Y)):
    # The axle runs through the body into both hubs, so every wheel is physically attached.
    axle_end = TRACK / 2.0 + AXLE_REACH
    axle = kit.curve_tube(name, [(-axle_end, hub_y, hub_height), (axle_end, hub_y, hub_height)],
                          AXLE_RADIUS, resolution=12, path_subdivisions=1)
    axle.data.materials.append(axle_material)
    axle.parent = body                            # the body sits at the origin, so the axle keeps its place

bpy.context.view_layer.update()
for part in [body] + vehicle.wheels_of(body) + [bpy.data.objects["Axle_Front"], bpy.data.objects["Axle_Rear"]]:
    kit.smart_unwrap(part)

wheels = vehicle.wheels_of(body)
spec = {"units": "m", "root": "Body",
        "parts": {**{wheel.name: {"attached_to": ["Axle_Front" if wheel.name.endswith(("FL", "FR")) else "Axle_Rear"]}
                     for wheel in wheels},
                  "Axle_Front": {"attached_to": ["Body"]}, "Axle_Rear": {"attached_to": ["Body"]}},
        "expect_embedded": [["Axle_*", "Body"], ["Axle_*", "Wheel_*"]]}
with open(os.path.join(out_folder, "vehicle_assembly.json"), "w") as spec_file:
    json.dump(spec, spec_file, indent=2)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "vehicle.blend"))
print(json.dumps({"hub_height_m": round(hub_height, 4), "pivots": vehicle.pivot_report(wheels),
                  "stance": vehicle.stance_report([body], wheels)}))
```

Then gate it:
- `assembly-check --model vehicle.blend --spec vehicle_assembly.json` passes: no floating parts, every wheel on
  its axle, the axles in the body.
- The pivot report shows every hub offset at 0.0 m, every wheel round about its local X, and the front wheels
  steered.
- `export --model vehicle.blend --out vehicle.glb` writes `Steer_FL` at the hub in glTF coordinates, with
  `Wheel_FL` at zero offset under it, and every part (steering nodes, rear wheels, axles) under `Body`, so
  the whole vehicle is one node tree.

### Recipe: a hinged part with its origin on the hinge line

```python
"""A door (or hood, flap, aileron) whose origin is moved onto its hinge line, so the engine rotates it about
one local axis: through a 60-degree swing the hinge edge stays put while the far edge travels."""
import json
import math

import bpy
import numpy as np

import construction_kit as kit
import vehicle_parts as vehicle

HINGE = (0.45, -0.5, 0.55)              # on the door's front edge, half way up
SWING_DEGREES = 60.0

kit.clear_default_scene()
# A 40 mm thick door panel lofted along Y from its front edge (y = -0.5) to its rear edge (y = 0.4).
section = kit.translate_section(kit.rounded_section(0.04, 0.60, 0.01, 0.01, segments=2), x=0.45, z=0.25)
door = kit.loft("Door_L", [(y, section) for y in (-0.5, 0.4)])
vehicle.set_origin(door, HINGE)
bpy.context.view_layer.update()
before = kit.world_vertices(door)
door.rotation_euler = (0.0, 0.0, math.radians(SWING_DEGREES))   # the engine animates only this
bpy.context.view_layer.update()
moved = np.linalg.norm(kit.world_vertices(door) - before, axis=1)
front_edge = np.abs(before[:, 1] - HINGE[1]) < 1e-6
print(json.dumps({"origin": [round(value, 4) for value in door.location],
                  "hinge_edge_max_move_m": round(float(moved[front_edge].max()), 4),
                  "far_edge_max_move_m": round(float(moved[~front_edge].max()), 4)}))
```

---

## 7. Interiors and cockpits at game budgets

| Camera | What to model | Budget guide |
|---|---|---|
| Chase or third person, closed car | Tinted glass with silhouettes of the seats, steering wheel and headrests. A dark interior texture behind the glass is enough. | A few percent of the vehicle |
| Chase, open cockpit (karts, buggies, bikes, open-wheel racers) | The driver, seat, steering wheel and visible frame are hero parts: they are in the silhouette | Treat the driver as a character asset |
| Cockpit or first person | The dashboard, gauges, steering wheel and mirrors in full, modelled from a camera at the driver's head. Density goes to front-facing surfaces; the floor and rear stay low. | Up to about 20k tris for the whole interior; textures 2048 interior, 1024 x 512 gauges, 512 seats (one sim studio's figures) |

Gauges, screens and stitching are texture. Only a small share of players use the cockpit view, so spend there
only when the game needs it.

---

## 8. LODs

| LOD | Triangles (of LOD0) | What goes | Switch at (Unity screen height) |
|---|---|---|---|
| LOD0 | 100 % | — | > 0.5 |
| LOD1 | 50-55 % | Interior detail, small undercarriage parts, decals, separate bolts and nuts | 0.25-0.5 |
| LOD2 | 25-30 % | Calipers and discs, tread blocks (normal map), wheel sides cut 32 to 16 | 0.1-0.25 |
| LOD3 | 10-12 %, one material | Everything but the silhouette; wheels may merge into the body if nothing rotates at that distance | < 0.1 |

- Halve the count per LOD over 3 to 4 LODs. Judge each LOD from its real viewing distance.
- Moving parts stay separate nodes until the LOD at which nobody can see them move.
- Keep detail toward the rear of a racing vehicle: players mostly see the car ahead from behind.
- Keep normal accuracy on glossy paint and chrome.
- Fast vehicles hide pops, so they can switch earlier.
- Far vehicles can collapse to a single-material proxy drawn in one call.
- **Naming:** `Body_LOD0`, `Body_LOD1` ... as siblings. Unity builds a LOD Group from `_LOD0` to `_LODn` names
  on import, and the Babylon Toolkit exports it. `lod_chain` makes the copies with the construction kit's
  `lod_chain` and transfers LOD0's normals onto each (decimation bends normals).

### Recipe: an LOD chain for a body and a wheel

```python
"""LOD copies by collapse decimation, named for Unity's LOD Group import, with their triangle counts."""
import json

import construction_kit as kit
import vehicle_parts as vehicle

kit.clear_default_scene()
body = kit.loft("Body_LOD0", [(y, kit.rounded_section(0.80, 0.50, 0.12, 0.04, segments=6)) for y in (-1.0, -0.5, 0.4, 1.0)])
wheel = vehicle.wheel("Wheel_FL_LOD0", 0.28, 0.22, 0.17, steps=48, tread_blocks=24)
report = {}
for part in (body, wheel):
    part.data.calc_loop_triangles()
    report[part.name] = {"triangles": len(part.data.loop_triangles), "lods": vehicle.lod_chain(part, [0.5, 0.25, 0.12])}
print(json.dumps(report))
```

Decimation is the fast route. For a hero vehicle, rebuild LOD2 and LOD3 by hand: re-loft with fewer stations
and fewer sides. Collapse decimation cannot keep the arch loops and silhouette shoulders it does not know about.

---

## 9. Vehicle types: what differs

| Type | Key differences |
|---|---|
| Car | Closed shell; glass, interior to the camera's needs; arches hold the stance; four wheels under steering nodes at the front |
| Kart, buggy | Exposed tube chassis (`curve_tube` through traced centre lines), big soft tyres (large shoulder radius), driver in the silhouette, no suspension visible or very simple. Collision is often the body only, so big wheels can clip: keep the wheel collider separate. |
| Motorbike | Two wheels. The front fork steers about the tilted rake axis; the swingarm pivots at the frame; the chain is a texture or an array. The rider leans the whole bike: put a lean node at the ground contact line. |
| Aircraft | Every control surface (ailerons, elevator, rudder, flaps) is its own object with its origin on the hinge line. Exported neutral, flaps up, gear down. Root at the centre of gravity. The propeller is static blades plus a blurred disc for speed. Landing gear has hinge pivots per strut. |
| Boat | (No source in this research; working practice.) Hull lofted from waterlines and sections like a fuselage, with the waterline at a known Z. Rudder and propeller on hinge or spin pivots. The deck is one shell. |
| Tank, tracked | Road wheels and sprockets as spun parts; tracks as a texture-scrolled belt or segment array; turret on a Z pivot, gun on an X pivot; the hull rests on the tracks |

---

## 10. Lessons from a production vehicle build

A vehicle front section was rebuilt over many review rounds against locked reference cameras. These are the
lessons, stated generally.

1. **Faceted versus rounded misread.** The brief called the forms "faceted", so they were built from planes
   with weighted normals. Every width passed, and the review still said "blocky". The reference rolled its
   shoulders over 15 to 45 mm. Measure the radius (§8.4b), then build rounded lofts or cages.
2. **Bulk came from the section table, not the modelling.** Free per-station widths contradicted the plan
   view. Build stations only from traces (section 4).
3. **Holding loops set the radius.** A chamfer does not hold. Size the loops from the measured radius and keep
   rings wide enough, or the global clamp shrinks every radius (`hard-surface.md`).
4. **Pods as primitive soup.** Lamp pods built as boxes with slots read as boxes for three rounds. They passed
   only when rebuilt as multi-section lofts with a recessed housing as a separate insert. Add no new primitives
   after the blockout.
5. **Stations catch what renders hide.** A part 10 to 15 % too fat looked "about right" in renders. The station
   tables found it every time. Measure the stations on the game camera's frames, not only on Blender masks: the
   two disagreed by a centimetre at the wing.
6. **Overhang disagreement between views** (section 2). Decide by sweeping and grading stations, and record
   the split.
7. **Lighting-limited highlight checks.** A highlight-ramp target on the shoulder stayed unreachable even at
   1.5x the reference radius, because the game's studio lighting concentrated the reflection in a narrow band.
   Prove the geometry by its section radius, and log the highlight check as lighting-limited instead of
   inflating the form.
8. **Depth needs value.** A lamp housing read flat until it was deep (several times the lens height), dark,
   and under a brow catching a 2 mm bevel highlight.
9. **Blocks, then blobs, then the third way.** Planar solids with small bevels read as plates and wedges
   (highlight ramps of 3 px against the reference's 22 to 53). A subdivided cage with no design lines read as a
   bar of soap. A sparse cage on the named lines with a sharpness per line made every panel's zebra continuous
   (section 4, "Rounded bodywork").
10. **Smooth is not the same as the right form.** That cage reached about 70 to 75 % of the reference: the front
    view read right, the close and three-quarter views did not. The causes were layout, not technique: a
    box-layout cage builder put poles on every corner, and the face, cheeks and pods were separate cages, so
    the pods read as scoops instead of wedges flowing into the nose.

---

## 11. Budgets (web and BabylonJS first)

| Item | Web / mobile | Desktop | Notes |
|---|---|---|---|
| Player or hero vehicle, LOD0 | 15-30k tris | 30-100k+ | Mobile racers sat around 15-25k; desktop sims 10k-26k in-game from 500k bake sources; AAA console hero cars go to 500k |
| AI or traffic vehicle | 50 % of the hero | 50 % | Far ones as one-material proxies |
| Materials | 2-4 (paint, trim and dark, glass, tyre and rim) | 4-8 | Each material is a draw per mesh per pass; far LODs use one |
| Textures | Body 1024-2048, wheels 256-512 | 2048-4096 | Wheels instanced: one mesh, four nodes |
| Wheels | 4 x (500-1,500) tris | 4 x (2-6k) | Lean, because they count four times |
| Interior | Silhouettes behind tinted glass | Up to about 20k in cockpit view | Section 7 |
| Draw calls per vehicle | 5-10 (body materials + 4 wheels that share one) | 10-25 | Count per pass: shadows draw it again |

---

## 12. Verification checklist

```bash
node <skill>/scripts/bt-blender.mjs view-consistency --spec refs/spec.json                        # settle view disagreements first
node <skill>/scripts/bt-blender.mjs world-gate --spec refs/spec.json --model vehicle.blend        # blockout >= 0.85, final >= 0.9 IoU
node <skill>/scripts/bt-blender.mjs measure-stations --spec refs/spec.json --model vehicle.blend  # no WRONG station, radii within 15 %
node <skill>/scripts/bt-blender.mjs review-render --model vehicle.blend --out review --distance 6 --fov 60
node <skill>/scripts/bt-blender.mjs assembly-check --model vehicle.blend --spec vehicle_assembly.json
node <skill>/scripts/bt-blender.mjs qa-check --model vehicle.blend
node <skill>/scripts/bt-blender.mjs export --model vehicle.blend --out build/vehicle.glb
```

- [ ] The brief records the scale anchor (wheelbase), every view disagreement and the split chosen.
- [ ] `stance_report` matches the reference: wheelbase, track, overhangs, wheel diameter, ride height.
- [ ] The body is built from traces: no station exceeds the plan envelope, and every station is MATCH or CLOSE.
- [ ] Rolled bodywork: named design lines with a sharpness each, one cage for surfaces that flow together,
      `cage_audit` clean, zebra continuous in both directions, a shading ramp of at least 15 px across each roll
      in the game camera.
- [ ] Wings and endplates are sections at absolute thickness: trailing edge 2 to 3 mm, tips tapered and
      quad-capped, endplate rounds inward.
- [ ] `pivot_report` passes: every wheel origin at its hub, round about local X, X across the vehicle, steering
      nodes at the hubs.
- [ ] Moving parts are separate, with identity parent inverses, no scale (no negative scale), hinge origins on
      hinge lines, and corner names in one scheme.
- [ ] assembly-check passes: wheels on axles, nothing floating, intended embeds declared.
- [ ] The LODs are named `_LOD0` to `_LODn`, with the triangle ratios and moving parts as planned.
- [ ] The review render at the gameplay camera reads: wheels, stance and hero features visible at play size.
- [ ] The exported glTF has the hierarchy (`Steer_*` at the hubs, `Wheel_*` at zero offset under them).

---

## Sources

- 80.lv, Irfan Haider, "Modeling Vehicles for AAA Games" — https://80.lv/articles/modeling-vehicles-for-aaa-games/
- BeamNG documentation, "Vehicle Art: Modeling" — https://documentation.beamng.com/modding/vehicle/vehicle-art/modeling/
- BeamNG blog, "A look at vehicle workflow: Part 2" (interiors) — https://beamng.com/game/news/blog/a-look-at-vehicle-workflow-part-2
- the-blueprints.com, "Setting up blueprints in Blender" — https://the-blueprints.com/tutorials/blender
- Blender Artists, "Problem with blueprints/reference pics not matching all views" —
  https://blenderartists.org/t/problem-with-blueprints-reference-pics-not-matching-all-views/1221567
- Car Design News, "What is stance and how do we achieve a good one?" —
  https://www.cardesignnews.com/cars/what-is-stance-and-how-do-we-achieve-a-good-one/451467 ; "Car design
  essentials part 1: bones" — https://www.cardesignnews.com/cars/car-design-essentials-part-1-bones/482965
- Pluralsight, "From 0 to Stunning: 10 Tips for Automotive Modeling" —
  https://www.pluralsight.com/resources/blog/software-development/0-stunning-10-tips-automotive-modeling
- Epic Games, "Vehicle Art Setup in Unreal Engine" and "How to Set Up Vehicles" —
  https://dev.epicgames.com/documentation/en-us/unreal-engine/vehicle-art-setup-in-unreal-engine ,
  https://dev.epicgames.com/documentation/en-us/unreal-engine/how-to-set-up-vehicles-in-unreal-engine
- Unity Manual, "Wheel collider tutorial" —
  https://docs.unity.com/en-us/engine/current/manual/physics-section/physics-overview/collision-section/collider-shapes/wheel-colliders/wheel-collider-tutorial
- Unity Vehicles package, "Getting started" — https://docs.unity3d.com/Packages/com.unity.vehicles@0.1/manual/getting-started.html
- Khronos glTF 2.0 specification, coordinate system — https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html
- War Thunder CDK, "3D models for aircraft" and "Creating a 3D tank model" (edge counts by wheel diameter,
  LOD tables, hinge pivots) — https://wiki.warthunder.com/cdk/232-3d-models-for-aircraft ,
  https://wiki.warthunder.com/cdk/249-creating-a-3d-tank-model
- Aerofly FS SDK, "Aircraft modelling" — https://www.aerofly.com/dokuwiki/doku.php/sdk:aircraft:modelling
- Microsoft Flight Simulator SDK, "LODs" — https://docs.flightsimulator.com/html/mergedProjects/How_To_Make_An_Aircraft/Contents/Modelling/LODs/LODs.htm
- Microsoft Game Dev / Simplygon, "How to Create AAA Quality Vehicle LODs for Racing Games" —
  https://developer.microsoft.com/en-us/games/articles/2025/12/level-of-detail-vehicle-models-simplygon/ ;
  Forza Motorsport 7 customer story — https://simplygon.com/posts/5f1e97cd-b9e9-4746-b669-d6d6e893b662
- iRacing, car modelling blog (2010) — https://www.iracing.com/?p=2624
- Cyberpunk 2077 modding wiki, "Adding wheels, tires and brake calipers" —
  https://wiki.redmodding.org/cyberpunk-2077-modding/modding-guides/vehicles/adding-moving-parts-to-your-vehicle/adding-wheels-tires-and-brake-calipers
- SuperTuxKart, "Making Karts: Modeling" — https://supertuxkart.net/Making_Karts:_Modeling
- Wikipedia, "Bicycle and motorcycle geometry" (rake) — https://en.wikipedia.org/wiki/Bicycle_and_motorcycle_geometry
- Wikipedia, "NACA airfoil" (thickness form, leading-edge radius 1.1019 t²) — https://en.wikipedia.org/wiki/NACA_airfoil
- Blender Artists, "Requesting some advice with edgeloops" (loops along a thin trailing edge) —
  https://blenderartists.org/t/requesting-some-advice-with-edgeloops/430156
- Ali Ismail (Ebal Studios), "Modeling Cars in Polygons" — https://ebalstudios.com/blog/modeling-cars-polygons
- note, Roman Nesuko, "Car in Blender: Eunos Cosmo" (one mesh until the shape is right; routed lines) —
  https://note.com/romannesuko/n/n9e507262bba6
- Unity Discussions, "Ideal poly count for a mobile racing game" —
  https://discussions.unity.com/t/what-would-be-an-ideal-poly-count-for-a-mobile-racing-game/673701
- Babylon Toolkit Agent Reference, `references/unity-authoring-recipes.md` §11 (WheelCollider to Havok raycast
  vehicle) and §20 (web budgets).
