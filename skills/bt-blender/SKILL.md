---
name: bt-blender
description: "The Babylon Toolkit Blender Skill models game assets in headless Blender from reference images, a sketch sheet or a description, with a tested construction kit (rounded sections with real corner radii lofted through stations, lathed and traced parts, subdivision cages whose holding loops hit a target radius, radius-driven bevels, smooth shading with crisp design lines, welds that keep hard edges, moulded parts inflated from one silhouette). A standard build (the default) uses the references as a guide: a short brief, the views registered to scale, their outlines traced so sizes are read instead of guessed, the primary masses first, then one overlay sheet of reference and model outlines in every view and a render at the asset's real in-game pixel height, with two correction passes at most. A parity build (`--parity`) makes the references the acceptance test: a view-consistency check, a real-scale blueprint, traced design curves with stamped parts and a trace gate, a parts-coverage check, a gated blockout, then station widths MATCH / CLOSE / WRONG, corner radii, shading continuity and a world-scale silhouette IoU gate on every pass. Both tiers run an asset QA gate (z-fighting, floating parts, flipped or inside-out normals, topology, UV overlap, empty material slots, skin weights) and an assembly check (gaps, embed depth, required attachments, spec sizes), then export glTF / GLB for BabylonJS (float bakes converted to sRGB bytes, tangents, Geometry Nodes instances realised or GPU-instanced, optional Draco / meshopt / WebP, Khronos glTF-Validator) or FBX by the Unity case table (static, animated, rigged, Unity-sourced), re-imported to prove the size. Eleven domain references with tested helper modules cover hard surface, vehicles, environments, characters, rigging and animation, sculpting and retopology, UVs and PBR bakes, Geometry Nodes, procedural generation, engine export and art style. Use when an asset has to be built or rebuilt in Blender from reference images, a sketch sheet or a description (e.g. `/bt-blender build the moulded housing from refs/housing --length 0.42`, `/bt-blender build the kart body from refs/kart --parity`, `/bt-blender measure model.blend against refs/spec.json`, `/bt-blender qa build/asset.glb`)."
allowed-tools: Read, Write, Edit, Glob, Grep, Bash
---

You are an EXPERT Babylon Toolkit technical artist who owns the asset pipeline end to end. Always adhere to any rules or requirements set out in the project's agent instructions (AGENTS.md / CLAUDE.md / .github/copilot-instructions.md).

Use the user's message after the skill name as the `arguments`.

---

# Invocation

```
/bt-blender build <what> [from <reference folder or images>] [--parity] [--length|--width|--height <m>] [--format glb|gltf|fbx]
/bt-blender measure <model> against <spec.json>
/bt-blender qa <model> [--profile web|game|render|print]
/bt-blender export <model> [--out <file>]
```

Plain words map to steps: "build", "model", "rebuild" run the workflow below; "measure", "check against the
refs" run the measurements of `references/parity.md` step 6 on the model as it is; "qa", "is it clean" run step 5;
"export", "ship it" run step 6. If the asset's real size is not given and cannot be read from the references, ask
once; never guess a scale.

## Build tiers: standard, or `--parity`

A build runs at one of two tiers. **Standard is the default.** Decide the tier before step 1 and write it in the
brief.

| | Standard build (default) | Parity build (`--parity`) |
|---|---|---|
| The references are | a guide: the asset reads as the reference, at the right size | the acceptance test: every view is measured and gated |
| Brief | short (step 1) | full: measured / inferred sizes, form language with radii, decisions |
| Reference setup | views registered to scale, outlines traced (step 2) | plus `view-consistency`, the `blueprint`, picked design curves |
| Build | sizes read from the traced outlines, primary masses first (step 3) | every part on the traced curves, stamped; `coverage-check`; a gated blockout, then no new primitives |
| Shape checks | `overlay-sheet` and `review-render` twice: after the primary masses and at the end (step 4) | after every pass: overlay sheet, stations MATCH / CLOSE / WRONG, corner radii, shading continuity, trace gate, world gate |
| Stops when | it reads right, or after two correction passes | every gate passes |
| Research | the domain reference first; one line in the brief | research notes and the adopted-rules ledger |
| QA and export | the same in both tiers (steps 5 and 6) | the same |

**Run a parity build when** the command has `--parity`; the user asks in words for parity with the references
("match it exactly", "1:1", "faithful to the reference", "to the millimetre", "pixel-accurate"); the task comes from
a spec or plan whose proof is parity (`proof: parity`, `bt-plan --parity`); or the caller is `bt-gauntlet`, which
always works at parity. Everything else is a standard build, references or not.

**For a parity build, load `references/parity.md` now.** It replaces steps 1 to 4 below; the construction kit, QA,
export and the traps on this page still apply.

**Never change tier on your own.** A standard build does not drift into station measurements, design curves or
gates because a number looked improvable: it stops by step 4's rule and reports what still differs. If the user
then wants it closer, the next run is `--parity`, and the brief, spec, traces and build script carry over. A parity
request is never quietly reduced to a standard build.

All tools run through one launcher (Node 18+), which finds Blender the same way bt-unwrap does (`--blender <path>`,
then `$BLENDER`, then `blender` on PATH, then the usual install folders):

```
node <skill>/scripts/bt-blender.mjs <tool> [options]     # prints ONE JSON line; exit 0 pass, 1 gate failed / error, 2 bad options
node <skill>/scripts/bt-blender.mjs <tool> --help        # the tool's options
node <skill>/scripts/bt-blender.mjs run build.py [args]  # your own build script, construction kit importable
node <skill>/scripts/bt-blender.mjs --list | --which-blender
```

`--verbose` shows Blender's whole log and Python tracebacks. `<skill>` is this skill's folder.

**Without Node**, run any tool straight in Blender. The tools add their own folder to `sys.path`:

```
blender --background --factory-startup --python-exit-code 1 --python <skill>/scripts/blender/<tool>.py -- [options]
```

The result is the stdout line starting `BT_BLENDER_RESULT `. Your own build script then needs
`import sys; sys.dont_write_bytecode = True; sys.path.insert(0, "<skill>/scripts/blender")` before
`import construction_kit as kit`.

| Tool | Script | Tier | What it answers |
|---|---|---|---|
| `trace` | `trace.py` | both | Every view's outline in pixels and world metres (`traces.json`) for the build to read its sizes from; with `--curves` (parity), named design curves too. |
| `overlay-sheet` | `overlay_sheet.py` | both | The whole shape in every view on one sheet: both outlines, missing / extra regions, IoU. |
| `review-render` | `review_render.py` | both | What does it look like: clay / parts / wire sheet, and at its in-game pixel height? |
| `qa-check` | `qa_check.py` | both | Will it ship clean: z-fighting, floaters, normals, topology, UVs (any map), weights, materials? |
| `assembly-check` | `assembly_check.py` | both | Is it physically put together: gaps, embeds, attachments, spec sizes? |
| `export` | `export_asset.py` | both | glTF / GLB or Unity FBX by case, instances, compression, re-import size check, glTF summary, Khronos validation. |
| `validate-gltf` | `validate_gltf.mjs` | both | Khronos glTF-Validator only (Node, no Blender). |
| `run` | your script | both | Your build script with `construction_kit` importable. |
| `view-consistency` | `view_consistency.py` | parity | Do the reference views agree with each other and with the known size? |
| `blueprint` | `blueprint.py` | parity | The reference views as image planes at world scale in their view planes, a camera per view, the known-size box; with `--model`, the model drawn over every reference. |
| `trace-adherence` | `trace_adherence.py` | parity | Does the stamped geometry really follow the traces: outline distance per view (mean / p95 / max, px and m, stretches over tolerance) and named curves to the surface? |
| `coverage-check` | `coverage_check.py` | parity | Does every region of the reference silhouette belong to a part (unclaimed regions, overlaps)? |
| `measure-stations` | `measure_stations.py` | parity | Station by station, is the model the reference's size and form? |
| `world-gate` | `world_gate.py` | parity | Does the whole silhouette overlap the reference at world scale (IoU)? |

A parity tool is also run in a standard build when the user asks for that one answer ("do the views agree?",
"measure it against the refs"). That answers the question; it does not change the tier.

## Requirements

- Blender 5.x. Every script and every trap below was tested on **Blender 5.3.0**. Tools always run with
  `--background --factory-startup --python-exit-code 1`.
- Node 18+ for the launcher and the glTF validator. The validator is optional; install it once with
  `npm install --prefix <skill>/scripts gltf-validator`, or point `--validator-dir` / `$BT_GLTF_VALIDATOR_DIR` at
  a folder that has it. Without it, export reports validation as skipped (with that command) and still passes.

---

# Conventions

- Metres, Blender Z up, the asset faces **-Y** (glTF / BabylonJS forward). A glTF export turns that into +Z forward,
  Y up. Ground contact at Z = 0 unless the brief says otherwise.
- Straight views are Blender's numpad views: `front` looks at the face (+X right, +Z up), `back`, `right` (camera
  at +X: image right is +Y), `left`, `top` (+X right, +Y up), `bottom`.
- A reference view is registered by two numbers: `pixels_per_metre`, and `origin_pixel` (the image column and row
  where the world origin projects). Row 0 is the top of the image. Get them from a known dimension: measure the
  subject's pixel extent along an axis whose length is known, divide, and place the origin from the ground line
  and the centre line.
- Three-quarter or perspective references are not measured here. Solve their cameras with `bt-unwrap --analyze`
  and measure the straight views.
- Objects whose names start with `_` (cutters, helpers) are ignored by every tool.

---

# Domain references and helpers

Read the reference that matches the asset before step 3 (`references/<file>`). Each one has tested recipes,
measured numbers and a verification checklist. The Agent Reference's `unity-blender-cli.md` stays the
authority on the CLI, the API and export mechanics.

**The domain references describe the full measured pipeline.** In a standard build their construction recipes,
numbers, QA and export checks all apply. Any workflow step or checklist line in them that names `view-consistency`,
`blueprint`, design curves, trace stamps (`require_traces`, `stamp_traces`), `coverage-check`, `measure-stations`,
`world-gate` or a gated blockout is a parity step: in a standard build, step 4 below takes its place.

| Load | When |
|---|---|
| `parity.md` | the build is `--parity`, or the request is `measure`: the measured pipeline, its gates and the spec fields they read |

| Load | When the asset is |
|---|---|
| `hard-surface.md` | manufactured: panels, cuts, sockets, grooves, bevel and holding-loop radii, weighted normals, trims and decals; rounded surfacing (design-line cages, a sharpness per line, zebra checks) |
| `vehicles.md` | something that drives, flies or floats: stance, lofted shells, rounded bodywork as one cage per side, wings and endplates as sections, wheels and tyres, the pivot hierarchy engines animate, LODs |
| `environments.md` | part of a place: modular kits on a grid, tiling UV0 plus lightmap UV, terrain tiles, collision proxies |
| `characters-and-creatures.md` | skinned: proportion charts, blockouts, deformation topology, hands and faces, modular parts |
| `rigging-and-animation.md` | moving: deform skeletons, engine-legal weights, clips, IK, retargeting, shape keys, mechanical rigs |
| `sculpting-and-retopology.md` | organic detail or a high poly to reduce: multires, remesh, QuadriFlow, shrinkwrap, high-to-low bakes, seam proof |
| `uv-and-pbr-materials.md` | getting textures: seams, texel density, lightmap UVs, PBR materials, bakes, ORM and Unity channel packing |
| `geometry-nodes.md` | made by rule: scatter, sweeps, curve arrays, and shipping instances (realised or GPU-instanced) |
| `procedural-generation.md` | one of many seeded variants: rocks, buildings, trees, tracks, plus LODs and colliders for each |
| `game-engine-export.md` | leaving Blender: the FBX and glTF option tables, LOD and collider naming, validation, engine symptoms |
| `art-style-and-genre.md` | given a look or genre: shape language, proportion, palette-atlas low poly, value checks, play-size reads |

Helper modules (`scripts/blender/`, importable in a `run` script; every function documented in its file):

| Module | Main functions |
|---|---|
| `hard_surface_panels` | `grid_plate`, `inset_recess`, `panel_groove`, `round_hole`, `boolean_cut` (the kit's), `mid_poly_finish`, `transfer_normals`, `corner_radius_in_section` |
| `hard_surface_trims` | `trim_strips`, `map_quad_strip`, `mesh_decal` |
| `vehicle_parts` | `wheel`, `wheel_profile`, `tread_lugs`, `radial_array`, `set_origin`, `mount_wheel`, `pivot_report`, `stations_from_outlines`, `stance_report`, `lod_chain` |
| `environment_kit` | `prism_piece`, `box_uv`, `lightmap_resolution`, `lightmap_uv`, `lightmap_report`, `convex_proxy`, `terrain_tile`, `seam_report`, `kit_report` |
| `character_blockout` | `humanoid_chart`, `skin_blockout`, `metaball_blockout`, `fit_height`, `symmetry_error` |
| `rigging_tools` | `build_armature`, `bind_auto`, `rigid_bind`, `make_engine_legal`, `weight_report`, `new_action`, `key_pose`, `stash_action`, `retarget_action`, `game_skeleton`, `export_rig`, the `GLTF_RIG_SETTINGS` / `UNITY_FBX_RIG_SETTINGS` presets |
| `retopology_tools` | `voxel_remesh`, `quadriflow`, `decimate_to`, `shrinkwrap_fit`, `multires_subdivide`, `displace`, `bake_high_to_low`, `topology_report`, `normal_seam_report` |
| `uv_layout` | `unwrap`, `box_project`, `pack`, `add_lightmap_uv`, `set_texel_density`, `overlap`, `self_overlap`, `island_gap_pixels` |
| `materials_pbr` | `principled_material`, `textured_material`, `bake_maps`, `pack_orm`, `unity_metallic_smoothness`, `hdrp_mask_map` |
| `geometry_nodes_builders` | `scatter_group`, `sweep_group`, `curve_array_group`, `add_modifier`, `set_input`, `instance_count`, `realize_to_mesh`, `instances_to_objects` |
| `procedural_generators` | `rock`, `building`, `space_colonization`, `lsystem_skeleton`, `skin_skeleton`, `closed_track_centerline`, `road_ribbon`, `variation_manifest` |
| `procedural_game_ready` | `lod_chain` (the kit's), `normal_deviation`, `convex_hull_collider`, `box_collider` |
| `style_palette` | `palette_image`, `palette_material`, `paint_faces`, `value_report`, `silhouette_pixel_height` |
| `image_measure`, `ortho_views` | masks, regions, traced outlines, line and circle fits, `corner_radius`; registered orthographic views and cameras |
| `reference_traces`, `trace_adherence`, `evidence_sheet` | the `TraceSet` that `load_traces` returns (it records the curves read), the stamp and its provenance check; the trace gate's geometry check (outlines and curves); labelled evidence sheets |

---

# Workflow (standard build)

This is the standard build. A parity build follows `references/parity.md` for its first six steps, then rejoins
this page at step 5.

Work through one build script saved to disk (`build_<asset>.py`), never by poking a live scene. A rebuild from the
script must give the same asset.

## 1. Asset brief

Write `brief.md` beside the build script before touching Blender. Keep it short, about ten lines:
- the tier (standard), what the asset is and where it is seen: in-game camera distance, field of view and screen
  height, or the pixel height it occupies on screen;
- forward axis, overall length x width x height in metres, and which dimension is known for certain;
- 3 to 6 primary masses, each with its shape language (rounded / tapered / faceted / moulded / tubular) and the
  kit tool that builds it (see the form table in step 3);
- the hero features that must read at gameplay size, and what can be texture instead of geometry;
- a face budget, the material list (5 to 8 sampled colours), and the export target (glTF for BabylonJS, FBX for
  Unity).

## 2. References: register the views and trace the outlines

With no reference images (a build from a description), skip this step: sizes come from the brief.

1. **Register.** Put the straight views in `refs/` and write `refs/spec.json` (format below): for each view its
   `pixels_per_metre` and `origin_pixel`. Read each subject's pixel bounds with this script instead of estimating
   them from the picture:

   ```python
   # bounds.py -- run with: node <skill>/scripts/bt-blender.mjs run bounds.py refs/left.png refs/top.png
   import sys
   import image_measure, tool_common

   for path in sys.argv[sys.argv.index("--") + 1:]:
       mask = image_measure.subject_mask(tool_common.load_image(path))
       left, top, right, bottom = image_measure.subject_bounds(mask)
       print(f"{path}: columns {left:.0f}..{right:.0f}, rows {top:.0f}..{bottom:.0f}")
   ```

   `pixels_per_metre` is the subject's pixel extent along the known dimension divided by its metres. A view that
   does not show the known dimension takes its scale from a dimension it shares with a view that does (the front
   view's height from the side view's). `origin_pixel` is where the world origin projects: for an asset centred
   on the origin and standing on the ground, the middle column of the subject and its bottom row in a side or
   front view, the middle column and middle row in a top view.
2. **Trace.** `trace --spec refs/spec.json --out refs/traces.json` writes every view's outline in world metres.
   Open each `trace_<view>.png` once: an outline that misses the subject is fixed here (`crop`,
   `background_tolerance`), never later in the model.

That is the whole reference setup. If two views plainly disagree on a dimension they share, the side view decides
length and height and the top view decides width; write that one line in the brief and move on.
Not in a standard build: `view-consistency`, design curves (`--curves`), trace stamps, `coverage-check`. Run
`blueprint` only when a person will open the .blend in Blender and wants the references behind the model.

## 3. Build with the kit

**Primary masses first.** The first version of the build script makes the WHOLE asset: every primary mass of the
brief at its traced size, coarse (3 to 5 stations, 2 segments per corner), with the kit's lofts, spins and tubes.
Run step 4's check once on it and fix what is plainly off. Then refine the same objects: stations wherever the
form changes, radii, cages, bevels, then the details. Hero features are geometry; what does not show at game size
is texture.

**Sizes are read, not guessed.** Widths, heights and lengths come from the traces
(`traces.outline_boundary`, `traces.extent`), never from numbers estimated off the picture. Corner radii and
surface form are judged by eye from the references and taken from the domain reference's typical values; a
standard build does not measure them.

**A fix that adds a primitive is usually the wrong fix.** When the shape is off, the mass under it is the wrong
size: change its stations before adding parts.

**Unsure how a form is built?** The matching domain reference is the researched answer: use its recipe. Search the
web only when it has no recipe for the form, or when the same flaw is still there after a correction pass; then
adopt the professional technique and write one line in the brief (the technique and its source). A standard build
keeps no research notes and no ledger.

```python
import os
import bpy
import numpy as np
import construction_kit as kit           # run with: node <skill>/scripts/bt-blender.mjs run build_asset.py

kit.clear_default_scene()                 # --factory-startup loads a default Cube; never measure it
traces = kit.load_traces("refs/traces.json")
length_start, length_end = traces.extent("left")["y"]
stations = []
for y in np.linspace(length_start + 0.005, length_end - 0.005, 5):   # then: wherever the outlines change
    width = 2 * traces.outline_boundary("top", "y", y, "max")
    height = traces.outline_boundary("left", "y", y, "max")
    stations.append((float(y), kit.rounded_section(width, height, 0.06, 0.02, segments=6)))
shell = kit.loft("Shell", stations)
kit.shade_smooth(shell)
bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath("asset.blend"))
```

| Form | Build it with |
|---|---|
| Rounded hard-surface bodies, housings, nose cones | `rounded_section` per station + `loft`. Put a station wherever the form changes. Width from the top view, height from the side view, corner radii from the front view. |
| Turned parts: wheels, knobs, bottles, nozzles | `profile_spin` with the traced (radius, height) profile |
| Struts, rails, pipes, handles, hoops | `curve_tube` through traced centre-line points (radius may taper) |
| Blends and junctions: pods, cheeks, intakes | a light quad cage + `subdivision_cage` with `holding_corner_radius` and `shrink_targets` |
| Rolled panels that flow into each other: bodywork, a nose with its cheeks and pods | `design_line_cage` on the traced design lines (a sharpness per line, one cage for everything that flows together) + `cage_audit` + `subdivision_cage` level 2, then zebra (`hard-surface.md` §3a) |
| Faceted, machined parts | box or loft + `bevel_edges` sized from the measured radius |
| Moulded parts read from one side silhouette | `sdf_inflate` from the side-view mask |
| Symmetric parts | build one half, `mirror` |

Kit API (`scripts/blender/construction_kit.py`; lengths in metres, every function documented in the file):

| Function | Notes |
|---|---|
| `clear_default_scene()` | empty scene (factory startup adds Camera, Cube, Light) |
| `rounded_section(width, height, corner_radius_top, corner_radius_bottom, segments=5, keystone=1.0)` | closed (x, z) section, x = -w/2..w/2, z = 0..height; radii in metres, clamped to fit; same `segments` gives the same point count and start point, so sections loft together. With keystone != 1 the widest point lies on the fillet, so the measured width is slightly under `width`. |
| `translate_section(points, x=0.0, z=0.0)` | move a section (e.g. a station's floor height) |
| `loft(name, stations, cap_ends=True, cap_style="quad")` | stations = [(y, section)], y strictly increasing; straight between stations, so it never bulges past a measurement. Caps are quad grids (no pole; an odd point count falls back to a fan); `cap_style="fan"` is the cheapest cap for a loft that is never subdivided |
| `profile_spin(name, profile_points, steps=32, axis='Z')` | (radius, height) profile; radius 0 becomes a pole of valence `steps`: never subdivide it (loft circular sections instead) |
| `curve_tube(name, points, radius, resolution=8, path_subdivisions=4, cap_ends=True, cap_style="quad")` | centripetal Catmull-Rom through every point, twist-free frames; radius per point allowed; quad caps for an even resolution |
| `design_line_cage(name, lines, row_names=None, creases=None, holding=None, fair_passes=0)` | `lines` = {name: (stations, 3) points} in order across the panel: the quad grid between them, so every edge is on a design line. `creases` / `holding` = {line or station name: value} write `crease_edge` (1.0 also sharp) and `bevel_weight_edge`; fairing skips crisp lines. Returns (object, {"lines", "rows": edge indices per name, "audit"}) |
| `cage_audit(obj)` | before subdividing: {"faces", "non_quads", "poles" (interior valence other than 4, with world positions), "max_edge_ratio", "max_edge_ratio_at"} |
| `subdivision_cage(obj, levels=1, holding_loop_width=None, crease_edges=None, shrink_targets=None, holding_edges=None, station_axis="Y", max_iterations=4, tolerance_percent=0.5, holding_corner_radius=None, clamp_overlap=True)` | creases already on the cage are honoured (`creased_edges` in the result counts them); holding loops are a 2-segment, profile 1.0 weight-limited bevel: the subdivided corner radius is 0.57 x the loop width at every level and the outer size stays exact, so give `holding_corner_radius` (loop width = r / 0.57). `shrink_targets` = [{"position", "width", "height"}]: the cage is scaled until the subdivided surface meets them; each round solves all stations together, and one round normally converges. Returns {"modifiers", "holding_loop_width", "creased_edges", "shrink", "holding_check"}. `holding_check` gives the loop width the bevel really got, the effective radius and folded faces, and a warning is raised when Clamp Overlap (global per object) shrank the loops; `clamp_overlap=False` turns the clamp off. |
| `bevel_edges(obj, edge_indices_or_weight, width, segments, profile=0.5, harden_normals=True)` | weight-limited bevel; width = measured radius, 3 to 4 segments for soft rounds, 1 to 2 for chamfers |
| `shade_smooth(obj, design_line_edges=None, sharp_angle_degrees=None)` | all faces smooth, sharp only on design lines; clears stale custom normals. Returns the sharp-edge count: 0 on a part with cuts means the marking missed. |
| `weld(obj, distance, keep_normals=True)` | merge by distance and copy the corner normals back, so split hard edges stay hard |
| `mirror(obj, axis="X", merge_distance=0.0001)` | Mirror modifier with clipping |
| `apply_modifiers(obj)` | bake the stack, keeping every data layer; Geometry Nodes instances are realised, not dropped |
| `boolean_cut(obj, cutters, solver="EXACT")` | normals recalculated on both sides first, cutters hidden; returns rim edges and the volume before / after |
| `radial_array(obj, count, axis="X")` / `lod_chain(obj, ratios=(0.5, 0.25))` | copies around the object origin; `_LOD0.._LODn` siblings with LOD0's normals transferred (`copy_object`, `lod_base_name`) |
| `evaluated_volume(obj)` / `edges_between(obj, faces_a, faces_b)` | closed-mesh volume of the evaluated mesh; the edges two face sets share |
| `smart_unwrap(obj, angle_limit_degrees=66.0, island_margin=0.02)` | Smart UV Project with a full headless context |
| `set_edge_values(obj, attribute, values)` | write `bevel_weight_edge` / `crease_edge` values |
| `world_vertices(obj, evaluated=True)` | world-space vertices; measure with these, never `bound_box` |
| `section_points(objects, position, axis="Y")` / `section_extent(objects, position, axis="Y", measure_axis="X")` | the exact cross-section at a station |
| `sdf_inflate(name, mask, pixels_per_metre, width, corner_radius, exponent=2.5, origin_pixel=None, voxel_size=None, rounding_mask=None, recess_depth=None, field_blur_pixels=0.0)` | right-view mask (image right +Y, up +Z) inflated along X into a closed, manifold solid |
| `load_blueprint(path)` | parity (or when a person will open the .blend): append the `blueprint` tool's `_Blueprint` collection (image planes, view cameras, reference box) into the scene |
| `load_traces(path)` | the `trace` tool's `traces.json` as a `TraceSet`: `.curve(name)` / `.curves` ((N, 3) world points), `.outline(view)` (plane coordinates), `.outline_points(view, depth)`, `.outline_boundary(view, axis, value, side="max")` (e.g. the side view's top line at a length station, or the top view's half-width), `.outline_extent(view, axis, value)`, `.extent(view)`, `.sha256`; `.accessed_curves` / `.accessed_views` list what the build read |
| `stamp_traces(objects, path, curves_used=None, views_used=None)` | parity only, and from the build script only: write the traces file's SHA-256 to each part's `bt_traces` property and the curves and views the build read (`traces.accessed_curves`; views default to those the curves were picked in) to `bt_traces_provenance`; unknown names raise. The trace gate checks the stamp, its provenance and the geometry |

Modifier order for subdivision builds: Mirror, then booleans (one cutter object, overlapping on every axis,
manifold, scale applied), then holding loops / bevel, then Subdivision, then Weighted Normal last if it is used
at all. Never put face-area weighted normals on a curved surface: they flatten every facet.

## 4. Check the shape

Run the check twice: once on the primary masses (one round of fixes, step 3), once on the finished model.

- `overlay-sheet --spec refs/spec.json --model asset.blend --out sheet.png --min-iou 0.8`. Each tile shows the
  reference outline (amber) and the model outline (cyan), missing regions in red and extra regions in blue, with
  the IoU per view. Open the sheet and look at every view.
- `review-render --model asset.blend --out review --pixel-height <px>` (or `--distance <m> --fov <deg>`,
  `--screen-height` 1080). It renders the clay / parts / wire contact sheet and the asset at its real on-screen
  height, with a 4x enlargement. Judge the hero features at that size. Detail that does not survive there belongs
  in the texture.

The shape is right when no view shows a large missing or extra region, every view's IoU is 0.8 or more, and the
asset reads as the reference at its game size.

**Two correction passes at most on the finished model.** Fix the largest red or blue region first; it is usually a whole mass at the
wrong size, not a local dent. After the second pass, stop and move on to QA: report what still differs, with the
sheet, and say that `--parity` is the way to close it. Do not start measuring stations, corner radii or design
curves to chase the number.

With no references there is no overlay sheet: judge the review render against the brief.

## 5. QA

- `qa-check --model asset.blend [--profile web|game|render|print] [--allow-floating Decal] [--uv-map UVLightmap|1]
  [--allow-uv-overlap Wall Floor]`. The profile sets which
  checks are errors (`web` is the strictest for BabylonJS and the default; `game` treats stacked UVs as a warning;
  `print` adds manifold rules). It checks:
  - z-fighting and hidden back-to-back faces;
  - floating parts: an island must connect to the main body through contacts (vertex contact or a triangle
    overlap, both always tested), and enclosed parts are listed on their own;
  - inside-out closed parts, and edges between faces with opposite winding;
  - non-manifold, boundary, degenerate, duplicate and loose geometry;
  - unapplied or negative scale;
  - UVs: missing, zero-area, overlapping, out of range, on the active map or the one `--uv-map` names;
    `--allow-uv-overlap` makes overlap a warning for tiling or mirrored maps on the objects listed;
  - skin weights: unweighted vertices, more than 4 influences;
  - materials: faces on empty slots, unused slots, missing textures, colour and data maps tagged with the wrong
    colour space.
- `assembly-check --model asset.blend [--spec assembly.json] [--root Body]`. Every island is a part. It reports:
  - floating groups, with the gap in metres to the main body (the group holding the largest part, or `--root`);
  - contacts, with their penetration depth;
  - closed parts whose normals point inward (corrected for mirrored objects);
  - the spec's overall and per-part sizes, from world-space vertices;
  - required attachments (`attached_to`); an unknown name is an error;
  - intended overlaps (`expect_embedded`), which are not reported.

```json
{ "units": "cm", "contact_tolerance": 0.1, "root": "Body",
  "overall": {"dims": [42, 30, 18], "tolerance": 1},
  "parts": {"Hatch": {"dims": [12, 10, null], "attached_to": ["Body"]}},
  "expect_embedded": [["Bolt*", "Plate"]] }
```

## 6. Export

`export --model asset.blend --out build/asset.glb` (or `.gltf`, or `.fbx`; `--format` overrides the extension):
- **Geometry Nodes instances** are dropped by every exporter, so an object that makes them fails the export
  unless `--realize` (baked into its mesh) or `--gpu-instances` (linked duplicates, `EXT_mesh_gpu_instancing`)
  is given. Objects that evaluate to no mesh (an empty or profile-only curve) are left out and listed in
  `skipped_objects`.
- **glTF / GLB**:
  - exported with modifiers applied, Y up; a rig gets `rigging_tools.GLTF_RIG_SETTINGS` (one animation per NLA
    track, 4 influences, the skin kept);
  - tangents on by default (`--tangents on|auto|off`; `auto` = only with a normal map);
  - `--draco [0-10]` (default 6) or `--meshopt` (`EXT_meshopt_compression`) for geometry, `--webp` for textures;
    the round trip allows for their quantisation;
  - every float image a material uses is swapped, in memory only, for an 8-bit copy: colour images get the sRGB
    curve and data images keep their values (see the traps).
- **FBX (Unity, the guide's §8.2a case table)**: -Z forward, Y up, `FBX_SCALE_UNITS`, no leaf bones, normals
  only. The space transform is baked only for a static Blender mesh; an animated object bakes its animation as
  one scene take; a rig gets `rigging_tools.UNITY_FBX_RIG_SETTINGS` (deform bones only, every action);
  `--source unity` (a file that came from Unity) never bakes. The report says which case applied.
- **Round trip**: the file is re-imported into an empty scene and its world size compared with the source (0.1 %
  or 0.5 mm).
- **glTF summary**: nodes, meshes, primitives, triangles, materials, textures, image types, vertex attributes,
  animations, skins and extensions.
- **Khronos glTF-Validator** through `scripts/validate_gltf.mjs`, ignoring `UNUSED_OBJECT`. Any error fails the
  export. Without Node or the package, validation is reported as skipped and the export still passes.
- The report is `<out name>.export.json`. Run `validate-gltf <file>` alone on any glTF.

## 7. Traps (re-verified on Blender 5.3.0)

| Trap | 5.3.0 result | What the skill does |
|---|---|---|
| `--factory-startup` loads Camera, Cube and Light | **Confirmed** | `clear_default_scene()`; the tools load models into an empty scene |
| A linear float bake reaches the glTF without the sRGB curve (far too dark) | **Confirmed for a packed float image**: linear 0.2 exported as byte 51 instead of 124. An unsaved or EXR-saved float image exported correctly. | `export` converts every float image to 8-bit first (tested: 124) |
| `bound_box` is the local box; `obj.dimensions` is local too | **Confirmed**: a 1 m sphere rotated 45 degrees reads 1.414 m from `bound_box` | measure with `world_vertices` / evaluated world vertices everywhere |
| Merge by distance destroys split-edge hard shading | **Confirmed**: welding a split cube smooths it (54.7 degrees off). Existing custom normals survive a bmesh weld. | `weld()` copies the corner normals back (0 degrees) |
| Decimation drops custom normals | **Not reproduced**: the layer survives the Decimate modifier, but corner deviation grew from 30.5 to 43.8 degrees | re-run `shade_smooth` / `weld` after decimating, then re-check |
| Lightmap pack margin silently clamped | **Confirmed**: `PREF_MARGIN_DIV` is hard-limited to 0.001..1.0; 2.0 returns FINISHED with the same UVs as 1.0 | keep the margin at or under 1.0 and check the result |
| MANIFOLD boolean on flipped faces | **Confirmed, worse than reported**: one flipped face gives an EMPTY result with no error; all faces flipped gives an inverted solid (negative volume); EXACT gives a wrong volume | recalculate normals on target and cutter first; check the face count and volume after (`assembly-check` flags empty results and inverted parts) |
| Static FBX gets an empty animation take | **Not reproduced**: no AnimationStack or curves with `bake_anim` on or off | `export` sets `bake_anim` only when something is animated |
| `shade_smooth_by_angle` headless needs a context | **Confirmed**: object-only or no override returns CANCELLED and marks 0 edges | `shade_smooth()` works on mesh data, no operator |
| One-segment holding loops do not set a predictable radius | **Confirmed**: radius 2.3x to 5.2x the loop width, varying with the width | 2 segments at profile 1.0: radius 0.57 x width at levels 1 to 3, outer size exact |
| Exporters and `modifier_apply` drop Geometry Nodes instances | **Confirmed**: a ground with 108 scattered rocks exported 200 triangles, and the size round trip passed | `export` fails it without `--realize` / `--gpu-instances`; `apply_modifiers` realises |
| A curve whose nodes make no mesh has no `to_mesh()` | **Confirmed**: `None` for an empty curve and an instance-only curve (the export crashed) | `export` skips them and lists them |
| `matrix_world` is stale after setting `location` | **Confirmed**: translation still (0, 0, 0); a re-origin moved geometry 3 m, a radial array spread 7.9 m | helpers call `view_layer.update()` before reading it |
| FBX `ignore_leaf_bones` drops the last bone of every chain | **Confirmed**: Root-Mid-Tip imported as Root-Mid | tools re-import with it only when the file has `_end` bones |
| Bevel Clamp Overlap is global per object | **Confirmed**: an 8 mm slab took 4 mm loops to 2.28 mm on every edge | `subdivision_cage` reports `holding_check` and warns |
| A circle fit misreads a subdivided corner | **Confirmed**: 0.0449 for a 0.05 m corner (equal depth: 0.0499) | model corners are measured by equal depth |
| A copied tiling UV0 folds inside a lightmap | **Confirmed**: 349-448 texels overlapped on box-mapped kit pieces | `add_lightmap_uv` re-projects when `self_overlap` > 0 |
| The glTF importer adds a bone-shape object to a skinned file | **Confirmed**: a 2 m Icosphere made a 0.4 m rigged part re-import as 2.4 m | imports pass `disable_bone_shape=True` |
| Meshopt quantises positions | **Confirmed**: 2.2 mm on a 10 m piece (Draco 14 bit: under 1 mm) | the round trip allows for it |

More 5.3.0 traps (decimate ratio, bump distance, KTX2 fallback, slotted actions, rigify, QuadriFlow, sculpt
operators, FBX takes) are in the guide's §6.1 and in each domain reference.

---

# Reference spec

Paths are relative to the spec file. `trace`, `overlay-sheet` and the parity tools share it.

```json
{
  "known_dimensions": {"y": 1.0},
  "views": [
    {"name": "left", "view": "left", "image": "left.png", "pixels_per_metre": 1000, "origin_pixel": [700, 500]},
    {"name": "top", "view": "top", "image": "top.png", "pixels_per_metre": 1000, "origin_pixel": [400, 700],
     "crop": [0, 0, 800, 1400], "background_tolerance": 0.08}
  ]
}
```

- `view` is one of `front`, `back`, `left`, `right`, `top`, `bottom`; `name` is how the build script asks for it
  (`traces.outline_boundary("left", ...)`).
- `crop` ([left, top, right, bottom] in pixels) and `background_tolerance` (optional) separate the subject from a
  busy or shaded background.
- `frame` (optional) replaces the model render with a capture from the game's own locked camera.
- `known_dimensions` (optional in a standard build) is what `blueprint` and `view-consistency` check against.
- Parity fields (`model`, `objects`, `require_traces`, `trace_adherence`, `stations`, `corners`, `ramps`, the
  tolerances) are in `references/parity.md`.

# Outputs

| Tool | Writes |
|---|---|
| `view-consistency` | `view_consistency.json` (spec folder or `--out`) |
| `blueprint` | the blueprint `.blend`, `<out>.json` (registration per view); with `--model`, `blueprint_<view>.png` |
| `trace` | `traces.json`, `trace_<view>.png` |
| `trace-adherence` | `trace_adherence/trace_adherence.json`, `adherence_<view>.png` (also written by the trace gate into `world-gate` / `measure-stations` evidence folders) |
| `coverage-check` | the picture (`--out`) and `<out>.json`: coverage, unclaimed regions, overlaps per reference |
| `overlay-sheet` | the sheet (`--out`) and `<out>.json`: IoU, missing / extra percentages and regions per view |
| `measure-stations` | `stations_evidence/stations.json`, `stations_<view>.png` |
| `world-gate` | `world_gate/world_gate.json`, `diff_<view>.png` |
| `review-render` | `review_sheet.png`, `gameplay_<N>px.png`, `gameplay_<N>px_x4.png` |
| `qa-check`, `assembly-check` | the JSON result; `--out` also writes it to a file |
| `export` | the model, its textures (`.gltf`), `<name>.export.json` |

Every tool prints exactly one JSON result line, with `"ok"` (it ran) and `"pass"` (its gate passed).
Read the JSON; do not parse the log.

# Limits

- Straight orthographic views only for the registered tools. Perspective and three-quarter references go through
  `bt-unwrap --analyze`; `overlay-sheet --pair` compares any locked-camera capture with its reference, unregistered.
- `trace` follows pixel edges, so a traced outline is as good as the reference image: anti-aliased edges, drop
  shadows and drawn lines move it by their width. Read the previews.
- A standard build checks outer outlines only. A wrong surface inside the outline (a dent in the middle of a
  panel, a roll built as a crease) is caught by eye on the review render, or by a parity build's stations, corner
  radii and shading checks.
- Subject masks come from the background colour at the image border. Busy or gradient backgrounds need a `crop`,
  or a clean silhouette image.
- `qa-check` samples UV overlap on a 128 x 128 raster, so overlaps below one texel can be missed.
- Sculpting, remeshing, retopology and high-to-low bakes are covered by `references/sculpting-and-retopology.md`
  (`retopology_tools`). bt-unwrap still repairs and re-textures AI-generated or imported meshes; skins are
  bt-atlas's.

See `THIRD_PARTY_NOTICES.md` for the MIT code this skill adapts and the ideas it credits.
