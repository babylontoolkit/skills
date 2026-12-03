"""
bt-blender character blockout: a proportioned joint chart for a biped (or any joint graph you write for a
creature), turned into a fused base mesh with the Skin modifier. The same chart later places the rig's
bones (rigging_tools.build_armature), so the mesh and the skeleton agree by construction - the
headless equivalent of building a ZSphere / Skin-modifier armature first and the body around it.

    import character_blockout as blockout
    chart = blockout.humanoid_chart(height=1.75, heads=7.5, arm_angle_degrees=45.0)
    body = blockout.skin_blockout("Body", chart)            # fused, closed, mostly quads
    blockout.fit_height(body, 1.75)                          # measured world height = brief height

Proportions follow the figure-drawing canon (realistic 7.5 heads tall, half height at the greater
trochanter, knee about two heads above the floor). Below the chin everything is measured in body units
(the floor-to-chin length / 6.5), so a stylised 3-head character gets a big head on a human-proportioned
body instead of a body inflated to the head size.

Lengths are metres; Blender is Z up and the character faces -Y (glTF / BabylonJS forward). Bone names are
the Mixamo set without its `mixamorig:` prefix, which Unity's Humanoid auto-mapping recognises.
"""
import math
from dataclasses import dataclass

import bmesh
import bpy
import mathutils
import numpy as np

import construction_kit as kit

# The realistic canon: a figure 7.5 heads tall, so the floor-to-chin length is 6.5 head units.
REALISTIC_HEADS = 7.5
BODY_UNITS_BELOW_CHIN = REALISTIC_HEADS - 1.0

# Heights above the floor, in body units (the realistic canon, where a body unit equals a head unit).
SHOULDER_LINE_HEIGHT = 6.15      # top of the clavicles, about a third of a head under the chin
CHEST_HEIGHT = 5.5               # nipple line, two heads from the top
WAIST_HEIGHT = 4.5               # navel, three heads from the top
PELVIS_HEIGHT = 3.95             # pelvis centre, the Hips bone head
HIP_JOINT_HEIGHT = 3.7           # femoral head, just above the greater trochanter at half height
KNEE_HEIGHT = 1.95               # knee pivot, about two heads above the floor
ANKLE_HEIGHT = 0.3               # ankle pivot
BALL_HEIGHT = 0.08               # ball of the foot (toe joint)

# Horizontal offsets in body units.
CLAVICLE_START_X = 0.12          # sternal end of the clavicle
SHOULDER_JOINT_X = 0.85          # glenohumeral pivot
SHOULDER_DROP = 0.12             # the shoulder pivot sits a little under the clavicle line
HIP_JOINT_X = 0.48
ANKLE_X = 0.5
BALL_FORWARD = 0.72              # ankle to ball of the foot, along -Y
TOE_TIP_FORWARD = 1.02           # ankle to toe tip

# Limb segment lengths in body units.
UPPER_ARM_LENGTH = 1.45
FOREARM_LENGTH = 1.25
HAND_LENGTH = 0.78               # about the face's height

# Natural joint bends in the rest pose (degrees), so IK and auto weights know which way each hinge folds.
ELBOW_REST_BEND = 8.0
KNEE_REST_BEND = 4.0

# Skin radii (half-widths, metres per body unit) along the local X / Y of each joint.
TORSO_RADII = {"Hips": (0.78, 0.55), "Spine": (0.66, 0.48), "Spine1": (0.74, 0.52), "Spine2": (0.82, 0.55)}
LIMB_RADII = {"Neck": 0.3, "Shoulder": 0.36, "Arm": 0.33, "ForeArm": 0.26, "Hand": 0.2, "HandEnd": 0.16,
              "UpLeg": 0.47, "Leg": 0.34, "Foot": 0.24, "ToeBase": 0.2, "ToeEnd": 0.16}

# Head volume, in head units: the skull's half-width and half-depth.
HEAD_RADII = (0.36, 0.42)
NECK_TOP_BELOW_CHIN = 0.05       # the neck joint sits just above the jaw line, in head units

# Branch smoothing relaxes joints with three or more edges; 0.5 rounds the crotch and armpits without the
# shrink a full 1.0 gives.
DEFAULT_BRANCH_SMOOTHING = 0.5

# Subdivision levels on top of the skin; 2 gives a smooth, fused sculpt-ready base.
DEFAULT_SKIN_SUBDIVISIONS = 2
FOLD_DEGENERATE_DISTANCE = 1e-6  # metres; dissolves the zero-length edges left by collapsing a fold


@dataclass
class ChartBone:
    """One bone of a joint chart: a named segment from head to tail, with its skin radius at each end."""
    name: str
    head: tuple
    tail: tuple
    parent: str = None
    connected: bool = False
    head_radius: tuple = (0.05, 0.05)
    tail_radius: tuple = (0.05, 0.05)
    deform: bool = True


def _point(x: float, y: float, z: float) -> tuple:
    """A rounded (x, y, z) tuple, so mirrored joints compare equal."""
    return (round(x, 6), round(y, 6), round(z, 6))


def _along(start: tuple, direction: tuple, length: float) -> tuple:
    """The point `length` metres from `start` along a (not necessarily unit) direction."""
    vector = np.array(direction, dtype=np.float64)
    vector /= np.linalg.norm(vector)
    return _point(*(np.array(start) + vector * length))


def _bent_chain(start: tuple, direction: tuple, lengths: list, bend_degrees: float, bend_axis: tuple) -> list:
    """
    Points of a two-segment limb with a small rest bend at the middle joint: the middle joint is pushed
    off the straight line along `bend_axis` so the hinge has a defined folding direction.

    :returns: [start, middle, end] points.
    """
    straight_middle = np.array(_along(start, direction, lengths[0]))
    offset = math.sin(math.radians(bend_degrees)) * lengths[0]
    middle = straight_middle + np.array(bend_axis, dtype=np.float64) * offset
    end = np.array(_along(tuple(middle), direction, lengths[1]))
    return [start, _point(*middle), _point(*end)]


def humanoid_chart(height: float = 1.75, heads: float = REALISTIC_HEADS, arm_angle_degrees: float = 45.0,
                   spine_bones: int = 3, radius_scale: float = 1.0) -> list:
    """
    The joint chart of a biped standing on Z = 0, facing -Y: bone segments with Mixamo / Unity-Humanoid
    compatible names and skin radii. Use it for the blockout (skin_blockout) and for the rig
    (rigging_tools.build_armature).

    :param height: Total height in metres, floor to the top of the skull.
    :param heads: How many heads tall: 7.5 realistic, 8 idealised, 8.5 heroic, 5-6 stylised, 2-4 chibi.
    :param arm_angle_degrees: Arms below horizontal in the rest pose: 0 is a T-pose, 30-45 an A-pose (deforms
        the shoulders better).
    :param spine_bones: 2 (Spine, Spine1) or 3 (adds Spine2, Unity's UpperChest).
    :param radius_scale: Multiplies every skin radius (0.8 slim, 1.2 heavy).
    :returns: List of ChartBone, parents before children.
    :raises ValueError: for a non-positive height, fewer than 2 heads or an unsupported spine count.
    """
    if height <= 0 or heads < 2 or spine_bones not in (2, 3):
        raise ValueError("humanoid_chart needs height > 0, heads >= 2 and spine_bones of 2 or 3")
    head_unit = height / heads
    chin = height - head_unit
    body_unit = chin / BODY_UNITS_BELOW_CHIN
    bones = []

    def radius(value: float) -> tuple:
        return (value * body_unit * radius_scale, value * body_unit * radius_scale)

    def torso(name: str) -> tuple:
        x_radius, y_radius = TORSO_RADII[name]
        return (x_radius * body_unit * radius_scale, y_radius * body_unit * radius_scale)

    neck_base = _point(0.0, 0.0, SHOULDER_LINE_HEIGHT * body_unit)
    neck_top = _point(0.0, 0.0, chin + NECK_TOP_BELOW_CHIN * head_unit)
    # The spine is Hips (pelvis) -> Spine (waist) -> Spine1 (chest) [-> Spine2 (upper chest)] -> neck base.
    spine_names = ["Hips", "Spine", "Spine1", "Spine2"][:spine_bones + 1]
    joint_heights = [PELVIS_HEIGHT, WAIST_HEIGHT, CHEST_HEIGHT][:spine_bones] + [SHOULDER_LINE_HEIGHT]
    if spine_bones == 2:
        joint_heights = [PELVIS_HEIGHT, WAIST_HEIGHT, (CHEST_HEIGHT + SHOULDER_LINE_HEIGHT) / 2.0]
    joints = [_point(0.0, 0.0, value * body_unit) for value in joint_heights] + [neck_base]
    for index, name in enumerate(spine_names):
        next_name = spine_names[index + 1] if index + 1 < len(spine_names) else name
        bones.append(ChartBone(name, joints[index], joints[index + 1], spine_names[index - 1] if index else None,
                               index > 0, torso(name), torso(next_name)))
    chest_name = spine_names[-1]
    head_radius = (HEAD_RADII[0] * head_unit * radius_scale, HEAD_RADII[1] * head_unit * radius_scale)
    bones.append(ChartBone("Neck", neck_base, neck_top, chest_name, True, radius(LIMB_RADII["Neck"]),
                           radius(LIMB_RADII["Neck"])))
    bones.append(ChartBone("Head", neck_top, _point(0.0, 0.0, height), "Neck", True, head_radius, head_radius))

    angle = math.radians(arm_angle_degrees)
    for side, sign in (("Left", 1.0), ("Right", -1.0)):
        clavicle_start = _point(sign * CLAVICLE_START_X * body_unit, 0.0, SHOULDER_LINE_HEIGHT * body_unit)
        shoulder_joint = _point(sign * SHOULDER_JOINT_X * body_unit, 0.0,
                                (SHOULDER_LINE_HEIGHT - SHOULDER_DROP) * body_unit)
        arm_direction = (sign * math.cos(angle), 0.0, -math.sin(angle))
        # The elbow bends backward (+Y) at rest: the forearm folds forward from there.
        arm = _bent_chain(shoulder_joint, arm_direction, [UPPER_ARM_LENGTH * body_unit, FOREARM_LENGTH * body_unit],
                          ELBOW_REST_BEND, (0.0, 1.0, 0.0))
        hand_tip = _along(arm[2], arm_direction, HAND_LENGTH * body_unit)
        bones.append(ChartBone(f"{side}Shoulder", clavicle_start, shoulder_joint, chest_name, False,
                               radius(LIMB_RADII["Shoulder"]), radius(LIMB_RADII["Arm"])))
        bones.append(ChartBone(f"{side}Arm", arm[0], arm[1], f"{side}Shoulder", True,
                               radius(LIMB_RADII["Arm"]), radius(LIMB_RADII["ForeArm"])))
        bones.append(ChartBone(f"{side}ForeArm", arm[1], arm[2], f"{side}Arm", True,
                               radius(LIMB_RADII["ForeArm"]), radius(LIMB_RADII["Hand"])))
        bones.append(ChartBone(f"{side}Hand", arm[2], hand_tip, f"{side}ForeArm", True,
                               radius(LIMB_RADII["Hand"]), radius(LIMB_RADII["HandEnd"])))

        hip_joint = _point(sign * HIP_JOINT_X * body_unit, 0.0, HIP_JOINT_HEIGHT * body_unit)
        ankle = _point(sign * ANKLE_X * body_unit, 0.0, ANKLE_HEIGHT * body_unit)
        thigh_length = HIP_JOINT_HEIGHT * body_unit - KNEE_HEIGHT * body_unit
        shin_length = KNEE_HEIGHT * body_unit - ANKLE_HEIGHT * body_unit
        leg_direction = np.array(ankle) - np.array(hip_joint)
        # The knee bends forward (-Y) at rest: the shin folds backward from there.
        leg = _bent_chain(hip_joint, tuple(leg_direction), [thigh_length, shin_length], KNEE_REST_BEND, (0.0, -1.0, 0.0))
        ball = _point(sign * ANKLE_X * body_unit, -BALL_FORWARD * body_unit, BALL_HEIGHT * body_unit)
        toe_tip = _point(sign * ANKLE_X * body_unit, -TOE_TIP_FORWARD * body_unit, BALL_HEIGHT * body_unit)
        bones.append(ChartBone(f"{side}UpLeg", leg[0], leg[1], "Hips", False,
                               radius(LIMB_RADII["UpLeg"]), radius(LIMB_RADII["Leg"])))
        bones.append(ChartBone(f"{side}Leg", leg[1], leg[2], f"{side}UpLeg", True,
                               radius(LIMB_RADII["Leg"]), radius(LIMB_RADII["Foot"])))
        bones.append(ChartBone(f"{side}Foot", leg[2], ball, f"{side}Leg", True,
                               radius(LIMB_RADII["Foot"]), radius(LIMB_RADII["ToeBase"])))
        bones.append(ChartBone(f"{side}ToeBase", ball, toe_tip, f"{side}Foot", True,
                               radius(LIMB_RADII["ToeBase"]), radius(LIMB_RADII["ToeEnd"])))
    return bones


def chart_graph(chart: list) -> tuple:
    """
    Turns a joint chart into a skin graph: unique joint points, the edges between them, and a radius per
    point. A bone whose head is not its parent's tail (a clavicle on the chest, a thigh on the pelvis) is
    joined to the nearest point of its parent, so the graph stays one connected piece.

    :param chart: List of ChartBone.
    :returns: (points [(x, y, z)], edges [(i, j)], radii [(rx, ry)]).
    """
    points, radii, index_of = [], [], {}

    def add(point: tuple, radius: tuple) -> int:
        if point not in index_of:
            index_of[point] = len(points)
            points.append(point)
            radii.append(radius)
        return index_of[point]

    by_name = {bone.name: bone for bone in chart}
    edges = set()
    for bone in chart:
        head_index = add(bone.head, bone.head_radius)
        tail_index = add(bone.tail, bone.tail_radius)
        edges.add((head_index, tail_index))
        parent = by_name.get(bone.parent)
        if parent is None or bone.head in (parent.head, parent.tail):
            continue
        anchors = [parent.head, parent.tail]
        nearest = min(anchors, key=lambda anchor: np.linalg.norm(np.subtract(anchor, bone.head)))
        edges.add((index_of[nearest], head_index))
    return points, sorted(edges), radii


def skin_blockout(name: str, chart: list, subdivisions: int = DEFAULT_SKIN_SUBDIVISIONS,
                  branch_smoothing: float = DEFAULT_BRANCH_SMOOTHING, apply: bool = True,
                  root_bone: str = None) -> bpy.types.Object:
    """
    Builds a fused base mesh around a joint chart with the Skin modifier (one closed, mostly-quad surface
    with no intersections), smoothed by Subdivision. This is the headless replacement for a ZSphere or
    blob blockout: sizes come from the chart, not from brush strokes.

    :param name: Object and mesh name.
    :param chart: List of ChartBone (humanoid_chart, or your own creature chart).
    :param subdivisions: Subdivision levels over the skin (0 keeps the raw skin cage).
    :param branch_smoothing: Skin branch smoothing, 0..1.
    :param apply: Bake the modifiers into the mesh (needed before remeshing or sculpt-style detail).
    :param root_bone: Bone whose head is the skin root (default: the first bone, the pelvis on a biped).
    :returns: The new object.
    """
    points, edges, radii = chart_graph(chart)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, edges, [])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    skin = obj.modifiers.new("Skin", "SKIN")
    skin.branch_smoothing = branch_smoothing
    skin.use_smooth_shade = True
    root_point = next((bone.head for bone in chart if bone.name == root_bone), chart[0].head)
    skin_data = mesh.skin_vertices[0].data
    for point, radius, vertex in zip(points, radii, skin_data):
        vertex.radius = radius
        vertex.use_root = point == root_point
    if not apply:
        if subdivisions:
            _add_subdivision(obj, subdivisions)
        return obj
    _apply_stack(obj)
    _clean_skin(obj)
    if subdivisions:
        _add_subdivision(obj, subdivisions)
        _apply_stack(obj)
    return obj


def _add_subdivision(obj: bpy.types.Object, levels: int) -> None:
    """Adds a Catmull-Clark Subdivision modifier with the same viewport and render levels."""
    smoothing = obj.modifiers.new("Subdivision", "SUBSURF")
    smoothing.levels = levels
    smoothing.render_levels = levels


def _fold_clusters(edit_mesh: bmesh.types.BMesh) -> list:
    """Groups the vertices of edges whose two faces are wound against each other into connected clusters."""
    folded = {edge for edge in edit_mesh.edges if len(edge.link_faces) == 2 and not edge.is_contiguous}
    unvisited = {vertex for edge in folded for vertex in edge.verts}
    clusters = []
    while unvisited:
        stack, cluster = [unvisited.pop()], []
        while stack:
            vertex = stack.pop()
            cluster.append(vertex)
            for edge in vertex.link_edges:
                if edge in folded:
                    for neighbour in edge.verts:
                        if neighbour in unvisited:
                            unvisited.remove(neighbour)
                            stack.append(neighbour)
        clusters.append(cluster)
    return clusters


def _clean_skin(obj: bpy.types.Object) -> dict:
    """
    Repairs the raw Skin cage before it is subdivided. The Skin modifier (Blender 5.3.0) leaves loose
    vertices where several branches meet and folds a few tiny faces (4-170 mm2 on a 1.75 m biped) against
    their neighbours at a 4-way junction such as a neck base with both clavicles. Each fold is collapsed to
    its centre, degenerate geometry is dissolved and the winding made consistent. Measured over six
    proportion sets this leaves 0-1 non-manifold edges on the cage (0-4 after two subdivisions), and the
    Skin hull itself is up to 4 cm asymmetric on a 1.75 m body: treat the result as a blockout and
    voxel-remesh it (retopology_tools.voxel_remesh) before anything needs a closed, symmetric shell.
    Cleaning after subdividing does not work: the fold spreads over 16-32 faces and welding opens holes.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    loose = [vertex for vertex in edit_mesh.verts if not vertex.link_edges]
    bmesh.ops.delete(edit_mesh, geom=loose, context="VERTS")
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    clusters = _fold_clusters(edit_mesh)
    for cluster in clusters:
        centre = sum((vertex.co for vertex in cluster), mathutils.Vector()) / len(cluster)
        bmesh.ops.pointmerge(edit_mesh, verts=cluster, merge_co=centre)
    bmesh.ops.dissolve_degenerate(edit_mesh, edges=edit_mesh.edges[:], dist=FOLD_DEGENERATE_DISTANCE)
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    return {"loose_removed": len(loose), "folds_collapsed": len(clusters)}


def metaball_blockout(name: str, chart: list, resolution: float = 0.02, threshold: float = 0.6,
                      samples_per_bone: int = 4) -> bpy.types.Object:
    """
    Builds a soft, blobby base from a chart with metaball ellipsoids along every bone, converted to a mesh.
    Masses melt into each other (good for creatures, bellies, cartoon forms); the Skin modifier keeps
    limbs crisper. Convert, then voxel-remesh before any other work: the converted surface is triangles.

    :param name: Object name of the resulting mesh.
    :param chart: List of ChartBone.
    :param resolution: Polygonisation size in metres (smaller is denser).
    :param threshold: Field level of the surface; lower grows every blob and merges more.
    :param samples_per_bone: Ball elements placed along each bone.
    :returns: The converted mesh object.
    """
    meta = bpy.data.metaballs.new(name + "Meta")
    meta.resolution = resolution
    meta.render_resolution = resolution
    meta.threshold = threshold
    for bone in chart:
        for step in range(samples_per_bone + 1):
            blend = step / samples_per_bone
            element = meta.elements.new(type="BALL")
            element.co = tuple(np.array(bone.head) * (1.0 - blend) + np.array(bone.tail) * blend)
            radius = (1.0 - blend) * bone.head_radius[0] + blend * bone.tail_radius[0]
            # A metaball's visible radius is smaller than its element radius at the default threshold.
            element.radius = radius * 1.6
            element.stiffness = 2.0
    meta_object = bpy.data.objects.new(name + "Meta", meta)
    bpy.context.scene.collection.objects.link(meta_object)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(meta_object.evaluated_get(depsgraph), depsgraph=depsgraph)
    bpy.data.objects.remove(meta_object)
    bpy.data.metaballs.remove(meta)
    mesh.name = name
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _apply_stack(obj: bpy.types.Object) -> None:
    """Bakes the modifier stack into the mesh, keeping the mesh name (the kit's apply, which also realises any
    Geometry Nodes instances instead of dropping them)."""
    kit.apply_modifiers(obj)


def world_extent(obj: bpy.types.Object) -> np.ndarray:
    """(min (3,), max (3,)) of the evaluated world-space vertices, as a (2, 3) array."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        coordinates = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", coordinates)
        matrix = np.array(evaluated.matrix_world)
    finally:
        evaluated.to_mesh_clear()
    world = coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    return np.array([world.min(axis=0), world.max(axis=0)])


def fit_height(obj: bpy.types.Object, height: float, ground: bool = True) -> float:
    """
    Scales a mesh about its floor centre so its measured world height is exactly `height` (skin radii
    and subdivision shrink make the raw blockout a few percent off), applies the scale into the mesh,
    and optionally rests it on Z = 0.

    :param obj: Mesh object (no parent).
    :param height: Target height in metres.
    :param ground: Move the lowest vertex to Z = 0.
    :returns: The scale factor applied.
    """
    low, high = world_extent(obj)
    factor = height / float(high[2] - low[2])
    pivot = np.array([(low[0] + high[0]) / 2.0, (low[1] + high[1]) / 2.0, low[2]])
    coordinates = np.empty(len(obj.data.vertices) * 3)
    obj.data.vertices.foreach_get("co", coordinates)
    local = coordinates.reshape(-1, 3)
    world = local @ np.array(obj.matrix_world)[:3, :3].T + np.array(obj.matrix_world)[:3, 3]
    world = pivot + (world - pivot) * factor
    if ground:
        world[:, 2] -= pivot[2]
    obj.matrix_world = obj.matrix_world.Identity(4)
    obj.data.vertices.foreach_set("co", world.ravel())
    obj.data.update()
    return factor


def scale_chart(chart: list, factor: float, ground_offset: float = 0.0) -> list:
    """
    Scales a chart about the floor origin (to follow fit_height), keeping radii in proportion.

    :param chart: List of ChartBone.
    :param factor: Uniform scale.
    :param ground_offset: Metres added to every Z after scaling.
    :returns: A new list of ChartBone.
    """
    def scaled(point):
        return _point(point[0] * factor, point[1] * factor, point[2] * factor + ground_offset)

    return [ChartBone(bone.name, scaled(bone.head), scaled(bone.tail), bone.parent, bone.connected,
                      tuple(value * factor for value in bone.head_radius),
                      tuple(value * factor for value in bone.tail_radius), bone.deform)
            for bone in chart]


def symmetry_error(obj: bpy.types.Object, axis: int = 0) -> float:
    """
    Largest distance (metres) from any vertex's mirror image to the nearest vertex: 0 on a perfectly
    symmetric mesh. Check it before relying on mirror tools (weights, shape keys, Symmetrize).

    :param obj: Mesh object.
    :param axis: 0 = X, 1 = Y, 2 = Z.
    :returns: The worst mirror mismatch in metres.
    """
    from mathutils.kdtree import KDTree

    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    tree = KDTree(len(edit_mesh.verts))
    for vertex in edit_mesh.verts:
        tree.insert(vertex.co, vertex.index)
    tree.balance()
    worst = 0.0
    for vertex in edit_mesh.verts:
        mirrored = vertex.co.copy()
        mirrored[axis] = -mirrored[axis]
        worst = max(worst, tree.find(mirrored)[2])
    edit_mesh.free()
    return worst
