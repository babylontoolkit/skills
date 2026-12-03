# Geometry Nodes: scatter, sweeps, arrays, and shipping instances to engines

**Load this when** an asset or a level piece is made by rule rather than by hand: rocks, grass tufts or debris
scattered over a surface, a road, rail, kerb or cable swept along a path, posts, sleepers or lamps placed
along a curve, or any parametric piece you will regenerate with new numbers. Load it in particular when you
must decide whether repeated objects ship as one realised mesh or as instances, because that decision changes
the file size, the draw calls and what each engine does on import.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the basics:
§6 (operators need context and return CANCELLED instead of raising), §7.1 (the 5.x API: build interfaces with
`interface.new_socket`, set modifier inputs through `modifier.properties.inputs`, never `mod["Socket_1"]`) and
§3 (the import and export operators). This file goes deeper and does not repeat them.

**Helpers.** `scripts/blender/geometry_nodes_builders.py`:
- building trees: `new_geometry_group`, `add_node`, `link`, `input_identifiers`;
- driving modifiers: `add_modifier`, `set_input`, `set_input_attribute`, `node_warnings`;
- ready groups: `scatter_group`, `sweep_group`, `curve_array_group`, `realize_group`;
- measuring: `instance_count`, `instance_transforms`;
- shipping: `realize_to_mesh`, `instances_to_objects`.

Every recipe below is a complete script. Save it and run
`node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`; the launcher puts the helpers on `sys.path`.

---

## 1. The professional workflow

1. **One node group per job, with its knobs on the interface.** Density, seed, scale range, spacing: every
   number you might tune is a group input, so a build script sets it and nobody edits nodes. Name the groups
   (`BT_Scatter`) and rebuild them in place on every run: `new_geometry_group` clears a group of the same name
   instead of making `.001` copies.
2. **Instances first, realise last.** Points, instances and curves are cheap; real geometry is not. Measured on
   5.3.0: 50,000 scattered icospheres (642 vertices each) evaluated in 0.004 s as instances and in 0.15 s, with
   8.1 million vertices, realised. Everything that can act on instances (rotate, scale, pick a variant)
   happens before any Realize Instances node.
3. **Masks are data, not node edits.** Paint or compute a vertex group or attribute (`scatter_mask`,
   `path_mask`), feed it to a field input with `set_input_attribute`, and the group never changes per level.
4. **Seed everything, record the seed.** Every random node has a seed input fed from the group's Seed plus a
   per-purpose offset, so scale, yaw and variant pick are independent streams. Write the seed into the asset
   (a custom property) or the variation manifest (see `procedural-generation.md`).
5. **Measure before you look.** `instance_count` and `instance_transforms` (sorted, so two runs compare value
   for value) prove the result. `node_warnings(modifier)` returns what the node editor would show in red:
   check it after every build, because a broken link does not raise.
6. **Decide how it ships** (section 6), convert, export, validate (`export`, `validate-gltf`) and look at it in
   the engine.

---

## 2. Building node trees headless on 5.3

`new_geometry_group(name, inputs, outputs)` creates the interface (`tree.interface.new_socket`), a Group Input
and a Group Output. Inputs declared with `"field": True` accept a per-element attribute from the modifier.
Then `add_node(tree, "GeometryNode…", column, row, **properties)` and `link(tree, a, "Socket", b, "Socket")`.

Set node properties **before** linking: `data_type`, `mode`, `domain` and `input_type` decide which sockets
exist. Many nodes keep a socket per mode with the same name and only enable the current one; `link` takes
the *enabled* socket of that name and raises `KeyError` listing the enabled ones when there is none.

Socket facts read on 5.3.0 that differ from tutorials and from memory:

| Node | What 5.3.0 has |
|---|---|
| Random Value | Only four inputs per data type: `Min`, `Max`, `ID`, `Seed` (FLOAT also has `Probability` for BOOLEAN). Set `data_type` first, then link by name; positional indices from older versions point at disabled sockets |
| Resample Curve | `Mode` is a **menu socket** (`"Count"` / `"Length"`), set with `node.inputs["Mode"].default_value = "Length"`, not a node property |
| Set Curve Normal | `Mode` is a menu socket too: `"Minimum Twist"`, `"Z Up"`; inputs `Curve`, `Selection`, `Mode`, `Normal` |
| Set Shade Smooth | Geometry input is called `Mesh`, not `Geometry`; the output is index 0 |
| Distribute Points on Faces | Inputs `Mesh`, `Selection`, `Density`, `Seed`; outputs `Points`, `Normal`, `Rotation`; `distribute_method` `RANDOM` or `POISSON` |
| Instance on Points | `Points`, `Selection`, `Instance`, `Pick Instance`, `Instance Index`, `Rotation`, `Scale` |
| Realize Instances | `Geometry`, `Selection`, `Realize All`, `Depth`, `Preserve Normals` (a Selection makes a partial realise possible) |
| Curve to Mesh | `Curve`, `Profile Curve`, `Scale`, `Fill Caps` plus miter inputs; point attributes of both the path and the profile reach the mesh (measured) |
| Curve to Points | `mode` `EVALUATED` / `COUNT` / `LENGTH`; outputs `Points`, `Tangent`, `Normal`, `Rotation` |
| Collection Info | `Separate Children` and `Reset Children` inputs: both on to pick one child per point at the child's own origin |
| Switch | `input_type="GEOMETRY"` gives `Switch`, `False`, `True` -> `Output` |

The modifier side: `set_input(modifier, "Density", 3.0)` writes
`getattr(modifier.properties.inputs, identifier).value`; `set_input_attribute(modifier, "Density Mask",
"scatter_mask")` switches that input's `type` to `ATTRIBUTE` and names the attribute (a vertex group counts).

**The rotation frame of a point on a curve.** Curve to Points and Sample Curve give a rotation whose local Z is
the tangent and local X the curve normal (measured). An asset modelled with -Y forward and +Z up needs the
local Euler (-90°, 0°, 180°) on top; `curve_array_group` applies it (`CURVE_FRAME_TO_ASSET_EULER`). Measured on
a rising curve: the post's -Y lay along the chord (0.80, 0.59, 0.12) and its +Z stayed at 0.993 of vertical.

---

## 3. Scatter: density, masks, rotation and scale

`scatter_group` is the production pattern: Distribute Points on Faces with `Density x mask`, a Collection
Info of variants, a random variant per point, a seeded uniform scale, an optional alignment to the surface and
a random yaw about the instance's own up axis, optionally the surface kept and optionally a realise.

| Decision | Choose | Because |
|---|---|---|
| Random or Poisson disk | **Random** for ground cover, debris, foliage; **Poisson** (`Distance Min`) for props that must not touch (rocks, trees, crates) | Random is cheap and its count tracks density x area (measured: density 5 on 10,000 m² gave exactly 50,000); Poisson rejects points, so the count falls below density x area as the distance grows |
| Mask by vertex group, attribute or texture | **Vertex group / attribute** for authored masks; a **texture** only when the mask is finer than the mesh | A vertex-group mask is interpolated across faces, so its resolution is the mesh's: subdivide the ground where the edge of the mask matters |
| Align to normal | **0** for trees, posts, buildings (they grow up); **0.6–1** for rocks, debris, moss, decals on slopes | Upright objects on a slope look wrong tilted; loose objects look glued on when upright |
| Scale range | 0.8–1.2 for props, 0.6–1.4 for rocks and foliage; never negative | A negative scale mirrors the instance: BabylonJS thin instances with mixed positive and negative determinants render wrong (its documented limitation) |
| Yaw | Random for everything without a facing | Repeated identical orientation is the first thing a player notices |
| Variants | 3–5 per kind | Fewer reads as copy-paste; more costs a draw call each (section 6) |

**The density mask is a probability per point.** Points are generated at the full density, then each survives
with the mask's value at its position. So the expected count is density x ∫mask dA, and the spread is
binomial: measured, density 3 over a half-masked 10 m ground (∫mask dA = 47.5 m²) gave 136 instances where
142.5 were expected. Test a scatter against expected ± 4·√expected, and pin the exact count only for a fixed
seed.

**Determinism.** Distribute Points on Faces is deterministic for the same mesh, density and seed. Every per-point
random value is hashed from the point's `ID` (which Distribute writes) and a seed, so scale, yaw and pick do not
shift when an unrelated input changes. Changing the ground's topology changes every point: freeze the ground
mesh before you tune a scatter.

### Recipe: a masked scatter, shipped realised and as GPU instances

```python
# recipe: gn-scatter
import os, sys
import bpy
import construction_kit as kit
import geometry_nodes_builders as gn

out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()

# Ground: 10 m, 0.5 m cells; the mask covers x < -0.25 (interpolated over one cell).
bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=10.0)
ground = bpy.context.active_object
ground.name = "Ground"
mask = ground.vertex_groups.new(name="scatter_mask")
for vertex in ground.data.vertices:
    mask.add([vertex.index], 1.0 if vertex.co.x < -0.25 else 0.0, "REPLACE")

# Variants live in a collection excluded from the view layer: they are only instanced.
variants = bpy.data.collections.new("RockVariants")
bpy.context.scene.collection.children.link(variants)
for name, subdivisions in (("RockA", 1), ("RockB", 2)):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdivisions, radius=0.2)
    rock = bpy.context.active_object
    rock.name = rock.data.name = name
    for collection in list(rock.users_collection):
        collection.objects.unlink(rock)
    variants.objects.link(rock)
bpy.context.view_layer.layer_collection.children["RockVariants"].exclude = True

modifier = gn.add_modifier(ground, gn.scatter_group())
gn.set_input(modifier, "Instances", variants)
gn.set_input(modifier, "Density", 3.0)
gn.set_input(modifier, "Seed", 11)
gn.set_input(modifier, "Align To Normal", 0.8)
gn.set_input_attribute(modifier, "Density Mask", "scatter_mask")
bpy.context.view_layer.update()
assert not any(gn.node_warnings(modifier)), gn.node_warnings(modifier)
print("instances", gn.instance_count(ground))

def export_selected(path, objects, **options):
    bpy.context.view_layer.update()
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in objects)
    assert "FINISHED" in bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True,
                                                   export_apply=True, **options)

# Realised: one mesh, one draw call, every vertex stored.
realised = ground.copy()
realised.data = ground.data.copy()
realised.name = "GroundRealised"
bpy.context.scene.collection.objects.link(realised)
bpy.context.view_layer.update()
print("realised", gn.realize_to_mesh(realised))
export_selected(os.path.join(out, "scatter_realised.glb"), [realised])
bpy.data.objects.remove(realised)

# Kept as instances: linked duplicates under one parent -> EXT_mesh_gpu_instancing.
shipped = gn.instances_to_objects(ground, modifier.name, parent_name="Rocks")
root = bpy.data.objects["Rocks"]
export_selected(os.path.join(out, "scatter_instanced.glb"), [ground, root, *root.children],
                export_gpu_instances=True)
print("instanced", shipped)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "scatter.blend"))
```

Measured: 136 instances. The realised GLB is 726 KB, one node and one mesh. The instanced GLB is 38 KB: the
ground, an empty `Rocks` and one node per variant carrying `EXT_mesh_gpu_instancing` with that variant's
transforms. Both have 0 validator errors. Then run `validate-gltf` on each file.

---

## 4. Curves: roads, rails, kerbs and cables

`sweep_group` sweeps a profile curve along the modified path:
- it resamples the path by length (`Segment Length`), so ring spacing is even whatever the curve resolution;
- it orients the profile by world Z (`Up Is Z`) or by minimum twist;
- it writes `UVMap` in metres: U is the distance along the profile, V the distance along the path, both
  divided by `Texture Length`.

| Profile orientation | Use for | Why |
|---|---|---|
| **Z Up** | Roads, track surfaces, kerbs, walls, fences | Keeps the cross-section level on a curving, climbing path; bank with the curve's tilt, not with the frame |
| **Minimum Twist** | Cables, pipes, tubes, ropes, rails that loop | Follows the path smoothly through vertical sections, where Z Up flips |

Lay out a road's UVs from the stored lengths, never from the 0..1 curve parameter. A parameter stretches the
texture wherever control points bunch up. Metres give every swept piece the same texel density: a 6.6 m road
profile and a 0.3 m kerb share one trim sheet. Measured on a 3-point Bezier: 368 vertices, U 0–1.011 across
the 6.6 m profile, V 0–6.92 along the path at 6.6 m per tile.

**Closed loops.** Curve to Mesh on a cyclic path closes the mesh, so V jumps from the full length back to 0
in the last ring of faces and the texture streaks. Open the loop at one point, sweep it, then weld the two end
rings by position: the vertices join, and the UVs keep their seam. `procedural_generators.road_ribbon` does
exactly this for a racing line (see `procedural-generation.md`).

`curve_array_group` places one instance every `Spacing` metres (Curve to Points in LENGTH mode), offsets it
sideways along the curve normal (`Offset`: one side of the road), keeps it upright (`Up Is Z`) and turns its -Y
along the curve. Two such modifiers make both roadsides. A straight two-point curve makes a linear array.

### Recipe: a road with posts along one side

```python
# recipe: gn-road
import os, sys
import bmesh, bpy
import construction_kit as kit
import geometry_nodes_builders as gn

out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()

def curve_object(name, points, kind="BEZIER", dimensions="3D"):
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions = dimensions
    spline = data.splines.new(kind)
    if kind == "BEZIER":
        spline.bezier_points.add(len(points) - 1)
        for point, location in zip(spline.bezier_points, points):
            point.co = location
            point.handle_left_type = point.handle_right_type = "AUTO"
    else:
        spline.points.add(len(points) - 1)
        for point, location in zip(spline.points, points):
            point.co = (*location, 1.0)
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj

path = curve_object("RoadPath", [(0, 0, 0), (20, 10, 2), (40, 0, 0)])
# Profile in its own XY plane: X across the road, Y up. Raised 15 cm shoulders.
profile = curve_object("RoadProfile", [(-3.3, 0.15, 0), (-3.0, 0, 0), (3.0, 0, 0), (3.3, 0.15, 0)],
                       kind="POLY", dimensions="2D")
sweep = gn.add_modifier(path, gn.sweep_group())
gn.set_input(sweep, "Profile", profile)
gn.set_input(sweep, "Segment Length", 0.5)
gn.set_input(sweep, "Texture Length", 6.6)
gn.set_input(sweep, "Up Is Z", True)

edit_mesh = bmesh.new()
bmesh.ops.create_cube(edit_mesh, size=1.0)
bmesh.ops.scale(edit_mesh, vec=(0.12, 0.12, 1.0), verts=edit_mesh.verts)
bmesh.ops.translate(edit_mesh, vec=(0, 0, 0.5), verts=edit_mesh.verts)      # origin at the post's foot
post = bpy.data.objects.new("Post", bpy.data.meshes.new("Post"))
edit_mesh.to_mesh(post.data)
bpy.context.scene.collection.objects.link(post)
post.hide_render = True
post.hide_set(True)

posts_path = bpy.data.objects.new("PostLine", path.data)       # shares the road's curve data
bpy.context.scene.collection.objects.link(posts_path)
array = gn.add_modifier(posts_path, gn.curve_array_group())
gn.set_input(array, "Instance", post)
gn.set_input(array, "Spacing", 2.5)
gn.set_input(array, "Offset", 3.6)
bpy.context.view_layer.update()
for modifier in (sweep, array):
    assert not any(gn.node_warnings(modifier)), gn.node_warnings(modifier)

depsgraph = bpy.context.evaluated_depsgraph_get()
road_mesh = path.evaluated_get(depsgraph).to_mesh()
uvs = [loop.uv for loop in road_mesh.uv_layers["UVMap"].data]
print("road", len(road_mesh.vertices), "vertices; U", round(max(uv.x for uv in uvs), 3),
      "V", round(max(uv.y for uv in uvs), 3), "; posts", gn.instance_count(posts_path))
path.evaluated_get(depsgraph).to_mesh_clear()
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "road.blend"))

# Ship: the road as its evaluated mesh, the posts as GPU instances of one mesh.
gn.instances_to_objects(posts_path, array.name, parent_name="Posts")
bpy.data.objects.remove(posts_path)
root = bpy.data.objects["Posts"]
for obj in bpy.context.view_layer.objects:
    obj.select_set(obj in (path, root) or obj.parent == root)
assert "FINISHED" in bpy.ops.export_scene.gltf(filepath=os.path.join(out, "road.glb"), export_format="GLB",
                                               use_selection=True, export_apply=True,
                                               export_gpu_instances=True)
```

Measured: 368 vertices, U to 1.011, V to 6.924, 19 posts. In the GLB the road is 546 triangles with its metre
UVs, and the posts are one `EXT_mesh_gpu_instancing` node. A curve object's Geometry Nodes result exports
through `export_apply`; to edit or bake it as a mesh first, convert it with
`bpy.ops.object.convert(target="MESH")` (context override, §6). The skill's `export` tool leaves out objects
that evaluate to no mesh (a 2D profile curve, an empty curve) and lists them under `skipped_objects`; a curve
whose nodes make only instances (the post line) needs `--realize` or `--gpu-instances` like any instancer.

---

## 5. Arrays and procedural modelling

| Need | Build | Notes |
|---|---|---|
| N copies in a line or grid | Mesh Line / Grid -> Mesh to Points -> Instance on Points | Spacing in metres; the Array modifier is simpler for a few copies of a mesh you edit by hand |
| Copies along a path | `curve_array_group` | Even spacing by length, not by parameter |
| Copies on every face or vertex of a mesh (bolts on a panel, windows on a facade) | Instance on Points with the mesh's points, or Instance on Elements | Align with the face normal; pick variants with a Random Value seeded per face index |
| A parametric part (a stair, a railing, a pipe run) | One group whose inputs are the measurements: step count, rise, going, width | Same structure as the scatter: knobs on the interface, `set_input` from the build script |
| Variation per copy | Random Value keyed on `ID` or `Index` plus a per-purpose seed offset | Never a Python loop of separate modifiers |

Keep procedural modelling in Geometry Nodes only while the shape is rule-driven and will be regenerated. For a
one-off hero piece, a modelled mesh (bmesh, construction kit) is easier to review and to fix.

---

## 6. Realise or keep instances: what each engine receives

**The decision**

| Situation | Ship as | Why |
|---|---|---|
| Few copies (< ~10) of a small mesh, or every copy will be edited | **Realised** into the parent mesh | One draw call, no instancing overhead; the file grows by vertices x copies |
| Many copies (tens to thousands) of a few variants, static | **Instances**: linked duplicates under one parent, exported with `export_gpu_instances=True` | One draw call per variant via thin instances in BabylonJS; the file stores each variant once plus 40 bytes of transform per copy |
| Copies that must cull individually (spread over a whole level), or that move, animate or get picked one by one | **Instances, chunked**: one parent per area (a grid tile, a track sector) | Thin instances in BabylonJS share one bounding box, so the set is culled all or nothing; collisions also use that one box |
| Copies that need per-copy physics, scripts or Unity components | **Separate objects** (linked duplicates, no GPU instancing) or Unity prefab instances | Each becomes a node with its own transform; the Toolkit exports Unity mesh instances as BabylonJS `InstancedMesh` |
| A lightmapped static set | **Realised**, or separate objects with their own lightmap UVs | Lightmapped copies cannot share a mesh: each needs its own lightmap UV region (the Toolkit's mesh-instance export is off for lightmapped renderers) |

**What happens on export (measured on 5.3.0)**

| Route | glTF result | Notes |
|---|---|---|
| A Geometry Nodes object exported as it is (default exporter options) | **The instances are dropped**: only the realised mesh component (the ground) is written | No warning from the exporter, and a size round trip passes because the instances lie inside the ground's bounds. The skill's `export` tool fails such an object unless `--realize` (one mesh) or `--gpu-instances` (`instances_to_objects`, below) is passed |
| `export_gn_mesh=True` | One node per instance, all sharing the variant meshes: 108 rocks -> 110 nodes, 34 KB | Experimental option. Without `use_selection`, the variant source objects were exported as well, as a stray copy at their own location |
| `export_gn_mesh=True, export_gpu_instances=True` | One `EXT_mesh_gpu_instancing` node per variant, 16 KB | Works directly on Geometry Nodes instances, but still experimental |
| `instances_to_objects` -> linked duplicates under one parent, `export_gpu_instances=True` | One `EXT_mesh_gpu_instancing` node per variant (the parent's children sharing a mesh are merged) | **Recommended.** Stable, inspectable, and the same objects export to FBX as linked duplicates (Unity: one mesh asset, many renderers) |
| `realize_to_mesh` -> export | One node, one mesh | 726 KB for 136 rocks vs 38 KB instanced |

The exporter merges objects into one `EXT_mesh_gpu_instancing` node when they share a mesh, have the same
parent, have no children and no per-object material differences (Blender manual, glTF add-on, GPU
Instances). Blender writes the extension in `extensionsUsed` only, not `extensionsRequired`. A loader that
does not support it draws a single copy at the node's transform.

**What BabylonJS does with each** (glTF loader, `EXT_mesh_gpu_instancing`): the node's mesh becomes a thin
instance source with `thinInstanceSetBuffer("matrix", …)`, one draw call for all copies. Per-instance
`_COLOR_0` is supported. Without the extension, nodes that share a mesh load as `InstancedMesh` objects: one draw
call per material via hardware instancing, but a node, a transform and culling for each. A realised mesh is
one ordinary mesh.

**Applying a stack that makes instances.** On 5.3.0, these keep only the mesh component and drop every
instance silently:
- `bpy.ops.object.modifier_apply`;
- `bpy.data.meshes.new_from_object`.

`construction_kit.apply_modifiers` checks for instances first and hands such an object to `realize_to_mesh`.

A Realize modifier further down the stack does not help `modifier_apply`, because that operator applies one
modifier at a time. `realize_to_mesh` appends a Realize Instances modifier and evaluates the whole stack once
(measured: 1,417 vertices with the instances, against 121 for the ground alone).

---

## 7. Performance

- **Evaluate as instances, realise once at the end** (section 1: 0.004 s vs 0.15 s for 50,000 copies).
  Rotate, scale and translate instances with the Instances nodes rather than realising to edit vertices.
- **Use Selection inputs** instead of separating geometry and joining it back.
- **Capture Attribute** a field you read after the geometry changes (a normal before a realise, a factor
  before a resample) instead of evaluating it twice.
- **Distribute on the simplest surface that gives the right placement**: a decimated copy of the terrain gives
  the same placement for far less work. Raycast to the detailed surface only when the height must be exact.
- **Booleans, proximity and raycasts scale with input size.** Run them on low-poly proxies.
- **Bake heavy results** (the modifier's bake, or `realize_to_mesh` on a copy) when a later step only reads
  them.

---

## 8. Budgets for the web

| Item | Budget | Reason |
|---|---|---|
| Variants per scatter kind | 3–5 | Each variant is one draw call per material per instanced set |
| Triangles per scattered variant | 50–500 for ground clutter, up to ~2,000 for hero rocks | Triangles x copies is what the GPU draws; 136 copies x 20–80 triangles costs less than one hero prop |
| Copies per thin-instance set | Thousands are fine to draw; split by area so each set culls | One shared bounding box per set |
| Materials per variant | 1 | Every extra material is another draw call for the whole set |
| Realised scatter mesh | One mesh per area, not per level | A realised mesh culls as one box, like a thin-instance set |

---

## 9. Pitfalls

| Symptom | Cause | Fix |
|---|---|---|
| `link()` raises "no enabled socket" | Node property (data type, mode) set after linking, or a 4.x socket index used | Set properties first, link by name |
| Modifier input change has no effect | Written to `modifier["Socket_n"]` (raises on 5.3) or to the node default instead of the modifier | `set_input`, then `view_layer.update()` before measuring |
| Scatter count changes between runs | The ground mesh changed (topology, modifier order) or the seed was not set | Freeze the surface; record the seed; compare `instance_transforms` |
| Instances missing from the GLB | Default export (and `modifier_apply`, `new_from_object`) drops Geometry Nodes instances | `realize_to_mesh`, or `instances_to_objects` plus `export_gpu_instances=True` |
| Variant source objects appear at the origin in the file | Exported without `use_selection`, so the variant collection came too | Export with `use_selection=True`, or keep variants in a collection the export ignores |
| New objects not exported or not selectable | `view_layer.objects` updates lazily; objects made since the last update are not in it | `bpy.context.view_layer.update()` before selecting (`instances_to_objects` does this) |
| Instances render inside out in BabylonJS | Negative scale in the scatter (mirrored instances) | Keep scale positive; mirror by a second variant mesh |
| Whole scatter pops in and out | One thin-instance set spans the level | Chunk per area: one parent per tile |
| Road texture stretches in places | UVs from the curve parameter | Metre UVs from the stored lengths (`sweep_group`) |
| Road flips or twists on a climb | Minimum Twist frame on a road | `Up Is Z`; bank with tilt |
| Posts face sideways along a curve | Curve point rotation used directly (Z = tangent) | Apply the curve-frame-to-asset Euler (`curve_array_group` does) |

---

## 10. Verification checklist

1. `node_warnings(modifier)` is empty for every modifier.
2. `instance_count` is within expected ± 4·√expected (density x ∫mask dA), and `instance_transforms` matches
   a second run with the same seed and differs with another.
3. No instance lies where its mask is 0 (check positions against the mask's boundary).
4. Swept meshes: UV ranges in metres as designed (U across = profile length / Texture Length).
5. The shipping route is chosen from the section 6 table and the export summary agrees: triangle count = surface
   + copies x variant triangles; `extensions_used` lists `EXT_mesh_gpu_instancing` when instanced.
6. `validate-gltf` reports 0 errors on every file; `qa-check --model` on the realised result (floating parts,
   z-fighting where instances overlap each other).
7. A look in the engine through the game camera: density reads right at play distance, and no copies are
   visibly identical side by side.

---

## Sources

- Blender Manual, Geometry Nodes: Distribute Points on Faces, Instance on Points, Realize Instances,
  Instances, Curve to Mesh, Fields, Random Value, Performance —
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/point/distribute_points_on_faces.html ,
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/instances/instance_on_points.html ,
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/instances/realize_instances.html ,
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/instances.html ,
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/curve/operations/curve_to_mesh.html ,
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/fields.html ,
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/utilities/random_value.html ,
  https://docs.blender.org/manual/en/latest/modeling/geometry_nodes/performance.html
- Blender Manual, glTF 2.0 add-on (GPU Instances, Geometry Nodes Instances, Apply Modifiers) —
  https://docs.blender.org/manual/en/latest/addons/import_export/scene_gltf2.html
- Khronos, `EXT_mesh_gpu_instancing` specification —
  https://github.com/KhronosGroup/glTF/blob/main/extensions/2.0/Vendor/EXT_mesh_gpu_instancing/README.md
- Babylon.js glTF loader, `EXT_mesh_gpu_instancing` (thin instance buffers, `_COLOR_0`) —
  https://github.com/BabylonJS/Babylon.js/blob/master/packages/dev/loaders/src/glTF/2.0/Extensions/EXT_mesh_gpu_instancing.ts
- Babylon.js documentation, Thin Instances (shared bounding info, picking, negative determinants) —
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/copies/thinInstances
- Poliigon, "Environment Scattering with Geometry Nodes in Blender" (masks, variation, scale and rotation
  ranges) — https://www.blog.poliigon.com/blog/environment-scattering-with-geometry-nodes-in-blender
- Blender Studio, "Geometry Nodes from Scratch: Advanced Rock Scattering" (course outline) —
  https://studio.blender.org/training/geometry-nodes-from-scratch/example-advanced-rock-scattering/
- EL4CTEO/blender-skills (MIT, © 2026 EL4CTEO): the 5.x modifier-input pattern in its scatter and node-builder
  scripts, read and re-verified here; no code taken.
