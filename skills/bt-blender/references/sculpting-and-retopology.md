# Sculpting and retopology: headless detail, remeshing, retopology routes, edge flow, baking and seam proof

**Load this when** a model needs organic detail (skin, scales, folds, wear) or a high poly turned into a game
mesh: remeshing a blockout or a generated mesh, retopologising a sculpt to a budget, building LODs, and baking
high-to-low normal and AO maps with proof that the seams will not show in an engine.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the basics:
§8.4a for the bake traps, the pre-bake checklist, the artefact table and PBR sanity values; §5 for weld and
decimate with custom normals; §8.4b for measuring against references. `characters-and-creatures.md` covers
bodies and their blockouts; `hard-surface.md` covers mechanical high-to-low and weighted normals. This file goes
deeper on what headless Blender can do for organic detail and topology, and on proving a bake.

**Helpers.** `scripts/blender/retopology_tools.py` provides:
- detail: `multires_subdivide`, `multires_reshape`, `displace`, `height_image`;
- remeshing: `voxel_remesh`, `quadriflow`, `decimate_to`;
- retopology: `shrinkwrap_fit`, `relax`;
- measurement: `triangle_count`, `manifold_report`, `topology_report`, `surface_deviation`;
- baking and its proof: `bake_high_to_low`, `normal_map_stats`, `normal_seam_report`.

Every recipe below is a complete script. Run it with
`node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. The professional workflow, and what runs headless

| Stage | Studio practice | Headless here | Hand-off |
|---|---|---|---|
| Base | ZSpheres / Skin / box model, then dynamic topology or voxel remesh | `skin_blockout`, `metaball_blockout`, `sdf_inflate`, `voxel_remesh` | |
| Primary and secondary forms | Brush sculpting at increasing multires levels | Shape from the chart and radii; `displace` with masks; shape keys from offsets | Expressive anatomy and likeness need a sculptor |
| Tertiary detail (pores, scales, fabric) | Alphas, stencils, noise brushes | `displace` with procedural textures (LOCAL coordinates) or height images (UV) on multires | |
| Retopology | Quad Draw / Poly Build / snapping, 16-80 h per character (80.lv) | `quadriflow`, Skin cage + `shrinkwrap_fit`, `decimate_to` for non-deforming LODs | Hero faces and shoulders: hand-placed loops |
| UVs | Seams on hard edges and hidden areas | `smart_unwrap`, or bt-unwrap | |
| Bake | Marmoset / Substance / Blender, cage tuned by eye | `bake_high_to_low` with a measured extrusion | |
| Proof | Look at it lit in the engine | `normal_map_stats`, `normal_seam_report`, `review-render` | |

**Measured in Blender 5.3.0 `--background`:**

| Operation | Headless result |
|---|---|
| Sculpt-mode operators (`sculpt.mesh_filter` and brushes) | **Crash**: SIGSEGV, exit 139, in `sculpt_paint::undo::push_begin_ex`. Do not enter sculpt mode headless |
| `object.multires_subdivide` (3 levels), `object.multires_reshape` | FINISHED; 4.6k triangles to about 300k in 1.1 s with the displacement |
| Displace modifier, procedural (Voronoi, LOCAL) and image (UV), masked by vertex groups | Works; 148k-vertex detail in about 1 s |
| Voxel remesh (`object.voxel_remesh`) | Works; 54k triangles in 0.04 s at 1 cm on a 1.75 m figure |
| QuadriFlow (`object.quadriflow_remesh`) | Works with caveats (section 3): about 0.6 s at a 5k budget |
| Cycles selected-to-active bake | Works on CPU; 1024 normal map in 0.3 s |

---

## 2. Headless detail: what replaces the brush

- **Multires is the container.** Subdivide the retopologised (or QuadriFlow) base 2-4 levels, build the detail
  on a copy with the same topology as the top level, and `multires_reshape` it in. The base stays the game mesh
  and the top level is the bake source. Every level multiplies the faces by 4.
- **Displace is the brush.** `displacement = (texture value - mid level) x strength` along the normal.
  - Procedural textures (Voronoi scales, Clouds noise, Musgrave-like ridges) use LOCAL or OBJECT coordinates:
    no UV seams.
  - Image height maps use UV coordinates. The modifier takes the first face it meets for a vertex, so a UV seam
    can show a step: keep displacement images seam-aware (tile them, or keep detail away from seams).
  - Height images can come from anywhere: generated with numpy (`height_image`), painted, scanned, or produced
    by an image model. Store them as float, Non-Color.
- **Vertex groups are the mask.** A region's group (by height band, by bone weights, by distance to a point,
  by a curvature measure) limits where the detail goes, as a masked stroke would.
- **Shape keys are the layers.** Large form changes (a heavier jaw, a bigger belly) as keys from offsets
  (`rigging_tools.add_shape_key`), mixed and applied, keep each change separate and reversible.
- **Geometry Nodes** (Displace Geometry node, Blender 5.0+; Set Position with an Image Texture fed the UV
  attribute) do the same on the evaluated mesh. Not measured here.
- **Multires baking** still exists for a multires-only workflow: `scene.render.bake.use_multires` with
  `.type` NORMALS, DISPLACEMENT or VECTOR_DISPLACEMENT (Blender 5.0+ API; it compares the viewport level, which
  must be 0, with the render level). Selected-to-active (section 6) is more flexible and is what is tested here.

### Recipe: multires detail from masked procedural and image displacement

```python
"""Headless sculpt detail: a 5k-triangle base gets three Multires levels, and the top level is filled from a
displaced copy - procedural Voronoi scales masked to the torso, and an image height map (generated ridges)
on UVs masked to the legs. Saves sculpt.blend with the Multires stack live, ready to bake."""
import json
import math
import os
import sys
import time

import bpy
import numpy as np

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75
LEVELS = 3                         # 3 levels: 4.6k triangles -> about 300k at the top
SCALE_SIZE = 0.03                  # Voronoi cell size, metres
SCALE_DEPTH = 0.006                # metres at full texture value
RIDGE_COUNT = 24                   # ridges across the UV height of the image
RIDGE_DEPTH = 0.004
HEIGHT_MAP_SIZE = 256
TORSO_BAND = (0.9, 1.45)           # metres: where the scales go
LEG_TOP = 0.6                      # metres: the ridges go below this

kit.clear_default_scene()
base = blockout.skin_blockout("Base", blockout.humanoid_chart(height=HEIGHT))
retopo.voxel_remesh(base, voxel_size=HEIGHT / 175.0)
retopo.quadriflow(base, target_triangles=5000, symmetry_axes=("X",))
kit.smart_unwrap(base, island_margin=0.01)
started = time.time()
levels = retopo.multires_subdivide(base, LEVELS)

# The shaped copy: same topology as the top multires level (a Subdivision of the same levels, applied).
shaped = base.copy()
shaped.data = base.data.copy()
shaped.name = "Shaped"
bpy.context.scene.collection.objects.link(shaped)
shaped.modifiers.clear()
smoothing = shaped.modifiers.new("Subdivision", "SUBSURF")
smoothing.levels = LEVELS
kit.apply_modifiers(shaped)

torso = shaped.vertex_groups.new(name="Torso")
torso.add([vertex.index for vertex in shaped.data.vertices if TORSO_BAND[0] < vertex.co.z < TORSO_BAND[1]],
          1.0, "REPLACE")
legs = shaped.vertex_groups.new(name="Legs")
legs.add([vertex.index for vertex in shaped.data.vertices if vertex.co.z < LEG_TOP], 1.0, "REPLACE")

scales = bpy.data.textures.new("Scales", type="VORONOI")
scales.noise_scale = SCALE_SIZE
retopo.displace(shaped, scales, SCALE_DEPTH, coordinates="LOCAL", vertex_group="Torso")

rows = np.linspace(0.0, 1.0, HEIGHT_MAP_SIZE)[:, None]
ridges = 0.5 + 0.5 * np.sin(rows * 2.0 * math.pi * RIDGE_COUNT) * np.ones((1, HEIGHT_MAP_SIZE))
ridge_texture = bpy.data.textures.new("Ridges", type="IMAGE")
ridge_texture.image = retopo.height_image("RidgesHeight", ridges)
retopo.displace(shaped, ridge_texture, RIDGE_DEPTH, coordinates="UV", vertex_group="Legs")

before = np.array([vertex.co[:] for vertex in shaped.data.vertices])
kit.apply_modifiers(shaped)
after = np.array([vertex.co[:] for vertex in shaped.data.vertices])
retopo.multires_reshape(base, shaped)
bpy.data.objects.remove(shaped)
base.name = "Sculpt"
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "sculpt.blend"))
print(json.dumps({"levels": levels, "top_level_vertices": len(after),
                  "largest_offset_m": round(float(np.linalg.norm(after - before, axis=1).max()), 5),
                  "seconds": round(time.time() - started, 2)}))
```

Measured: 3 levels, 147,586 vertices at the top level, largest offset 3.6 mm, 1.1 s.

---

## 3. Remeshing: voxel, QuadriFlow, decimate

| Tool | Gives | Destroys / needs | Use for | Never for |
|---|---|---|---|---|
| **Voxel remesh** | A closed, manifold, even quad grid; overlaps fused | UVs, vertex groups, shape keys, multires, every data layer; needs thickness (Solidify flat parts first) | Fusing a blockout or a kitbash into one shell; a sculpt base; a clean input for QuadriFlow | The final game mesh: no edge flow |
| **QuadriFlow** | Curvature-aligned quads to a face count, optional mirror symmetry | Every data layer; a manifold, consistently wound input with no edge under 0.1 mm, no Multires, Object Mode | An automatic quad retopology of an organic form; a subdivision base | Intersecting input (voxel remesh first); final loops of a hero face |
| **Decimate (Collapse)** | The closest shape at a triangle ratio; keeps UVs (seams can drift) and vertex groups | Edge flow: the result is triangles with poles everywhere | LODs, a lighter bake source, static props | The topology of a deforming mesh |
| **Decimate (Planar / Un-Subdivide)** | Dissolves flat regions / reverses a subdivision | | Hard-surface cleanup; a lower level of a grid mesh | |

**Voxel size.** About two voxels survive as the smallest detail. Use 1/150-1/250 of the height for a
character base (1 cm on 1.75 m), finer for a bake source. Preserve Volume costs time and keeps the size;
adaptivity above 0 turns Fix Poles off and adds triangles.

**QuadriFlow, measured on Blender 5.3.0:**
- **Give a face count.** Headless, only `mode="FACES"` with `target_faces` is read; the ratio and edge-length
  modes are converted to a face count only by the operator's UI pop-up. `quadriflow` takes a triangle budget,
  asks for 92 % of it and retries lower until the result fits.
- **It refuses small meshes** with "needs to be manifold" even when they are (a 1.75 cm figure). `quadriflow`
  solves at a 2 m size and scales back.
- **Symmetry leaves the mirror seam open**: 144 open edges on a biped, seam vertices up to 2.7 mm off the plane.
  `quadriflow` snaps the open-edge vertices onto the plane and welds them (welding interior vertices near the
  plane instead fuses unrelated edges), retries another seed when the weld fails, and falls back to a
  whole-mesh solve on shapes whose seam never welds (`"symmetric": false`). Over 30 biped runs (five body
  shapes, three budgets, two scales) every result was manifold.
- **It is not deterministic**: the same input and seed gave 4,500 triangles in one run and needed a second
  seed for 4,612 in the next. Gate on the measured result, not on the request.
- **It lands well under large budgets** on simple forms: asking 12k gave 6.9-11.3k. It does not add loops
  where a joint bends.

---

## 4. Retopology routes

| Route | Loops placed by | Poles | Deviation from the high poly | Choose when |
|---|---|---|---|---|
| **QuadriFlow** | The curvature cross field | Many (59 on a 4.4k biped), none on joints in the test | p95 4.2 mm, max 27 mm (thin tips are lost) | Organic forms where clean quads matter more than exact loops; LOD0 of non-hero characters |
| **Skin cage + shrinkwrap** | The chart: one ring per joint point | Few (46), only where branches meet | Level 1 (1.6k): p95 9.5 mm; level 2 (6.3k): p95 0.9 mm | Characters and creatures built from a chart: the loop layout a rigger wants, all quads |
| **Decimate** | Nobody | Everywhere (2,302 on 5k) | p95 0.24 mm | LODs and static meshes; never a deforming LOD0 |
| **Manual (GUI)** | The artist | Placed on purpose | As drawn | Hero faces, shoulders, anything a lead will review loop by loop |

**Shrinkwrap settings for retopology** (the headless stand-in for snapping while drawing):

| Wrap method | Behaviour | Use |
|---|---|---|
| Nearest Surface Point | Each vertex to the closest point on the high poly | The default for a cage close to the surface |
| Project (along normals, both directions) | Along the vertex normal, with an optional limit | A cage that sits inside or outside the high; avoids sliding across thin parts |
| Target Normal Project | Smoother projection using the target's normals; slower | Retopology over noisy or scanned detail |
| Nearest Vertex | Snaps to vertices | Rarely: it clumps |

Snap mode: On Surface, Outside Surface (offset always outward) or Above Surface (offset along the smooth
normal) with a small offset keeps a retopology shell just outside the sculpt. After shrinkwrap, `relax`
(Laplacian smoothing, then a re-projection) evens the spacing; on the test asset it changed the deviation
by under 0.1 mm, because the skin cage was already evenly spaced.

### Recipe: three retopology routes on one high poly, measured the same way

```python
"""Three retopology routes on one high poly, measured the same way: QuadriFlow (automatic quads), a skin
cage shrinkwrapped onto the high poly (loops placed by construction) and collapse decimation (no flow, for
contrast). Prints triangles, poles and the two-way surface deviation of each. Saves retopology.blend."""
import json
import os
import sys

import bpy

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75
HIGH_VOXEL = 0.006                 # the "sculpt": a fine voxel remesh of the blockout
BUDGET = 5000
JOINT_RADIUS = 0.04


def copy_of(source, name):
    """An independent copy of a mesh object, linked to the scene."""
    duplicate = source.copy()
    duplicate.data = source.data.copy()
    duplicate.name = name
    bpy.context.scene.collection.objects.link(duplicate)
    return duplicate


def measure(low, high, joints):
    """The numbers that compare retopology routes: budget, poles (and how many sit on a joint), deviation."""
    topology = retopo.topology_report(low, joints=joints, joint_radius=JOINT_RADIUS)
    deviation = retopo.surface_deviation(low, high)
    return {"triangles": topology["triangles"], "poles": topology["poles"],
            "poles_at_joints": topology["poles_at_joints"], "manifold": topology["manifold"],
            "high_to_low_p95_mm": round(deviation["high_to_low"]["p95_m"] * 1000.0, 2),
            "high_to_low_max_mm": round(deviation["high_to_low"]["max_m"] * 1000.0, 2)}


kit.clear_default_scene()
chart = blockout.humanoid_chart(height=HEIGHT)
joints = [bone.head for bone in chart if bone.name.endswith(("Arm", "ForeArm", "UpLeg", "Leg"))]
high = blockout.skin_blockout("High", chart)
retopo.voxel_remesh(high, voxel_size=HIGH_VOXEL)
routes = {"high_triangles": retopo.triangle_count(high)}

quadriflow_low = copy_of(high, "Low_QuadriFlow")
retopo.quadriflow(quadriflow_low, target_triangles=BUDGET, symmetry_axes=("X",))
routes["quadriflow"] = measure(quadriflow_low, high, joints)

# The skin cage has a ring of quads around every bone and its poles at the branch points: the loops a
# rigger wants. Shrinkwrap pulls it onto the sculpt; relax evens the spacing and re-projects.
for subdivisions in (1, 2):
    cage = blockout.skin_blockout(f"Low_SkinCage{subdivisions}", chart, subdivisions=subdivisions)
    retopo.shrinkwrap_fit(cage, high, method="NEAREST_SURFACEPOINT", wrap_mode="ON_SURFACE")
    retopo.relax(cage, iterations=3, factor=0.5, keep_on=high)
    routes[f"skin_cage_{subdivisions}"] = measure(cage, high, joints)

decimated = copy_of(high, "Low_Decimate")
retopo.decimate_to(decimated, BUDGET, symmetry_axis="X")
routes["decimate"] = measure(decimated, high, joints)
for obj in bpy.data.objects:
    obj.data.materials.append(bpy.data.materials.get("Body") or bpy.data.materials.new("Body"))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "retopology.blend"))
print(json.dumps(routes))
```

Measured (high poly 147k triangles):

| Route | Triangles | Poles | Poles at joints | High-to-low p95 / max |
|---|---|---|---|---|
| QuadriFlow | 4,448 | 59 | 0 | 4.2 / 27.0 mm |
| Skin cage level 1, shrinkwrapped | 1,572 | 46 | 0 | 9.5 / 20.8 mm |
| Skin cage level 2, shrinkwrapped | 6,288 | 46 | 0 | 0.9 / 6.0 mm |
| Decimate | 5,000 | 2,302 | 0 | 0.24 / 11.1 mm |

The deviation is not the only score: decimation is closest but has no flow, and QuadriFlow's poles are
where its field put them. Pick by the table above, then measure.

---

## 5. Edge flow for a game low poly that bakes and deforms

- **Silhouette first.** "Add more polygons where there's curvature, less where it's straight" and "don't waste
  polys where they don't add to the silhouette" (Polycount). A review render at play size decides.
- **Flow follows the form.** Loops follow anatomy or the design lines of clothing and armour (80.lv); in
  deforming areas, never end a loop mid-surface or drop a triangle that breaks the surrounding loops
  (Frozenbyte).
- **Poles on flat, non-deforming areas**; check with `topology_report(joints=...)`.
- **Hard edges only on UV seams**, and at mechanical bends of about 45-90 degrees or more: a hard edge on a seam
  costs no extra vertices (Polycount, Normal Map Modeling). Organic low polys are usually all smooth.
- **Support edges** on the low poly are the best fix for skewed bake detail (Polycount, Texture Baking).
- **Triangulate before baking**, and ship that triangulation: the engine re-triangulating quads differently
  shifts the shading the map was baked for ("x-shaped smoothing errors", Marmoset). Mirror the triangulation
  on mirrored halves.
- **Bake the whole mesh**, not a mirrored half; move mirrored or stacked UV islands one whole UV tile away
  during the bake.

---

## 6. High-to-low baking, deeper than the checklist

Guide §8.4a has the pre-bake checklist and the artefact table. What it leaves to judgement:

**Size the cage from a measurement.** Run `surface_deviation(low, high)` first. The bake rays start
`cage_extrusion` outside the low poly and travel `max_ray_distance` inward; the extrusion must exceed the
furthest the high poly stands outside the low (the high-to-low maximum on convex areas), and the ray distance
must reach the deepest point inside. On the test asset the high stands up to 6 mm proud: an extrusion of 2 cm
and a ray of 4 cm baked clean; 0 (Blender's default) failed.

**Padding (Polycount, Edge padding):**

| Map size | Padding | UV gutter between islands |
|---|---|---|
| 256 | 2 px | 4 px |
| 512 | 4 px | 8 px |
| 1024 | 8 px | 16 px |
| 2048 | 16 px | 32 px |
| 4096 | 32 px | 64 px |

**Tangent basis.** "The game engine and the baking tool should use the same tangent basis" (Polycount).
Blender bakes in MikkTSpace; Unity uses MikkTSpace; the glTF specification says clients should compute
MikkTSpace when tangents are absent. **BabylonJS does not**: without a TANGENT attribute it builds a
screen-space-derivative frame in the shader (`bumpFragmentMainFunctions.fx`), which differs from MikkTSpace
most along UV seams and on stretched islands. Export tangents for BabylonJS: the skill's `export` adds them
when a material has a normal map (`--tangents auto`); for rigs exported with `rigging_tools.export_rig`, pass
`{"export_tangents": True}` (measured: +22 % on a 5k skinned character's file).

**Green channel.** Blender, Unity, glTF and BabylonJS use +Y (OpenGL). The BabylonJS glTF loader handles its
own handedness flip, so ship Blender's bake as it is. A DirectX map (3ds Max, Unreal, CryENGINE, Source)
must be flipped once on import. A flipped map passes the whole-map statistics: only the seam check (section 7)
caught it.

**AO bakes.** Cycles AO uses the World's AO distance (default 10 m, far too long for a character: set it to a
fraction of the model, 0.1-0.3 m) and ignores lights. Floating high-poly parts cast unwanted AO: bake them
exploded, or with a shorter distance than the floater's gap.

**Curvature** for wear and dirt masks: Cycles Geometry > Pointiness, or the AO node with Inside for convexity.

### Recipe: bake a normal map and prove it, then prove two broken bakes fail

```python
"""High-to-low normal bake with proof. A detailed high poly (voxel-remeshed blockout with displaced scales) is
baked onto its 5k QuadriFlow low poly with a ray cage, then verified: whole-map statistics, and a seam
check that decodes the map through the MikkTSpace frame and compares it with the high poly's normal. The
same checks run on two classic failures - zero cage extrusion and a flipped green channel - to show they
fail. Saves bake.blend and low_normal.png."""
import json
import os
import sys

import bpy
import numpy as np

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75
MAP_SIZE = 1024
MARGIN = 8                         # pixels of padding at 1K (Polycount: 2 at 256, 4 at 512, 16 at 2K)
CAGE_EXTRUSION = 0.02              # metres: more than the high poly ever stands outside the low
MAX_RAY_DISTANCE = 0.04            # about twice the extrusion
SCALE_DEPTH = 0.006
SEAM_P95_LIMIT = 3.0               # degrees: the seam gate this recipe proposes
SEAM_SHARE_LIMIT = 0.05


def flipped_green(image):
    """A copy of a normal map with the green channel inverted (a DirectX map read as OpenGL)."""
    pixels = np.empty(image.size[0] * image.size[1] * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(-1, 4)
    pixels[:, 1] = 1.0 - pixels[:, 1]
    copy = bpy.data.images.new(image.name + "_flipped", image.size[0], image.size[1], float_buffer=True)
    copy.colorspace_settings.name = "Non-Color"
    copy.pixels.foreach_set(pixels.ravel())
    return copy


def seam_gate(report):
    """True when the seams would not show: 95 % of samples within 3 degrees, under 5 % over 5 degrees."""
    return report["error_p95_degrees"] <= SEAM_P95_LIMIT and report["error_over_limit_share"] <= SEAM_SHARE_LIMIT


kit.clear_default_scene()
chart = blockout.humanoid_chart(height=HEIGHT)
low = blockout.skin_blockout("Low", chart)
retopo.voxel_remesh(low, voxel_size=HEIGHT / 175.0)
retopo.quadriflow(low, target_triangles=5000, symmetry_axes=("X",))
kit.smart_unwrap(low, island_margin=0.01)

high = low.copy()
high.data = low.data.copy()
high.name = "High"
bpy.context.scene.collection.objects.link(high)
smoothing = high.modifiers.new("Subdivision", "SUBSURF")
smoothing.levels = 3
scales = bpy.data.textures.new("Scales", type="VORONOI")
scales.noise_scale = 0.03
retopo.displace(high, scales, SCALE_DEPTH, coordinates="LOCAL")
kit.apply_modifiers(high)

normal_map = retopo.bake_high_to_low(low, high, size=MAP_SIZE, cage_extrusion=CAGE_EXTRUSION,
                                     max_ray_distance=MAX_RAY_DISTANCE, margin=MARGIN)
good = {"stats": retopo.normal_map_stats(normal_map, low), "seams": retopo.normal_seam_report(low, normal_map, high)}
good["pass"] = good["stats"]["pass"] and seam_gate(good["seams"])

no_cage = retopo.bake_high_to_low(low, high, size=MAP_SIZE // 4, cage_extrusion=0.0, max_ray_distance=0.0,
                                  margin=MARGIN // 2)
broken = {"stats": retopo.normal_map_stats(no_cage, low),
          "seams": retopo.normal_seam_report(low, no_cage, high, inset_pixels=1.0)}
broken["pass"] = broken["stats"]["pass"] and seam_gate(broken["seams"])

flipped = flipped_green(normal_map)
wrong_green = {"stats": retopo.normal_map_stats(flipped, low), "seams": retopo.normal_seam_report(low, flipped, high)}
wrong_green["pass"] = wrong_green["stats"]["pass"] and seam_gate(wrong_green["seams"])

normal_map.filepath_raw = os.path.join(out_folder, "low_normal.png")
normal_map.file_format = "PNG"
normal_map.save()
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "bake.blend"))
print(json.dumps({"good": good, "zero_extrusion": broken, "flipped_green": wrong_green}))
```

---

## 7. Proving a normal map: statistics and seams

`normal_map_stats` checks the whole map inside the UV islands: the mean must be near (0.5, 0.5, 1.0) and almost
no texel may point backwards (blue under 0.5). It catches failed rays and wrong colour spaces.

`normal_seam_report` checks where engines show errors: along every UV seam edge it samples the map just inside
each of the two islands (at a quarter, half and three quarters of the edge, `inset_pixels` in), decodes the
texel exactly as a shader does (through the MikkTSpace tangent frame interpolated at that point, +Y green),
and compares the decoded normal with the high poly's smooth normal where the bake ray from that point lands.
A clean bake decodes to the high poly on both sides, so the seam vanishes. A wrong green channel, a different
tangent basis, missed rays or skew all show as angular error.

Measured on the test asset (1024 map, 8 px margin; values are degrees):

| Bake | Mean RGB | Low-blue texels | Seam median / p95 | Seam samples over 5 degrees | Verdict |
|---|---|---|---|---|---|
| Good (extrusion 2 cm, ray 4 cm) | 0.50, 0.50, 0.996 | 0 % | 0.27 / 1.1 | 0.3 % | Pass |
| Zero extrusion (Blender's default) | 0.50, 0.50, 0.78 | 22 % | 3.9 / 167 | 41 % | Fails both checks |
| Green flipped (DirectX map read as OpenGL) | 0.50, 0.50, 0.996 | 0 % | 8.3 / 21 | 70 % | Passes the statistics, fails the seams |

Proposed gate: **seam p95 at or under 3 degrees and at most 5 % of samples over 5 degrees**, plus the statistics
pass. On a smooth (undetailed) high poly the same good bake measured a median of 0.01 degrees and a p95 of
0.75; decoding at face centres agrees with Blender's own normals within 0.4 degrees median, which is the
floor of the method.

---

## 8. Budgets (web and BabylonJS first)

| Item | Web / mobile | Desktop | Notes |
|---|---|---|---|
| Sculpt / bake source | 0.2-2M triangles | 2-20M | Triangles smaller than a bake texel slow the bake without improving it: decimate the source to about one triangle per texel |
| Multires levels over a 5k base | 3 (about 300k) | 4-5 (1.2-5M) | Each level is x4 |
| Character normal map | 1024 | 2048 (4096 cinematic) | Same size as the base colour; WebP / KTX2 for delivery |
| Prop normal map | 256-512 | 512-1024 | Texel density by camera: `art-style-and-genre.md` §4 |
| Padding | 8 px at 1K, 16 px at 2K | | Section 6 table |
| Bake time (Cycles CPU, 1024) | 0.3 s normal; AO about 64 samples | | Measured on the test asset |
| Tangents in the glTF | Export them | | +22 % file size measured; correct normal mapping in BabylonJS |

---

## 9. Pitfalls

| Pitfall | What happens | Fix |
|---|---|---|
| Entering sculpt mode headless | Blender 5.3.0 segfaults (exit 139) | Multires + Displace + reshape instead |
| QuadriFlow with `mode="RATIO"` or `"EDGE"` from Python | The operator source converts them to a face count only in the UI pop-up | Give `target_faces` (`quadriflow` takes a triangle budget) |
| QuadriFlow on a mesh with overlaps or flipped faces | "needs to be manifold", CANCELLED, no exception | `voxel_remesh` first; check `manifold_report` |
| QuadriFlow symmetry | Open mirror seam | `quadriflow` welds it and reports `"symmetric"` |
| Voxel remesh after UVs, weights or shape keys | All lost | Remesh first, then build the rest |
| Decimated mesh used as LOD0 of a character | Poles everywhere, bad deformation and shading | QuadriFlow or a cage for LOD0; decimate for LODs only |
| Displace on a low-density mesh | Nothing visible, or spikes | Displace only after enough subdivision (multires top level) |
| Image displacement across a UV seam | A step along the seam | Procedural (LOCAL) textures there, or seam-aware images |
| Bake with the default 0 extrusion | Mean blue 0.78, 22 % backwards texels | Size the cage from `surface_deviation` |
| Green channel flipped | Passes whole-map statistics; lighting inverted on one axis | `normal_seam_report` catches it (p95 21 degrees) |
| glTF without tangents in BabylonJS | Seams and swimming highlights on curved islands | `export --tangents auto` (the default), or `export_tangents=True` for `export_rig` |
| Packed float bake in a glTF | Six times too dark (guide §8.4a) | Save to a file, or 8-bit sRGB / Non-Color data |

---

## 10. Verification checklist

```bash
node <skill>/scripts/bt-blender.mjs qa-check --model low.blend --profile web
node <skill>/scripts/bt-blender.mjs assembly-check --model low.blend
node <skill>/scripts/bt-blender.mjs review-render --model low.blend --out review --pixel-height 180
node <skill>/scripts/bt-blender.mjs measure-stations --spec refs/spec.json --model low.blend   # the low still matches the sheet
node <skill>/scripts/bt-blender.mjs export --model low.blend --out build/low.glb
node <skill>/scripts/bt-blender.mjs validate-gltf build/low.glb
```

- [ ] The high poly is one manifold shell (or one per part) and the bake source is under the size limit.
- [ ] The low poly is within budget, manifold, with poles off the joints (`topology_report`).
- [ ] `surface_deviation(low, high)` is recorded; the cage extrusion exceeds its high-to-low maximum.
- [ ] `normal_map_stats` passes; `normal_seam_report` p95 at or under 3 degrees, at most 5 % over 5 degrees.
- [ ] The low poly ships with the triangulation it was baked with, and with tangents in the glTF.
- [ ] Padding matches the map size; no island closer than the gutter.
- [ ] The review render shows the detail at play size; detail that does not survive there was not worth baking.

---

## Sources

- Blender Manual (5.3 source): Retopology / remeshing; Remesh, Decimate, Shrinkwrap, Multiresolution and
  Displace modifiers; Cycles baking; snapping; Poly Build; AO and Geometry nodes; Displace Geometry node —
  https://projects.blender.org/blender/blender-manual/raw/branch/main/manual/modeling/meshes/retopology.rst ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/remesh.html ,
  https://docs.blender.org/manual/en/5.0/modeling/geometry_nodes/geometry/operations/displace_geometry.html
- Blender Python API: bpy.ops.object (quadriflow_remesh, voxel_remesh, multires_*); BakeSettings;
  WorldLighting; export_scene — https://docs.blender.org/api/current/bpy.ops.object.html ,
  https://docs.blender.org/api/current/bpy.types.BakeSettings.html ,
  https://docs.blender.org/api/current/bpy.types.WorldLighting.html ,
  https://docs.blender.org/api/current/bpy.ops.export_scene.html
- Blender source, QuadriFlow manifold check (object_remesh.cc) —
  https://projects.blender.org/blender/blender/raw/branch/main/source/blender/editors/object/object_remesh.cc
- Polycount wiki: Normal map; Texture Baking; Normal Map Technical Details; Normal Map Modeling; Edge padding;
  Ambient occlusion map; Curvature map; Topology; ReTopology Modeling — http://wiki.polycount.com/wiki/Normal_map ,
  http://wiki.polycount.com/wiki/Texture_Baking , http://wiki.polycount.com/wiki/Normal_Map_Technical_Details ,
  http://wiki.polycount.com/wiki/Normal_Map_Modeling , http://wiki.polycount.com/wiki/Edge_padding ,
  http://wiki.polycount.com/wiki/Ambient_occlusion_map , http://wiki.polycount.com/wiki/Curvature_map ,
  http://wiki.polycount.com/wiki/Topology , http://wiki.polycount.com/wiki/ReTopologyModeling
- Khronos, glTF 2.0 specification (tangents, normal textures) — https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html
- BabylonJS source: glTF loader (normal-map inversions) and bumpFragmentMainFunctions.fx (cotangent frame) —
  https://github.com/BabylonJS/Babylon.js/blob/master/packages/dev/loaders/src/glTF/2.0/glTFLoader.pure.ts ,
  https://github.com/BabylonJS/Babylon.js/blob/master/packages/dev/core/src/Shaders/ShadersInclude/bumpFragmentMainFunctions.fx
- Marmoset, Toolbag baking tutorial — https://marmoset.co/posts/toolbag-baking-tutorial/
- 80.lv, Topology for game characters — https://80.lv/articles/topology-for-game-and-game-based-characters
- Frozenbyte wiki, 3D asset workflow: retopology — https://wiki.frozenbyte.com/index.php/3D_Asset_Workflow:_Retopology
