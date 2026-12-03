# Environment modelling: modular kits, trims and tiling, terrain, scatter, collision and lightmaps

**Load this when** the asset is part of a place rather than a thing: wall, floor and corner kits, buildings
built from pieces, track or road pieces, cliffs and terrain tiles, rocks and scatter props, and the collision
and lightmap UVs those pieces need. Load it before the first piece of a new kit: the footprint, the grid and
the pivot convention are the decisions that are costly to change later.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the basics:
§8.4b for measuring against references, and §8.4d for the construction kit. `hard-surface.md` covers bevels,
trims and decals on a single piece. `references/geometry-nodes.md` covers scatter and sweeps along curves. The
Agent Reference's `unity-authoring-recipes.md` covers what reaches BabylonJS: lightmaps (§4), terrain (§10),
physics (§11), static flags (§19) and web budgets (§20).

**Helpers.** `scripts/blender/environment_kit.py` provides:
- `prism_piece` and `drop_hidden_faces` for pieces;
- `box_uv`, `lightmap_resolution`, `lightmap_uv`, `lightmap_report` and `texel_density` for UVs
  (`lightmap_uv` is `uv_layout.add_lightmap_uv` with Smart UV Project, plus the report);
- `convex_proxy` for collision (one `procedural_game_ready.convex_hull_collider` hull, named `UCX_<piece>_00`);
- `rolling_hills`, `terrain_tile` and `seam_report` for terrain;
- `kit_report`, the kit gate.

Every recipe below is a complete script. Run it with
`node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. Who does what: Unity directs the level, Blender makes the pieces

In this pipeline the level is composed in Unity and exported to BabylonJS by the Toolkit. Blender's job is the
pieces, each one correct on its own: on the grid, with its pivot where the kit says, with tiling UVs and a
lightmap UV set, light on triangles and hidden faces.

| Step | Where | What |
|---|---|---|
| Footprint, grid, pivot convention, piece list | Brief (written down) | Section 2. Decide before modelling, because late changes "can break hundreds or thousands of layouts" (Burgess). |
| Pieces, UV0 tiling or trim, UV1 lightmap, LODs | Blender (this file) | One object per piece, named `Kit_Type_Size` (`Wall_2m`, `Floor_2x2`, `Corner_Out`). Each piece passes `kit_report`, `lightmap_report` and qa-check. |
| Import, prefabs, colliders | Unity | One prefab per piece. Primitive colliders on the prefab (section 7). Lightmap UVs authored, or `generateSecondaryUV` on the importer (section 8). |
| Layout | Unity | Increment snap = the kit grid. Nested prefabs keep their links, so a re-exported piece updates every placement. |
| Static flags, bake | Unity | Contribute GI and Batching Static on non-moving pieces. Bake, then wait for `completed` (Agent Reference §4). |
| Export, draw-call proof | Toolkit, browser | Section 9. Count draws per pass with bt-optimize before tuning anything. |

Re-export from Blender with the **same object names and pivots**, and edit models in place (the Agent
Reference's Blender guide keeps GUIDs and importer settings). Unity then keeps every placement. A changed pivot
moves every placed copy of the piece.

---

## 2. The grid, the footprint and the pivot

**The footprint is the foundation of a kit** (Burgess). Every piece exists inside it, and footprints of
sub-kits are multiples of each other. A 512-unit room tiles with a 256-unit hallway, while a 384-unit room
eventually leaves gaps or overlaps.

| Decision | Practice |
|---|---|
| Scale anchor | The character. Doorways, step height (about 0.2 m) and the narrowest path (two character widths at least) come from it. Fix one door or portal size across all kits. |
| Footprint | Metres that divide the texture cleanly. At 512 px/m, 4 m = 2048 px, 2 m = 1024 px, 1 m = 512 px and 0.5 m = 256 px (Nazirov). A 3 m module on 2048 px gives fractional splits (37.5 cm = 256 px). Use 3 m only if the kit's textures are planned for it (Ian London: 3 m footprint at about 683 px/m). |
| Grid snap | As large as possible, usually **half the footprint** (Burgess; Ian London snaps a 3 m kit at 1.5 m). A sub-grid of 0.25 m for props. Avoid 0.125 m or 0.0625 m pieces: they are hard to snap (Nazirov). |
| Tiling axes | Chosen per sub-kit. Hallways tile on one axis, rooms on two. Vertical tiling is its own fixed-plane sub-kit. Avoid kits that tile on every axis. |
| Wall and floor thickness | Decided up front, under one grid cell (Ian London: 0.125 m, set in 0.125 m from the footprint edge so perpendicular pieces do not clip). Never stack coplanar pieces: they z-fight. |
| Pivot height | On the walking surface: Z = 0 where the character stands. Walls stand on it, floor slabs hang below it. |
| Pivot in plan | One convention for the whole kit (below). |

**Corner or centre pivot.** The professional convention is a floor-level pivot centred on the footprint
(Burgess: "usually at the ground plane and centred"; Ian London: the centre of the footprint box). A centred
piece turns in place, and the snap step is half the footprint. A corner pivot (the footprint's minimum X and
Y) puts every placement on a plain grid multiple, which suits tile maps and track pieces laid by code. But a
corner piece turned 90 degrees must move by its own width to stay in its cell. `kit_report(..., pivot=)` checks
either convention. The recipe below uses corners, as a tile-placed kit would.

**Greebles** (props that attach to a surface) take their pivot on the surface they attach to: a table's
bottom centre, a switch's back plane, a lamp's top (Ian London).

### The modular checklist

- [ ] Footprint, grid, tiling axes, wall and floor thickness, and pivot convention are written in the brief.
- [ ] Every tiling length is a whole multiple of the grid. Thin sides are under one cell and flush with a cell
      edge (corner kits) or inside the centred footprint (centre kits).
- [ ] Rotation and scale are applied. No negative scale anywhere: build `_L` and `_R` pieces instead.
- [ ] Hidden faces are deleted: a wall's underside on the floor, a slab's underside, faces buried in a
      neighbour.
- [ ] UV0 has the kit's texel density, within 25 % of the kit median. UV1 is a non-overlapping lightmap set
      with a margin of at least 2 texels (4 to survive block compression) at the piece's lightmap size.
- [ ] Names follow `Kit_Type_Size_Variant`, with `_L` and `_R` for mirrored pieces. Avoid cryptic names
      (Burgess's cautionary example is `UtlBayCorInMidPRTT01L01`).
- [ ] One visually complete piece is finished before its variants. No hero pieces during the proof stage.
- [ ] Variation goes into clutter first: players notice repeated detail before repeated architecture.

### Recipe: a three-piece kit on a 1 m grid (the environment test asset)

```python
"""Environment test asset: a floor slab, a wall and an outside corner on a 1 m grid, pivots at the footprint
corners on the walking surface, world-scaled tiling UV0, a lightmap UV1 packed for each piece's lightmap size,
and the kit gate. Saves modular_kit.blend and prints the kit and lightmap reports."""
import json
import os
import sys

import bpy

import construction_kit as kit
import environment_kit as env

out_folder = sys.argv[sys.argv.index("--") + 1]
GRID = 1.0                       # metres: the snap step and the length unit of every piece
WALL_HEIGHT = 3.0
WALL_THICKNESS = 0.2             # under one cell, flush with the cell edge at y = 0
FLOOR_THICKNESS = 0.1            # the slab hangs below the walking surface
METRES_PER_TILE = 2.0            # a 1024 px tiling texture at 512 px/m
TEXTURE_PIXELS = 1024
LIGHTMAP_TEXELS_PER_METRE = 40   # the scene's Lightmap Resolution
LIGHTMAP_MARGIN_TEXELS = 4       # survives 4 x 4 block compression
SHEET_SPACING = 3.0              # pieces laid out apart on the grid, as a kit sheet

kit.clear_default_scene()
floor = env.prism_piece("Floor_2x2", [((0, 0), (2, 0), (2, 2), (0, 2))], height=-FLOOR_THICKNESS)
wall = env.prism_piece("Wall_2m", [((0, 0), (2, 0), (2, WALL_THICKNESS), (0, WALL_THICKNESS))], height=WALL_HEIGHT)
# The L of an outside corner as three quads: the corner block and one arm along each axis (no n-gon caps).
corner = env.prism_piece("Corner_Out", [
    ((0, 0), (WALL_THICKNESS, 0), (WALL_THICKNESS, WALL_THICKNESS), (0, WALL_THICKNESS)),
    ((WALL_THICKNESS, 0), (1, 0), (1, WALL_THICKNESS), (WALL_THICKNESS, WALL_THICKNESS)),
    ((0, WALL_THICKNESS), (WALL_THICKNESS, WALL_THICKNESS), (WALL_THICKNESS, 1), (0, 1))], height=WALL_HEIGHT)

pieces = [floor, wall, corner]
removed = {piece.name: env.drop_hidden_faces(piece, below=0.0) for piece in pieces}   # undersides nobody sees
lightmaps = {}
for index, piece in enumerate(pieces):
    piece.location = (index * SHEET_SPACING, 0.0, 0.0)
    env.box_uv(piece, metres_per_tile=METRES_PER_TILE)
    resolution = env.lightmap_resolution(piece, LIGHTMAP_TEXELS_PER_METRE)
    lightmaps[piece.name] = {"resolution": resolution,
                             **env.lightmap_uv(piece, resolution, margin_pixels=LIGHTMAP_MARGIN_TEXELS)}
    piece.data.materials.append(bpy.data.materials.get("Kit_Concrete") or bpy.data.materials.new("Kit_Concrete"))

bpy.context.view_layer.update()
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "modular_kit.blend"))
print(json.dumps({"hidden_faces_removed": removed, "lightmaps": lightmaps,
                  "kit": env.kit_report(pieces, grid=GRID, texture_pixels=TEXTURE_PIXELS, pivot="corner")}))
```

Then gate it:
- `kit` passes: every piece has its footprint corner at the pivot, lengths on the 1 m grid, and the same
  texel density (512 px/m).
- Every `lightmaps` entry passes: charts inside 0..1, no overlapping texel, and every chart at least
  `margin - 1` texels from its neighbours at the piece's own lightmap size.
- `qa-check --model modular_kit.blend --objects Wall_2m --profile game`, and the same for each piece, passes.
  Use `--profile game` because a tiling UV0 overlaps itself by design. The web profile flags that overlap as an
  error. The lightmap set is gated by `lightmap_report`, because qa-check reads only the active UV map.

---

## 3. Texturing a kit: tiling, trims, unique and blends

| Surface | Use | Why |
|---|---|---|
| Large flat runs (walls, floors, ground) | A **tiling** material, UV0 at the kit's density (`box_uv`) | Unlimited area at constant density. With the pivot on the grid and the tile size dividing the grid, the pattern continues across piece seams. |
| Edges, frames, pipes, mouldings, kerbs | A **trim sheet** (`hard_surface_trims.map_quad_strip`) | One material for every edge of the kit. Strips tile along U only. Scale islands at most about 25 % off the target density (Beyond Extent). |
| Hero pieces seen up close (a gate, a statue) | **Unique** UVs and textures | Only where the piece is singular and inspected. |
| Repetition breakers | **Vertex colour** blending 2-3 tiling materials, plus **decals** | Keeps the base clean and inconspicuous. Big cracks or colour jumps in a tiling texture reveal the repeat (Roeder). |

Rules that keep a kit consistent:
- **One texel density for the kit**, calibrated on a 1 x 1 m wall. Then pick each tiling texture's repeat from
  it (Beyond Extent). `kit_report` flags any piece more than 25 % off the kit median.
- **Sheets that share grid lines swap without touching UVs**: a metal trim and a wood trim with the same strip
  layout re-skin the whole kit (Roeder).
- **Fewer materials, fewer draws.** Each material on a mesh is one draw per pass in BabylonJS. A kit drawn with
  one tiling material, one trim and one decal atlas stays at three draws per merged chunk.

---

## 4. Terrain pieces, roads and cliffs

Use **Unity Terrain** for open ground. It reaches BabylonJS as a quadtree-LOD heightfield with up to 16 splat
layers, thin-instanced trees, instanced details and a Havok heightfield collider (Agent Reference §10). Model
terrain in Blender only when the terrain is a **kit**: track tiles, island pieces, cliff modules, or terrain
under a camera that never leaves a corridor.

| Need | Practice |
|---|---|
| Tiles that meet without cracks | Sample heights from one **world-space** height field (`rolling_hills`, or your own function), so each border vertex gets the same height from both tiles. |
| Tiles that meet without a shading crease | Set normals from the same field (`terrain_tile` does it). Normals computed from each tile's own faces differ along every border, because the faces beyond the edge are missing. The recipe measures 1.7 degrees of crease on rolling hills; field normals measure 0. |
| Density | Quads about the size the silhouette needs. A 16 m tile at 1 m quads is 512 triangles. Detail goes into the splat textures and the normal map. |
| Roads on terrain | Sweep a road profile along a curve (`references/geometry-nodes.md`). Sample the curve's heights from the terrain's height field. Give the road a skirt sunk below the surface, so the terrain never shows through at the edge. Unreal's landscape splines do the reverse: they raise or lower the terrain with a cosine falloff (Raise suits embankments, Lower suits rivers). |
| Rock-to-ground blend | Without Unreal's runtime virtual textures: a vertex-colour mask on the rock's or the road skirt's bottom, blending to a material that matches the terrain's tiling material. |
| Cliffs | A cliff kit of 2-4 pieces on the grid, sunk below the terrain at the base. Rotate and scale uniformly to vary them, never mirror (section 9). |

### Recipe: two terrain tiles that meet with no crack and no crease

```python
"""Two 16 m terrain tiles side by side, heights and normals sampled from one world-space height field, and the
seam proof. A third pair with per-tile normals shows the crease that field normals remove. Saves terrain.blend."""
import json
import os
import sys

import bpy

import construction_kit as kit
import environment_kit as env

out_folder = sys.argv[sys.argv.index("--") + 1]
TILE_SIZE = 16.0
CELLS = 16                                       # 1 m quads
hills = env.rolling_hills(amplitude=3.0, wavelength=40.0)

kit.clear_default_scene()
west = env.terrain_tile("Terrain_0_0", (0.0, 0.0), TILE_SIZE, CELLS, hills)
east = env.terrain_tile("Terrain_1_0", (TILE_SIZE, 0.0), TILE_SIZE, CELLS, hills)
bpy.context.view_layer.update()
field_normals = env.seam_report(west, east)

# The common mistake, for comparison: the same tiles with normals from their own faces.
plain_west, plain_east = west.copy(), east.copy()
for plain in (plain_west, plain_east):
    plain.data = plain.data.copy()
    bpy.context.scene.collection.objects.link(plain)
    plain.data.attributes.remove(plain.data.attributes["custom_normal"])
    plain.location.z = -10.0                     # out of the way of the real tiles
bpy.context.view_layer.update()
face_normals = env.seam_report(plain_west, plain_east)
bpy.data.objects.remove(plain_west)
bpy.data.objects.remove(plain_east)

for tile in (west, east):
    tile.data.materials.append(bpy.data.materials.get("Terrain_Grass") or bpy.data.materials.new("Terrain_Grass"))
    kit.smart_unwrap(tile)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "terrain.blend"))
print(json.dumps({"field_normals": field_normals, "face_normals": face_normals}))
```

`field_normals` passes with 17 shared vertices, a gap of 0 and an angle of 0. `face_normals` fails on the
angle: that crease is the line a player sees along every tile border.

---

## 5. Props and scatter

- **Scatter is a placement problem, not a modelling one.** Build each prop once, with its pivot at its contact
  point (a rock's base, a lamp's foot), then place copies. In Blender, scatter with Geometry Nodes: points on
  faces, a density mask, random rotation and uniform scale, instance on points
  (`references/geometry-nodes.md`). For a level, prefer to place props in Unity, or as Unity Terrain trees and
  details, which become thin instances in BabylonJS (Agent Reference §10).
- **Rules, not hand placement, at scale.** Horizon Zero Dawn places 500+ asset types and 100,000+ objects from
  paintable density maps, with layered maps settling footprint conflicts (van Muijden, GDC 2017). Scaled down,
  that means density masks plus a few rules: slope, height and distance from paths.
- **Vary copies by rotation, uniform scale and per-instance colour, never by mirroring.** A negative-scale
  instance renders apart from its group in BabylonJS, and mixed-sign thin instances render wrongly.
- **Keep variants few and strong**: 3-5 silhouettes per prop family, each read at play size
  (`review-render --pixel-height`).
- **Let the engine see repetition.** The same mesh with the same material, not lightmapped and with Light
  Probes Off, is one instanced draw per pass (section 9). Ten unique rocks are ten draws.

---

## 6. Hidden faces, closed pieces and z-fighting

- Delete faces no camera sees once the piece is placed (`drop_hidden_faces`): wall bottoms on the floor, the
  undersides of slabs, the back of a piece that always stands against another.
- Two pieces must never share a coplanar face. A wall's bottom face lying on a floor's top is a back-to-back
  pair that qa-check flags and the depth buffer cannot resolve.
- Keep pieces closed where the player can see round them (pillars, freestanding walls). Open them only where
  a neighbour always hides the side.

---

## 7. Collision proxies

| Shape | Collider | Notes |
|---|---|---|
| Walls, floors, steps, boxes | **Box** colliders on the Unity prefab | The cheapest and most stable. An L corner takes **two** boxes, one per arm. |
| Columns, logs, barrels | **Capsule** or **sphere** | Unreal uses about 8 segments for these when they are modelled. |
| A rock or prop a primitive cannot fit | **Convex mesh** (`convex_proxy`) | Unity limits a convex mesh collider to **255 triangles**. A convex hull fills every concavity: the hull of an L blocks the inside corner. |
| A concave shape that matters | Several convex pieces, or boxes | A non-convex mesh collider works only on static or kinematic bodies, and costs the most. |
| Terrain | The Unity TerrainCollider | It becomes a Havok heightfield (Agent Reference §10). |
| Scatter (grass, pebbles) | None, or one hand-placed primitive | Thin instances share one bounding box for collisions in BabylonJS. |

Unreal's naming (`UBX_`, `UCP_`, `USP_` and `UCX_<RenderMesh>_##`) suits FBX pipelines that import collision
by name. In this pipeline, put collision on the Unity prefab instead. It reaches BabylonJS as a `collision`
block, a static Havok body when there is no Rigidbody, and two or more colliders become a compound body
(Agent Reference §11).

### Recipe: why an L corner takes two boxes, not a hull

```python
"""Collision for an outside corner: its convex hull against two box proxies, one per arm. The hull's volume
shows how much of the walkable inside corner it would block. Saves collision.blend."""
import json
import os
import sys

import bmesh
import bpy

import construction_kit as kit
import environment_kit as env

out_folder = sys.argv[sys.argv.index("--") + 1]
WALL_HEIGHT, WALL_THICKNESS, ARM = 3.0, 0.2, 1.0


def volume(obj: bpy.types.Object) -> float:
    """Volume of a closed mesh, cubic metres."""
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    result = edit_mesh.calc_volume(signed=False)
    edit_mesh.free()
    return result


kit.clear_default_scene()
corner = env.prism_piece("Corner_Out", [
    ((0, 0), (WALL_THICKNESS, 0), (WALL_THICKNESS, WALL_THICKNESS), (0, WALL_THICKNESS)),
    ((WALL_THICKNESS, 0), (ARM, 0), (ARM, WALL_THICKNESS), (WALL_THICKNESS, WALL_THICKNESS)),
    ((0, WALL_THICKNESS), (WALL_THICKNESS, WALL_THICKNESS), (WALL_THICKNESS, ARM), (0, ARM))], height=WALL_HEIGHT)
hull = env.convex_proxy(corner)
# Two boxes, one per arm, overlapping in the corner block: what the Unity prefab gets as Box colliders.
boxes = [env.prism_piece("Corner_Out_Box_X", [((0, 0), (ARM, 0), (ARM, WALL_THICKNESS), (0, WALL_THICKNESS))], WALL_HEIGHT),
         env.prism_piece("Corner_Out_Box_Y", [((0, 0), (WALL_THICKNESS, 0), (WALL_THICKNESS, ARM), (0, ARM))], WALL_HEIGHT)]
for box in boxes:
    box.display_type, box.hide_render = "WIRE", True
piece_volume = volume(corner)
hull_volume = volume(bpy.data.objects[hull["object"]])
shared_block = WALL_THICKNESS * WALL_THICKNESS * WALL_HEIGHT        # where the two boxes overlap
boxes_volume = sum(volume(box) for box in boxes) - shared_block
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "collision.blend"))
print(json.dumps({"hull": hull, "piece_m3": round(piece_volume, 4), "hull_m3": round(hull_volume, 4),
                  "boxes_m3": round(boxes_volume, 4), "hull_extra_share": round(hull_volume / piece_volume - 1.0, 2)}))
```

The hull fits Unity's convex limit (16 triangles), but it holds 89 % more volume than the piece. That extra
volume is the inside corner, where a player would hit an invisible wall. The two boxes cover exactly the piece
(`boxes_m3` equals `piece_m3`).

---

## 8. Lightmap UVs

Unity bakes from the mesh's second UV set (Unity's UV1, glTF's `TEXCOORD_1`). The Toolkit carries the
lightmap with each renderer's scale and offset baked into that set (Agent Reference §4).

| Decision | Practice |
|---|---|
| Who makes UV1 | **Author it in Blender** (`lightmap_uv`) when the piece is reused, curved or seen up close: you control where the splits go. Use Unity's **Generate Lightmap UVs** (`generateSecondaryUV`) for simple, boxy imports. Its defaults are Hard Angle 88, Angle Error 8 %, Area Error 15 %, and a Pack Margin of 4 px "assuming the Mesh fills a 1024 x 1024 lightmap". A mesh without UV2 falls back to UV0, which is wrong for any tiling or overlapping UV0. |
| Validity | Every chart inside 0..1, no overlapping faces, and chart areas in proportion to the surface (Unity, Epic). `lightmap_report` checks all three by rasterising at the bake size. |
| Margin | At least **2 full texels** between charts (Unity). **4** survives 4 x 4 block compression (Epic). The margin is in texels **at the piece's own lightmap size**, which is its surface area times the scene's Lightmap Resolution: `lightmap_resolution(piece, texels_per_metre)` computes it, like Unity's *Calculate* margin method. A margin set for a 1024 lightmap bleeds on a piece that gets 64 texels. |
| Splits | Split only at hard corners, deep recesses and hidden backs. "Any edge split will break the smoothness of the lighting" (Epic). Straighten curved charts: continuity beats exact proportion. |
| Resolution per piece | Raise Scale In Lightmap on pieces with lighting detail (trim, doorways). Doubling a trim mesh's lightmap from 64 to 128 removed most of its artifacts in Epic's example. Lower it on floors seen at a distance. |
| Cost in BabylonJS | A lightmapped renderer never shares its mesh: each copy gets its own mesh with its lightmap scale and offset baked in (Agent Reference §4). So lightmap the architecture, but keep repeated small props off lightmaps when they should instance (section 9). |

---

## 9. Draw calls and instancing for BabylonJS

The browser is CPU-bound on draws long before the GPU is busy. Every pass multiplies the draws of what it
renders: each shadow cascade, a depth pass, each camera's post chain (Agent Reference §20).

| Situation | What it costs | What to do |
|---|---|---|
| The same mesh and material, repeated | One draw per pass for the group, **if** the copies are not lightmapped and have Light Probes Off | glTF mesh instancing is on by default (`ExportMeshInstances`). Lightmapped copies each get their own mesh, and probe-lit nodes are loaded as their own meshes (Agent Reference §20). Decide per prop family: lightmapped (one draw each) or instanced (one draw for all). |
| Thousands of static copies (grass, pebbles, seats) | One draw for all, with no per-copy culling | Thin instances: Unity terrain trees and details become thin instances automatically. They suit "many static instances" seen together. Regular instances suit copies scattered widely, few visible at once (Babylon docs). |
| Unique static pieces sharing one material | One draw per mesh per pass | Merge them per area where they are scattered (bt-optimize's MeshCombiner). A level already drawn as one renderer per material gains nothing. `MergeMeshes` sources should share one material. Over 64k vertices needs 32-bit indices. |
| Mirrored copies (negative scale) | A separate draw; culling flips | Never mirror. Build `_L` and `_R` pieces. A negative-determinant instance renders apart from its group, and mixed-sign thin instances render wrongly. |
| A piece with N materials | N draws per pass | Trims and atlases: one tiling material, one trim and one decal atlas per kit. |
| Static pieces | CPU per frame | Mark them Static: frozen world matrices (`freezeworldmatrix`). Never on anything a clip, Timeline or physics body moves. |
| LODs | — | LOD Groups on heavy meshes. Unity switches by screen height, and the Toolkit runs the same rule. Name levels `<Name>_LOD0`, `_LOD1`. Instances follow LODs automatically in BabylonJS. |

**Budgets.** No authoritative web draw-call budget exists. Meta's WebXR guidance shows 1,000 single-triangle
draws dropping below 72 FPS, and recommends merging small meshes and batching by material. *Starting points*:
under about 100 draws per pass on mobile, and a few hundred on desktop. Measure with bt-optimize, and count per
pass and per owning object.

---

## 10. Budgets (web and BabylonJS first)

The figures marked *starting point* are working defaults, not published standards.

| Item | Web / mobile | Desktop | Source or reason |
|---|---|---|---|
| Wall or floor piece | 12-200 tris | 50-1,000 | *Starting point*. Detail lives in the tiling and trim textures |
| Prop | 100-1,500 tris | 500-5k | *Starting point*. Arm's mobile demo: 360-tri units, 3k-tri towers |
| Texel density | 256 px/m (top-down, mobile) to 512 px/m (third person) | 512-1024 px/m (1024 for first person) | CryEngine targets 512 px/m. Beyond Extent: highest for first person, lower for third person and top-down |
| Kit texture | 1024 px tiling, 1024-2048 trim | 2048 | Agent Reference §20: 2048 hero surfaces, 1024 or less for props |
| Lightmap | Lightmap Resolution 10-20 texels/m, 1024 atlases | 20-40, 2048 atlases | *Starting point*. Agent Reference §20: fewer, fuller atlases are cheaper |
| Lightmap margin | 4 texels at the piece's size | 4 | Epic (block compression), Unity (2 minimum) |
| Terrain | 4-8 layers, heightmap 257-513 | 8 layers, 513-1025 | Agent Reference §20 |
| Convex collider | ≤ 255 tris | ≤ 255 | Unity |
| Vertices per mesh | < 65,535 (16-bit indices) | same | Arm; Babylon `MergeMeshes` needs 32-bit indices above that |

---

## 11. Pitfalls

| Symptom | Cause | Fix |
|---|---|---|
| Gaps or overlaps after a few pieces | A footprint that is not a multiple of the others (384 against 512) | Footprints and lengths as grid multiples. `kit_report` |
| Every placed copy jumped | A pivot changed after layout | Fix pivots in the proof stage. Re-export with the same names and pivots |
| Flicker where a wall meets the floor | Coplanar faces from two pieces | `drop_hidden_faces`. Keep pieces from stacking faces |
| A visible seam in texture resolution between pieces | Texel density differs | One kit density. `kit_report` flags more than 25 % off |
| The pattern jumps at a piece seam | UV0 not world-scaled, or a pivot off the grid | `box_uv` with a tile size that divides the grid |
| Light bleeds between charts, dark spots at seams | The lightmap margin was set for a bigger lightmap than the piece gets | Pack at `lightmap_resolution(piece, scene texels per metre)`. Check with `lightmap_report` |
| A line of shading along terrain tile borders | Normals from each tile's own faces | `terrain_tile` (field normals). Check with `seam_report` |
| An invisible wall in an inside corner | A convex hull on a concave piece | Primitive colliders per arm, or several convex pieces |
| Draws do not drop although the props repeat | The copies are lightmapped or probe-lit, or mirrored | Keep repeated props off lightmaps with Light Probes Off. Never use negative scale |
| Repetition is obvious | Repeated detail props | Vary clutter first, then vertex-colour blends and decals |

---

## 12. Verification checklist

```bash
node <skill>/scripts/bt-blender.mjs run kit.py out                         # prints kit_report and lightmap reports
node <skill>/scripts/bt-blender.mjs qa-check --model out/modular_kit.blend --objects Wall_2m --profile game
node <skill>/scripts/bt-blender.mjs review-render --model out/modular_kit.blend --out review --pixel-height 240
node <skill>/scripts/bt-blender.mjs measure-stations --spec refs/spec.json --model out/modular_kit.blend   # hero pieces with references
node <skill>/scripts/bt-blender.mjs world-gate --spec refs/spec.json --model out/modular_kit.blend
```

- [ ] The brief records the footprint, grid, tiling axes, thicknesses, pivot convention, texel density and
      lightmap resolution.
- [ ] `kit_report` passes for every piece: pivot, grid lengths and placement, applied transforms, density.
- [ ] `lightmap_report` passes for every piece at its own `lightmap_resolution`.
- [ ] qa-check passes per piece (`--objects <piece> --profile game`). No hidden coplanar faces.
- [ ] Terrain tiles pass `seam_report` against each neighbour.
- [ ] Collision is planned per piece: primitives, or convex hulls of at most 255 triangles.
- [ ] Repeated props are marked for instancing (no lightmap, Light Probes Off, no negative scale), or
      deliberately lightmapped and counted.
- [ ] A review render of a test layout at play size shows the seams and the repetition hidden. In Unity, a
      snapped test room exports and its draw count is measured per pass (bt-optimize).

---

## Sources

- Joel Burgess, "Skyrim's Modular Approach to Level Design" (GDC 2013, Game Developer) —
  https://www.gamedeveloper.com/design/skyrim-s-modular-approach-to-level-design ; slides:
  https://www.slideshare.net/JoelBurgess/gdc2013-kit-buildingfinal
- 80.lv, Joel Burgess, "Building Huge Open Worlds: Modularity, Kits & Art Fatigue" —
  https://80.lv/articles/building-huge-open-worlds-modularity-kits-art-fatigue
- Ian London, "Modular Level Kit Design Considerations" — https://ianlondon.github.io/posts/modular-level-kit-geometry
- 80.lv, Ruslan Nazirov, "Quick Tip: Texture Planning for Modular Environments" —
  https://80.lv/articles/quick-tip-texture-planning-for-modular-environments
- 80.lv, Robert Roeder, "Arabian Afternoon: Working with Trim Sheets Efficiently" —
  https://80.lv/articles/arabian-afternoon-working-with-trim-sheets-efficiently
- Beyond Extent, "Texel Density" deep dive — https://www.beyondextent.com/deep-dives/deepdive-texeldensity
- GDC Vault, Morten Olsen, "The Ultimate Trim: Texturing Techniques of Sunset Overdrive" —
  https://gdcvault.com/play/1022323/
- CryEngine documentation, "Texels Per Meter" —
  https://www.cryengine.com/docs/static/engines/cryengine-3/categories/1114113/pages/21267831
- Epic Games, "Landscape Splines", "Understanding Lightmapping", "Generating Lightmap UVs" and "FBX Static
  Mesh Pipeline" — https://dev.epicgames.com/documentation/en-us/unreal-engine/landscape-splines-in-unreal-engine ,
  https://dev.epicgames.com/documentation/en-us/unreal-engine/understanding-lightmapping-in-unreal-engine ,
  https://dev.epicgames.com/documentation/en-us/unreal-engine/generating-lightmap-uvs-in-unreal-engine ,
  https://dev.epicgames.com/documentation/en-us/unreal-engine/fbx-static-mesh-pipeline-in-unreal-engine
- Jaap van Muijden, "GPU-Based Procedural Placement in Horizon Zero Dawn" (GDC 2017) —
  https://www.guerrilla-games.com/read/gpu-based-procedural-placement-in-horizon-zero-dawn
- Unity Manual: "Generating lightmap UVs", "Lightmap UVs settings reference", "Troubleshooting lightmap UVs",
  "Mesh Collider", "Draw call batching", "GPU instancing", "Nested prefabs", "Move, rotate, and scale in
  increments" — https://docs.unity.com/en-us/engine/current/manual/lighting-overview/direct-and-indirect-lighting/lightmapping/lighting-gi-uvs/generating-lightmapping-uvs ,
  https://docs.unity.com/en-us/engine/6000.6/manual/lighting-overview/direct-and-indirect-lighting/lightmapping/lighting-gi-uvs/reference ,
  https://docs.unity3d.com/6/Documentation/Manual/LightingGiUVs-Troubleshooting.html ,
  https://docs.unity.com/en-us/engine/current/manual/physics-section/physics-overview/collision-section/collider-shapes/mesh-colliders/class-mesh-collider ,
  https://docs.unity.com/en-us/engine/6000.0/manual/analysis/graphics-performance-profiling/reduce-draw-calls/draw-call-batching/draw-call-batching ,
  https://docs.unity.com/en-us/engine/6000.0/manual/analysis/graphics-performance-profiling/reduce-draw-calls/gpuinstancing/gpuinstancing ,
  https://docs.unity.com/en-us/engine/current/manual/working-with-gameobjects/prefabs/nested ,
  https://docs.unity.com/en-us/engine/6000.6/manual/working-with-scenes/scenes-manage-gameobjects/grid-snapping/snap-increments
- BabylonJS documentation: "Instances", "Thin Instances", "Merging Meshes", "Optimizing Your Scene", "Level of
  Detail" — https://doc.babylonjs.com/features/featuresDeepDive/mesh/copies/instances ,
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/copies/thinInstances ,
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/mergeMeshes ,
  https://doc.babylonjs.com/features/featuresDeepDive/scene/optimize_your_scene ,
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/LOD
- Meta, "WebXR Performance Optimization Workflow" — https://developers.meta.com/horizon/documentation/web/webxr-perf-workflow/
- Android Developers / Arm, "Optimize geometry" — https://developer.android.com/games/optimize/geometry
- Babylon Toolkit Agent Reference, `references/unity-authoring-recipes.md` §4 (lightmaps), §10 (terrain),
  §11 (physics), §19 (static flags) and §20 (web budget).
- Ideas credited, no code copied: EL4CTEO/blender-skills, `blender-environment-kits` (the grid footprint and
  pivot checks, and texel density within 25 % of the kit median) — https://github.com/EL4CTEO/blender-skills
