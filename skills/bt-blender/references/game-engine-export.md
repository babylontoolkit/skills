# Game-engine export: FBX for Unity, glTF for BabylonJS, LODs, collision and validation

**Load this when** a Blender asset leaves Blender for an engine:
- an FBX going into a Unity project, new or replaced in place;
- a GLB going straight to BabylonJS;
- an LOD set;
- collision proxies;
- compressed geometry or textures;
- a file that loads wrong in the engine (rotated, scaled, missing parts, dark, flat-shaded, too many draws).

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the
baseline, and this file goes deeper without repeating it:
- §3: which import and export operators exist;
- §7.1: the 5.3 glTF option renames;
- §8.1–8.3: in-place vs new models, importer settings carried across;
- §8.2a: the Unity FBX preset, the `bake_space_transform` table by case, the FBX root-transform check and leaf
  bones;
- §8.4a: packed float images shipping too dark;
- §8.5: components come only from Unity.

Sibling references:
- the skill's `SKILL.md` step 6: the `export` tool;
- `environments.md` §7 (collision in a Unity level) and §9 (draw calls and instancing);
- `uv-and-pbr-materials.md` (UV2, texture sets);
- `geometry-nodes.md` §6 (instances).

**Helpers.**
- The `export` and `validate-gltf` tools.
- `scripts/blender/procedural_game_ready.py`: `lod_chain`, `normal_deviation`, `convex_hull_collider`,
  `box_collider`, `triangle_count`.
- `scripts/blender/geometry_nodes_builders.py`: `realize_to_mesh`, `instances_to_objects`.

Every recipe below is a complete script: run `node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. Choose the route

| The asset needs | Route | Why |
|---|---|---|
| Unity components (Rigidbody, colliders, Animator, scripts, audio), baked lightmaps, light probes, LOD Groups with screen coverages | **Blender -> FBX -> Unity -> Toolkit -> glTF** | Only Unity adds `extras.metadata.components` (§8.5); the Toolkit carries LOD Groups and physics under a Pro licence (`unity-authoring-recipes.md` §11, §17) |
| Geometry, materials, skinning or animation only (a prop, a scatter set, a clip) | **Blender -> GLB -> BabylonJS** | One step, no licence; LODs and physics are then set up in code (sections 4–5) |
| A model that already lives in the Unity project | **In place**: same path, same names (§8.1–8.2) | Keeps the GUID, the importer settings and every scene reference |

**FBX settings per case** (the preset is §8.2a's; these are the choices on top):

| Case | `bake_space_transform` | `mesh_smooth_type` | `use_tspace` | `bake_anim` | Notes |
|---|---|---|---|---|---|
| New static mesh authored in Blender | `True` | `OFF` (normals only) | off | off | Root at 0°. The skill's `export` tool does exactly this |
| New rigged or animated asset | **`False`** | `OFF` | off | on | Baking is broken for rigs (§8.2a). The `export` tool always bakes, so call `bpy.ops.export_scene.fbx` yourself for rigs |
| An FBX from the Unity project, edited in place | **`False`** | `OFF` | off | as the source | Check root transforms against the backup (§8.2a) before overwriting |
| An LOD set (`<Name>_LOD0..n`) | as the case above | `OFF` | off | off | Unity builds the LOD Group from the names (section 4) |
| A mesh with a baked tangent-space normal map | as above | `OFF` | optional | — | Unity recalculates tangents (MikkTSpace) by default, matching Blender's bake; triangulate before the bake so both see the same triangles |

`mesh_smooth_type='OFF'` writes the corner normals as they are, custom normals included. Measured: an LOD set
exported to FBX and re-imported deviated from the source normals by under 0.001° on average, 0.016° at most.
`'FACE'` or `'EDGE'` instead write smoothing groups, which Unity turns back into normals of its own.

---

## 2. glTF / GLB for BabylonJS on 5.3

| Option | Set | Why (measured on 5.3.0 where marked) |
|---|---|---|
| `export_apply` | `True` | Modifiers applied. Geometry Nodes **instances are dropped** unless realised or converted (`geometry-nodes.md` §6) |
| `export_yup` | `True` | glTF is +Y up; Blender's -Y forward becomes glTF +Z forward, the spec's front. BabylonJS's loader adds a `__root__` node that converts to its left-handed system |
| `export_tangents` | `True` with any normal map | Default **False**. Without tangents the engine derives its own, which may not match the bake's MikkTSpace. The `export` tool writes them by default (`--tangents on`; `auto` = only with a normal map, `off`): +22 to +47 % file size measured |
| `export_image_format` | `AUTO` (PNG/JPEG as the source), or `WEBP` for size | Measured on a 512 px crate set: PNG 339 KB; WebP quality 90 39 KB, written with `EXT_texture_webp` in `extensionsRequired` (no fallback) |
| `export_image_add_compressed_images` + `export_compressed_images_type='KTX2'` | Only when GPU memory matters more than download | Measured: a PNG fallback was written with every KTX2 image, even with `export_compressed_images_fallback=False`: 877 KB (527 KB with `export_use_ktx_compression` zstd) vs 339 KB PNG alone. For KTX2-only files, export through the Toolkit (`TextureImageFormat` 3) or post-process with a glTF tool |
| `export_draco_mesh_compression_enable` | For heavy geometry | Measured on a 7,320-face realised scatter: 726 KB -> 113 KB (level 6), 109 KB (level 10). `KHR_draco_mesh_compression` is required; BabylonJS needs its Draco decoder. `export --draco [LEVEL]` (default 6) |
| `export_meshopt_compression_enable` + `export_meshopt_extension='EXT_meshopt_compression'` | Alternative to Draco: decodes faster, compresses less | Measured: 726 KB -> 258 KB. BabylonJS's loader lists `EXT_meshopt_compression`, **not** the `KHR_` variant. `export --meshopt`; its positions are quantised (2.2 mm on a 10 m piece), which the tool's round trip allows for |
| `export_gpu_instances` | `True` for scatter shipped as linked duplicates | `EXT_mesh_gpu_instancing` -> BabylonJS thin instances (`geometry-nodes.md` §6). `export --gpu-instances` converts Geometry Nodes instances and sets it; `--realize` bakes them into the mesh instead; with neither, the tool fails an object whose instances would be dropped |
| `export_animation_mode` | `ACTIONS` (one glTF animation per action) or `NLA_TRACKS` | Each glTF animation becomes one BabylonJS `AnimationGroup`; name actions as the game will call them |
| `export_influence_nb` | 4 | BabylonJS and the guide's §4.4 rules: ≤ 4 influences, normalised |
| `export_extras` | `True` to carry custom properties | Node extras reach BabylonJS as `metadata.gltf.extras` |
| `export_attributes` | `True` for custom vertex attributes | Only attributes whose names start with `_` are exported |
| `use_selection` / `use_visible` | Select exactly what ships | Unselected helper objects (variant sources, profiles) otherwise come along |

Every extension written was checked with the Khronos validator: 0 errors. The validator reports
`UNSUPPORTED_EXTENSION` as an info for Draco, meshopt and basisu (it cannot decode them), which is expected.

---

## 3. Names, pivots, units

| Rule | Why |
|---|---|
| Object names are the node names; mesh data names the glTF mesh names and Unity's sub-asset names | Code finds nodes by name; Unity references mesh sub-assets by name |
| No `.001` suffixes | Blender adds them on a clash; a renamed mesh breaks Unity references even with the same GUID (§8.2a) |
| Origin where the object is placed or pivots: bottom centre for props, the hinge for doors, the wheel centre for wheels | Engines rotate and place about the origin |
| Metres, scale applied (1, 1, 1), rotation applied for static meshes | Non-uniform scale on a normal-mapped mesh breaks its tangent frame; the Toolkit warns against it |
| -Y forward, +Z up in Blender | Becomes +Z forward, +Y up in glTF, and the FBX preset lands it at 0° in Unity |
| Helpers prefixed and excluded: `UCX_`/`UBX_` collision, `_LOD<n>` levels, no stray cameras or lights | Loaders and importers key on these names |

---

## 4. LODs

`lod_chain(obj, ratios=(0.5, 0.25))`:
- applies the object's modifiers;
- renames it `<Name>_LOD0`;
- adds `<Name>_LOD1..n` by collapse decimation to the triangle ratios;
- parents the set to an Empty `<Name>`.

**Each level gets LOD0's shading by a Data Transfer of custom normals** (`POLYINTERP_NEAREST`: interpolated
from the nearest LOD0 face). A plain decimate re-smooths the coarser faces, so the light jumps when the level
switches. The normal layer survives decimation; what goes wrong is the values (the guide's §8 table measured
30.5° growing to 43.8°).

`normal_deviation(lod, lod0)` measures it per corner. Both meshes' shading normals are interpolated at the
same nudged surface point, so a mesh against itself gives exactly 0.

| Asset (measured on 5.3.0) | Level | Plain decimate, mean / p95 | LOD0 normals transferred, mean / p95 |
|---|---|---|---|
| Bevelled canister, weighted normals, 764 tris | LOD1 (382) | 9.6° / 30.5° | 7.0° / 29.5° |
| | LOD2 (190) | 19.8° / 36.5° | 3.0° / 14.1° |
| Rock, 3,000 tris | LOD1 | 1.10° / 2.81° | 0.53° / 1.32° |
| | LOD2 | 1.85° / 4.68° | 0.87° / 2.17° |

Of the mappings tried, `POLYINTERP_NEAREST` beat `POLYINTERP_LNORPROJ` and `NEAREST_POLYNOR` on both assets.
Exported and re-imported, the levels kept their normals: GLB mean 0.003°, max 0.021°; FBX mean under 0.001°, max 0.016°.

**Where each engine gets its LODs**

| Engine | How | Notes |
|---|---|---|
| Unity (FBX import) | Meshes named `<Name>_LOD0`, `_LOD1`, … in one file: the importer builds an LOD Group on the root automatically | Up to 8 levels; set the transition heights on the importer or the LOD Group |
| BabylonJS through the Toolkit | The Unity LOD Group is exported with its screen coverages (Pro) | `unity-authoring-recipes.md` §17; instances follow their source mesh's LOD |
| BabylonJS from a Blender GLB | No standard LOD in glTF from Blender (the loader reads `MSFT_lod`, which Blender does not write). Load the levels and call `lod0.addLODLevel(distance, lodN)`, or use screen coverage with `useLODScreenCoverage` | Hide LOD1..n themselves; `addLODLevel(distance, null)` culls beyond the last level |

Ratios: halve the triangles per level (0.5, 0.25, 0.125). Stop when the silhouette breaks at the distance the
level is used. Skip LODs on meshes under ~300 triangles; switching costs more than it saves.

---

## 5. Collision proxies

**BabylonJS Physics V2 (Havok) shapes, cheapest first:**

| Shape | Use for | From Blender |
|---|---|---|
| Sphere, Capsule, Cylinder, Box | Anything a primitive covers: crates, walls, characters, barrels | `box_collider(obj)` -> `UBX_<Name>_00` (its size); or just the size in metadata |
| ConvexHull | Rocks, props, vehicles' main volume (dynamic bodies allowed) | `convex_hull_collider(obj, max_vertices=64)` -> `UCX_<Name>_NN`; the shape builds its own hull, so the proxy only needs to be the right volume |
| Container (compound) | A concave object made of convex parts | One hull per loose part (`per_part=True`), each added to a container |
| Mesh | Static, concave level geometry (a track, a terrain piece) | The render mesh or a simplified copy; **static only** |
| HeightField | Terrain from a height grid | Unity Terrain through the Toolkit |

- **Hull budget.** Unity's convex MeshCollider allows at most 255 triangles, and a hull of V vertices has
  2V - 4 triangles, so stay at or under 129 vertices. `convex_hull_collider` refuses more than that, and reduces
  a bigger hull by farthest-point sampling of its own vertices, which keeps the extremes. Measured: a
  1,200-triangle rock gave a 64-vertex, 124-triangle hull at the default budget. A building block gave four
  8-vertex hulls, one per loose part (the shell and each roof unit).
- **A hull fills every concavity.** An L-shaped piece needs two boxes, not one hull (`environments.md` §7
  measures how much the hull blocks).
- **Shipping.** In the Unity route, put colliders on the prefab (Box / Capsule / convex Mesh Collider); the
  Toolkit exports a convex MeshCollider as a convex hull and a non-convex one only for static bodies.
  In the direct route, export the `UCX_`/`UBX_` objects with the asset (no material, no UVs). At load time,
  build a `PhysicsShapeConvexHull` or `PhysicsShapeBox` from each and set `isVisible = false`.

---

## Recipe: an LOD set with hulls, shipped as FBX for Unity and as GLB for BabylonJS

```python
# recipe: ship-lods
import json, os, sys
import bpy
import construction_kit as kit
import procedural_game_ready as game_ready
import procedural_generators as procedural

out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
rock = procedural.rock("Boulder", seed=3, size=(2.0, 1.6, 1.2), target_triangles=3000)
hulls = game_ready.convex_hull_collider(rock, max_vertices=64)
levels = game_ready.lod_chain(rock, ratios=(0.5, 0.25))
report = {"triangles": [game_ready.triangle_count(level) for level in levels],
          "deviation": [game_ready.normal_deviation(level, levels[0])["mean"] for level in levels[1:]],
          "hulls": [(hull.name, len(hull.data.vertices)) for hull in hulls]}
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "boulder.blend"))

def select(objects):
    bpy.context.view_layer.update()
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in objects)

shipped = [levels[0].parent, *levels, *hulls]
# Unity: a static mesh authored in Blender -> the §8.2a preset with the space transform baked.
select(shipped)
assert "FINISHED" in bpy.ops.export_scene.fbx(
    filepath=os.path.join(out, "Boulder.fbx"), use_selection=True, axis_forward="-Z", axis_up="Y",
    apply_scale_options="FBX_SCALE_UNITS", bake_space_transform=True, add_leaf_bones=False,
    mesh_smooth_type="OFF", bake_anim=False)
# BabylonJS: GLB with Draco geometry (add export_tangents=True when a normal map is used); hide the hulls at load.
select(shipped)
assert "FINISHED" in bpy.ops.export_scene.gltf(
    filepath=os.path.join(out, "Boulder.glb"), export_format="GLB", use_selection=True, export_apply=True,
    export_yup=True, export_draco_mesh_compression_enable=True)

# Re-import the FBX: the LOD names Unity keys on must survive.
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=os.path.join(out, "Boulder.fbx"))
report["fbx_objects"] = sorted(obj.name for obj in bpy.data.objects)
print(json.dumps(report))
```

Measured:
- triangles 3,000 / 1,500 / 750, LOD mean deviation 0.48° / 0.87°;
- one 64-vertex hull;
- the FBX re-imports as `Boulder`, `Boulder_LOD0`–`_LOD2` and `UCX_Boulder_00`;
- the GLB validates with 0 errors and 0 warnings (one `UNSUPPORTED_EXTENSION` info for Draco); 66.8 KB of
  buffer for four meshes.

---

## 6. Validate, then look

1. `export` runs the Khronos glTF-Validator after every glTF export (`--validator-dir`, or
   `BT_GLTF_VALIDATOR_DIR`; install once with `npm install --prefix <folder> gltf-validator`). It fails on
   any error. `validate-gltf <file>` checks a file on its own. Infos such as `UNSUPPORTED_EXTENSION` for Draco,
   meshopt or basisu are expected.
2. Read the export summary:
   - triangles (with every instance and LOD level counted as you expect);
   - nodes and materials (one per slot);
   - `TANGENT` when a normal map is used, `TEXCOORD_1` for a lightmap UV;
   - the extensions in `extensions_used`.
3. The round-trip size check (`export` re-imports and compares world sizes) catches unit and axis mistakes. It
   does **not** catch missing instances inside the bounds, or a missing LOD level.
4. Load the file in the engine and look through the game camera: orientation, scale against a known object,
   shading at LOD switches, draw calls per pass (`bt-optimize` / the Babylon inspector).

**Pre-export checklist**

- [ ] Names: no `.001`; LODs `_LOD0..n`; helpers `UCX_`/`UBX_`; mesh data named like its object.
- [ ] Transforms applied (scale 1, rotation 0 for static meshes); origin at the placement pivot; metres.
- [ ] No Geometry Nodes instances left unrealised or unconverted (`instance_count` is 0, or they were
      converted to linked duplicates on purpose).
- [ ] Materials: 1–2 per asset, single-sided for closed meshes, no unused slots, images saved to files (8-bit
      sRGB for colour), colour spaces right.
- [ ] UV0 present; UV2 present and clean if lightmapped.
- [ ] Normals: custom normals intended? `mesh_smooth_type='OFF'` for FBX; `normal_deviation` per LOD.
- [ ] Skinned: ≤ 4 influences, normalised, `add_leaf_bones=False`, `bake_space_transform=False`.
- [ ] Settings per section 1 (FBX) or section 2 (glTF); validator 0 errors; summary as expected.

---

## 7. Pitfalls

| Symptom in the engine | Cause | Fix |
|---|---|---|
| Scattered objects missing | Geometry Nodes instances dropped by export (no exporter warning; a size round trip passes) | `realize_to_mesh` or `instances_to_objects` before exporting; the `export` tool fails them without `--realize` / `--gpu-instances` |
| Unity: rig rotated or meshes +90° X after an in-place edit | `bake_space_transform=True` on a rig or a Unity-sourced file | Per-case table (section 1, §8.2a). The `export` tool follows it: True only for a static Blender mesh; rigs get the rig preset, animated objects bake their animation, and `--source unity` never bakes |
| LOD levels pop in light | Decimated levels re-smoothed | `lod_chain` (normals transferred); check `normal_deviation` |
| No LOD Group in Unity | Names not `_LOD<n>`, or levels in different files | One FBX, suffixed names |
| Normal-mapped asset shaded wrong in BabylonJS | No tangents exported (default off) | `export_tangents=True` (the `export` tool writes them by default) |
| GLB will not load: unsupported extension | Draco, meshopt or WebP required but the decoder or format is not there; or `KHR_meshopt_compression` used | Register Babylon's Draco / meshopt decoders; use `EXT_meshopt_compression`; keep PNG for very old browsers |
| KTX2 file bigger than the PNG one | Blender 5.3 writes a PNG fallback with every KTX2 image | WebP for download size; KTX2 via the Toolkit or a glTF post-process |
| Helper objects visible (hull, profile curve, variant source) | Exported without a selection | `use_selection=True` with an explicit list; hide `UCX_`/`UBX_` at load |
| `export` stops with `'NoneType' object has no attribute 'vertices'` | An exported curve or empty evaluates to no mesh (a 2D profile, an instance-only curve) | `--objects` with only mesh-producing objects, or convert first |
| Doubled draw calls | Double-sided materials, or one material slot per part | Single-sided closed meshes, shared materials (`uv-and-pbr-materials.md` §8) |

---

## Sources

- Blender Manual, glTF 2.0 add-on (all export options: GPU instances, Geometry Nodes instances, tangents,
  compression, images, animation modes, extras, attributes) —
  https://docs.blender.org/manual/en/latest/addons/import_export/scene_gltf2.html
- Khronos, glTF 2.0 specification (units, +Y up, +Z front, tangents, materials) —
  https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html
- Khronos glTF-Validator — https://github.com/KhronosGroup/glTF-Validator
- Unity Manual, configuring an LOD Group, with LOD meshes imported by the `_LOD<n>` naming convention —
  https://docs.unity.com/en-us/engine/6000.6/manual/analysis/graphics-performance-profiling/lod/lod-group/lod-group-configure
- Babylon.js documentation, Levels of Detail (`addLODLevel`, screen coverage, instances) —
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/LOD/
- Babylon.js documentation, Physics V2 shapes (convex hull, mesh static-only, container, cost order) —
  https://doc.babylonjs.com/features/featuresDeepDive/physics/shapes/
- Babylon.js glTF loader extensions (EXT_meshopt_compression, KHR_draco_mesh_compression, KHR_texture_basisu,
  EXT_texture_webp, EXT_mesh_gpu_instancing, MSFT_lod) —
  https://github.com/BabylonJS/Babylon.js/tree/master/packages/dev/loaders/src/glTF/2.0/Extensions
- Epic Games, FBX Static Mesh Pipeline (UCX_/UBX_ collision naming, LOD import) —
  https://docs.unrealengine.com/4.27/en-US/WorkingWithContent/Importing/FBX/StaticMeshes/
- EL4CTEO/blender-skills (MIT, © 2026 EL4CTEO): its LOD script's overclaim (a plain decimate that drops the
  custom normals) is the case the normal transfer and the deviation measure here answer; no code taken.
