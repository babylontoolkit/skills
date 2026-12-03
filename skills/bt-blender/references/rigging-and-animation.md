# Rigging and animation: skeletons, weights, clips, IK, retargeting, shape keys, mechanical rigs and export

**Load this when** something has to move: a character or creature skeleton, skin weights, walk and idle cycles,
constraints that must become keys, a clip moved from one skeleton to another, shape keys, or a mechanical rig
(wheels, steering, doors, turrets) driven by an object hierarchy. Load it for the export to Unity (FBX,
Humanoid) and to glTF for BabylonJS, and for proving the exported animation matches the source.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the basics:
§4 for the four ways to (re)build weights, the verified re-weight script, direct weight edits, the clean ->
limit -> normalize order (§4.4), weight transfer (§4.5) and the weight report (§4.6); §5 for listing actions;
§8.2a for Unity's axes and scale and `bake_space_transform` (False for anything rigged). This file goes deeper on
building rigs and clips headless and on what survives export. `characters-and-creatures.md` builds the meshes
and the joint chart the skeleton is made from; `vehicles.md` §6 covers vehicle pivots and parts.

**Helpers.** `scripts/blender/rigging_tools.py` provides:
- skeletons: `build_armature`, `mirror_report`, `humanoid_report`, `game_skeleton`, `UNITY_HUMANOID_MAP`;
- weights: `bind_auto`, `heat_weights`, `make_engine_legal`, `fill_unweighted`, `rigid_bind`, `attach`,
  `weight_report`;
- clips: `new_action`, `use_action`, `fcurves`, `key_pose`, `key_object`, `set_interpolation`, `make_cyclic`,
  `stash_action`, `clear_active_action`, `split_action`, `bake_to_keys`, `fit_pole_angle`;
- retargeting: `retarget_action`, `bone_direction_error`; shape keys: `add_shape_key`, `key_shape`;
- mechanical rigs: `set_origin`, `pivot_empty`, `parent_to`, `wheel_degrees_per_frame`;
- export and proof: `GLTF_RIG_SETTINGS`, `UNITY_FBX_RIG_SETTINGS`, `UNITY_FBX_SCENE_TAKE`, `export_rig`,
  `gltf_animation_summary`, `import_rig`, `find_clip`, `play`, `play_clip`, `gltf_rest`, `nearest_vertex`,
  `evaluated_positions`, `reset_pose`.

Every recipe below is a complete script. Run it with
`node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. The professional workflow

1. **Two skeletons, one job each.** The *deform skeleton* is what ships: only bones that move vertices, in one
   clean hierarchy. The *control rig* (IK, constraints, widgets) drives it and never ships (Valve; every
   studio rig). Small rigs can be one skeleton with no controls; then the clips are keyed on the deform bones.
2. **Build the deform skeleton from the same chart as the mesh** (section 2), check names, mirror and rolls.
3. **Bind** with automatic weights made engine-legal (section 4); check every vertex is weighted.
4. **Deformation test**: pose every joint to its range (elbow 140 degrees, knee 140, shoulder up and forward,
   hip forward and to the side, spine twist, neck turn) and look at a review render of each. Bad weights are a
   hand-off for weight painting by eye when a hero character must look right in close-up.
5. **Author clips** on the control rig or directly on the deform bones (section 5); bake constraints to keys
   (section 6).
6. **Export** by target (section 10), then **re-import and compare** (section 11). An export that has not been
   re-imported has not been checked.

**What needs a person.** Weight painting judged by eye, facial expressions with acting, and polished motion
(timing, spacing, overlap: the animator's craft) need a person or motion capture. Headless covers skeletons,
binding, procedural and keyed clips, mechanical motion, baking, retargeting and every check.

---

## 2. A deform skeleton from scratch

`build_armature(name, chart)` creates one bone per chart entry, connected where the chart says so, with the
rolls recalculated in one pass. Rules that matter:

- **Chains, not islands**: every bone has a parent except the root; a clavicle's head may sit off its parent's
  tail (unconnected) but it still has a parent.
- **Roll** decides which local axis a bend uses. `GLOBAL_NEG_Y` (local Z towards the character's front, -Y)
  gives every hinge (elbow, knee, finger) a fold about local X, and mirrors left and right exactly
  (`mirror_report`: 8 pairs, 0 errors). `GLOBAL_POS_Z` gave the legs an 88-degree roll: rotations still work,
  but X no longer means "bend" on every bone, which makes keyed clips and IK pole angles inconsistent.
- **A rest bend** of a few degrees at elbows and knees sets the IK bend direction (`humanoid_chart` puts 8 and 4
  in).
- **Scale 1, rotation 0** on the armature object, applied before binding and exporting.

### Names: Mixamo, Unity Humanoid and other conventions

| Mixamo (`mixamorig:` prefix optional) | Unity HumanBodyBones | Common game-engine name | Required by Humanoid |
|---|---|---|---|
| Hips | Hips (must be the root of the bone hierarchy) | pelvis | Yes |
| Spine | Spine | spine_01 | Yes |
| Spine1 | Chest | spine_02 | Optional |
| Spine2 | UpperChest | spine_03 | Optional |
| Neck | Neck | neck | Optional |
| Head | Head | head | Yes |
| LeftShoulder | LeftShoulder | clavicle_l | Optional |
| LeftArm | LeftUpperArm | upperarm_l | Yes |
| LeftForeArm | LeftLowerArm | lowerarm_l | Yes |
| LeftHand | LeftHand | hand_l | Yes |
| LeftUpLeg | LeftUpperLeg | thigh_l | Yes |
| LeftLeg | LeftLowerLeg | calf_l | Yes |
| LeftFoot | LeftFoot | foot_l | Yes |
| LeftToeBase | LeftToes | ball_l | Optional |
| LeftHandThumb1-3, Index1-3, ... | Left Thumb/Index/... Proximal, Intermediate, Distal | thumb_01_l ... | Optional (0-3 per finger) |

Right mirrors left. Unity needs at least these 15 bones (Hips, Spine, Head and per side upper arm, lower arm,
hand, upper leg, lower leg, foot); its auto-mapping recognises the Mixamo names with or without the prefix.
`humanoid_report` checks the map, the hierarchy, the arm angle and the scale. Humanoid has **no twist-bone
slots** (it spreads twist itself, 50 % by default): twist bones in a Humanoid rig are not driven by Humanoid
clips. Mixamo's full rig is about 65 bones with fingers and end bones and has no twist bones.

**Pose for Unity.** Humanoid's reference is a T-pose: an A-pose rig imports with "Character not in T-Pose", and
**Pose > Enforce T-Pose** in the avatar configuration fixes it without touching the file. Translation is
animated on the Hips only by default (Translate DoF off).

**Root bone.** Unity Humanoid wants Hips as the root. A Generic rig or a glTF character that uses root motion
wants a dedicated root bone at the floor under the hips that represents no body part: in-place clips leave it
still, root-motion clips move it (Unreal's convention, which Unity's Generic Root node setting also follows).

---

## 3. Rigify headless, or a plain deform rig

| | Plain deform rig (`build_armature`) | Rigify control rig + `game_skeleton` |
|---|---|---|
| Bones | Exactly the chart (22 for the test biped) | 222 generated, 35 deform for the basic human |
| Authoring | Keys on deform bones; constraints added by script | FK/IK switches, foot roll, pole controls: the animator's rig |
| Export | Directly | Bake to the game skeleton, export that alone |
| Unity Humanoid | Names map directly | Rename (`DEF-upper_arm.L` style) or map the avatar by hand |
| Use | Procedural, keyed and retargeted clips; mechanical props | Hand animation in the GUI, then headless bake and export |

**Rigify runs headless** (Blender 5.3.0, 0.07 s for the basic human) with one trap: `pose.rigify_generate`
asserts that the metarig is the context's active object. Select it and make it active in the view layer, and
call the operator **without** `temp_override`; an override fails the assertion.

**The game-skeleton problem.** Rigify parents 11 of its 35 deform bones under ORG / MCH helper bones, so a
deform-only export is not one connected chain and Unity's auto-mapping struggles. `game_skeleton` copies the
deform bones at their rest matrices into a new armature, parents each to its nearest deform ancestor (one
root, `spine`), drives them from the control rig with Copy Transforms and moves the skinned meshes over;
`bake_to_keys` then turns each clip into plain keys.

### Recipe: Rigify headless, a clean game skeleton, a baked clip

```python
"""Rigify headless, then a game skeleton. Rigify generates a full control rig from its human metarig; the
deform (DEF-) bones hang under ORG / MCH helpers, which engines should not get. game_skeleton copies the
deform bones into a clean single-root hierarchy driven by the control rig; one clip animated on the controls
is baked onto it. Saves rigify.blend and exports game_skeleton.glb."""
import json
import os
import sys
import time

import addon_utils
import bpy

import construction_kit as kit
import rigging_tools as rig

out_folder = sys.argv[sys.argv.index("--") + 1]
WAVE_DEGREES = 60.0


def strip_deform_prefix(name):
    """DEF-upper_arm.L -> upper_arm.L (the engine-side name)."""
    return name[len(rig.DEFORM_PREFIX):] if name.startswith(rig.DEFORM_PREFIX) else name


kit.clear_default_scene()
bpy.context.scene.render.fps = 30
addon_utils.enable("rigify", default_set=True, persistent=False)
bpy.ops.object.armature_basic_human_metarig_add()
metarig = bpy.context.view_layer.objects.active
# rigify_generate asserts that the metarig is the context's active object: select it in the view layer and
# call it WITHOUT temp_override (an override fails that assertion in Blender 5.3).
bpy.context.view_layer.update()
for obj in bpy.context.view_layer.objects:
    obj.select_set(obj == metarig)
bpy.context.view_layer.objects.active = metarig
started = time.time()
outcome = bpy.ops.pose.rigify_generate()
seconds = time.time() - started
if "FINISHED" not in outcome:
    raise RuntimeError(f"rigify_generate returned {outcome}")
control = metarig.data.rigify_target_rig
bones = control.data.bones
report = {"rigify": {"seconds": round(seconds, 2), "bones": len(bones), "deform": sum(bone.use_deform for bone in bones),
                     "deform_under_helpers": sum(1 for bone in bones
                                                 if bone.use_deform and bone.parent and not bone.parent.use_deform)}}

game = rig.game_skeleton(control, "GameRig", rename=strip_deform_prefix)
report["game"] = {"bones": len(game.data.bones), "roots": [bone.name for bone in game.data.bones if not bone.parent]}

wave = rig.new_action(control, "WaveControls")
for frame, angle in ((1, 0.0), (10, WAVE_DEGREES), (20, 0.0)):
    rig.key_pose(control, wave, frame, {"upper_arm_fk.L": (0.0, 0.0, angle)})
bpy.context.scene.frame_set(10)
wanted = (control.matrix_world @ control.pose.bones["DEF-forearm.L"].head).copy()
baked = rig.bake_to_keys(game, "Wave", 1, 20)
rig.play(game, baked, 10)
report["game"]["bake_error_m"] = ((game.matrix_world @ game.pose.bones["forearm.L"].head) - wanted).length
rig.stash_action(game, baked)
rig.clear_active_action(game)
rig.reset_pose(game)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "rigify.blend"))
glb_path = os.path.join(out_folder, "game_skeleton.glb")
rig.export_rig(glb_path, [game])
report["glb"] = rig.gltf_animation_summary(glb_path)
print(json.dumps(report))
```

Measured: 222 bones, 35 deform, 11 of them under helpers; game skeleton 35 bones, one root; baked forearm
position error 1.3e-7 m; the GLB holds exactly one animation, `Wave`.

---

## 4. Automatic weights: failure modes and fixes

Bone heat (`parent_set` with ARMATURE_AUTO) is the right start for organic meshes, and fails in known ways:

| Situation | Plain bone heat (measured) | Cause | `bind_auto` fix (measured) |
|---|---|---|---|
| Character modelled at the wrong scale (1.75 cm) | **All 1,870 vertices unweighted**, no error | The heat solve depends on absolute size; it works from about 0.175 m up | Binds at 1.8 m and scales back: 0 unweighted |
| Floating parts (an eye, a loose card, a box) | 24 vertices unweighted | Heat does not cross between disconnected islands no bone sits in | Proxy: voxel-remesh a copy into one shell, heat-weight it, transfer the weights; leftovers filled from the nearest weighted vertex: 0 unweighted |
| Open holes | Fine (0 unweighted) | | |
| Any mesh | 5 influences on some vertices; sums 0.92-1.0 (median 0.988), 88 % of vertices not normalised | Heat keeps every bone it reaches | Clean -> limit 4 -> normalize (guide §4.4): max 4, all normalised |
| Intersecting or zero-area faces | "Bone Heat Weighting: failed to find solution" | Bad geometry | The proxy route, or clean the mesh |

Hard-surface parts (a helmet, a weapon, armour plates) want **rigid** weights: `rigid_bind(mesh, armature,
bone)` puts every vertex at 1.0 on one bone. Mixed meshes: bind organically, then overwrite the rigid parts'
groups by direct edits (guide §4.3).

### Recipe: where bone heat fails, and bind_auto on the same inputs

```python
"""Automatic weights: where bone heat fails and what fixes it. The same character is bound raw (bone heat,
ARMATURE_AUTO) and with bind_auto in three broken situations: built at 1/100 scale, with floating parts
that no bone's heat reaches (an eye, a loose card, a detached box), and with open holes. Prints the
unweighted vertex counts and influence limits for each. Saves weights.blend."""
import json
import os
import sys

import bmesh
import bpy
from mathutils import Matrix

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo
import rigging_tools as rig

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75
TINY_HEIGHT = 0.0175               # a character modelled in the wrong units (1.75 cm)


def character(name, height):
    """Mesh and matching armature at a height."""
    chart = blockout.humanoid_chart(height=height)
    body = blockout.skin_blockout(name, chart)
    retopo.voxel_remesh(body, voxel_size=height / 175.0)
    retopo.quadriflow(body, target_triangles=5000, symmetry_axes=("X",))
    chart = blockout.scale_chart(chart, blockout.fit_height(body, height))
    return body, rig.build_armature(name + "_Rig", chart)


def add_floating_parts(body):
    """An eye sphere off the face, a loose card behind the head and a box behind the hips: separate islands."""
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(body.data)
    bmesh.ops.create_uvsphere(edit_mesh, u_segments=12, v_segments=8, radius=0.025,
                              matrix=Matrix.Translation((0.035, -0.08, 1.62)))
    bmesh.ops.create_grid(edit_mesh, x_segments=3, y_segments=3, size=0.06, matrix=Matrix.Translation((0.0, 0.25, 1.3)))
    bmesh.ops.create_cube(edit_mesh, size=0.05, matrix=Matrix.Translation((0.0, 0.6, 0.9)))
    edit_mesh.to_mesh(body.data)
    edit_mesh.free()


def open_holes(body):
    """Deletes the faces of the back of the head: an open mesh, as scans and kitbashed parts often are."""
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(body.data)
    back_of_head = [face for face in edit_mesh.faces
                    if face.calc_center_median().z > 1.6 and face.calc_center_median().y > 0.0]
    bmesh.ops.delete(edit_mesh, geom=back_of_head, context="FACES")
    edit_mesh.to_mesh(body.data)
    edit_mesh.free()


def bind_both_ways(name, height, damage=None):
    """Plain bone heat, then bind_auto, on fresh copies of the same damaged character."""
    raw_body, raw_armature = character(f"{name}_heat", height)
    auto_body, auto_armature = character(f"{name}_auto", height)
    if damage:
        damage(raw_body)
        damage(auto_body)
    rig.heat_weights(raw_body, raw_armature)
    raw = rig.weight_report(raw_body, raw_armature)
    bound = rig.bind_auto(auto_body, auto_armature)
    return {"heat": {"vertices": raw["vertices"], "unweighted": raw["unweighted"],
                     "max_influences": raw["max_influences"], "not_normalised": raw["not_normalised"]},
            "bind_auto": {key: bound[key] for key in ("method", "unweighted", "max_influences", "not_normalised",
                                                      "filled_from_nearest", "scaled_for_heat")}}


kit.clear_default_scene()
report = {"tiny_scale": bind_both_ways("Tiny", TINY_HEIGHT),
          "floating_parts": bind_both_ways("Floating", HEIGHT, add_floating_parts),
          "open_holes": bind_both_ways("Holes", HEIGHT, open_holes)}
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "weights.blend"))
print(json.dumps(report))
```

---

## 5. Clips in bpy (Blender 5.x)

**Actions are slotted in Blender 5.x.** `Action.fcurves` is gone: an action holds layers, strips and slots, and
the F-curves live in a channelbag per slot (`bpy_extras.anim_utils.action_get_channelbag_for_slot`, wrapped by
`fcurves(action, owner)`). The owner picks an action **and** a slot (`animation_data.action_slot`).

**The slot trap (measured).** Every object slot "suits" every object. When several objects share one action (a
mechanical rig's Drive clip), giving each object the first suitable slot keys all of them into the first
object's curves: the exported Drive animation had one channel instead of six, with no error anywhere.
`use_action` gives each owner the slot named after it (or the one it used last) and creates one otherwise.

| Task | How | Note |
|---|---|---|
| Key a pose | `key_pose(armature, action, frame, {bone: (x, y, z) degrees}, {bone: location})` | Euler for authoring; the exporters sample quaternions |
| Key an object | `key_object(obj, action, frame, location=..., rotation_degrees=..., scale=...)` | Mechanical rigs |
| Interpolation | `set_interpolation(action, "LINEAR")` (wheels, conveyors), `"BEZIER"` (bodies), `"CONSTANT"` (snaps) | glTF stores STEP, LINEAR or CUBICSPLINE: Bezier and easing are sampled per frame on export |
| Loop | `make_cyclic(action)`: copies the first key to the last frame, adds a Cycles modifier, sets the frame range | It reports `max_seam_jump`; 0 means the loop is seamless. The last frame repeats the first: in an engine, play to the last frame minus one or let the loop wrap |
| One clip per engine animation | `stash_action(owner, action)`: an NLA track named after the clip, muted | glTF writes one animation per track name; FBX one take per action |
| Split a long take | `split_action(take, "Nod", 20, 40, start_at=1)` | Copies the keys in the range, moves them to start at frame 1, sets the manual frame range |
| Trim | `split_action` with the kept range | |
| Bake constraints / drivers | `bake_to_keys(armature, name, start, end)` | Visual keying, constraints removed (section 6) |

**Timing.** glTF stores seconds. BabylonJS's glTF loader converts at 60 frames per second (`targetFps`) and
starts the first animation group looped (`animationStartMode` FIRST); every glTF animation becomes one
`AnimationGroup`, named after the clip. A clip keyed from frame 1 at 30 fps starts at 0.0333 s in the file
(`export_anim_slide_to_zero` False keeps clips aligned to the scene; set it True if every clip must start at 0).
Unity clips get **Loop Time** and **Loop Pose**; for a walk, match rotation and Y in the loop-match indicators,
not XZ.

**Root motion.** Author loops in place unless the game reads motion from the clip. For root motion, move the
root bone (or Hips, for Humanoid) forward through the clip; in Unity choose per clip whether to **Bake Into
Pose** the root's rotation, Y and XZ (Based Upon: Body Orientation, Feet, Center of Mass). glTF has no root
motion concept: the engine code reads the root's translation from the animation group.

### Recipe: the rig test asset, two looping clips, GLB and FBX export, and the round trip

```python
"""Rig test asset and round trip. The 5k biped gets a 22-bone deform skeleton with Mixamo / Unity-Humanoid
names (built from the same chart as the mesh), automatic weights made engine-legal, and two looping clips
(Walk, 32 frames; Idle, 60 frames). It is exported to GLB (BabylonJS) and FBX (Unity), then each file is
re-imported into an empty scene and a hand vertex is compared at two frames of each clip."""
import json
import math
import os
import sys

import bpy
import numpy as np

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo
import rigging_tools as rig

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75
FPS = 30
WALK_FRAMES = 32                   # one full stride (two steps) in about 1.07 s: a typical walking cadence
IDLE_FRAMES = 60
WALK_KEYS = 4                      # keys per cycle: contact, passing, contact, passing
CHECK_FRAMES = {"Walk": (5, 13), "Idle": (16, 31)}
ROUND_TRIP_TOLERANCE = 0.001       # metres


def walk_pose(phase):
    """Bone rotations (degrees) and the hips' bob (metres) at a phase of the stride, 0..1."""
    swing = math.sin(2.0 * math.pi * phase)
    knee = 40.0 * max(0.0, math.sin(2.0 * math.pi * phase + 1.2))
    other_knee = 40.0 * max(0.0, -math.sin(2.0 * math.pi * phase + 1.2))
    rotations = {"LeftUpLeg": (-25.0 * swing, 0.0, 0.0), "RightUpLeg": (25.0 * swing, 0.0, 0.0),
                 "LeftLeg": (knee, 0.0, 0.0), "RightLeg": (other_knee, 0.0, 0.0),
                 "LeftArm": (20.0 * swing, 0.0, 0.0), "RightArm": (-20.0 * swing, 0.0, 0.0),
                 "Spine": (0.0, 4.0 * swing, 0.0)}
    bob = {"Hips": (0.0, 0.02 * abs(math.cos(2.0 * math.pi * phase)), 0.0)}
    return rotations, bob


def build_character():
    """The character test asset: chart, Skin blockout, voxel remesh, QuadriFlow, UVs, one material."""
    chart = blockout.humanoid_chart(height=HEIGHT, arm_angle_degrees=45.0)
    body = blockout.skin_blockout("Body", chart)
    retopo.voxel_remesh(body, voxel_size=HEIGHT / 175.0)
    retopo.quadriflow(body, target_triangles=5000, symmetry_axes=("X",))
    chart = blockout.scale_chart(chart, blockout.fit_height(body, HEIGHT))
    kit.smart_unwrap(body)
    body.data.materials.append(bpy.data.materials.new("Body_Skin"))
    return body, chart


def author_clips(armature):
    """Walk and Idle, cyclic, each stashed on its own NLA track: one glTF animation / FBX take each."""
    walk = rig.new_action(armature, "Walk")
    for key in range(WALK_KEYS + 1):
        frame = 1 + key * WALK_FRAMES / WALK_KEYS
        rotations, locations = walk_pose(key / WALK_KEYS)
        rig.key_pose(armature, walk, frame, rotations, locations)
    walk_loop = rig.make_cyclic(walk)
    idle = rig.new_action(armature, "Idle")
    for frame, breath in ((1, 0.0), (1 + IDLE_FRAMES // 2, 3.0), (1 + IDLE_FRAMES, 0.0)):
        rig.key_pose(armature, idle, frame, {"Spine1": (breath, 0.0, 0.0), "Neck": (-breath, 0.0, 0.0),
                                             "LeftArm": (0.0, 0.0, breath), "RightArm": (0.0, 0.0, -breath)})
    idle_loop = rig.make_cyclic(idle)
    for clip in (walk, idle):
        rig.stash_action(armature, clip)
    rig.clear_active_action(armature)
    return {"Walk": walk_loop, "Idle": idle_loop}


def sample_clips(armature, mesh, vertex):
    """World position of one vertex at the check frames of each clip, as the exporters play them."""
    samples = {}
    for clip, frames in CHECK_FRAMES.items():
        for frame in frames:
            rig.play(armature, rig.find_clip(clip), frame)
            samples[f"{clip}@{frame}"] = rig.evaluated_positions(mesh)[vertex].tolist()
    rig.clear_active_action(armature)
    rig.reset_pose(armature)
    return samples


def round_trip(path, rest_point, samples):
    """Re-imports an exported file and measures bones, clips and the sampled vertex against the source."""
    armature, mesh = rig.import_rig(path, FPS)
    vertex = rig.nearest_vertex(mesh, armature, rest_point)
    errors = {}
    for key, expected in samples.items():
        clip, frame = key.split("@")
        rig.play(armature, rig.find_clip(clip), int(frame))
        errors[key] = float(np.linalg.norm(rig.evaluated_positions(mesh)[vertex] - expected))
    clips = sorted({name for name in CHECK_FRAMES if rig.find_clip(name) is not None})
    return {"bones": len(armature.data.bones), "clips": clips, "worst_error_m": max(errors.values()),
            "pass": max(errors.values()) <= ROUND_TRIP_TOLERANCE}


kit.clear_default_scene()
bpy.context.scene.render.fps = FPS
body, chart = build_character()
armature = rig.build_armature("Rig", chart)
report = {"humanoid": rig.humanoid_report(armature), "mirror": rig.mirror_report(armature),
          "bind": rig.bind_auto(body, armature)}
# Pick the probe vertex in the rest pose, before any clip has posed the bones: the left fingertip, the
# longest lever in the skeleton, so any bone or weight error shows there first.
rest_positions = rig.evaluated_positions(body)
hand_vertex = int(np.argmax(rest_positions[:, 0]))
rest_point = rest_positions[hand_vertex].tolist()
report["loops"] = author_clips(armature)
samples = sample_clips(armature, body, hand_vertex)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "character_rig.blend"))
glb_path = os.path.join(out_folder, "character.glb")
fbx_path = os.path.join(out_folder, "character.fbx")
rig.export_rig(glb_path, [armature, body])
rig.export_rig(fbx_path, [armature, body])
report["gltf"] = rig.gltf_animation_summary(glb_path)
report["source_bones"] = len(armature.data.bones)
report["round_trip_glb"] = round_trip(glb_path, rest_point, samples)
report["round_trip_fbx"] = round_trip(fbx_path, rest_point, samples)
print(json.dumps(report))
```

Measured: 22 bones, Humanoid map passes (arm angle 44.5 degrees), 0 unweighted, 4 influences, normalised;
Walk and Idle loop with a seam jump of 0. The GLB holds two animations (66 channels each: rotation, scale and
translation for every bone, because force sampling and reset-pose write them all) and one 22-joint skin.
Re-imported, both files give 22 bones, both clips, and the fingertip within 4e-7 m at all four frames.

---

## 6. IK and constraints baked to keys

Engines play keys, not Blender constraints. Author with constraints, then bake:

- **IK chain**: an IK constraint on the shin (chain length 2) with a foot target and a knee pole in front of the
  knee. **Fit the pole angle, do not guess it**: it depends on the bone rolls. `fit_pole_angle` searches for
  the angle that leaves the rest pose unchanged (90 degrees for this rig; the rest knee then moved 0.01 mm).
- **Bake**: `bake_to_keys` runs `nla.bake` with visual keying (constraint results become keys) and removes the
  constraints. Without visual keying the constraint's effect is not keyed. Keep an authoring copy with the
  constraints if the clip will be edited again.
- **Check**: play the baked clip and compare a bone's world position with the constrained version.

Other constraints bake the same way: Damped Track and Locked Track for eyes and turrets, Copy Rotation for
gears, Child Of for picking up props, drivers for anything procedural. BabylonJS has a 2-bone IK
(`BoneIKController`) and a look-at controller (`BoneLookController`) for runtime IK; anything else must be
keys.

---

## 7. Retargeting

`retarget_action(source, target, bone_map, frames, name, root_source, root_target)` copies a clip between
skeletons with different names, proportions and bone rolls: for every mapped bone and frame it takes the
source bone's world rotation change from its rest, applies the same change to the target bone's rest, and keys
it; the root's translation is scaled by the ratio of hip heights.

- **Rolls do not matter**: the change is measured in world space (the test retargets onto a rig with
  `GLOBAL_POS_Z` rolls and other names: 0.0 degrees bone-direction error with matching rest poses).
- **Rest poses do**: the target keeps its rest-pose difference. A 45-degree A-pose clip on a 30-degree A-pose rig
  stays 15 degrees off (measured exactly 15.0). Pose the target's rest to match the source first, or retarget
  in Unity's Humanoid, which maps through muscle space.
- **Lossless Humanoid retargeting** (Unity) needs the same local bone positions, no animation on in-between
  bones, and translation on the Hips only.
- **Proportions**: foot sliding comes from different leg lengths; scale the root translation (done) and add a
  foot IK pass baked to keys (section 6) when contact matters.

### Recipe: IK baked to keys, a clip split from a take, and retargeting

```python
"""Constraints baked to keys, a clip split out of a long take, and retargeting. A two-bone IK leg (pole angle
fitted, not guessed) follows an animated foot target and is baked to plain rotation keys; a long take is
split into two clips; a clip is retargeted onto a smaller rig with other bone names and rolls, once with a
matching rest pose and once with a different one. Saves constraints.blend."""
import json
import os
import sys

import bpy
from mathutils import Vector

import character_blockout as blockout
import construction_kit as kit
import rigging_tools as rig

out_folder = sys.argv[sys.argv.index("--") + 1]
FOOT_LIFT = 0.25                   # metres
STEP_FORWARD = 0.1
POLE_DISTANCE = 0.5                # the knee pole sits this far in front of the knee
GAME_RIG_NAMES = {"Hips": "pelvis", "Spine": "spine_01", "Spine1": "spine_02", "Spine2": "spine_03",
                  "Neck": "neck", "Head": "head"}
for side, suffix in (("Left", "l"), ("Right", "r")):
    for source, target in (("Shoulder", "clavicle"), ("Arm", "upperarm"), ("ForeArm", "lowerarm"),
                           ("Hand", "hand"), ("UpLeg", "thigh"), ("Leg", "calf"), ("Foot", "foot"),
                           ("ToeBase", "ball")):
        GAME_RIG_NAMES[side + source] = f"{target}_{suffix}"


def world_head(armature, bone):
    """World position of a pose bone's head."""
    return armature.matrix_world @ armature.pose.bones[bone].head


def ik_leg(armature):
    """A two-bone IK on the left shin, with a foot target and a knee pole, pole angle fitted."""
    rest_foot = armature.data.bones["LeftFoot"].head_local.copy()
    target = rig.pivot_empty("FootTarget", rest_foot)
    pole = rig.pivot_empty("KneePole", armature.data.bones["LeftLeg"].head_local + Vector((0, -POLE_DISTANCE, 0)))
    constraint = armature.pose.bones["LeftLeg"].constraints.new("IK")
    constraint.target, constraint.pole_target, constraint.chain_count = target, pole, 2
    pole_angle = rig.fit_pole_angle(armature, "LeftLeg")
    knee_drift = (world_head(armature, "LeftLeg") - armature.data.bones["LeftLeg"].head_local).length
    return target, rest_foot, {"pole_angle_degrees": pole_angle, "rest_knee_drift_m": knee_drift}


def renamed_chart(height, heads, arm_angle):
    """A humanoid chart with game-engine (UE-style) bone names instead of Mixamo names."""
    chart = blockout.humanoid_chart(height=height, heads=heads, arm_angle_degrees=arm_angle)
    for bone in chart:
        bone.name = GAME_RIG_NAMES[bone.name]
        bone.parent = GAME_RIG_NAMES.get(bone.parent) if bone.parent else None
    return chart


kit.clear_default_scene()
scene = bpy.context.scene
armature = rig.build_armature("Rig", blockout.humanoid_chart(height=1.75, arm_angle_degrees=45.0))
report = {}

# 1. IK to keys.
target, rest_foot, report["ik"] = ik_leg(armature)
lift = bpy.data.actions.new("FootLiftTarget")
for frame, height in ((1, 0.0), (11, FOOT_LIFT), (21, 0.0)):
    forward = Vector((0.0, -STEP_FORWARD if height else 0.0, height))
    rig.key_object(target, lift, frame, location=tuple(rest_foot + forward))
wanted = {}
for frame in (6, 11):
    scene.frame_set(frame)
    wanted[frame] = target.matrix_world.translation.copy()
baked = rig.bake_to_keys(armature, "FootLift", 1, 21)
rig.clear_active_action(target)
report["ik"]["constraints_left"] = len(armature.pose.bones["LeftLeg"].constraints)
report["ik"]["foot_error_m"] = {}
for frame, position in wanted.items():
    rig.play(armature, baked, frame)
    report["ik"]["foot_error_m"][frame] = (world_head(armature, "LeftFoot") - position).length

# 2. Split a long take into clips.
take = rig.new_action(armature, "Take")
for frame, wave, nod in ((1, 0, 0), (10, 70, 0), (20, 0, 0), (30, 0, 25), (40, 0, 0)):
    rig.key_pose(armature, take, frame, {"RightArm": (0, 0, -wave), "Head": (nod, 0, 0)})
wave_clip = rig.split_action(take, "Wave", 1, 20, start_at=1)
nod_clip = rig.split_action(take, "Nod", 20, 40, start_at=1)
rig.play(armature, take, 30)
nod_in_take = armature.pose.bones["Head"].rotation_euler.x
rig.play(armature, nod_clip, 11)
report["split"] = {"wave_range": list(wave_clip.frame_range), "nod_range": list(nod_clip.frame_range),
                   "nod_value_error": abs(armature.pose.bones["Head"].rotation_euler.x - nod_in_take)}

# 3. Retarget the take onto a smaller, differently named and rolled rig: matching rest, then a 30-degree A-pose.
report["retarget"] = {}
for label, arm_angle in (("same_rest", 45.0), ("other_rest", 30.0)):
    small = rig.build_armature(f"Small_{label}", renamed_chart(1.1, 4.0, arm_angle), roll_type="GLOBAL_POS_Z")
    small.location.x = 1.5
    rig.play(armature, take, 1)
    retargeted = rig.retarget_action(armature, small, GAME_RIG_NAMES, list(range(1, 41)), f"Take_{label}",
                                     "Hips", "pelvis")
    worst = 0.0
    for frame in (10, 30):
        rig.play(armature, take, frame)
        rig.play(small, retargeted, frame)
        worst = max(worst, rig.bone_direction_error(armature, small, GAME_RIG_NAMES))
    report["retarget"][label] = {"worst_direction_error_degrees": round(worst, 3)}
rig.clear_active_action(armature)
rig.reset_pose(armature)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "constraints.blend"))
print(json.dumps(report))
```

Measured: pole angle 90 degrees, rest knee drift 1e-5 m; baked foot within 18-47 µm of the IK target, no
constraints left; the split clip reads the take's values exactly; retarget error 0.0 degrees with matching rest
poses, 15.0 degrees with a 30-degree A-pose target.

---

## 8. Shape keys (morph targets, blendshapes)

- Every key stores a full copy of the positions (and normals) in the file: 50 face keys on a 10k-vertex head is
  50 extra position and normal arrays. Keep keys on the head mesh, not the whole body.
- Build keys from offsets (`add_shape_key(mesh, name, offsets)`): a region, a falloff and a direction (the
  vertex normal for puffs and breathing, a bone's axis for jaw corrections).
- Animate with `key_shape(mesh, action, frame, {name: value})` on an action owned by the shape-key block
  (`mesh.data.shape_keys`), stashed like any clip. glTF writes it as a `weights` channel; FBX as a blendshape
  channel.
- **BabylonJS**: WebGL2 stores targets in textures (memory is the limit); the WebGL1 attribute fallback allows
  8 active targets. Every target must have the mesh's vertex count. CPU skinning cannot be combined with morph
  targets.
- **Corrective shapes** (an elbow that keeps its volume) are keys driven by a bone angle; drivers do not export,
  so bake the key's value per clip (`key_shape` per frame) or drive it in engine code.

### Recipe: shape keys on a skinned character, exported to GLB and FBX

```python
"""Shape keys (morph targets / blendshapes) on a skinned mesh. Two keys built from offsets along the vertex
normals inside a region - a cheek puff on the head and a breath on the chest - and a Breathe clip that
animates them. Exported to GLB (morph targets, a "weights" animation channel) and FBX (blendshapes), and
both files re-imported to check the keys survived. Saves shapes.blend."""
import json
import os
import sys

import bpy
import numpy as np

import character_blockout as blockout
import construction_kit as kit
import retopology_tools as retopo
import rigging_tools as rig

out_folder = sys.argv[sys.argv.index("--") + 1]
HEIGHT = 1.75
PUFF = 0.012                       # metres along the normal at the centre of the region
BREATH = 0.015
FALLOFF_POWER = 2.0                # smooth falloff: (1 - distance / radius) ** power


def region_offsets(mesh, centre, radius, depth):
    """Per-vertex offsets along the vertex normal, fading out smoothly to zero at `radius` from `centre`."""
    positions = np.array([vertex.co[:] for vertex in mesh.data.vertices])
    normals = np.array([vertex.normal[:] for vertex in mesh.data.vertices])
    distance = np.linalg.norm(positions - np.asarray(centre), axis=1)
    weight = np.clip(1.0 - distance / radius, 0.0, 1.0) ** FALLOFF_POWER
    return normals * (weight * depth)[:, None]


kit.clear_default_scene()
bpy.context.scene.render.fps = 30
chart = blockout.humanoid_chart(height=HEIGHT)
body = blockout.skin_blockout("Body", chart)
retopo.voxel_remesh(body, voxel_size=HEIGHT / 175.0)
retopo.quadriflow(body, target_triangles=5000, symmetry_axes=("X",))
chart = blockout.scale_chart(chart, blockout.fit_height(body, HEIGHT))
kit.smart_unwrap(body)
body.data.materials.append(bpy.data.materials.new("Body_Skin"))
bones = {bone.name: bone for bone in chart}
armature = rig.build_armature("Rig", chart)
rig.bind_auto(body, armature)

head = bones["Head"]
cheek = (0.06, head.head[1] - 0.08, head.head[2] + 0.06)
chest = (0.0, bones["Spine1"].head[1] - 0.12, bones["Spine1"].tail[2])
rig.add_shape_key(body, "CheekPuff", region_offsets(body, cheek, 0.07, PUFF))
rig.add_shape_key(body, "ChestBreath", region_offsets(body, chest, 0.2, BREATH))
keys = body.data.shape_keys
breathe = rig.new_action(keys, "Breathe")
for frame, puff, breath in ((1, 0.0, 0.0), (20, 1.0, 1.0), (40, 0.0, 0.0)):
    rig.key_shape(body, breathe, frame, {"CheekPuff": puff, "ChestBreath": breath})
rig.stash_action(keys, breathe)
rig.clear_active_action(keys)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "shapes.blend"))

glb_path = os.path.join(out_folder, "shapes.glb")
fbx_path = os.path.join(out_folder, "shapes.fbx")
rig.export_rig(glb_path, [armature, body])
rig.export_rig(fbx_path, [armature, body])
report = {"gltf": rig.gltf_animation_summary(glb_path)}
for label, path in (("glb_keys", glb_path), ("fbx_keys", fbx_path)):
    imported_armature, imported_mesh = rig.import_rig(path)
    report[label] = [block.name for block in imported_mesh.data.shape_keys.key_blocks]
print(json.dumps(report))
```

Measured: the GLB carries both morph targets (`CheekPuff`, `ChestBreath`), a `Breathe` animation with one
`weights` channel, and the 22-joint skin; both files re-import with the three key blocks.

---

## 9. Mechanical rigs: wheels, steering, hinges, turrets

No bones: an object hierarchy where every moving part rotates about its own origin. Pivots and part setup are
in `vehicles.md` §6; what matters for animation:

| Part | Hierarchy | Animate | Rule |
|---|---|---|---|
| Wheel | Body > (steering pivot) > wheel, origin on the axle | Rotation X: `wheel_degrees_per_frame(speed, radius, fps)` per frame, LINEAR | Spin must match ground speed: speed / radius radians per second |
| Steering | Body > pivot empty at the hub > wheel | Rotation Z of the pivot | The wheel's spin and the steer are on different objects, so they never fight |
| Hinged door, hatch, lid | Body > door, origin on the hinge line (`set_origin`) | One rotation axis | Rotate the origin, not the geometry |
| Turret | Body > yaw empty > pitch empty > barrel | Yaw Z, pitch X | One axis per object: no gimbal surprises, engine code can drive each |
| Piston, suspension | Parent > slider | One translation axis | Keep travel in the object's local axis |

- **`parent_to` and `set_origin` update the view layer first.** In a script, `matrix_world` is stale after
  setting `.location`; parenting with the stale (identity) matrix silently moves the child to the origin. The
  first version of the recipe below exported every wheel at the origin with no error.
- **One action, a slot per object** for a clip that moves several objects (Drive moves four wheels and two
  pivots): glTF writes one animation with six channels. See the slot trap in section 5.
- **Reset to rest before export.** Objects keep the last keyed transform when an action is unassigned: a door
  left open by the last sample exports open as its rest.
- **Engines**: BabylonJS plays each animation group on its nodes only, and nodes it does not animate keep their
  current state. Unity imports each FBX take as a clip on the hierarchy.

### Recipe: a wheeled, hinged mechanical rig through GLB and FBX

```python
"""Mechanical rig: no bones, an object hierarchy. A body with four wheels (front ones under steering pivots)
and a door hinged on its front edge. Clips: Drive (wheel spin matched to ground speed, a steering sweep)
and DoorOpen. Exported to GLB (one animation per clip) and to FBX (one file per clip, one scene take each),
re-imported, and the world positions of points on the moving parts compared. Saves vehicle_rig.blend."""
import json
import os
import sys

import bpy
from mathutils import Vector

import construction_kit as kit
import rigging_tools as rig

out_folder = sys.argv[sys.argv.index("--") + 1]
FPS = 30
SPEED = 5.0                        # metres per second
WHEEL_RADIUS = 0.3
STEER_DEGREES = 25.0
DOOR_OPEN_DEGREES = 70.0
CLIP_FRAMES = {"Drive": (0, 30), "DoorOpen": (0, 20)}
CHECK_FRAMES = {"Drive": (7, 15), "DoorOpen": (10, 20)}
PROBE_POINTS = ((0.0, 0.0, 0.3), (0.0, 0.3, 0.0))   # local points off each origin: catch spin, not just travel
WHEEL_PROFILE = [(0.0, -0.08), (0.28, -0.08), (0.3, -0.05), (0.3, 0.05), (0.28, 0.08), (0.0, 0.08)]
WHEELS = {"WheelFL": (0.5, -0.6), "WheelFR": (-0.5, -0.6), "WheelRL": (0.5, 0.6), "WheelRR": (-0.5, 0.6)}
WATCHED = ("WheelFL", "WheelRR", "Door")
TOLERANCE = 0.001


def build_vehicle():
    """Body, wheels with their origins on the axle, steering pivots, a door with its origin on the hinge."""
    body_section = kit.translate_section(kit.rounded_section(0.9, 0.35, 0.08, 0.03), z=0.25)
    body = kit.loft("Body", [(-0.9, body_section), (0.9, body_section)])
    parts = {"Body": body}
    for name, (x, y) in WHEELS.items():
        wheel = kit.profile_spin(name, WHEEL_PROFILE, steps=24, axis="X")
        wheel.location = (x, y, WHEEL_RADIUS)
        parts[name] = wheel
    door_section = kit.translate_section(kit.rounded_section(0.04, 0.3, 0.01, 0.01, segments=2), x=0.47, z=0.28)
    door = kit.loft("Door", [(-0.3, door_section), (0.3, door_section)])
    rig.set_origin(door, (0.47, -0.3, 0.43))                      # the hinge line, at the door's front edge
    parts["Door"] = door
    for corner in ("FL", "FR"):
        knuckle = rig.pivot_empty(f"Steer{corner}", parts[f"Wheel{corner}"].location, parent=body)
        rig.parent_to(parts[f"Wheel{corner}"], knuckle)
        parts[knuckle.name] = knuckle
    for corner in ("RL", "RR"):
        rig.parent_to(parts[f"Wheel{corner}"], body)
    rig.parent_to(door, body)
    return parts


def author_clips(parts):
    """Drive: one action, a slot per moving object. DoorOpen: the door alone. Linear keys (constant spin)."""
    drive = bpy.data.actions.new("Drive")
    drive.use_fake_user = True
    spin_per_frame = rig.wheel_degrees_per_frame(SPEED, WHEEL_RADIUS, FPS)
    last = CLIP_FRAMES["Drive"][1]
    for name in WHEELS:
        for frame in CLIP_FRAMES["Drive"]:
            rig.key_object(parts[name], drive, frame, rotation_degrees=(-spin_per_frame * frame, 0.0, 0.0))
    for corner in ("FL", "FR"):
        for frame, angle in ((0, 0.0), (last // 2, STEER_DEGREES), (last, 0.0)):
            rig.key_object(parts[f"Steer{corner}"], drive, frame, rotation_degrees=(0.0, 0.0, angle))
    rig.set_interpolation(drive, "LINEAR")
    door_open = bpy.data.actions.new("DoorOpen")
    door_open.use_fake_user = True
    for frame, angle in zip(CLIP_FRAMES["DoorOpen"], (0.0, DOOR_OPEN_DEGREES)):
        rig.key_object(parts["Door"], door_open, frame, rotation_degrees=(0.0, 0.0, angle))
    return {"Drive": drive, "DoorOpen": door_open}


def owners_of(action):
    """The scene objects an action has a slot for."""
    return [bpy.data.objects[slot.name_display] for slot in action.slots if slot.name_display in bpy.data.objects]


def world_points(names):
    """World positions of the probe points of each watched object."""
    return {name: [list(bpy.data.objects[name].matrix_world @ Vector(point)) for point in PROBE_POINTS]
            for name in names}


def rest_all(parts):
    """Unassigns every clip and returns each object to its rest transform (objects keep their last keyed values)."""
    for obj in parts.values():
        rig.clear_active_action(obj)
    for name in WHEELS:
        parts[name].rotation_euler = (0.0, 0.0, 0.0)
    for name in ("SteerFL", "SteerFR", "Door"):
        parts[name].rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()


def sample(clips, parts):
    """World probe points at the check frames of each clip, as the exporters play them."""
    samples = {}
    for name, action in clips.items():
        for frame in CHECK_FRAMES[name]:
            rest_all(parts)
            for owner in owners_of(action):
                rig.play(owner, action, frame)
            samples[f"{name}@{frame}"] = world_points(WATCHED)
    rest_all(parts)
    return samples


def compare(samples, single_take=None, rest=None):
    """
    Worst distance between the re-imported probe points and the source, per clip key. A GLB holds every
    clip (each is played by name); a single-take FBX holds one, already active, whose time 0 the importer
    puts on frame 1.
    """
    errors = {}
    for key, expected in samples.items():
        clip, frame = key.split("@")
        if single_take is None:
            rig.play_clip(clip, int(frame), rest)
        elif clip == single_take:
            bpy.context.scene.frame_set(int(frame) + 1)
        else:
            continue
        actual = world_points(WATCHED)
        errors[key] = max((Vector(actual[name][index]) - Vector(point)).length
                          for name, points in expected.items() for index, point in enumerate(points))
    return errors


kit.clear_default_scene()
bpy.context.scene.render.fps = FPS
parts = build_vehicle()
clips = author_clips(parts)
samples = sample(clips, parts)
for name, action in clips.items():
    for owner in owners_of(action):
        rig.stash_action(owner, action)
rest_all(parts)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "vehicle_rig.blend"))
objects = list(parts.values())
glb_path = os.path.join(out_folder, "vehicle.glb")
rig.export_rig(glb_path, objects)
report = {"gltf": rig.gltf_animation_summary(glb_path)}

# FBX: one scene take per file. The clip is made active on its owners and the scene range set to the clip;
# with NLA strips and all-actions off, the exporter writes exactly one take of the whole hierarchy.
fbx_paths = {}
for name, action in clips.items():
    for owner in owners_of(action):
        rig.use_action(owner, action)
    bpy.context.scene.frame_start, bpy.context.scene.frame_end = CLIP_FRAMES[name]
    fbx_paths[name] = os.path.join(out_folder, f"vehicle_{name}.fbx")
    rig.export_rig(fbx_paths[name], objects, rig.UNITY_FBX_SCENE_TAKE)
    rest_all(parts)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.render.fps = FPS
bpy.ops.import_scene.gltf(filepath=glb_path)
report["glb_errors_m"] = compare(samples, rest=rig.gltf_rest(glb_path))
report["fbx_errors_m"] = {}
for name, path in fbx_paths.items():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = FPS
    bpy.ops.import_scene.fbx(filepath=path)
    report["fbx_errors_m"].update(compare(samples, single_take=name))
worst = max(list(report["glb_errors_m"].values()) + list(report["fbx_errors_m"].values()))
report["pass"] = worst <= TOLERANCE
print(json.dumps(report))
```

Measured: the GLB holds `Drive` (6 rotation channels) and `DoorOpen` (1); re-imported, probe points on two
wheels and the door are within 1e-7 m in both clips; the FBX scene takes within 2e-7 m (one frame later: FBX
takes start at time 0, which Blender's importer puts on frame 1).

---

## 10. Export

### glTF for BabylonJS (`GLTF_RIG_SETTINGS`)

| Setting | Value | Why |
|---|---|---|
| `export_animation_mode` | `NLA_TRACKS` | One animation per stashed track name, merged across objects. The default ACTIONS mode plus "Export all Armature Actions" gave a single-armature file every armature action in the .blend (a control rig's authoring clip shipped on the game skeleton) |
| `export_apply` | False | The Armature modifier is the skin: applying modifiers would bake a pose |
| `export_def_bones` | True | Deform bones only; control bones stay home |
| `export_leaf_bone` | False | No `_end` bones |
| `export_influence_nb` | 4 | `JOINTS_0` / `WEIGHTS_0`, BabylonJS's default; 8 adds `JOINTS_1` |
| `export_force_sampling`, `export_frame_step` 1 | On | Bezier, easing and constraints become per-frame keys |
| `export_reset_pose_bones` | True | Bones a clip does not key go back to rest between clips |
| `export_anim_slide_to_zero` | False | Clips keep their scene timing |
| `export_morph`, `export_morph_animation` | True | Shape keys and their clips |
| `export_tangents` | Pass True when the mesh has a normal map | BabylonJS otherwise builds a screen-space frame (`sculpting-and-retopology.md` section 6) |

glTF weights must sum to 1 (unorm: exactly; float: within about 2e-7 per weight): run `make_engine_legal` last.

### FBX for Unity (`UNITY_FBX_RIG_SETTINGS`)

Guide §8.2a's preset with `bake_space_transform=False` (rigs), plus: deform bones only, no leaf bones, normals
only, `bake_anim_use_all_actions` True (one take per action), Key All Bones, start and end keyed, no
simplification. Unity reads a take named `Rig|Walk`; Blender re-imports it as `Rig|Rig|Walk`
(`find_clip` compares the part after the last `|`).

For a **mechanical rig**, all-actions mode writes a take per object and action (14 for a 7-object rig with 2
clips) and NLA-strip mode a take per strip (6 identical `Drive` takes). Export one file per clip instead: make
the clip active on its objects, set the scene range to the clip and use `UNITY_FBX_SCENE_TAKE`, which writes
exactly one take.

The skill's `export` tool is for static assets: its FBX preset bakes the space transform even for armatures
(guide §8.2a says False for rigs) and its importer check drops leaf bones. Export rigs with `export_rig`.

**Unity import settings** for a Humanoid: Rig tab Animation Type Humanoid, Avatar Create From This Model,
Skin Weights Standard (4 bones); Animation tab per clip Loop Time / Loop Pose, root transform Bake Into Pose as
needed. Optimize Game Object strips the transform hierarchy (expose bones you attach props to).

---

## 11. The round trip

Re-import every export into an empty scene and compare: bone count, clip names, and an evaluated vertex (the
fingertip: the longest lever) at two frames of each clip. Traps the check itself must avoid (each one gave a
false failure while this file was written):

- **Pick the probe vertex in the rest pose**, before any clip has posed the bones: `clear_active_action` leaves
  every bone at the last evaluated pose (a 2.8 cm false error from a hip bob the idle clip never keys).
- **Reset the pose between clips** (`play` does): bones a clip does not key keep the previous clip's values,
  but the exporters reset them (glTF `export_reset_pose_bones`, FBX Key All Bones).
- **Vertex order and count change** (glTF splits vertices at UV seams): find the vertex by its rest position
  (`nearest_vertex`).
- **Blender's glTF importer evaluates the first animation at the current frame** right after import, overwriting
  object transforms; for object rigs, return every node to its file rest (`gltf_rest`) before playing a clip
  (`play_clip(name, frame, rest)`).
- **FBX takes start at time 0**; the importer puts that on frame 1.

---

## 12. Budgets (web and BabylonJS first)

| Item | Web / mobile | Desktop / console | Notes |
|---|---|---|---|
| Deform bones, character | 20-35 (no fingers); under 30 (Unity, mobile) | 50-75 with fingers; 15-60 (Unity, desktop); 100-200+ AAA hero | One industry guide: 30-50 background / mobile, 60-100 standard, 100-200+ hero |
| Twist bones | 0 (Humanoid ignores them) | 1-2 forearm, 1 upper arm, 1 thigh per side | UE5's Manny: 16 of its 89 |
| Influences per vertex | 4 | 4; 8 maximum in BabylonJS | Unity Standard: 4; Custom 1-32 |
| Clip sample rate | 30 fps keys, sampled per frame on export | 30-60 | BabylonJS plays at 60: 30 fps keys interpolate |
| Clips per character | As needed; each is an AnimationGroup | | File size grows with bones x frames x 3 channels (66 channels for 22 bones) |
| Morph targets | A few per mesh | 50+ for a face | WebGL1: 8 active |
| Mechanical rig | One object per moving axis | | Each moving object is a node and, with its own material, a draw |

---

## 13. Pitfalls

| Pitfall | What happens | Fix |
|---|---|---|
| Shared multi-object action, first suitable slot | All objects keyed into one slot; one channel exported | `use_action` (owner's own slot) |
| Parenting right after setting `.location` | The child jumps to the origin | `parent_to` updates the view layer first |
| Selection-based export right after linking objects | An empty file (a 4 KB FBX), "export finished" | Update the view layer before selecting (`export_rig` does) |
| glTF ACTIONS mode with one armature | Every armature action in the .blend ships | `NLA_TRACKS` (the preset) |
| Bone heat at the wrong scale | Every vertex unweighted, no error | `bind_auto` (scales to 1.8 m) |
| Floating parts | Unweighted vertices | `bind_auto` proxy + fill, or `rigid_bind` |
| Raw heat weights | 5 influences, sums 0.92-1.0 | `make_engine_legal` |
| Rigify generate under `temp_override` | Assertion error | Active object in the view layer, no override |
| Rigify deform bones exported directly | 11 roots, broken chains | `game_skeleton` |
| Rolls by `GLOBAL_POS_Z` | 88-degree leg roll; X no longer "bend" | `GLOBAL_NEG_Y` |
| IK pole angle guessed | The knee twists at rest | `fit_pole_angle` |
| Constraints not baked | Engine plays no motion | `bake_to_keys` (visual keying) |
| Retarget between different rest poses | Constant offset (15 degrees for 45 vs 30) | Match rest poses first |
| FBX all-actions on a mechanical rig | A take per object and action | One file per clip, `UNITY_FBX_SCENE_TAKE` |
| FBX `bake_space_transform=True` on a rig | Root rotations disagree in Unity (guide §8.2a) | False (`UNITY_FBX_RIG_SETTINGS`) |
| Re-importing FBX with `ignore_leaf_bones=True` | Real end bones dropped | Leave it False for checks |
| Probe vertex picked after authoring | False round-trip errors | Pick in the rest pose |
| Objects left at the last keyed transform | Wrong rest in the export | Reset before export |

---

## 14. Verification checklist

```bash
node <skill>/scripts/bt-blender.mjs qa-check --model character_rig.blend --profile web   # weights: none unweighted, <= 4 influences
node <skill>/scripts/bt-blender.mjs assembly-check --model character_rig.blend
node <skill>/scripts/bt-blender.mjs review-render --model character_rig.blend --out review --pixel-height 180
node <skill>/scripts/bt-blender.mjs measure-stations --spec refs/spec.json --model character_rig.blend
node <skill>/scripts/bt-blender.mjs validate-gltf build/character.glb
```

- [ ] `humanoid_report` passes (for Unity Humanoid) and `mirror_report` shows no errors.
- [ ] `weight_report`: 0 unweighted, max 4 influences, 0 not normalised.
- [ ] Every joint posed to its range looks right in a review render.
- [ ] Every clip loops with `max_seam_jump` 0 (or is a one-shot by design) and is stashed on its own track.
- [ ] No constraints or drivers left on what ships; IK baked and checked against its target.
- [ ] `gltf_animation_summary` lists exactly the intended clips, the skin's joint count and the morph targets.
- [ ] The GLB and the FBX re-import with the same bone count and clips, and a probe vertex matches within 1 mm
      at two frames of every clip.
- [ ] Mechanical rigs: origins on pivots, every object reset to rest, probe points match after re-import.

---

## Sources

- Unity Manual: Using humanoid characters; Configuring the Avatar; Rig tab; Animation tab; Muscle definitions;
  HumanDescription; HumanBodyBones; Preparing a character from scratch (5.3); Looping animation clips —
  https://docs.unity.com/en-us/engine/current/manual/assets-and-media/asset-types/models/creating-dccassets/using-humanoid-chars ,
  https://docs.unity.com/en-us/engine/current/manual/assets-and-media/asset-types/models/importing/configuringthe-avatar ,
  https://docs.unity.com/en-us/engine/current/manual/assets-and-media/asset-types/models/importing/fbximporter-rig ,
  https://docs.unity.com/en-us/engine/current/manual/assets-and-media/asset-types/models/importing/class-animation-clip ,
  https://docs.unity.com/en-us/engine/current/manual/animation-section/animation-mecanim/avatar-creationand-setup/muscle-definitions ,
  https://docs.unity.com/en-us/engine/current/script-reference/unityengine/humandescription ,
  https://docs.unity.com/en-us/engine/current/script-reference/unityengine/humanbodybones ,
  https://docs.unity3d.com/530/Documentation/Manual/Preparingacharacterfromscratch.html ,
  https://docs.unity3d.com/2019.4/Documentation/Manual/LoopingAnimationClips.html
- Unity blog, Mecanim humanoids — https://unity.com/blog/engine-platform/mecanim-humanoids
- Mixamo bone names — https://gist.github.com/frnsys/e1eaea896bd01e6388b54e1ebf9782c7 ,
  https://cosindra.ai/guides/mixamo-bone-names
- Khronos, glTF 2.0 specification (skins, animations, weights) — https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html
- Blender glTF importer/exporter documentation and add-on options —
  https://docs.blender.org/manual/en/latest/addons/import_export/scene_gltf2.html ,
  https://github.com/KhronosGroup/glTF-Blender-IO/blob/main/addons/io_scene_gltf2/__init__.py
- Blender FBX exporter options — https://github.com/blender/blender/blob/main/scripts/addons_core/io_scene_fbx/__init__.py
- Blender Manual: Bone roll; Parenting with automatic weights; Armature modifier; IK solver; Actions; F-curve
  modifiers and properties; Rigify basics and rig features —
  https://docs.blender.org/manual/en/latest/animation/armatures/bones/editing/bone_roll.html ,
  https://docs.blender.org/manual/en/latest/animation/armatures/skinning/parenting.html ,
  https://docs.blender.org/manual/en/latest/modeling/modifiers/deform/armature.html ,
  https://docs.blender.org/manual/en/latest/animation/constraints/tracking/ik_solver.html ,
  https://docs.blender.org/manual/en/latest/animation/actions.html ,
  https://docs.blender.org/manual/en/latest/editors/graph_editor/fcurves/modifiers.html ,
  https://docs.blender.org/manual/en/latest/addons/rigify/basics.html ,
  https://docs.blender.org/manual/en/latest/addons/rigify/rig_features.html
- Blender source, Bake Action (`nla.bake`) — https://github.com/blender/blender/blob/main/scripts/startup/bl_operators/anim.py
- Rigify deform-bone parenting — https://devtalk.blender.org/t/rigify-parent-bones-of-some-def-bones/14745 ,
  https://projects.blender.org/blender/blender-addons/pulls/104644
- Bone heat weighting failures — https://www.blendernation.com/2023/05/19/solutions-to-bone-heat-weighting-error/
- BabylonJS: Bones and skeletons; glTF loader; Animation groups; Morph targets —
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/bonesSkeletons ,
  https://github.com/BabylonJS/Babylon.js/blob/master/packages/dev/loaders/src/glTF/2.0/glTFLoader.pure.ts ,
  https://doc.babylonjs.com/features/featuresDeepDive/animation/groupAnimations ,
  https://doc.babylonjs.com/features/featuresDeepDive/mesh/morphTargets
- Epic Games, Root motion — https://dev.epicgames.com/documentation/en-us/unreal-engine/root-motion-in-unreal-engine
- Valve Developer Community, Skeletons and rigging — https://developer.valvesoftware.com/wiki/Skeletons_and_Rigging
- Mocap Online, skeleton hierarchy guide (bone budgets) — https://mocaponline.com/blogs/mocap-news/skeleton-hierarchy-animation-guide
- GDC Vault: T. Wang, Joint-Based Skin Deformation in God of War Ragnarok; B. Hanke, Rigging a Resident Evil —
  https://gdcvault.com/play/1029203/Joint-Based-Skin-Deformation-in ,
  https://gdcvault.com/play/1015533/Rigging-a-Resident-Evil-Inside
- Technique credits: the heat-weights-then-voxel-proxy fallback and the deform-only game skeleton follow
  EL4CTEO/blender-skills (bind_mesh.py, rigify_build.py; MIT; ideas only, no code copied) —
  https://github.com/EL4CTEO/blender-skills
