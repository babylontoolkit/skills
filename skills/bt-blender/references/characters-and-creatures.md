# Characters and creatures: proportions, blockouts, deformation topology, hands, faces, modular parts and LODs

**Load this when** the asset has a skeleton or will get one: player characters, NPCs, crowds, mascots,
animals, monsters, anything with limbs, a head or a tail. Load it for the reference sheet and proportions, the
blockout, the topology that has to bend, hands and faces at a game budget, modular (swappable) parts and LODs.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the basics:
§8.4b for the brief, the reference registration, `measure-stations` and `world-gate`; §4 for skin weights;
§8.2a for the Unity export. `art-style-and-genre.md` §2 covers stylised versus realistic in general and §4 the
genre budgets. `sculpting-and-retopology.md` covers detail, retopology routes and baking; `rigging-and-animation.md`
covers the skeleton, weights and clips. This file goes deeper on what is specific to bodies.

**Helpers.** `scripts/blender/character_blockout.py` provides:
- `humanoid_chart` (a proportioned biped joint chart with Mixamo / Unity-Humanoid bone names) and `ChartBone`
  for writing your own creature chart;
- `skin_blockout` and `metaball_blockout` (fused base meshes around a chart), `chart_graph`;
- `fit_height`, `scale_chart`, `world_extent` and `symmetry_error` for the proof.

`scripts/blender/retopology_tools.py` provides `voxel_remesh`, `quadriflow`, `decimate_to`, `topology_report`
and `surface_deviation`. The same chart builds the skeleton (`rigging_tools.build_armature`), so mesh and bones
agree by construction.

Every recipe below is a complete script. Run it with
`node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. The professional workflow

1. **Brief and reference sheet.** Front and side orthographic views at the same scale, in the rest pose the rig
   will use (section 2), one ground line, the height written on the sheet. Register them as in guide §8.4b.
2. **Proportions as numbers.** Pick the head count and the landmarks (section 2) and write them into the chart.
   Proportion errors cost the most to fix later, and every later stage inherits them.
3. **Blockout from the joint chart** (Skin modifier, metaballs or `sdf_inflate`), checked against the sheet with
   `overlay-sheet` before any detail (a parity build gates it with `world-gate` and `measure-stations`). Judge
   the silhouette, not the surface.
4. **Voxel remesh** the blockout into one closed shell. It fuses overlapping parts and evens the density.
5. **Detail** (headless: multires plus displacement, `sculpting-and-retopology.md`). Big forms first; pores and
   cloth folds belong in the normal map, not the mesh.
6. **Retopology to the budget**, with loops where the body bends (section 4). Check poles against the joints.
7. **UVs, bake, materials** (`sculpting-and-retopology.md` section 6; guide §8.4a).
8. **Rig and weights** (`rigging-and-animation.md`), then a deformation test: bend every joint to its range
   and look at elbows, knees, shoulders, hips and the neck in `review-render`.
9. **Modular split and LODs** (section 8), then export (guide §8.2a for Unity, `rigging-and-animation.md` for glTF).

**What needs a person.** Headless Blender cannot run sculpt brushes or paint by eye. Faces with likeness or
expression, hand-placed edge loops on a hero character's shoulders and face, and weight painting judged by eye
are hand-offs: save the `.blend` at the stage before, name what needs doing (which joint, which loop, what is
wrong in which render), and continue the pipeline from the file the artist returns. Everything else in this file
runs headless.

---

## 2. Reference sheets and proportions

### Head units

A figure's height is measured in heads (chin to crown). Draw the sheet in head units, then scale to metres.

| Type | Heads tall | Head height (1.75 m figure) | Use |
|---|---|---|---|
| Realistic adult | 7.5 | 0.233 m | Realistic games, crowds |
| Idealised / fashion | 8 | 0.219 m | Heroes, more elegant |
| Heroic | 8.5 | 0.206 m | Gods and superheroes: the extra length is a bigger chest and longer legs |
| Stylised / comic | About 6 | 0.29 m | Most stylised action games; reads at distance |
| Cartoon | 3-5 | 0.35-0.58 m | Platformers, mascots, racers |
| Chibi / super-deformed | 2-4 | 0.44-0.88 m | Big head, readable face at tiny screen size |

The realistic, idealised and heroic counts are canon (Wikipedia, Body proportions; Loomis); the stylised
counts are conventions that sources disagree on (chibi is quoted as 2-4 and as 3-4).

### Landmarks (realistic adult, measured from the floor)

| Landmark | Where | Note |
|---|---|---|
| Half height | Greater trochanters, just above the pubic arch | Legs (floor to crotch) are 3.5-4 heads |
| Knee pivot | About 2 heads up | `humanoid_chart`: 1.95 body units |
| Nipples, navel, crotch | 1, 2 and 3 heads below the chin (Loomis) | The elbow sits level with the navel, arms down |
| Wrist | Level with the crotch, arms down | The hand reaches mid-thigh |
| Shoulder width | 2⅓ heads (Loomis ideal male); hips 1.5 heads | Clavicles run nearly horizontal |
| Hand length | The face's height (chin to hairline) | Arms are about 3 heads. Small-screen characters get bigger hands (Android / Arm) |
| Eye line | Half the head's height | Lower for "cute" (big forehead) |

Stylised and cartoon figures keep the head at its stylised size and scale the body as a human body: the chart
works in body units (floor to chin / 6.5), so a 3-head character gets a big head on a body with human joint
placement instead of a body inflated to the head size. Then exaggerate deliberately: larger hands and feet,
shorter upper arms, a wider stance (see `art-style-and-genre.md` §2).

### The rest pose on the sheet

| Rest pose | For | Against |
|---|---|---|
| **A-pose, arms 30-45 degrees down** | "May be more suitable for vertex deformation around the shoulders" (Wikipedia, T-pose): the shoulder travels about 45 degrees to either extreme instead of 90, so less crunch in the armpit | Unity Humanoid wants a T-pose for the avatar: set it with Enforce T-Pose or pose it in the avatar configuration |
| T-pose, arms horizontal | The most common: major parts axis-aligned, easy rigging; Unity Humanoid's reference pose | The shoulder region is modelled stretched; it collapses when the arms are down, which is most of the time |
| Relaxed bends at elbows and knees | IK solvers need a preferred bend direction; a dead-straight limb can flip | Modelling symmetry is unchanged, so always add a few degrees (`humanoid_chart`: elbow 8, knee 4) |

---

## 3. Blockout: from a joint chart to a clean shell

| Method | What it makes | Best for | Measured (Blender 5.3.0) |
|---|---|---|---|
| **Skin modifier** (`skin_blockout`) | One fused, mostly-quad hull around a graph of joints with per-joint radii | Bipeds, limbs, tails, anything branching; the chart is also the skeleton | 0.4 s for a biped. Folds at a 4-way junction and up to 4 cm asymmetry on a 1.75 m body: always voxel-remesh after |
| **Metaballs** (`metaball_blockout`) | A blobby implicit surface, converted to triangles | Soft masses: bellies, cartoon bodies, slimes, muscle groups melting together | Fields grow past the chart: a 1.75 m chart gave a 2.04 m blob. Fit the height after |
| **SDF inflate** (`construction_kit.sdf_inflate`) | A rounded solid from one side-view mask | Heads, muzzles, shells, carapaces, helmets: forms defined by a profile | Dense: decimate it or use it as a shrinkwrap / bake target |
| **Primitives + voxel remesh** | Spheres, capsules and loft sections fused by remesh | Quick creature parts, armour plates | Union is free: the remesh fuses overlaps |

Then **voxel remesh** at about 1/175 of the height (1 cm on a 1.75 m figure): manifold, even quads, overlaps
fused. It destroys UVs, vertex groups and shape keys, so remesh before any of those exist. Then retopologise.

### Recipe: the character test asset (chart, Skin blockout, remesh, QuadriFlow at 5k)

```python
"""Character test asset: a 1.75 m, 7.5-head biped in a 45-degree A-pose. Joint chart -> Skin blockout ->
voxel remesh -> symmetric QuadriFlow at a 5k-triangle budget -> height fitted, UVs, one material. Saves
character.blend and prints the topology at each stage."""
import json
import os
import sys

import bpy

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75                      # metres, floor to the top of the skull
HEADS = 7.5                        # realistic canon; 5-6 stylised, 2-4 chibi
ARM_ANGLE = 45.0                   # A-pose: the shoulders deform better than in a T-pose
VOXEL_SIZE = HEIGHT / 175.0        # 1 cm: keeps the blockout's forms, fuses every overlap
TRIANGLE_BUDGET = 5000             # web hero / third-person character, LOD0
JOINT_RADIUS = 0.03                # a pole closer than this to an elbow, knee, shoulder or hip is flagged

kit.clear_default_scene()
chart = blockout.humanoid_chart(height=HEIGHT, heads=HEADS, arm_angle_degrees=ARM_ANGLE)
body = blockout.skin_blockout("Body", chart)
stages = {"skin": retopo.topology_report(body)}
stages["voxel"] = retopo.voxel_remesh(body, voxel_size=VOXEL_SIZE)
stages["quadriflow"] = retopo.quadriflow(body, target_triangles=TRIANGLE_BUDGET, symmetry_axes=("X",))
# Remeshing shrinks or grows the surface a little: fit the measured height back to the brief, and move the
# chart by the same factor so the skeleton built from it still sits inside the mesh.
height_factor = blockout.fit_height(body, HEIGHT)
chart = blockout.scale_chart(chart, height_factor)
kit.smart_unwrap(body)
body.data.materials.append(bpy.data.materials.new("Body_Skin"))
joints = [bone.head for bone in chart if bone.name.endswith(("Arm", "ForeArm", "UpLeg", "Leg"))]
stages["final"] = retopo.topology_report(body, joints=joints, joint_radius=JOINT_RADIUS)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "character.blend"))
print(json.dumps({"stages": stages, "height_factor": round(height_factor, 4),
                  "symmetry_error_m": blockout.symmetry_error(body),
                  "extent_m": [round(value, 4) for value in blockout.world_extent(body).ravel()]}))
```

Measured: Skin cage 6,288 triangles (46 poles); voxel remesh 53,928 triangles, manifold; QuadriFlow 4,500-4,600
triangles, all quads, manifold, symmetric, no pole within 3 cm of a limb joint; height refit by 0.4 %.
`qa-check --profile web` and `assembly-check` pass on `character.blend`.

---

## 4. Topology that deforms

The rules every production follows (Polycount topology pages; the shoulder and face pages):

- **Rings around every limb**, perpendicular to the bone. Topology matters most at the hips and groin, the
  shoulders and armpits, the mouth corners and cheeks, knees, elbows and hands (Polycount). The working rule is
  **3 loops** across a joint (one on the pivot, one each side); a common refinement is 2-3 tight rings on the
  crease side and 1-2 broader ones on the stretch side. These counts are practitioner consensus, not a
  published standard. A low-poly mesh can bend on a single edge if the pivot sits exactly on it.
- **Loops do not fix volume loss.** The inside of a bend loses volume because of linear blend skinning
  itself; production rigs add helper (support) joints and corrective shapes (God of War Ragnarok's joint-based
  deformation talk). glTF and FBX carry linear blend weights only, so Blender's Preserve Volume does not survive
  export.
- **Density where the shape changes when it bends**: the inside of the elbow and knee, the armpit, the groin,
  the mouth corners. Straight shins and forearms need few loops.
- **Poles (vertices with 3 or 5+ edges) away from joints.** A pole on a pivot pinches. Put them on flat,
  non-deforming areas: the chest, the back, the side of the skull.
- **Shoulder**: loops around the arm meet loops running over the deltoid and down the chest; the armpit needs
  a loop that can fold. A-pose modelling halves the stretch.
- **Hips and groin**: the leg rings must merge into the torso without a pole in the crease.
- **Face**: edges run parallel and perpendicular to the expected deformation: concentric rings all the way
  around the eyes (at least two: lid border and socket) and the mouth, extra resolution at the nasolabial fold
  and the crow's feet, poles ("stars") walked onto the flat cheek planes (Autodesk, face modelling).
- **Game reality**: "triangles are fine, but you want every edge to be there for a reason" (Polycount):
  triangles on areas that never deform (a helmet, a buckle), and silhouette edges earn the budget.
- **Manual retopology costs 16-80 hours per character** (80.lv, Metro Exodus breakdown): that is the hand-off
  this file's headless routes replace for everything short of a hero face.

| Route | Where the loops come from | Headless? |
|---|---|---|
| QuadriFlow (`quadriflow`) | A cross field aligned to curvature: rings around limbs, but no extra loops at joints, and poles wherever the field needs them | Yes. Check `topology_report(joints=...)`: 0 poles at joints on the test asset |
| Skin cage + shrinkwrap | One ring per chart point, poles only at branch points: the loop layout a rigger wants. Add chart points at joints for more loops | Yes (`sculpting-and-retopology.md` section 4) |
| Manual retopology | Every loop placed by intent | **No**: hand off the high poly and the cage; continue from the returned mesh |

---

## 5. Stylised versus realistic characters

| Decision | Stylised | Realistic |
|---|---|---|
| Head count | 2-6 heads; a big head carries the expression at game distance | 7-8.5 heads, from measured reference |
| Silhouette | Read from the shape alone at play size: exaggerated shoulders, hands, feet, hair masses | Correct anatomy first |
| Topology | Fewer, cleaner loops; big smooth forms; often under 5k triangles (80.lv, Elwood) | Muscle-following loops, more density at joints |
| Faces | Painted or texture-swapped eyes and mouths, a few shape keys | Facial rig (bones and/or 50+ blendshapes); hand-off for likeness |
| Hands | Mittens or 3 fingers and a thumb | 5 fingers, knuckle loops |
| Detail | In the texture (hand-painted) | In the normal map from a sculpt |

---

## 6. Creature anatomy

Build the creature's skeleton chart from real anatomy, even for a fantasy creature: the eye believes joints that
fold the way an animal's do.

| Stance | Stands on | Examples | Chart consequence |
|---|---|---|---|
| Plantigrade | The whole foot, heel down | Humans, bears, apes | Ankle near the ground; human-like leg |
| **Digitigrade** | The toes, heel (hock) high | Dogs, cats, birds, most fantasy beasts | Three long segments: thigh forward-down, shin back-down, metatarsus nearly vertical to the toes. The "backward knee" is the ankle |
| Unguligrade | The tip of the toe (hoof) | Horses, deer, goats | Like digitigrade with a longer metatarsus and a single hoof |

- **Forelimbs**: the scapula is not fixed; it slides on the ribcage (give it its own bone). The elbow points
  back, the wrist is low; the upper arm is mostly hidden inside the body outline.
- **The spine** carries the motion: arch and flex, so give it 3-5 segments plus a neck of 2-3 for long necks.
- **Tails** are chains of 3-8 segments (more for prehensile tails), thick at the root, tapering.
- **Wings** are arms: humerus, forearm, a long hand. Membrane wings hang between the fingers.
- **Six limbs and more**: one shoulder girdle per pair; keep pairs mirrored so `mirror_report` still applies.
- **Size**: the withers (top of the shoulder blades) is the standard height measure for quadrupeds.

### Recipe: a digitigrade quadruped from a hand-written chart

```python
"""Creature test asset: a digitigrade quadruped (dog-like, 0.6 m at the withers) from a hand-written joint
chart. Spine, neck, head and tail on the centre line; scapula-humerus-radius-metacarpus-toe forelegs and
femur-tibia-metatarsus-toe hind legs that stand on the toes with the hock (heel) high. Skin blockout ->
voxel remesh -> symmetric QuadriFlow at 3k triangles. Saves creature.blend."""
import json
import os
import sys

import bpy

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo

out_folder = sys.argv[sys.argv.index("--") + 1]
WITHERS_HEIGHT = 0.6               # top of the shoulder blades, the standard quadruped size measure
VOXEL_SIZE = 0.006
TRIANGLE_BUDGET = 3000             # background creature; a hero creature takes 5-15k


def joint(x, y, z):
    """A chart point in withers units: x across, y along the body (head at -Y), z up."""
    return (round(x * WITHERS_HEIGHT, 6), round(y * WITHERS_HEIGHT, 6), round(z * WITHERS_HEIGHT, 6))


def ring(radius_across, radius_up=None):
    """A skin radius pair in withers units."""
    return (radius_across * WITHERS_HEIGHT, (radius_up or radius_across) * WITHERS_HEIGHT)


Bone = blockout.ChartBone
chart = [
    Bone("Hips", joint(0, 0.45, 0.88), joint(0, 0.2, 0.92), None, False, ring(0.17, 0.2), ring(0.16, 0.2)),
    Bone("Spine", joint(0, 0.2, 0.92), joint(0, -0.05, 0.92), "Hips", True, ring(0.16, 0.2), ring(0.19, 0.25)),
    Bone("Chest", joint(0, -0.05, 0.92), joint(0, -0.3, 0.92), "Spine", True, ring(0.19, 0.25), ring(0.17, 0.26)),
    Bone("Neck", joint(0, -0.3, 0.92), joint(0, -0.5, 1.15), "Chest", True, ring(0.12, 0.15), ring(0.09, 0.1)),
    Bone("Head", joint(0, -0.5, 1.15), joint(0, -0.8, 1.08), "Neck", True, ring(0.14, 0.16), ring(0.07, 0.07)),
    Bone("Tail", joint(0, 0.45, 0.88), joint(0, 0.7, 0.92), "Hips", True, ring(0.06), ring(0.04)),
    Bone("Tail1", joint(0, 0.7, 0.92), joint(0, 0.95, 0.8), "Tail", True, ring(0.04), ring(0.02)),
]
for side, sign in (("Left", 1.0), ("Right", -1.0)):
    # Forelimb: the scapula slides on the ribcage, the elbow points back, the wrist sits low.
    chart += [
        Bone(f"{side}Scapula", joint(sign * 0.1, -0.2, 0.92), joint(sign * 0.14, -0.33, 0.68), "Chest", False,
             ring(0.08), ring(0.08)),
        Bone(f"{side}UpperArm", joint(sign * 0.14, -0.33, 0.68), joint(sign * 0.14, -0.25, 0.45), f"{side}Scapula",
             True, ring(0.08), ring(0.06)),
        Bone(f"{side}ForeArm", joint(sign * 0.14, -0.25, 0.45), joint(sign * 0.14, -0.27, 0.12), f"{side}UpperArm",
             True, ring(0.055), ring(0.04)),
        Bone(f"{side}Wrist", joint(sign * 0.14, -0.27, 0.12), joint(sign * 0.14, -0.3, 0.04), f"{side}ForeArm", True,
             ring(0.04), ring(0.045)),
        Bone(f"{side}FrontToe", joint(sign * 0.14, -0.3, 0.04), joint(sign * 0.14, -0.38, 0.03), f"{side}Wrist", True,
             ring(0.045), ring(0.035)),
    ]
    # Hind limb (digitigrade): knee forward, hock (heel) high and back, the animal stands on its toes.
    chart += [
        Bone(f"{side}Thigh", joint(sign * 0.12, 0.38, 0.8), joint(sign * 0.14, 0.26, 0.52), "Hips", False,
             ring(0.11), ring(0.07)),
        Bone(f"{side}Shin", joint(sign * 0.14, 0.26, 0.52), joint(sign * 0.14, 0.4, 0.26), f"{side}Thigh", True,
             ring(0.065), ring(0.04)),
        Bone(f"{side}Hock", joint(sign * 0.14, 0.4, 0.26), joint(sign * 0.14, 0.37, 0.04), f"{side}Shin", True,
             ring(0.04), ring(0.045)),
        Bone(f"{side}HindToe", joint(sign * 0.14, 0.37, 0.04), joint(sign * 0.14, 0.29, 0.03), f"{side}Hock", True,
             ring(0.045), ring(0.035)),
    ]

kit.clear_default_scene()
creature = blockout.skin_blockout("Creature", chart, root_bone="Hips")
blockout.fit_height(creature, 1.0 * WITHERS_HEIGHT + 0.25 * WITHERS_HEIGHT)   # ears-free head top over the withers
remesh = retopo.voxel_remesh(creature, voxel_size=VOXEL_SIZE)
quads = retopo.quadriflow(creature, target_triangles=TRIANGLE_BUDGET, symmetry_axes=("X",))
kit.smart_unwrap(creature)
creature.data.materials.append(bpy.data.materials.new("Creature_Fur"))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "creature.blend"))
print(json.dumps({"bones": len(chart), "voxel": remesh, "quadriflow": quads,
                  "topology": retopo.topology_report(creature),
                  "extent_m": [round(value, 4) for value in blockout.world_extent(creature).ravel()]}))
```

Measured: 25 chart bones; voxel remesh about 70k triangles, manifold; QuadriFlow about 1.9-2.7k triangles,
manifold. On this shape the symmetric solve sometimes never welds (the seam runs along a thin crest), and
`quadriflow` then falls back to a whole-mesh solve and reports `"symmetric": false`: still manifold, topology
only approximately mirrored. Sharp zig-zags between neighbouring chart segments twist the Skin hull; keep
consecutive segments within about 90 degrees of each other and the radii generous, and look at the review
render before remeshing.

---

## 7. Hands and faces at game budgets

No published source gives hand or face triangle counts; the tiers below are *working defaults*. The data points
behind them: a 1,420-triangle mobile hand was judged too much for a small on-screen character (Polycount
forum); mobile characters often have 1 loop per knuckle, mid-poly work 2-3; a face cage of about 2,000
polygons plus one subdivision, or about 10k quads for quality (Autodesk, face modelling). HUNT: Showdown spends
a 1024 face texture but 4096 x 2048 on the hands, because hands fill a first-person view (CRYENGINE).

| Tier | Hands | Faces | Triangles (both hands / face), *starting point* |
|---|---|---|---|
| Far crowd, mobile | Mitten: one block, a thumb | Painted; no mouth geometry | 50-150 / 100-300 |
| Stylised hero, web | 3 fingers and a thumb, or 4 fingers merged in pairs | Painted or swapped eye / mouth textures, a few shape keys | 300-800 / 500-1,500 |
| Realistic third person | 5 fingers, 2-3 loops per knuckle | Loops around eyes and mouth, a mouth bag, eyelids | 1,000-2,000 / 2,000-4,000 |
| Cinematic / first-person hands | 5 fingers with knuckle detail, nails | Full facial loops, 50+ blendshapes or a face rig | 2,000-6,000 / 4,000-20,000 |

- **Fingers** need three loops per knuckle on the palm side (the side that folds), fewer on the back. Model
  hands in a relaxed half-curl so both a fist and an open hand deform from the middle.
- **Finger bones** cost: a 5-finger hand is 15-20 bones per side. Far LODs drop them (section 8) and Unity's
  Humanoid treats fingers as optional.
- **Eyes** are separate spheres (or textured cards on a stylised face) so they rotate; give them their own bones
  or animate the UV offset. A floating eye sphere is a separate island: bind it rigidly to the head bone
  (`rigging-and-animation.md` section 4 measures bone heat skipping such islands).
- **Mouths** that open need a mouth bag (an inner cavity) and teeth; mouths that never open are paint.
- **Headless limits**: `humanoid_chart` ends the arm at the hand; for fingers add `ChartBone`s (3 phalanges per
  finger) to the chart before `skin_blockout`, which then grows them. Facial loops for expressions are a manual
  retopology hand-off on hero faces; shape keys can be generated from offsets (`rigging_tools.add_shape_key`).

---

## 8. Modular characters and LODs

**Modular parts** (heads, torsos, legs, gear swapped at runtime) must meet without a crack or a shading line:

1. **Split on a loop that both parts keep**: neck, waist, wrists, ankles, or a clothing line that hides the seam.
2. **The seam vertices are identical** in both parts: same positions, same order of edges, same weights.
3. **Copy the seam normals from the uncut body.** Each part computes its own normals from its own faces, so the
   two sides of a seam disagree. Measured on the test asset: 33 degrees of disagreement at the neck before,
   0.03 degrees after copying.
4. **One skeleton.** The main mesh carries the full skeleton; parts use the same joints and never add or
   skip one (Unreal's Leader Pose rule). Same bind pose everywhere. BabylonJS and Unity cannot share one
   skeleton across skinned meshes with different transforms, so keep every part at the same transform.
5. **Hide what clothing covers**: delete body faces under a fixed outfit; mask them per outfit with vertex
   groups when outfits swap. Expect a little clipping at the edges.
6. **Draw calls**: every part is a draw per material per pass. Unreal's numbers: 3 parts x 50 characters is
   150 draws, merged into one mesh with one atlas material it is 50. Merge parts that never swap.

The recipe below fixes the seam in Python. The modifier route does the same: a Data Transfer
modifier (Face Corner Data, Custom Normals, "Nearest Corner and Best Matching Face Normal") limited to a
vertex group holding only the seam vertices, with the uncut body as the source (the method the BG3 modding
wiki documents for head / body neck seams).

**LODs** for skinned characters:

| Level | Triangles | Bones / influences | What goes |
|---|---|---|---|
| LOD0 | Budget (section 9) | All, 4 influences | Nothing |
| LOD1 | About 50 % | All, 4 (2 is enough far away) | Interior loops, small accessories |
| LOD2 | About 25 % | Drop finger and face bones | Fingers merged into mittens, mouth geometry |
| LOD3 / impostor | About 10 % or a billboard | 1-2 per vertex, or none | Everything but the silhouette |

Arm's guidance is about 50 % fewer triangles per level; neither Unity nor BabylonJS publishes default switch
distances. Decimation keeps the vertex groups, so a decimated skinned LOD stays bound; run
`make_engine_legal` on it. In BabylonJS use `mesh.addLODLevel(distance, lodMesh)` (`useLODScreenCoverage` for
0-1 screen coverage; `null` culls). In Unity use an LOD Group (it switches on screen-height percentage) with
one skinned mesh per level: Unity 6's automatic Mesh LOD ignores skin weights and blend shapes and still
deforms LOD0 on skinned meshes, so it saves nothing on a character.

### Recipe: a modular head / body split with matched seam normals, and an LOD chain

```python
"""Modular character and LODs. The biped is cut into a swappable head and body at a ring around the neck: both
parts share the seam vertices exactly, and the seam normals are copied from the uncut body so no shading
line shows where they meet. Then an LOD chain at 50 % per level. Saves modular.blend."""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75
TRIANGLE_BUDGET = 5000
LOD_SHARES = (0.5, 0.25)           # LOD1 and LOD2 as shares of LOD0: about 50 % per level
SEAM_HEIGHT_SHARE = 0.84           # the neck cut, as a share of the height (under the jaw, over the collar)
SEAM_TOLERANCE = 1e-6              # metres: a seam vertex of one part matches one of the other this closely


def build_body():
    """The character test asset's mesh: chart, Skin blockout, voxel remesh, symmetric QuadriFlow."""
    chart = blockout.humanoid_chart(height=HEIGHT)
    body = blockout.skin_blockout("Body", chart)
    retopo.voxel_remesh(body, voxel_size=HEIGHT / 175.0)
    retopo.quadriflow(body, target_triangles=TRIANGLE_BUDGET, symmetry_axes=("X",))
    blockout.fit_height(body, HEIGHT)
    return body


def cut_ring(obj, height):
    """Inserts one edge ring at a height (a horizontal plane cut), so both parts end on the same vertices."""
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    geometry = edit_mesh.verts[:] + edit_mesh.edges[:] + edit_mesh.faces[:]
    bmesh.ops.bisect_plane(edit_mesh, geom=geometry, plane_co=(0.0, 0.0, height), plane_no=(0.0, 0.0, 1.0))
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()


def split_part(source, name, keep_above, height):
    """A copy of the source keeping only the faces above (or below) the cut height."""
    part = source.copy()
    part.data = source.data.copy()
    part.name = part.data.name = name
    bpy.context.scene.collection.objects.link(part)
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(part.data)
    doomed = [face for face in edit_mesh.faces if (face.calc_center_median().z > height) != keep_above]
    bmesh.ops.delete(edit_mesh, geom=doomed, context="FACES")
    edit_mesh.to_mesh(part.data)
    edit_mesh.free()
    return part


def vertex_normals(obj):
    """Vertex normals of a mesh (object space), from its own faces."""
    return np.array([vertex.normal[:] for vertex in obj.data.vertices])


def seam_pairs(first, second):
    """Index pairs of the vertices the two parts share on the seam."""
    tree_points = np.array([vertex.co[:] for vertex in second.data.vertices])
    pairs = []
    for vertex in first.data.vertices:
        distances = np.linalg.norm(tree_points - np.array(vertex.co[:]), axis=1)
        nearest = int(np.argmin(distances))
        if distances[nearest] <= SEAM_TOLERANCE:
            pairs.append((vertex.index, nearest))
    return pairs


def seam_normal_error(first, second, pairs, first_normals, second_normals):
    """Largest angle, degrees, between the two parts' normals at the shared seam vertices."""
    worst = 0.0
    for first_index, second_index in pairs:
        cosine = float(np.clip(np.dot(first_normals[first_index], second_normals[second_index]), -1.0, 1.0))
        worst = max(worst, math.degrees(math.acos(cosine)))
    return round(worst, 3)


def open_vertices(part):
    """Indices of the vertices on open (boundary) edges: the seam of a cut part."""
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(part.data)
    indices = {vertex.index for edge in edit_mesh.edges if edge.is_boundary for vertex in edge.verts}
    edit_mesh.free()
    return indices


def copy_seam_normals(part, whole):
    """Gives every seam vertex of a part the uncut body's vertex normal, as custom split normals."""
    whole_points = np.array([vertex.co[:] for vertex in whole.data.vertices])
    whole_normals = vertex_normals(whole)
    normals = vertex_normals(part)
    for index in open_vertices(part):
        distances = np.linalg.norm(whole_points - np.array(part.data.vertices[index].co[:]), axis=1)
        nearest = int(np.argmin(distances))
        if distances[nearest] <= SEAM_TOLERANCE:
            normals[index] = whole_normals[nearest]
    part.data.normals_split_custom_set_from_vertices([Vector(normal) for normal in normals])


def corner_normals(obj):
    """Per-vertex normal as rendered (the first corner's split normal), unit length."""
    normals = vertex_normals(obj)
    for loop in obj.data.loops:
        normals[loop.vertex_index] = loop.normal[:]
    return normals


kit.clear_default_scene()
whole = build_body()
cut_ring(whole, SEAM_HEIGHT_SHARE * HEIGHT)
head = split_part(whole, "Head", True, SEAM_HEIGHT_SHARE * HEIGHT)
torso = split_part(whole, "Torso", False, SEAM_HEIGHT_SHARE * HEIGHT)
pairs = seam_pairs(head, torso)
report = {"seam_vertices": len(pairs),
          "seam_error_before_degrees": seam_normal_error(head, torso, pairs, vertex_normals(head), vertex_normals(torso))}
for part in (head, torso):
    copy_seam_normals(part, whole)
report["seam_error_after_degrees"] = seam_normal_error(head, torso, pairs, corner_normals(head), corner_normals(torso))

lods = {"LOD0": retopo.triangle_count(whole)}
for level, share in enumerate(LOD_SHARES, start=1):
    lod = whole.copy()
    lod.data = whole.data.copy()
    lod.name = f"Body_LOD{level}"
    bpy.context.scene.collection.objects.link(lod)
    retopo.decimate_to(lod, int(lods["LOD0"] * share), symmetry_axis="X")
    lods[lod.name] = {"triangles": retopo.triangle_count(lod),
                      "deviation": retopo.surface_deviation(lod, whole)["high_to_low"]}
whole.name = "Body_LOD0"
report["lods"] = lods
for obj in bpy.data.objects:
    kit.smart_unwrap(obj)
    obj.data.materials.append(bpy.data.materials.get("Body_Skin") or bpy.data.materials.new("Body_Skin"))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "modular.blend"))
print(json.dumps(report))
```

Measured: 42 shared seam vertices; seam normal disagreement 33.1 degrees before, 0.03 after; LOD1 2,346
triangles (high-to-low deviation p95 0.7 mm), LOD2 1,172 (p95 2.0 mm, max 5.7 mm) from a 4,696-triangle LOD0.

---

## 9. Budgets (web and BabylonJS first)

| Item | Web / mobile | Desktop web / console | Notes |
|---|---|---|---|
| Hero / player character, LOD0 | 3-10k tris | 10-30k | Stylised characters are often under 5k with 1024 textures (Elwood, 80.lv). Half-Life 2 characters were 2.5-5k, PS3-era 5-7k (Unity 4.6 manual). AAA heroes: 35-70k LOD0, 5-8k LOD3 (CRYENGINE, HUNT: Showdown) |
| NPC / enemy | 1.5-5k | 5-15k | HUNT grunts 25-35k LOD0. Many on screen: count the total |
| Crowd member | 300-1,500 | 1-3k | Arm's army demo: 360-triangle soldiers. Instanced or vertex-animated (bt-optimize) |
| Creature, background / hero | 2-5k / 5-15k | 5-15k / 20-50k | HUNT bosses 25-45k |
| Deform bones | Under 30 (Unity 4.6, mobile) | 15-60 (Unity 4.6, desktop); 60-100 standard, 100-200+ AAA hero (one industry guide) | Each bone costs: 15 more on a 30-bone rig is 50 % more work (Unity). Mixamo: 65 with fingers |
| Influences per vertex | 4 (BabylonJS default, glTF JOINTS_0, Unity's default) | 8 maximum in BabylonJS (JOINTS_1) | BabylonJS drops to 3 on low-end hardware |
| Skinned meshes per character | 1 | 1-2 | Two skinned meshes "could roughly double the rendering time" (Unity) |
| Materials per character | 1-2 | 2-3 (Unity 4.6) | Each is a draw per pass: shadows draw it again |
| Textures | 1024 base colour + normal + ORM | 2048 (4096 for a cinematic hero) | Texel density by camera: `art-style-and-genre.md` §4 |
| Shape keys (morph targets) | A few per mesh | 50+ for a face | WebGL2 stores targets in textures (memory is the limit); WebGL1 attribute mode: 8 active. CPU skinning cannot be combined with morph targets |
| Vertices per mesh | Under 65,535 | | 16-bit indices |

BabylonJS stores bone matrices in a texture by default, so the bone count does not hit a uniform limit (on
devices that fall back to uniforms, too many bones can make the mesh silently fail to render). Keep the count
low anyway: every bone is evaluated every frame, and shader skinning reads 16 texels per vertex per instance.

---

## 10. Pitfalls

| Pitfall | What happens | Fix |
|---|---|---|
| Proportions fixed after the rig | Weights, clips and UVs are redone | Gate the blockout with `measure-stations` / `world-gate` first |
| T-pose modelling | The shoulder collapses with the arms down | Model in an A-pose (30-45 degrees); enforce the T-pose in Unity's avatar |
| Unity Mesh LOD on a skinned character | LOD0 is still deformed; no saving | Author LOD meshes and use an LOD Group |
| Skin hull used as the final shell | Folded faces at 4-way junctions, up to 4 cm asymmetry | Voxel remesh, then symmetric QuadriFlow (the result measured 0.0 m asymmetry) |
| Metaball blockout at the chart's size | Fields grow past the chart: 2.04 m from a 1.75 m chart | `fit_height` after conversion |
| QuadriFlow on a tiny model | Refuses ("needs to be manifold") | `quadriflow` solves at a 2 m size and scales back |
| QuadriFlow symmetry | The mirror seam is left open (144 open edges on a biped) | `quadriflow` snaps and welds it, retries other seeds, then falls back to a whole-mesh solve |
| Poles on joints | Pinching when bent | `topology_report(joints=...)` must show 0 poles at joints |
| No rest bend in elbows and knees | IK flips the joint the wrong way | Keep a few degrees of bend in the chart |
| Floating eyes, teeth or gear in one mesh | Bone heat leaves them unweighted | `bind_auto` (proxy fallback) or a rigid bind to one bone |
| Modular seam lit differently on each side | A visible line where parts meet | Copy seam normals from the uncut body; same weights on seam vertices |
| Chart edited after the mesh was fitted | The skeleton no longer sits in the mesh | Move the chart with `scale_chart(chart, fit_height(...))` |

---

## 11. Verification checklist

```bash
node <skill>/scripts/bt-blender.mjs view-consistency --spec refs/spec.json                         # sheet views agree
node <skill>/scripts/bt-blender.mjs world-gate --spec refs/spec.json --model character.blend      # blockout >= 0.85 IoU
node <skill>/scripts/bt-blender.mjs measure-stations --spec refs/spec.json --model character.blend # no WRONG station
node <skill>/scripts/bt-blender.mjs qa-check --model character.blend --profile web
node <skill>/scripts/bt-blender.mjs assembly-check --model character.blend
node <skill>/scripts/bt-blender.mjs review-render --model character.blend --out review --pixel-height 180
```

- [ ] The sheet's height, head count and rest pose are in the brief; the chart uses them.
- [ ] The blockout passes `world-gate` and `measure-stations` before any detail.
- [ ] The final mesh is one manifold shell (`qa-check` clean: no boundary, non-manifold or inconsistent edges),
      within the triangle budget, `symmetry_error` under 1 mm unless the design is asymmetric.
- [ ] `topology_report(joints=...)` shows 0 poles within 3-4 cm of the elbows, knees, shoulders and hips.
- [ ] Hands and face match the tier in section 7; eyes and other floating parts are separate and bound.
- [ ] Modular parts share their seam vertices and seam normals (seam disagreement under 1 degree).
- [ ] LODs are about 50 % per level, named `_LOD0` to `_LODn`, with the same skeleton.
- [ ] The review render at the gameplay pixel height reads: silhouette, head, hands and pose.

---

## Sources

- Blender Manual: Skin modifier; Metaball properties and editing; Remesh modifier; sculpt-mode Remesh; Mirror
  modifier — https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/skin.html ,
  https://docs.blender.org/manual/en/latest/modeling/metas/properties.html ,
  https://docs.blender.org/manual/en/latest/modeling/metas/editing.html ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/remesh.html ,
  https://docs.blender.org/manual/en/latest/sculpt_paint/sculpting/tool_settings/remesh.html ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/generate/mirror.html
- Blender 4.1 release notes, modelling (Auto Smooth replaced, custom normals) —
  https://developer.blender.org/docs/release_notes/4.1/modeling/
- Polycount wiki: Topology; Polygon Count; Shoulder Topology; Face Topology — http://wiki.polycount.com/wiki/Topology ,
  http://wiki.polycount.com/wiki/Polygon_Count , http://wiki.polycount.com/wiki/ShoulderTopology ,
  http://wiki.polycount.com/wiki/FaceTopology
- Wikipedia: Body proportions; T-pose; Digitigrade; Clavicle — https://en.wikipedia.org/wiki/Body_proportions ,
  https://en.wikipedia.org/wiki/T-pose , https://en.wikipedia.org/wiki/Digitigrade , https://en.wikipedia.org/wiki/Clavicle
- Proko, Loomis ideal proportions notes — https://www.proko.com/course-lesson/human-proportions-idealistic-figures/notes
- Unity Manual: Modeling optimized characters (current and 4.6); LOD Group; Mesh LOD —
  https://docs.unity.com/en-us/engine/current/manual/assets-and-media/asset-types/models/creating-dccassets/modeling-optimized-characters ,
  https://docs.unity3d.com/462/Documentation/Manual/ModelingOptimizedCharacters.html ,
  https://docs.unity.com/en-us/engine/current/manual/analysis/graphics-performance-profiling/lod/lod-group/class-lodgroup ,
  https://docs.unity.com/en-us/engine/current/manual/analysis/graphics-performance-profiling/lod/mesh-lod/mesh-lod-introduction
- CRYENGINE, character budgets (HUNT: Showdown) —
  https://www.cryengine.com/docs/static/engines/cryengine-5/categories/23756816/pages/23307976
- Epic Games, Working with modular characters —
  https://dev.epicgames.com/documentation/en-us/unreal-engine/working-with-modular-characters-in-unreal-engine
- Android developers (Arm), Geometry optimization — https://developer.android.com/games/optimize/geometry
- BabylonJS: Levels of detail; Bones and skeletons — https://doc.babylonjs.com/features/featuresDeepDive/mesh/LOD ,
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/bonesSkeletons
- 80.lv: Stylization in video games; Optimization of stylized game assets (Elwood); Topology for game characters —
  https://80.lv/articles/stylization-in-video-games-a-deep-dive-analysis/ ,
  https://80.lv/articles/optimization-of-stylized-game-assets ,
  https://80.lv/articles/topology-for-game-and-game-based-characters
- School of Motion, How to rig quadrupeds — https://schoolofmotion.com/blog/how-to-rig-quadrupeds-animation
- Autodesk Softimage 2014, Modeling the head —
  https://download.autodesk.com/global/docs/softimage2014/en_us/files/face_modeling_ModelingtheHead.htm
- Game Developer, Y. Oliveira, "Your problems are not always what they seam" —
  https://gamedeveloper.com/programming/your-problems-are-not-always-what-they-seam-combining-different-meshes-into-seamless-procedural-characters
- BG3 wiki, Modding: fixing neck seams — https://bg3.wiki/wiki/Modding:Fixing_neck_seams
- GDC Vault, T. Wang, "Joint-Based Skin Deformation in God of War Ragnarok" —
  https://gdcvault.com/play/1029203/Joint-Based-Skin-Deformation-in
