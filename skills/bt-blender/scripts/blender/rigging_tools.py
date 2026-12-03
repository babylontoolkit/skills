"""
bt-blender rigging tools: deform skeletons, engine-legal skin weights, keyframed clips, retargeting,
shape keys, mechanical (object-hierarchy) rigs, and the export settings and round-trip measurements for
Unity (FBX, Humanoid) and BabylonJS (glTF). Import from a build script run with `bt-blender.mjs run`:

    import character_blockout as blockout, rigging_tools as rig
    chart = blockout.humanoid_chart(1.75)
    armature = rig.build_armature("Rig", chart)                 # Mixamo / Unity-Humanoid names, rolls set
    report = rig.bind_auto(body, armature)                       # heat weights, proxy fallback, 4 influences
    walk = rig.new_action(armature, "Walk")
    rig.key_pose(armature, walk, 1, {"LeftUpLeg": (-25, 0, 0)})
    rig.make_cyclic(walk)
    rig.stash_action(armature, walk)                              # one glTF animation / FBX take per action

Blender 5.x actions are layered and slotted: an action's F-curves live in a channelbag per slot, reached
with bpy_extras.anim_utils (Action.fcurves no longer exists). Everything here is data-level where Blender
allows it; every operator's return value is checked. Lengths are metres, angles degrees unless named
otherwise. Z up, the character faces -Y.

Technique credits (ideas, no code copied): the heat-weights-then-voxel-proxy fallback and the deform-only
game skeleton follow EL4CTEO/blender-skills (bind_mesh.py, rigify_build.py, MIT).
"""
import json
import math
import os
import struct

import bpy
import numpy as np
from bpy_extras import anim_utils
from mathutils import Matrix, Quaternion, Vector

# Unity HumanBodyBones names for the Mixamo-style bone names character_blockout writes. Unity's Humanoid
# auto-mapping recognises these names (with or without the `mixamorig:` prefix Mixamo adds).
UNITY_HUMANOID_MAP = {
    "Hips": "Hips", "Spine": "Spine", "Spine1": "Chest", "Spine2": "UpperChest", "Neck": "Neck", "Head": "Head",
    "LeftShoulder": "LeftShoulder", "LeftArm": "LeftUpperArm", "LeftForeArm": "LeftLowerArm", "LeftHand": "LeftHand",
    "RightShoulder": "RightShoulder", "RightArm": "RightUpperArm", "RightForeArm": "RightLowerArm",
    "RightHand": "RightHand",
    "LeftUpLeg": "LeftUpperLeg", "LeftLeg": "LeftLowerLeg", "LeftFoot": "LeftFoot", "LeftToeBase": "LeftToes",
    "RightUpLeg": "RightUpperLeg", "RightLeg": "RightLowerLeg", "RightFoot": "RightFoot", "RightToeBase": "RightToes",
}

# The 15 bones a Unity Humanoid Avatar cannot be created without.
UNITY_REQUIRED_BONES = {"Hips", "Spine", "Head", "LeftUpperArm", "LeftLowerArm", "LeftHand", "RightUpperArm",
                        "RightLowerArm", "RightHand", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot", "RightUpperLeg",
                        "RightLowerLeg", "RightFoot"}

# Each Humanoid bone's parent in Unity's model, nearest first: the closest mapped ancestor must be one of these.
UNITY_HUMANOID_PARENTS = {
    "Spine": ("Hips",), "Chest": ("Spine",), "UpperChest": ("Chest",), "Neck": ("UpperChest", "Chest", "Spine"),
    "Head": ("Neck", "UpperChest", "Chest"), "LeftShoulder": ("UpperChest", "Chest", "Spine"),
    "RightShoulder": ("UpperChest", "Chest", "Spine"), "LeftUpperArm": ("LeftShoulder", "UpperChest", "Chest"),
    "RightUpperArm": ("RightShoulder", "UpperChest", "Chest"), "LeftLowerArm": ("LeftUpperArm",),
    "RightLowerArm": ("RightUpperArm",), "LeftHand": ("LeftLowerArm",), "RightHand": ("RightLowerArm",),
    "LeftUpperLeg": ("Hips",), "RightUpperLeg": ("Hips",), "LeftLowerLeg": ("LeftUpperLeg",),
    "RightLowerLeg": ("RightUpperLeg",), "LeftFoot": ("LeftLowerLeg",), "RightFoot": ("RightLowerLeg",),
    "LeftToes": ("LeftFoot",), "RightToes": ("RightFoot",),
}

# Prefix Mixamo puts on every bone; add it only when an animation library expects it.
MIXAMO_PREFIX = "mixamorig:"

# Roll convention: every bone's local Z points to the character's front (-Y), so every hinge (elbow, knee)
# folds about its local X axis on both sides, and right-side rolls mirror left-side rolls.
DEFAULT_ROLL_TYPE = "GLOBAL_NEG_Y"

# Skin weights legal for glTF / BabylonJS / Unity's default quality: 4 influences, normalised, none tiny.
MAX_INFLUENCES = 4
MINIMUM_WEIGHT = 0.01

# Heat weighting leaves vertices unweighted on a bad mesh; above this share of the vertices, use the proxy.
PROXY_FALLBACK_SHARE = 0.0

# Voxel size of the weighting proxy, as a share of the mesh height.
PROXY_VOXEL_SHARE = 1.0 / 160.0

# Bone heat solves well at human size; meshes outside this height range are bound at 1.8 m and scaled back.
HEAT_MIN_HEIGHT = 0.5
HEAT_MAX_HEIGHT = 20.0
HEAT_BIND_HEIGHT = 1.8

# Tolerances.
NORMALISED_TOLERANCE = 1e-4
MIRROR_TOLERANCE = 1e-4
INFLUENCE_EPSILON = 1e-4


# --- context helpers ------------------------------------------------------------------------------------------

def _override(obj: bpy.types.Object, extra=()) -> dict:
    """A full context override with `obj` active and selected (plus any extra selected objects)."""
    selected = [obj] + list(extra)
    return {"object": obj, "active_object": obj, "selected_objects": selected, "selected_editable_objects": selected}


def _select(objects: list, active: bpy.types.Object) -> None:
    """
    Selects exactly `objects` and makes `active` the view layer's active object. The view layer is updated
    first: objects linked by a script are missing from view_layer.objects until then (Blender 5.3.0), and a
    selection-only export of them silently writes an empty file.
    """
    bpy.context.view_layer.update()
    for other in bpy.context.view_layer.objects:
        other.select_set(other in objects)
    bpy.context.view_layer.objects.active = active


def _check(outcome: set, what: str) -> None:
    """Raises when an operator did not finish (operators never raise on their own)."""
    if "FINISHED" not in outcome:
        raise RuntimeError(f"{what} returned {outcome}")


# --- armature -------------------------------------------------------------------------------------------------

def build_armature(name: str, chart: list, roll_type: str = DEFAULT_ROLL_TYPE, prefix: str = "") -> bpy.types.Object:
    """
    Builds a deform armature from a joint chart (character_blockout.humanoid_chart or your own list of
    ChartBone): one bone per chart entry, parents and connections as charted, rolls recalculated so all
    hinges fold about local X and the two sides mirror.

    :param name: Armature object and data name.
    :param chart: List of ChartBone, parents before children.
    :param roll_type: armature.calculate_roll type for every bone.
    :param prefix: Added to every bone name (e.g. MIXAMO_PREFIX for a Mixamo-compatible file).
    :returns: The armature object, in Object Mode, at the world origin with identity transform.
    """
    data = bpy.data.armatures.new(name)
    armature = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(armature)
    _select([armature], armature)
    with bpy.context.temp_override(**_override(armature)):
        _check(bpy.ops.object.mode_set(mode="EDIT"), "mode_set EDIT")
        for bone in chart:
            edit_bone = data.edit_bones.new(prefix + bone.name)
            edit_bone.head, edit_bone.tail = bone.head, bone.tail
            edit_bone.use_deform = bone.deform
        for bone in chart:
            if bone.parent:
                edit_bone = data.edit_bones[prefix + bone.name]
                edit_bone.parent = data.edit_bones[prefix + bone.parent]
                edit_bone.use_connect = bone.connected
        for edit_bone in data.edit_bones:
            edit_bone.select = edit_bone.select_head = edit_bone.select_tail = True
        _check(bpy.ops.armature.calculate_roll(type=roll_type), "calculate_roll")
        _check(bpy.ops.object.mode_set(mode="OBJECT"), "mode_set OBJECT")
    return armature


def mirror_report(armature: bpy.types.Object) -> dict:
    """
    Checks the Left / Right bone pairs mirror across X: heads, tails and rolls. Mirrored rolls make a
    pose copied to the other side (and Unity's Humanoid mirror) behave.

    :returns: {"pairs", "position_errors", "roll_errors"} (error lists hold bone names).
    """
    bones = armature.data.bones
    position_errors, roll_errors, pairs = [], [], 0
    for bone in bones:
        if "Left" not in bone.name:
            continue
        other = bones.get(bone.name.replace("Left", "Right"))
        if other is None:
            position_errors.append(bone.name)
            continue
        pairs += 1
        flip = Vector((-1.0, 1.0, 1.0))
        if ((bone.head_local * flip) - other.head_local).length > MIRROR_TOLERANCE or \
                ((bone.tail_local * flip) - other.tail_local).length > MIRROR_TOLERANCE:
            position_errors.append(bone.name)
        # A mirrored bone's X axis flips sign and its Z axis keeps it.
        left_z, right_z = bone.matrix_local.col[2].xyz, other.matrix_local.col[2].xyz
        if ((left_z * flip) - right_z).length > 1e-3:
            roll_errors.append(bone.name)
    return {"pairs": pairs, "position_errors": position_errors, "roll_errors": roll_errors}


def humanoid_report(armature: bpy.types.Object, name_map: dict = None, prefix: str = "") -> dict:
    """
    What Unity needs to build a Humanoid Avatar from this rig: the 15 required bones present, each mapped
    bone's nearest mapped ancestor where Unity expects it, uniform unit object scale, and how far the arms
    are from a T-pose (Unity asks for a T-pose; an A-pose works with Configure > Pose > Enforce T-Pose).

    :param armature: Armature object.
    :param name_map: {bone name: Unity HumanBodyBones name}; default UNITY_HUMANOID_MAP.
    :param prefix: Bone-name prefix to strip before mapping (e.g. "mixamorig:").
    :returns: {"mapped", "missing_required", "hierarchy_errors", "arm_angle_degrees", "scale_ok", "pass"}.
    """
    name_map = name_map or UNITY_HUMANOID_MAP
    bones = armature.data.bones
    mapped = {}
    for bone in bones:
        plain = bone.name[len(prefix):] if prefix and bone.name.startswith(prefix) else bone.name
        if plain in name_map:
            mapped[name_map[plain]] = bone
    missing = sorted(UNITY_REQUIRED_BONES - set(mapped))
    by_bone = {bone.name: unity for unity, bone in mapped.items()}
    hierarchy_errors = []
    for unity, bone in mapped.items():
        expected = UNITY_HUMANOID_PARENTS.get(unity)
        if not expected:
            continue
        ancestor = bone.parent
        while ancestor is not None and ancestor.name not in by_bone:
            ancestor = ancestor.parent
        found = by_bone.get(ancestor.name) if ancestor else None
        if found not in expected:
            hierarchy_errors.append(f"{bone.name} ({unity}) under {found}, expected one of {list(expected)}")
    arm_angle = None
    if "LeftUpperArm" in mapped:
        direction = mapped["LeftUpperArm"].tail_local - mapped["LeftUpperArm"].head_local
        arm_angle = round(math.degrees(math.atan2(-direction.z, math.hypot(direction.x, direction.y))), 2)
    scale_ok = all(abs(value - 1.0) < 1e-6 for value in armature.scale)
    return {"mapped": len(mapped), "missing_required": missing, "hierarchy_errors": hierarchy_errors,
            "arm_angle_degrees": arm_angle, "scale_ok": scale_ok,
            "pass": not missing and not hierarchy_errors and scale_ok}


# --- skin weights ---------------------------------------------------------------------------------------------

def weight_report(mesh: bpy.types.Object, armature: bpy.types.Object) -> dict:
    """
    The skin-weight numbers that decide whether a mesh ships: unweighted vertices, the most influences on
    any vertex, vertices over the 4-influence limit, and vertices whose deform weights do not sum to 1.

    :returns: {"vertices", "unweighted", "max_influences", "over_limit", "not_normalised", "groups"}.
    """
    deform = {bone.name for bone in armature.data.bones if bone.use_deform}
    deform_groups = {group.index for group in mesh.vertex_groups if group.name in deform}
    unweighted = over = not_normalised = most = 0
    for vertex in mesh.data.vertices:
        weights = [entry.weight for entry in vertex.groups if entry.group in deform_groups
                   and entry.weight > INFLUENCE_EPSILON]
        most = max(most, len(weights))
        unweighted += not weights
        over += len(weights) > MAX_INFLUENCES
        not_normalised += bool(weights) and abs(sum(weights) - 1.0) > NORMALISED_TOLERANCE
    return {"vertices": len(mesh.data.vertices), "unweighted": unweighted, "max_influences": most,
            "over_limit": over, "not_normalised": not_normalised, "groups": len(deform_groups)}


def make_engine_legal(mesh: bpy.types.Object, limit: int = MAX_INFLUENCES, minimum: float = MINIMUM_WEIGHT) -> None:
    """
    Cleans, limits and normalises the weights, in that order (normalising first and then limiting leaves
    the sums wrong again). keep_single stops cleaning from leaving a vertex with no weight at all.

    :param mesh: Skinned mesh object.
    :param limit: Influences per vertex (4 for glTF JOINTS_0 / Unity's default quality).
    :param minimum: Weights at or below this are removed.
    """
    with bpy.context.temp_override(**_override(mesh)):
        _check(bpy.ops.object.vertex_group_clean(group_select_mode="ALL", limit=minimum, keep_single=True),
               "vertex_group_clean")
        _check(bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=limit),
               "vertex_group_limit_total")
        _check(bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False),
               "vertex_group_normalize_all")


def _detach(mesh: bpy.types.Object) -> None:
    """Removes old weights, Armature modifiers and the parent, keeping the world transform."""
    world = mesh.matrix_world.copy()
    mesh.vertex_groups.clear()
    for modifier in [modifier for modifier in mesh.modifiers if modifier.type == "ARMATURE"]:
        mesh.modifiers.remove(modifier)
    mesh.parent = None
    mesh.matrix_world = world


def attach(mesh: bpy.types.Object, armature: bpy.types.Object) -> bpy.types.ArmatureModifier:
    """
    Parents a mesh to an armature and adds the Armature modifier, without operators (the result of
    parent_set ARMATURE_NAME, but keeping the existing vertex groups). The mesh keeps its world transform.

    :returns: The Armature modifier.
    """
    world = mesh.matrix_world.copy()
    mesh.parent = armature
    mesh.matrix_parent_inverse = armature.matrix_world.inverted()
    mesh.matrix_world = world
    modifier = next((existing for existing in mesh.modifiers if existing.type == "ARMATURE"), None)
    modifier = modifier or mesh.modifiers.new("Armature", "ARMATURE")
    modifier.object = armature
    modifier.use_vertex_groups = True
    modifier.use_bone_envelopes = False
    return modifier


def _height(objects: list) -> float:
    """World-space height of the objects' mesh vertices."""
    heights = []
    for obj in objects:
        matrix = obj.matrix_world
        heights.extend((matrix @ vertex.co).z for vertex in obj.data.vertices)
    return max(heights) - min(heights) if heights else 0.0


def heat_weights(mesh: bpy.types.Object, armature: bpy.types.Object) -> None:
    """
    Plain bone heat: parent_set ARMATURE_AUTO with no scale fix, no fallback and no cleanup - what a
    one-line script gets. Use bind_auto for real work; this exists to show and test the failure modes.
    The armature must be active and both selected (done here).
    """
    _select([mesh, armature], armature)
    with bpy.context.temp_override(**_override(armature, [mesh])):
        _check(bpy.ops.object.parent_set(type="ARMATURE_AUTO", keep_transform=True), "parent_set ARMATURE_AUTO")


def _proxy_weights(mesh: bpy.types.Object, armature: bpy.types.Object, voxel_size: float) -> None:
    """
    Heat-weights a voxel-remeshed (closed, manifold, single-shell) copy of the mesh, then transfers its
    weights back by nearest interpolated face. Bone heat needs a watertight mesh; the proxy is one even
    when the real mesh is a kitbash of open, intersecting or floating parts.
    """
    proxy = mesh.copy()
    proxy.data = mesh.data.copy()
    proxy.name = mesh.name + "_WeightProxy"
    proxy.modifiers.clear()
    proxy.vertex_groups.clear()
    if proxy.data.shape_keys:
        proxy.shape_key_clear()
    proxy.parent = None
    proxy.matrix_world = mesh.matrix_world
    bpy.context.scene.collection.objects.link(proxy)
    proxy.data.remesh_voxel_size = voxel_size
    proxy.data.use_remesh_fix_poles = True
    _select([proxy], proxy)
    with bpy.context.temp_override(**_override(proxy)):
        _check(bpy.ops.object.voxel_remesh(), "voxel_remesh (weight proxy)")
    heat_weights(proxy, armature)
    _select([proxy, mesh], proxy)
    with bpy.context.temp_override(**_override(proxy, [mesh])):
        _check(bpy.ops.object.data_transfer(data_type="VGROUP_WEIGHTS", vert_mapping="POLYINTERP_NEAREST",
                                            layers_select_src="ALL", layers_select_dst="NAME"),
               "data_transfer VGROUP_WEIGHTS")
    proxy_mesh = proxy.data
    bpy.data.objects.remove(proxy)
    bpy.data.meshes.remove(proxy_mesh)


def bind_auto(mesh: bpy.types.Object, armature: bpy.types.Object, limit: int = MAX_INFLUENCES,
              minimum: float = MINIMUM_WEIGHT, method: str = "auto", proxy_voxel_size: float = None) -> dict:
    """
    Skins a mesh to an armature with automatic (bone heat) weights and makes them engine-legal. Bone heat
    fails quietly on non-manifold, intersecting or floating geometry (vertices are left with no weight);
    method "auto" then re-binds through a voxel proxy, and any vertex still unweighted (a part far from
    every bone) takes the weights of its nearest weighted neighbour. Meshes far from human size are bound
    at 1.8 m and scaled back, because heat weighting depends on scale.

    :param mesh: Mesh object, transforms applied, in the rest pose.
    :param armature: Deform armature in its rest pose.
    :param limit: Influences per vertex after cleanup.
    :param minimum: Smallest weight kept.
    :param method: "auto" (heat, proxy when it leaves vertices unweighted), "heat" or "proxy".
    :param proxy_voxel_size: Proxy voxel size in metres (default height / 160).
    :returns: {"method", "heat_unweighted", "filled_from_nearest", "scaled_for_heat", plus weight_report()}.
    :raises ValueError: for an unknown method.
    """
    if method not in ("auto", "heat", "proxy"):
        raise ValueError("method must be 'auto', 'heat' or 'proxy'")
    _detach(mesh)
    height = _height([mesh])
    factor = HEAT_BIND_HEIGHT / height if height and not HEAT_MIN_HEIGHT <= height <= HEAT_MAX_HEIGHT else 1.0
    saved = (armature.matrix_world.copy(), mesh.matrix_world.copy())
    if factor != 1.0:
        scale = Matrix.Scale(factor, 4)
        armature.matrix_world = scale @ saved[0]
        mesh.matrix_world = scale @ saved[1]
        bpy.context.view_layer.update()
    heat_unweighted = None
    used = method
    if method in ("auto", "heat"):
        heat_weights(mesh, armature)
        heat_unweighted = weight_report(mesh, armature)["unweighted"]
        if method == "auto" and heat_unweighted > PROXY_FALLBACK_SHARE * len(mesh.data.vertices):
            used = "proxy"
    if used == "proxy":
        _detach(mesh)
        _proxy_weights(mesh, armature, proxy_voxel_size or _height([mesh]) * PROXY_VOXEL_SHARE)
        attach(mesh, armature)
    if factor != 1.0:
        armature.matrix_world = saved[0]
        mesh.matrix_world = saved[1]
        bpy.context.view_layer.update()
    filled = fill_unweighted(mesh, armature) if method == "auto" else 0
    make_engine_legal(mesh, limit, minimum)
    return {"method": used, "heat_unweighted": heat_unweighted, "filled_from_nearest": filled,
            "scaled_for_heat": round(factor, 4), **weight_report(mesh, armature)}


def fill_unweighted(mesh: bpy.types.Object, armature: bpy.types.Object) -> int:
    """
    Gives every vertex with no deform weight the weights of the nearest weighted vertex. The last resort
    for parts bone heat cannot reach (a detached accessory, a floating card); prefer rigid_bind for parts
    that should follow exactly one bone.

    :returns: How many vertices were filled.
    """
    from mathutils.kdtree import KDTree

    deform = {bone.name for bone in armature.data.bones if bone.use_deform}
    deform_groups = {group.index for group in mesh.vertex_groups if group.name in deform}
    weighted, empty = [], []
    for vertex in mesh.data.vertices:
        entries = [(entry.group, entry.weight) for entry in vertex.groups
                   if entry.group in deform_groups and entry.weight > INFLUENCE_EPSILON]
        (weighted if entries else empty).append((vertex.index, entries))
    if not empty or not weighted:
        return 0
    tree = KDTree(len(weighted))
    for slot, (index, _) in enumerate(weighted):
        tree.insert(mesh.data.vertices[index].co, slot)
    tree.balance()
    for index, _ in empty:
        _, slot, _ = tree.find(mesh.data.vertices[index].co)
        for group_index, weight in weighted[slot][1]:
            mesh.vertex_groups[group_index].add([index], weight, "REPLACE")
    return len(empty)


def rigid_bind(mesh: bpy.types.Object, armature: bpy.types.Object, bone: str) -> None:
    """
    Weights every vertex of a rigid part (helmet, armour plate, prop in hand) 1.0 to one bone: rigid parts
    must not stretch between bones.
    """
    _detach(mesh)
    group = mesh.vertex_groups.new(name=bone)
    group.add([vertex.index for vertex in mesh.data.vertices], 1.0, "REPLACE")
    attach(mesh, armature)


# --- actions and keys -----------------------------------------------------------------------------------------

def new_action(owner, name: str) -> bpy.types.Action:
    """
    Creates an action and makes it the owner's active action (its slot is created by the first key).
    The action gets a fake user, so it survives being unassigned when the next clip is authored.

    :param owner: An object (armature, mesh, empty) or a shape-key block (mesh.data.shape_keys).
    :param name: Clip name; it becomes the glTF animation / BabylonJS AnimationGroup / FBX take name.
    :returns: The action.
    """
    existing = bpy.data.actions.get(name)
    if existing is not None:
        bpy.data.actions.remove(existing)
    action = bpy.data.actions.new(name)
    action.use_fake_user = True
    owner.animation_data_create()
    owner.animation_data.action = action
    return action


def _slot_for(owner, action: bpy.types.Action):
    """
    The slot of `action` that belongs to `owner`: the one named after it, else the one it used last
    (importers name FBX slots "Slot" and assign them). Every object slot "suits" every object, so with
    several objects sharing one action (a mechanical rig's Drive clip) taking the first suitable or the
    only existing slot would key every object into the first object's curves - one channel exported
    instead of six. Returns None when the action has no slot for the owner yet.
    """
    slots = [slot for slot in action.slots if slot.target_id_type == owner.id_type]
    by_name = next((slot for slot in slots if slot.name_display == owner.name), None)
    if by_name is not None:
        return by_name
    last = owner.animation_data.last_slot_identifier if owner.animation_data else ""
    by_last = next((slot for slot in slots if slot.identifier == last), None)
    return by_last


def use_action(owner, action: bpy.types.Action) -> None:
    """Makes `action` the owner's active action with the owner's own slot (created when there is none)."""
    owner.animation_data_create()
    owner.animation_data.action = action
    slot = _slot_for(owner, action) or action.slots.new(id_type=owner.id_type, name=owner.name)
    owner.animation_data.action_slot = slot


def fcurves(action: bpy.types.Action, owner=None) -> list:
    """
    The F-curves of an action (Blender 5.x: per slot, through the channelbag). With `owner`, only the
    slot assigned to that owner; without, every slot's curves.
    """
    if owner is not None:
        bag = anim_utils.action_get_channelbag_for_slot(action, owner.animation_data.action_slot)
        return list(bag.fcurves) if bag else []
    curves = []
    for slot in action.slots:
        bag = anim_utils.action_get_channelbag_for_slot(action, slot)
        curves.extend(bag.fcurves if bag else [])
    return curves


def key_pose(armature: bpy.types.Object, action: bpy.types.Action, frame: float, rotations: dict = None,
             locations: dict = None, rotation_mode: str = "XYZ") -> None:
    """
    Keys a pose: bone rotations (Euler degrees in the bone's local space, from the rest pose) and
    locations (metres, local). Every bone listed is keyed on every channel of that property, so poses stay
    exact at the keys. Bones not listed keep whatever they had.

    :param armature: Armature object.
    :param action: The clip; it is made active on the armature.
    :param frame: Frame number.
    :param rotations: {bone: (x, y, z) degrees}.
    :param locations: {bone: (x, y, z) metres}.
    :param rotation_mode: Euler order used for authoring; exporters sample it into quaternions.
    """
    use_action(armature, action)
    for bone_name, degrees in (rotations or {}).items():
        pose_bone = armature.pose.bones[bone_name]
        pose_bone.rotation_mode = rotation_mode
        pose_bone.rotation_euler = [math.radians(value) for value in degrees]
        pose_bone.keyframe_insert("rotation_euler", frame=frame, group=bone_name)
    for bone_name, offset in (locations or {}).items():
        pose_bone = armature.pose.bones[bone_name]
        pose_bone.location = offset
        pose_bone.keyframe_insert("location", frame=frame, group=bone_name)


def key_object(obj: bpy.types.Object, action: bpy.types.Action, frame: float, location=None,
               rotation_degrees=None, scale=None) -> None:
    """
    Keys an object's transform (mechanical rigs: wheels, doors, turrets are objects in a hierarchy, each
    pivoting about its own origin). Only the given channels are keyed.
    """
    use_action(obj, action)
    if location is not None:
        obj.location = location
        obj.keyframe_insert("location", frame=frame)
    if rotation_degrees is not None:
        obj.rotation_mode = "XYZ"
        obj.rotation_euler = [math.radians(value) for value in rotation_degrees]
        obj.keyframe_insert("rotation_euler", frame=frame)
    if scale is not None:
        obj.scale = scale
        obj.keyframe_insert("scale", frame=frame)


def set_interpolation(action: bpy.types.Action, interpolation: str = "BEZIER", easing: str = "AUTO") -> int:
    """
    Sets every key's interpolation: BEZIER (organic motion), LINEAR (constant-speed spins, mechanical
    motion), CONSTANT (stepped). Exporters sample the curves, so what plays is what Blender evaluates.

    :returns: The number of keys changed.
    """
    changed = 0
    for curve in fcurves(action):
        for key in curve.keyframe_points:
            key.interpolation = interpolation
            key.easing = easing
            changed += 1
        curve.update()
    return changed


def make_cyclic(action: bpy.types.Action, first_frame: float = None, last_frame: float = None) -> dict:
    """
    Makes a looping clip: the last frame's key is set equal to the first frame's on every curve (so time
    T and time 0 are the same pose and the loop has no pop), the curves get a Cycles modifier and
    cyclic-aware handles, and the action's manual frame range is set to [first, last] for exporters.

    :param action: The clip.
    :param first_frame: Loop start (default: the first key).
    :param last_frame: Loop end, the frame that repeats the start (default: the last key).
    :returns: {"frame_start", "frame_end", "curves", "max_seam_jump"} (the largest value change the seam
        fix made, in curve units).
    """
    curves = fcurves(action)
    first = first_frame if first_frame is not None else min(curve.range()[0] for curve in curves)
    last = last_frame if last_frame is not None else max(curve.range()[1] for curve in curves)
    seam = 0.0
    for curve in curves:
        start_value = curve.evaluate(first)
        seam = max(seam, abs(curve.evaluate(last) - start_value))
        curve.keyframe_points.insert(first, start_value, options={"REPLACE"})
        curve.keyframe_points.insert(last, start_value, options={"REPLACE"})
        if not any(modifier.type == "CYCLES" for modifier in curve.modifiers):
            curve.modifiers.new("CYCLES")
        curve.update()
    action.use_cyclic = True
    action.use_frame_range = True
    action.frame_start, action.frame_end = first, last
    return {"frame_start": first, "frame_end": last, "curves": len(curves), "max_seam_jump": seam}


def stash_action(owner, action: bpy.types.Action, mute: bool = True) -> bpy.types.NlaTrack:
    """
    Puts an action on its own NLA track named after it, so the glTF exporter (animation mode NLA_TRACKS)
    writes it as its own animation and the FBX exporter as its own take. The track is muted so stashed
    clips do not blend into what the scene plays.

    :returns: The NLA track.
    """
    owner.animation_data_create()
    track = owner.animation_data.nla_tracks.get(action.name) or owner.animation_data.nla_tracks.new()
    track.name = action.name
    for strip in list(track.strips):
        track.strips.remove(strip)
    start = action.frame_range[0]
    strip = track.strips.new(action.name, int(start), action)
    strip.name = action.name
    slot = _slot_for(owner, action)
    if slot is not None:
        strip.action_slot = slot
    track.mute = mute
    return track


def clear_active_action(owner) -> None:
    """Unassigns the active action (the clips stay in the file through their fake user and NLA tracks)."""
    if owner.animation_data:
        owner.animation_data.action = None


def split_action(source: bpy.types.Action, name: str, frame_start: float, frame_end: float,
                 start_at: float = None) -> bpy.types.Action:
    """
    Cuts a clip out of a longer action (a mocap take, an authored sequence): a copy keyed exactly at the
    cut frames with the evaluated values, keys outside removed, optionally shifted to start at `start_at`.

    :param source: The long action.
    :param name: New clip name.
    :param frame_start: First frame of the clip.
    :param frame_end: Last frame of the clip.
    :param start_at: Frame the clip is moved to start on (None keeps the original timing).
    :returns: The new action, with a fake user and its manual frame range set.
    """
    clip = source.copy()
    clip.name = name
    clip.use_fake_user = True
    shift = 0.0 if start_at is None else start_at - frame_start
    for curve in fcurves(clip):
        for modifier in list(curve.modifiers):
            curve.modifiers.remove(modifier)
        start_value, end_value = curve.evaluate(frame_start), curve.evaluate(frame_end)
        curve.keyframe_points.insert(frame_start, start_value, options={"REPLACE"})
        curve.keyframe_points.insert(frame_end, end_value, options={"REPLACE"})
        for key in reversed(list(curve.keyframe_points)):
            if key.co.x < frame_start - 1e-6 or key.co.x > frame_end + 1e-6:
                curve.keyframe_points.remove(key)
        if shift:
            for key in curve.keyframe_points:
                key.co.x += shift
                key.handle_left.x += shift
                key.handle_right.x += shift
        curve.update()
    clip.use_frame_range = True
    clip.frame_start, clip.frame_end = frame_start + shift, frame_end + shift
    return clip


def bake_to_keys(armature: bpy.types.Object, action_name: str, frame_start: int, frame_end: int,
                 clear_constraints: bool = True, step: int = 1) -> bpy.types.Action:
    """
    Bakes what the rig evaluates (IK, constraints, drivers, NLA) into plain FK keys on every pose bone, one
    key per frame, in a new action. Exporters and engines do not run Blender constraints, so a rig that
    uses them must ship baked keys.

    :param armature: Armature object.
    :param action_name: Name of the baked clip.
    :param frame_start: First frame.
    :param frame_end: Last frame.
    :param clear_constraints: Remove the constraints after baking (keep them on the authoring copy).
    :param step: Frame step.
    :returns: The baked action, active on the armature, with a fake user.
    """
    _select([armature], armature)
    with bpy.context.temp_override(**_override(armature)):
        _check(bpy.ops.object.mode_set(mode="POSE"), "mode_set POSE")
        _check(bpy.ops.pose.select_all(action="SELECT"), "pose select_all")
        _check(bpy.ops.nla.bake(frame_start=frame_start, frame_end=frame_end, step=step, only_selected=False,
                                visual_keying=True, clear_constraints=clear_constraints, use_current_action=False,
                                bake_types={"POSE"}), "nla.bake")
        _check(bpy.ops.object.mode_set(mode="OBJECT"), "mode_set OBJECT")
    action = armature.animation_data.action
    action.name = action_name
    action.use_fake_user = True
    return action


def fit_pole_angle(armature: bpy.types.Object, ik_bone: str, steps: int = 72) -> float:
    """
    Finds the IK pole angle that leaves the rest pose where it is (the right angle depends on the bone
    rolls, so it is searched, not guessed): the angle whose solve moves the chain's middle joint least,
    refined to 0.1 degree. Call with the IK constraint already on `ik_bone` and the scene at rest.

    :returns: The pole angle in degrees (already set on the constraint).
    :raises ValueError: when the bone has no IK constraint.
    """
    pose_bone = armature.pose.bones[ik_bone]
    constraint = next((item for item in pose_bone.constraints if item.type == "IK"), None)
    if constraint is None:
        raise ValueError(f"{ik_bone} has no IK constraint")
    rest_head = armature.data.bones[ik_bone].head_local.copy()

    def moved(angle_degrees: float) -> float:
        constraint.pole_angle = math.radians(angle_degrees)
        bpy.context.view_layer.update()
        return (pose_bone.head - rest_head).length

    best = min((index * 360.0 / steps - 180.0 for index in range(steps)), key=moved)
    step = 360.0 / steps
    while step > 0.1:
        step /= 2.0
        best = min((best - step, best, best + step), key=moved)
    moved(best)
    return best


# --- retargeting ----------------------------------------------------------------------------------------------

def _rest_world_rotation(armature: bpy.types.Object, bone_name: str) -> Quaternion:
    """World-space rest orientation of a bone."""
    return (armature.matrix_world @ armature.data.bones[bone_name].matrix_local).to_quaternion()


def _ordered(bones: list, armature: bpy.types.Object) -> list:
    """Target bone names sorted parents first."""
    def depth(name: str) -> int:
        return len(armature.data.bones[name].parent_recursive)
    return sorted(bones, key=depth)


def retarget_action(source: bpy.types.Object, target: bpy.types.Object, bone_map: dict, frames: list,
                    action_name: str, root_source: str = None, root_target: str = None) -> bpy.types.Action:
    """
    Retargets a clip between two rigs whose bone names, proportions and rolls differ. Each mapped target
    bone gets the source bone's world-space rotation change from its rest pose (delta = pose x rest^-1,
    applied on the target's own rest), which makes the method independent of bone rolls. The root bone's
    translation from rest is scaled by the two root heights, so a shorter character takes shorter strides.

    :param source: Armature playing the source action at the frames given.
    :param target: Armature that receives the keys (rest poses need not match).
    :param bone_map: {source bone: target bone}.
    :param frames: Frames to sample (every frame of the clip; the result is one key per frame).
    :param action_name: Name of the new action on the target.
    :param root_source: Source root (hips) bone, whose translation is carried over; None for rotation only.
    :param root_target: The matching target bone.
    :returns: The new action.
    """
    action = new_action(target, action_name)
    order = _ordered(list(bone_map.values()), target)
    inverse_map = {value: key for key, value in bone_map.items()}
    rest_source = {name: _rest_world_rotation(source, name) for name in bone_map}
    rest_target = {name: _rest_world_rotation(target, name) for name in order}
    ratio = 1.0
    if root_source and root_target:
        ratio = (target.matrix_world @ target.data.bones[root_target].head_local).z / \
                max((source.matrix_world @ source.data.bones[root_source].head_local).z, 1e-6)
    scene = bpy.context.scene
    for pose_bone in target.pose.bones:
        pose_bone.rotation_mode = "QUATERNION"
    for frame in frames:
        scene.frame_set(int(frame), subframe=frame - int(frame))
        source_world = {name: (source.matrix_world @ source.pose.bones[name].matrix) for name in bone_map}
        for target_name in order:
            source_name = inverse_map[target_name]
            delta = source_world[source_name].to_quaternion() @ rest_source[source_name].inverted()
            world_rotation = delta @ rest_target[target_name]
            pose_bone = target.pose.bones[target_name]
            current = target.matrix_world @ pose_bone.matrix
            if target_name == root_target and root_source:
                rest_head = source.matrix_world @ source.data.bones[root_source].head_local
                moved = (source_world[root_source].translation - rest_head) * ratio
                head = target.matrix_world @ target.data.bones[root_target].head_local + moved
            else:
                head = current.translation
            world = Matrix.LocRotScale(head, world_rotation, Vector((1.0, 1.0, 1.0)))
            pose_bone.matrix = target.matrix_world.inverted() @ world
            # Children read the parent's evaluated matrix: update before setting the next bone.
            bpy.context.view_layer.update()
        for target_name in order:
            pose_bone = target.pose.bones[target_name]
            pose_bone.keyframe_insert("rotation_quaternion", frame=frame, group=target_name)
            if target_name == root_target and root_source:
                pose_bone.keyframe_insert("location", frame=frame, group=target_name)
    return action


def bone_direction_error(source: bpy.types.Object, target: bpy.types.Object, bone_map: dict) -> float:
    """Largest angle (degrees) between the world-space directions of mapped bones in the current pose."""
    worst = 0.0
    for source_name, target_name in bone_map.items():
        source_bone, target_bone = source.pose.bones[source_name], target.pose.bones[target_name]
        source_direction = source.matrix_world.to_3x3() @ (source_bone.tail - source_bone.head)
        target_direction = target.matrix_world.to_3x3() @ (target_bone.tail - target_bone.head)
        worst = max(worst, math.degrees(source_direction.angle(target_direction)))
    return worst


# --- game skeleton from a control rig -------------------------------------------------------------------------

# Prefixes of a Rigify rig's non-deform layers; ORG-x / MCH-x stand for the deform bone DEF-x.
CONTROL_PREFIXES = ("ORG-", "MCH-")
DEFORM_PREFIX = "DEF-"


def _deform_ancestor(bone: bpy.types.Bone, deform_names: set):
    """
    The deform bone a deform bone should hang from: its nearest deform ancestor, where an ORG- / MCH-
    ancestor counts as the DEF- bone of the same name (Rigify parents DEF-thigh.L to ORG-spine, which stands
    for DEF-spine). None for the skeleton root.
    """
    ancestor = bone.parent
    while ancestor is not None:
        if ancestor.name in deform_names:
            return ancestor.name
        if ancestor.name.startswith(CONTROL_PREFIXES):
            counterpart = DEFORM_PREFIX + ancestor.name[len(CONTROL_PREFIXES[0]):]
            if counterpart in deform_names and counterpart != bone.name:
                return counterpart
        ancestor = ancestor.parent
    return None


def game_skeleton(control: bpy.types.Object, name: str, rename=None) -> bpy.types.Object:
    """
    Builds a clean deform-only skeleton from a control rig (e.g. a Rigify rig, whose DEF bones hang under
    ORG / MCH bones): every deform bone copied at its rest matrix, parented to its nearest deform ancestor,
    and constrained (Copy Transforms) to the control rig, so animating the control rig moves it. Bake it
    with bake_to_keys and export it alone; re-point the skinned meshes to it with attach().

    :param control: The control rig.
    :param name: New armature name.
    :param rename: Optional function old bone name -> new name (e.g. strip "DEF-").
    :returns: The new armature.
    """
    rename = rename or (lambda bone_name: bone_name)
    deform = [bone for bone in control.data.bones if bone.use_deform]
    deform_names = {bone.name for bone in deform}
    data = bpy.data.armatures.new(name)
    skeleton = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(skeleton)
    skeleton.matrix_world = control.matrix_world
    _select([skeleton], skeleton)
    with bpy.context.temp_override(**_override(skeleton)):
        _check(bpy.ops.object.mode_set(mode="EDIT"), "mode_set EDIT")
        for bone in deform:
            edit_bone = data.edit_bones.new(rename(bone.name))
            edit_bone.head, edit_bone.tail = bone.head_local, bone.tail_local
            edit_bone.matrix = bone.matrix_local
        for bone in deform:
            parent_name = _deform_ancestor(bone, deform_names)
            if parent_name is not None:
                data.edit_bones[rename(bone.name)].parent = data.edit_bones[rename(parent_name)]
        _check(bpy.ops.object.mode_set(mode="OBJECT"), "mode_set OBJECT")
    for bone in deform:
        constraint = skeleton.pose.bones[rename(bone.name)].constraints.new("COPY_TRANSFORMS")
        constraint.target, constraint.subtarget = control, bone.name
    for mesh in [obj for obj in bpy.data.objects if obj.type == "MESH"]:
        modifier = next((item for item in mesh.modifiers if item.type == "ARMATURE" and item.object == control), None)
        if modifier is None:
            continue
        for group in mesh.vertex_groups:
            if group.name in deform_names:
                group.name = rename(group.name)
        attach(mesh, skeleton)
    return skeleton


# --- shape keys -----------------------------------------------------------------------------------------------

def add_shape_key(mesh: bpy.types.Object, name: str, offsets: np.ndarray) -> bpy.types.ShapeKey:
    """
    Adds a shape key (glTF morph target / Unity and BabylonJS blendshape) from per-vertex offsets.
    The Basis key is created first when missing. Keys hold full vertex positions, so every key costs a
    copy of the positions (and normals) in the exported file.

    :param mesh: Mesh object.
    :param name: Key name; exported as the morph target name (glTF mesh.extras.targetNames).
    :param offsets: (vertices, 3) displacement from the basis, metres, local space.
    :returns: The key block.
    :raises ValueError: when the offsets do not match the vertex count.
    """
    count = len(mesh.data.vertices)
    offsets = np.asarray(offsets, dtype=np.float64)
    if offsets.shape != (count, 3):
        raise ValueError(f"offsets must be ({count}, 3), got {offsets.shape}")
    if mesh.data.shape_keys is None:
        mesh.shape_key_add(name="Basis", from_mix=False)
    key = mesh.shape_key_add(name=name, from_mix=False)
    basis = np.empty(count * 3)
    mesh.data.shape_keys.key_blocks["Basis"].data.foreach_get("co", basis)
    key.data.foreach_set("co", (basis.reshape(-1, 3) + offsets).ravel())
    mesh.data.update()
    return key


def key_shape(mesh: bpy.types.Object, action: bpy.types.Action, frame: float, values: dict) -> None:
    """Keys shape-key values {key name: 0..1} at a frame on the mesh's shape-key block."""
    keys = mesh.data.shape_keys
    use_action(keys, action)
    for key_name, value in values.items():
        keys.key_blocks[key_name].value = value
        keys.key_blocks[key_name].keyframe_insert("value", frame=frame)


# --- mechanical rigs ------------------------------------------------------------------------------------------

def set_origin(obj: bpy.types.Object, pivot_world) -> None:
    """
    Moves a mesh object's origin to a world-space pivot (wheel axle centre, hinge line, turret ring)
    without moving its geometry: an object rotates about its origin, so the pivot must be exact.
    """
    bpy.context.view_layer.update()
    pivot = Vector(pivot_world)
    local_pivot = obj.matrix_world.inverted() @ pivot
    obj.data.transform(Matrix.Translation(-local_pivot))
    obj.data.update()
    obj.matrix_world = obj.matrix_world @ Matrix.Translation(local_pivot)


def pivot_empty(name: str, location, parent: bpy.types.Object = None, display_size: float = 0.1) -> bpy.types.Object:
    """An empty at a world-space pivot (steering knuckle, suspension arm), optionally parented."""
    empty = bpy.data.objects.new(name, None)
    empty.empty_display_type = "ARROWS"
    empty.empty_display_size = display_size
    bpy.context.scene.collection.objects.link(empty)
    empty.location = location
    if parent is not None:
        parent_to(empty, parent)
    return empty


def parent_to(child: bpy.types.Object, parent: bpy.types.Object) -> None:
    """
    Parents keeping the child's world transform (a clean parent inverse, no operator). The view layer is
    updated first: matrix_world is stale after setting .location in a script, and parenting with the stale
    (identity) matrices silently moves the child to the origin.
    """
    bpy.context.view_layer.update()
    world = child.matrix_world.copy()
    child.parent = parent
    child.matrix_parent_inverse = parent.matrix_world.inverted()
    child.matrix_world = world


def wheel_degrees_per_frame(speed_mps: float, radius: float, fps: float) -> float:
    """Spin a rolling wheel needs to match ground speed: (speed / radius) radians per second."""
    return math.degrees(speed_mps / radius) / fps


# --- export and round trip ------------------------------------------------------------------------------------

# glTF for BabylonJS: every NLA track name becomes one animation (one AnimationGroup), merged across the
# objects that carry a track of that name; 4 influences, shape keys as morph targets, no leaf bones.
# Modifiers are not applied: the Armature modifier is the skin. NLA_TRACKS, not the default ACTIONS: with
# ACTIONS and "Export all Armature Actions" (export_anim_single_armature, on by default) a file with one
# armature gets every armature action in the .blend - a control rig's authoring clip turned up as a second
# animation on a baked game skeleton. Here only stashed clips ship.
GLTF_RIG_SETTINGS = {
    "export_format": "GLB", "export_yup": True, "export_apply": False, "export_animations": True,
    "export_animation_mode": "NLA_TRACKS", "export_nla_strips": True, "export_force_sampling": True,
    "export_frame_step": 1, "export_def_bones": True, "export_leaf_bone": False, "export_influence_nb": 4,
    "export_all_influences": False, "export_morph": True, "export_morph_animation": True,
    "export_anim_slide_to_zero": False, "export_reset_pose_bones": True, "export_optimize_animation_size": True,
}

# FBX for Unity (guide 8.2a): -Z forward, Y up, unit scale, NO baked space transform for rigs, no leaf
# bones, deform bones only, one take per action, start and end keyed.
UNITY_FBX_RIG_SETTINGS = {
    "axis_forward": "-Z", "axis_up": "Y", "apply_scale_options": "FBX_SCALE_UNITS", "bake_space_transform": False,
    "add_leaf_bones": False, "use_armature_deform_only": True, "mesh_smooth_type": "OFF",
    "bake_anim": True, "bake_anim_use_all_bones": True, "bake_anim_use_nla_strips": False,
    "bake_anim_use_all_actions": True, "bake_anim_force_startend_keying": True, "bake_anim_step": 1.0,
    "bake_anim_simplify_factor": 0.0,
}


# Overrides for a mechanical (object-hierarchy) rig: one scene take per file. With all-actions on, the FBX
# exporter writes a take per object x action (14 for a 7-object rig with 2 clips); with NLA strips on, a
# take per strip (6 identical "Drive" takes). Make the clip active on its objects, set the scene frame range
# to the clip, and export with these: exactly one take, which round-trips to 1e-7 m.
UNITY_FBX_SCENE_TAKE = {"bake_anim_use_nla_strips": False, "bake_anim_use_all_actions": False}

# GLB layout: 12-byte header, then the JSON chunk's length (4 bytes), type (4 bytes) and data.
GLB_MAGIC = b"glTF"
GLB_JSON_LENGTH_OFFSET = 12
GLB_JSON_OFFSET = 20


def export_rig(path: str, objects: list, settings: dict = None) -> dict:
    """
    Exports a rig and its meshes: .glb / .gltf with GLTF_RIG_SETTINGS, .fbx with UNITY_FBX_RIG_SETTINGS.

    :param path: Output file; the extension picks the format.
    :param objects: Armature, its meshes, and any mechanical-rig objects to export.
    :param settings: Overrides merged into the preset.
    :returns: The settings used.
    :raises RuntimeError: when the exporter does not finish or writes nothing.
    """
    fbx = path.lower().endswith(".fbx")
    used = dict(UNITY_FBX_RIG_SETTINGS if fbx else GLTF_RIG_SETTINGS)
    if not fbx and path.lower().endswith(".gltf"):
        used["export_format"] = "GLTF_SEPARATE"
    used.update(settings or {})
    _select(objects, objects[0])
    exporter = bpy.ops.export_scene.fbx if fbx else bpy.ops.export_scene.gltf
    _check(exporter(filepath=path, use_selection=True, **used), f"export {path}")
    if not os.path.exists(path):
        raise RuntimeError(f"nothing was written to {path}")
    return used


def _gltf_document(path: str) -> dict:
    """The JSON document of a .glb (its first chunk) or a .gltf file."""
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:4] == GLB_MAGIC:
        length = struct.unpack_from("<I", data, GLB_JSON_LENGTH_OFFSET)[0]
        return json.loads(data[GLB_JSON_OFFSET:GLB_JSON_OFFSET + length])
    return json.loads(data)


def gltf_animation_summary(path: str) -> dict:
    """
    Reads a .glb / .gltf and lists what BabylonJS will load: animations (one AnimationGroup each) with
    their duration in seconds and channel paths, skins with joint counts, and morph target names.
    """
    document = _gltf_document(path)
    animations = []
    for animation in document.get("animations", []):
        inputs = {animation["samplers"][channel["sampler"]]["input"] for channel in animation["channels"]}
        duration = max(document["accessors"][index]["max"][0] for index in inputs)
        start = min(document["accessors"][index]["min"][0] for index in inputs)
        animations.append({"name": animation.get("name"), "start_s": round(start, 4), "end_s": round(duration, 4),
                           "channels": len(animation["channels"]),
                           "paths": sorted({channel["target"]["path"] for channel in animation["channels"]})})
    skins = [{"name": skin.get("name"), "joints": len(skin["joints"])} for skin in document.get("skins", [])]
    targets = [mesh.get("extras", {}).get("targetNames", []) for mesh in document.get("meshes", [])]
    attributes = sorted({name for mesh in document.get("meshes", []) for primitive in mesh["primitives"]
                         for name in primitive["attributes"]})
    return {"animations": animations, "skins": skins, "morph_targets": [names for names in targets if names],
            "attributes": attributes}


def evaluated_positions(mesh: bpy.types.Object) -> np.ndarray:
    """World-space positions (N, 3) of the mesh as currently evaluated (skinning and shape keys applied)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = mesh.evaluated_get(depsgraph)
    data = evaluated.to_mesh()
    try:
        coordinates = np.empty(len(data.vertices) * 3)
        data.vertices.foreach_get("co", coordinates)
        matrix = np.array(evaluated.matrix_world)
    finally:
        evaluated.to_mesh_clear()
    return coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]


def reset_pose(armature: bpy.types.Object) -> None:
    """Puts every pose bone back to its rest transform (bones a clip does not key keep their last values)."""
    for pose_bone in armature.pose.bones:
        pose_bone.location = (0.0, 0.0, 0.0)
        pose_bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pose_bone.rotation_euler = (0.0, 0.0, 0.0)
        pose_bone.scale = (1.0, 1.0, 1.0)


def play(owner, action: bpy.types.Action, frame: float) -> None:
    """
    Plays a clip at a frame the way the exporters write it: an armature's pose is reset first (glTF
    "Reset Pose Bones Between Actions", FBX "Key All Bones"), so bones the clip does not key sit at rest
    instead of keeping the previous clip's pose. Then the clip is assigned with a fitting slot and the
    scene is evaluated.
    """
    if getattr(owner, "type", None) == "ARMATURE":
        reset_pose(owner)
    use_action(owner, action)
    bpy.context.scene.frame_set(int(frame), subframe=frame - int(frame))


# --- round trip ---------------------------------------------------------------------------------------------

def import_rig(path: str, fps: int = 30) -> tuple:
    """
    Loads an exported .glb / .gltf / .fbx into an empty scene, the way a round-trip check needs it: every
    other datablock is discarded first (objects held from before become invalid). Returns the armature and
    the mesh skinned to it (the mesh is None for a file with no skinned mesh).

    :param path: The exported file.
    :param fps: Scene frame rate to compare frames at (glTF stores seconds, FBX stores time).
    :raises RuntimeError: when the importer does not finish or the file holds no armature.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = fps
    importer = bpy.ops.import_scene.fbx if path.lower().endswith(".fbx") else bpy.ops.import_scene.gltf
    _check(importer(filepath=path), f"import {path}")
    armature = next((obj for obj in bpy.data.objects if obj.type == "ARMATURE"), None)
    if armature is None:
        raise RuntimeError(f"{path} holds no armature")
    mesh = next((obj for obj in bpy.data.objects if obj.type == "MESH" and obj.find_armature() == armature), None)
    return armature, mesh


def find_clip(name: str) -> bpy.types.Action:
    """
    The imported action for a clip name. glTF keeps the name ("Walk"); FBX re-imports a take written as
    "Rig|Walk" as "Rig|Rig|Walk", so the part after the last "|" is compared.
    """
    return next((action for action in bpy.data.actions if action.name.split("|")[-1] == name), None)


def nearest_vertex(mesh: bpy.types.Object, armature: bpy.types.Object, point) -> int:
    """Index of the mesh vertex nearest a world point in the rest pose (vertex order is not kept by exporters)."""
    armature.data.pose_position = "REST"
    bpy.context.view_layer.update()
    positions = evaluated_positions(mesh)
    armature.data.pose_position = "POSE"
    bpy.context.view_layer.update()
    return int(np.argmin(np.linalg.norm(positions - np.asarray(point), axis=1)))


def gltf_rest(path: str) -> dict:
    """
    The static node transforms of a .glb / .gltf, converted to Blender's Z-up object space: {node name:
    (location, rotation_quaternion, scale)}. Blender's glTF importer evaluates the active animation at the
    current frame straight after import, overwriting object transforms; this is the rest to return to.
    """
    document = _gltf_document(path)
    rest = {}
    for node in document.get("nodes", []):
        x_value, y_value, z_value = node.get("translation", (0.0, 0.0, 0.0))
        x_rotation, y_rotation, z_rotation, w_rotation = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
        x_scale, y_scale, z_scale = node.get("scale", (1.0, 1.0, 1.0))
        rest[node.get("name")] = ((x_value, -z_value, y_value), (w_rotation, x_rotation, -z_rotation, y_rotation),
                                  (x_scale, z_scale, y_scale))
    return rest


def play_clip(name: str, frame: float, rest: dict = None) -> int:
    """
    Plays one imported clip on every object it animates, at a frame: all NLA tracks muted and every active
    action cleared first, then each action of that clip (glTF: one action, a slot per object; FBX: "Owner|Clip"
    actions) assigned to the objects its slots name. Armatures are reset to rest first, and with `rest`
    (gltf_rest) every object is put back on its node transform, as an engine shows nodes a clip does not
    animate. Returns how many objects were assigned.

    :raises KeyError: when no action belongs to the clip.
    """
    for obj in bpy.data.objects:
        if obj.animation_data is None:
            continue
        obj.animation_data.action = None
        for track in obj.animation_data.nla_tracks:
            track.mute = True
        if obj.type == "ARMATURE":
            reset_pose(obj)
    for node_name, (location, rotation, scale) in (rest or {}).items():
        obj = bpy.data.objects.get(node_name)
        if obj is not None and obj.type != "ARMATURE":
            obj.location, obj.scale = location, scale
            obj.rotation_mode = "QUATERNION"
            obj.rotation_quaternion = rotation
    actions = [action for action in bpy.data.actions if action.name.split("|")[-1] == name]
    if not actions:
        raise KeyError(f"no imported action for clip {name}")
    assigned = 0
    for action in actions:
        owner_name = action.name.split("|")[0] if "|" in action.name else None
        for slot in action.slots:
            owner = bpy.data.objects.get(slot.name_display) or bpy.data.objects.get(owner_name or "")
            if owner is None:
                continue
            owner.animation_data_create()
            owner.animation_data.action = action
            owner.animation_data.action_slot = slot
            assigned += 1
    bpy.context.scene.frame_set(int(frame), subframe=frame - int(frame))
    return assigned
