# Procedural generation: seeded generators, variation sets and game-ready output

**Load this when** you are about to make many related assets from one set of rules, or one asset you will
regenerate with new numbers:
- rocks, boulders and cliff chunks;
- blocks of buildings, rooftops and greebles;
- trees, shrubs and roots;
- roads, track centre lines and kerbs;
- any "give me ten variants".

Load it in particular when the output must be reproducible (the same seed gives the same file next month), or
when generated meshes must pass the same QA as hand-made ones.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the rest:
- §6: data over operators; check every operator's return;
- §8.4b–d: measure forms against references, and the construction kit's lofts, tubes, bevels and shading;
- `hard-surface.md`: bevels and normals on manufactured parts;
- `geometry-nodes.md`: scatter, sweeps and instancing;
- `uv-and-pbr-materials.md` and `game-engine-export.md`: UVs, LODs and collision in depth.

This file goes deeper on generation itself and does not repeat them.

**Helpers.**
- `scripts/blender/procedural_generators.py`:
  - `SeededRandom` (labelled streams);
  - `rock`, `building`;
  - `space_colonization`, `lsystem_expand`, `lsystem_skeleton`, `skin_skeleton`;
  - `closed_track_centerline`, `road_ribbon`;
  - `geometry_fingerprint`, `variation_manifest`.
- `scripts/blender/procedural_game_ready.py`: `lod_chain`, `normal_deviation`, `convex_hull_collider`,
  `box_collider`.

Every recipe below is a complete script: run `node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. The professional workflow

1. **Write the parameters before the code.** A generator is a function of named, unit-bearing parameters
   (metres, degrees, counts) plus one integer seed. Ranges, not values, go in the parameters
   (`width_range=(8, 14)`), and the seed picks within them.
2. **Build from the big form down** (primary, secondary, tertiary), each stage reading its own random stream:
   the rock's cleavage planes, then its surface noise; the building's bay grid, then windows, then roof units.
3. **Close the determinism contract.** The same parameters and seed give the same geometry in a new process,
   checked by fingerprint (section 2).
4. **Make it game-ready inside the generator**, not afterwards by hand:
   - origin at the bottom centre;
   - metres;
   - material slots named and shared across variants;
   - UVs;
   - smooth and hard shading by angle.

   Then LODs and collision (section 5).
5. **Gate every variant** with `qa-check --model … --objects <one variant>` (profile `game`). Run it per
   object: qa-check treats the objects it is given as one asset, so separate variants report each other as
   floating parts.
6. **Record the set**: `variation_manifest` (name, seed, size, faces, fingerprint, parameters, Blender and Python
   versions) beside the exported files. The manifest is what lets someone rebuild variant 7 exactly.

---

## 2. Seeded randomness and determinism

| Source of randomness | Reproducible? | Use |
|---|---|---|
| `random.Random(seed).random()` | **Yes, across Python versions**: the only method the Python docs guarantee | The base of `SeededRandom`; derive uniform, integer, choice, vectors from it yourself |
| `Random.randint`, `choice`, `shuffle`, `gauss`, `sample` | **No guarantee**: their algorithms may change between versions | Avoid in generators |
| `numpy.random.default_rng(seed)` | Same stream on the same NumPy version; NumPy's compatibility policy allows streams to change between versions | Fine inside one Blender build; record the NumPy version in the manifest |
| `hash(string)` | **No**: randomised per process (`PYTHONHASHSEED`) | Never seed from it; `SeededRandom.child(label)` uses SHA-256 |
| `mathutils.noise` (Perlin, fBm) | Yes: a pure function of position | Offset the sample position by a seeded vector to vary it |
| Geometry Nodes Random Value / Distribute | Yes: hashed from ID or index and the seed | Feed the seed from the group input |
| Set and dict iteration of Blender objects | Insertion order, but object and mesh names gain `.001` when one exists | Clear the scene first; name everything explicitly |

**Independent streams.** One `SeededRandom(seed)` per asset. Each stage calls `child("cuts")`,
`child("windows")` and so on, which hashes `(seed, label)` with SHA-256 into a new seed. Adding a random call to
the windows does not move a single roof unit.

**Fingerprint.** `geometry_fingerprint(obj)` hashes the evaluated mesh: positions rounded to 1e-7 m, the face
corner indices and the material indices. Measured on 5.3.0: three seeds gave three different fingerprints, and
for every rock and building the fingerprint was identical in a second Blender process. Voxel remesh and
collapse decimation included, nothing drifted.

---

## 3. Generators: what each technique is good for

| Asset | Technique | Why it reads right | Helper |
|---|---|---|---|
| Boulders, cliff chunks | **Cleave + displace + remesh**: an ellipsoid cut by random planes (fracture facets), fractal noise along the normals, voxel remesh, collapse decimation to a triangle budget | Flat facets with sharp breaks read as rock; noise alone reads as a potato. Remesh makes the topology even and manifold before decimation | `rock` |
| Low-rise buildings | **Bay grid**: the facade split into bays per floor, a window or a blank per bay by seeded chance, insets for recesses, a parapet, roof units | Real facades are rhythmic. A grid keeps every variant structurally plausible and the UVs world-scaled | `building` |
| Trees with believable crowns | **Space colonisation** (Runions et al. 2007): attraction points fill the crown; branches grow toward them and compete | Branching follows the crown shape and fills it without crossing; one parameter set gives many species-like variants | `space_colonization` + `skin_skeleton` |
| Stylised plants, ferns, coral, fractal props | **L-systems**: rewriting rules interpreted by a 3D turtle | Strong, regular structure; stochastic rules vary it | `lsystem_expand` + `lsystem_skeleton` + `skin_skeleton` |
| Race tracks, roads | **Seeded control polygon + centripetal Catmull-Rom**, then a ribbon with metre UVs | Centripetal parameterisation has no cusps or self-loops on uneven spacing; the ribbon gives exact widths and banking | `closed_track_centerline` + `road_ribbon` |
| Swept profiles, scatters, arrays | Geometry Nodes | Rule-driven and live; see `geometry-nodes.md` | `geometry_nodes_builders` |

### Rocks

Parameters that matter:
- `cuts` (5–9): fewer cuts read as river stones, more as quarried blocks;
- `cut_depth` (8–30 % of the radius);
- `noise_scale` (lumps per metre) and `noise_strength` (scaled by the mean radius);
- `target_triangles`.

The voxel size is the smallest dimension / 40: fine enough to keep the facets, coarse enough to stay fast.
Edges over 50° shade hard (the fracture edges) and the rest smooth, and the unwrap seams follow the same 50°
angle. Measured: three 1 x 0.8 x 0.6 m rocks in 0.3 s, each exactly 1,200 triangles, all passing qa-check.

`rock(…, sink=…)` buries the base. By default the lowest point sits at Z = 0, so a level can place the rock and
sink it per placement (qa-check flags a base below the ground plane as a warning).

### Buildings

The facade is one closed shell: perimeter rings on the bay grid, shared corners, a bottom cap, a parapet and a
recessed roof deck. Windows are `inset_individual` per bay, recessed by `window_depth`, glass in slot 1 and
frames in slot 2. Roof units are boxes, kept apart from each other, sunk 2 cm into the deck, with their buried
bottom face deleted. Two bmesh traps cost a full debugging round here (measured on 5.3.0):
- `bmesh.ops.inset_individual` on freshly created faces did **nothing**: zero-area ring faces, because the
  face normals were not computed yet. Call `bm.normal_update()` first.
- Without `use_even_offset=True`, an inset of 0.6 m moved the corners 0.6 m diagonally, which is 0.42 m per
  side. A 1.4 x 1.7 m window came out 1.75 x 2.35 m.

UVs are world-scale box projection (`uv_layout.box_project`, 4 m per tile), so every variant shares one texel
density on tiling or trim materials. qa-check then warns that the UV area overlaps 100 %, which is correct for
tiling and would be wrong for a unique bake or a lightmap (add a lightmap UV, section 5).

### Trees by space colonisation

| Parameter | Effect | Start at |
|---|---|---|
| Attraction points N | Density and fineness of branching (the paper's figures use hundreds to 12,000) | 400–1,000 for real-time |
| Segment length D | Node spacing; sets the polygon budget | 0.2–0.3 m for a 6 m tree |
| Influence radius d_i | Large: smooth, open branching; small (≈ 1–2 D): gnarled, wandering tips | 8 D |
| Kill distance d_k | How close a branch must come to consume a point; larger: sparser twigs | 2 D (the paper's figures) |
| Crown envelope | The silhouette: an ellipsoid, or any point set you sample | From the reference |

Radii follow the pipe model, r_parent^n = Σ r_child^n. n = 2 conserves cross-section (da Vinci's rule); higher
values thin the tips faster; the helper uses 2.5.

`skin_skeleton` turns a skeleton into tubes. A limb runs on through each fork along its thickest child, so a
trunk is one unbroken tube. Side branches start on the parent's axis at half their own radius, so they leave
the parent through its wall at an angle, and their buried base cap is deleted. Branches that start at full
radius on the parent's surface lie along its wall: coplanar overlaps, which qa-check reported as z-fighting.

### L-systems

`lsystem_expand(axiom, rules, iterations, seed)` rewrites in parallel. A rule is a string, or a weighted list
for a stochastic system. `lsystem_skeleton` interprets the result:

| Symbol | Turtle action |
|---|---|
| `F` / `f` | Move forward one step, drawing / not drawing |
| `+` / `-` | Yaw about the turtle's up axis |
| `&` / `^` | Pitch down / up |
| `\` / `/` | Roll about the heading |
| `|` | Turn around |
| `[` / `]` | Push / pop the state; each push shortens later steps by `step_decay` |

**Turn about the right axis.** The turtle heads along its local Z. If `+` and `-` rotate about Z, they only
roll. Then `[+X][-X]` grows both branches straight ahead, on top of each other. Measured with that mistake: 42 of
111 nodes duplicated, and 864 z-fighting triangle pairs in qa-check; with yaw about local Y, 0 and 0.

### Roads and race tracks

`closed_track_centerline(seed, radius, control_points, irregularity, elevation)` jitters control points on a
circle, then samples a closed centripetal Catmull-Rom spline through them. `road_ribbon(name, centerline,
width, lanes, bank_degrees, texture_metres)` builds the surface:
- one ring across the road per centre-line point;
- the side direction taken against world up, so the road stays level unless banked;
- UVs in metres: U = 0..1 over the width, V = distance / `texture_metres`;
- the closing ring duplicated and welded, so V runs on to the full length and the UV seam stays.

For curbs, rails and walls along the same line, sweep profiles with `geometry-nodes.md` §4.

---

## 4. Variation sets

- **Name by kind and seed**: `Rock_007`, `Building_012`. The manifest maps each name to its seed and
  fingerprint.
- **Share materials across variants** (`assign_slots` reuses materials by name). Variants with one material
  batch; a material per variant does not.
- **Normalise what the level needs to be uniform**: footprint grid, height range, pivot, texel density. Vary
  the rest.
- **Reject near-duplicates.** Distinct fingerprints prove only that the bytes differ. For silhouettes, compare
  bounding proportions (`size_m` in the manifest) and reject a variant within a few per cent of another on
  every axis.
- **3–5 variants per kind** for scatter (each is a draw call per instanced set); more for hero placements.

---

## 5. Making generated meshes game-ready

| Need | Do | Where |
|---|---|---|
| Unique UVs (bakes, unique textures) | Seams from hard edges, unwrap, equal texel density, pack | `uv-and-pbr-materials.md` §2–3 |
| Tiling UVs | World-scale box projection; the same metres per tile on every variant | `uv_layout.box_project` |
| Lightmap UV | `uv_layout.add_lightmap_uv` (no overlap, margin at the lightmap's size) | `uv-and-pbr-materials.md` §4, `environments.md` §8 |
| LODs | `lod_chain(obj, ratios=(0.5, 0.25))`: `<Name>_LOD0..2`, LOD0 normals transferred | `game-engine-export.md` §4 |
| Collision | `convex_hull_collider` (one hull per loose part, ≤ 64 vertices) or `box_collider` | `game-engine-export.md` §5, `environments.md` §7 |
| Pivot and scale | Origin at the bottom centre, metres, transforms applied | Every generator here does it |

### Recipe: a rock variation set with a manifest, LODs and hulls

```python
# recipe: rock-set
import json, os, sys
import bpy
import construction_kit as kit
import procedural_game_ready as game_ready
import procedural_generators as procedural

out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
parameters = {"generator": "rock", "size": [1.2, 0.9, 0.7], "cuts": 7, "target_triangles": 1200}
rocks = []
for index, seed in enumerate((1, 2, 3)):
    rock = procedural.rock(f"Rock_{seed:03d}", seed, size=parameters["size"], cuts=parameters["cuts"],
                           target_triangles=parameters["target_triangles"])
    rock.location.x = index * 2.0
    rocks.append(rock)
manifest = procedural.variation_manifest(rocks, parameters)
fingerprints = {variant["name"]: variant["fingerprint"] for variant in manifest["variants"]}
assert len(set(fingerprints.values())) == len(rocks), "two seeds gave the same rock"

# Determinism: rebuild one variant and compare.
again = procedural.rock("Rock_check", 2, size=parameters["size"], cuts=parameters["cuts"],
                        target_triangles=parameters["target_triangles"])
assert procedural.geometry_fingerprint(again) == fingerprints["Rock_002"]
bpy.data.objects.remove(again)

for rock in rocks:
    hulls = game_ready.convex_hull_collider(rock, max_vertices=48)
    levels = game_ready.lod_chain(rock, ratios=(0.5, 0.25))
    print(levels[0].name, [game_ready.triangle_count(level) for level in levels],
          [hull.name for hull in hulls], game_ready.normal_deviation(levels[2], levels[0]))
json.dump(manifest, open(os.path.join(out, "rocks.manifest.json"), "w"), indent=2)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "rocks.blend"))
```

Then gate each variant: `qa-check --model rocks.blend --profile game --objects Rock_001_LOD0`.

### Recipe: buildings, a tree and a race track

```python
# recipe: generators
import os, sys
import bpy
import construction_kit as kit
import procedural_generators as procedural

out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
for index, seed in enumerate((4, 5, 6)):
    block = procedural.building(f"Building_{seed:03d}", seed, floors_range=(2, 5))
    block.location.x = index * 25.0
    print(block.name, len(block.data.polygons), "faces", [m.name for m in block.data.materials])

skeleton = procedural.space_colonization(seed=5, crown_center=(0, 0, 4.5), crown_radii=(2.2, 2.2, 1.8),
                                         attraction_points=600, segment_length=0.25)
tree = procedural.skin_skeleton("Tree_005", skeleton, sides=6)
tree.location = (-12, 0, 0)
print(tree.name, len(skeleton["positions"]), "nodes,", len(tree.data.polygons), "faces, trunk radius",
      round(skeleton["radii"][0], 3))

rules = {"X": [(1, "F[+X][-X]FX"), (1, "F[&X][^X]/X")], "F": "FF"}
plant = procedural.skin_skeleton("Plant_007", procedural.lsystem_skeleton(
    procedural.lsystem_expand("X", rules, 4, seed=7), step=0.15, angle_degrees=25), sides=5)
plant.location = (-18, 0, 0)

line = procedural.closed_track_centerline(seed=4, radius=40.0, control_points=10, elevation=3.0)
road = procedural.road_ribbon("Track_004", line, width=10.0, lanes=4, bank_degrees=4.0, texture_metres=10.0)
road.location.y = 70.0
print(road.name, len(road.data.polygons), "faces,", round(road["bt_road_length_m"], 1), "m")
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "generators.blend"))
```

Measured on 5.3.0:
- buildings of 144–321 faces (2–5 floors) with slots Wall, Glass and Trim;
- a 259-node tree skinned to 1,944 faces in 0.06 s, trunk radius 6.4 cm;
- a 261 m track ribbon of 480 faces.

The buildings and the track pass `qa-check --profile game` per object. The tree and the plant report their
side branches as floating (26 and 20 parts): a limitation of qa-check's contact test, not of the meshes. With
the intersection test run for every part, both report 0 (pitfalls). The rock recipe's LODs all pass, and LOD2
keeps a mean normal deviation of 0.8–1.0° from LOD0.

---

## 6. Budgets

| Generated asset | Web / mobile | Desktop | Note |
|---|---|---|---|
| Rock, scatter size (< 1 m) | 100–500 tris | 300–1,500 | Many copies: triangles x copies is the real cost |
| Rock, hero (2–5 m) | 1,000–3,000 | 3,000–8,000 | Silhouette is everything; spend triangles on the outline |
| Low-rise building block | 300–1,500 tris + roof units | 1,500–5,000 | Detail goes in trims and decals (`hard-surface.md` §6) |
| Tree skeleton mesh | 1,500–5,000 tris before leaves | 5,000–15,000 | Leaves are cards on a separate alpha-tested material |
| Track ribbon | 2–4 lanes across, a ring every 1–3 m on straights, closer in corners | same | Ribbons are long: split by sector so each piece culls |
| Variants per kind | 3–5 | 5–10 | Each variant is a draw call per instanced set |

All figures are *starting points*, sized to the web budgets in `hard-surface.md` §8; adjust them to the pixel
height the asset gets in the game.

---

## 7. Pitfalls

| Symptom | Cause | Fix |
|---|---|---|
| Different geometry from the same seed in a new session | `randint`/`choice`/`shuffle`, `hash()`, or a stream shared between stages | `SeededRandom` with `child(label)` per stage; compare fingerprints across two processes |
| Inset does nothing, or zero-area faces appear | `bmesh.ops.inset_*` on faces whose normals were never computed | `bm.normal_update()` before insetting |
| Insets 30 % too thin at corners (window too big) | `use_even_offset` left False | `use_even_offset=True` |
| All faces on material 0 after assigning materials | `mesh.materials.clear()` resets every face's material index | Fill slots in place (`assign_slots` does) |
| Decimate misses the budget (a 900 target gave 1,735 faces) | Ratio computed from faces, while Decimate counts triangles | Ratio = target / triangles (`len(vertices) - 2` per face) |
| Rooftop boxes z-fight | Overlapping greebles share coplanar faces | Reject overlapping placements (clearance), sink into the deck, delete the buried bottom face |
| L-system branches grow on top of each other | `+`/`-` rotate about the heading (a roll) | Yaw about the turtle's up axis |
| Tree branches z-fight with their parent | Branches start at full radius on the parent's surface | Start on the parent's axis at half radius |
| qa-check calls tree branches "floating" | Its contact graph skips the intersection test for a part that already touched another part within tolerance, so siblings meeting at one fork link only to each other | Run per tree with `--allow-floating <Tree>` and check attachment yourself; measured: 26 false "floating" parts with the stock check, 0 when the intersection test runs for every part |
| Variants report each other as floating | Several variants checked as one asset | `qa-check --objects <one variant>` per variant |
| Track texture streaks where the loop closes | Parameter UVs, or the last ring welded with its UVs | Metre V and a duplicated, position-welded closing ring (`road_ribbon`) |

---

## 8. Verification checklist

1. Fingerprints of all variants are distinct, and a rebuild of one seed **in a fresh process** matches its
   fingerprint.
2. The manifest records the seed, parameters, Blender, Python (and NumPy) versions and the fingerprint per
   variant.
3. `qa-check --profile game --objects <variant>` passes for each variant; the expected warnings are only the
   ones you chose (tiling UV overlap, a deliberate sink).
4. Triangle counts sit inside the budget per LOD; `normal_deviation(LODn, LOD0)` mean stays a few degrees at
   most.
5. Pivots at the bottom centre, sizes in metres within the parameter ranges (`size_m` in the manifest).
6. Materials shared by name across variants (one material list for the set).
7. A render through the game camera (`review-render`) at play distance: the set reads as one family, and no
   two variants read as the same shape.

---

## Sources

- Runions, Lane and Prusinkiewicz, "Modeling Trees with a Space Colonization Algorithm", Eurographics
  Workshop on Natural Phenomena 2007 — http://algorithmicbotany.org/papers/colonization.egwnp2007.html
- Prusinkiewicz and Lindenmayer, *The Algorithmic Beauty of Plants* (turtle interpretation, bracketed and
  stochastic L-systems) — http://algorithmicbotany.org/papers/#abop ; overview:
  https://en.wikipedia.org/wiki/L-system
- Python documentation, `random`: Notes on Reproducibility (only `random()` is guaranteed across versions) —
  https://docs.python.org/3/library/random.html
- NumPy documentation, Random Generator and its compatibility policy —
  https://numpy.org/doc/stable/reference/random/generator.html ,
  https://numpy.org/doc/stable/reference/random/compatibility.html
- Blender Manual, Remesh and Displace modifiers —
  https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/remesh.html ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/deform/displace.html
- Blender Python API, `bmesh.ops` (inset, convex hull, remove doubles) —
  https://docs.blender.org/api/current/bmesh.ops.html
- Blender Studio, "Geometry Nodes from Scratch: Advanced Rock Scattering" —
  https://studio.blender.org/training/geometry-nodes-from-scratch/example-advanced-rock-scattering/
