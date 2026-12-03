"""
bt-blender Geometry Nodes builders: node groups for the procedural work game assets need, built with the
Blender 5.3 API, and the helpers to drive, measure and ship them headless.

    import geometry_nodes_builders as gn

    tree = gn.scatter_group()
    modifier = gn.add_modifier(ground, tree)
    gn.set_input(modifier, "Instances", rock_collection)
    gn.set_input(modifier, "Seed", 7)
    gn.set_input_attribute(modifier, "Density Mask", "scatter_mask")    # a vertex group or float attribute
    print(gn.instance_count(ground))

What is in it:
- building trees: new_geometry_group (interface sockets through `interface.new_socket`), add_node, link,
  input_identifiers;
- driving modifiers on 5.3: add_modifier, set_input (`modifier.properties.inputs.<identifier>.value`; the old
  `modifier["Socket_1"]` raises TypeError), set_input_attribute, node_warnings;
- ready groups: scatter_group (density per square metre x a 0..1 mask field, seeded, random pick from a
  collection, align to normal, random yaw and scale), sweep_group (a profile swept along a path with metre-based
  UVs: roads, rails, kerbs, cables), curve_array_group (instances every N metres along a curve: posts, sleepers,
  lamps);
- measuring: instance_count, instance_transforms (deterministic, sorted);
- shipping: realize_group, realize_to_mesh (apply with every instance realised; a plain apply drops them), instances_to_objects (linked duplicates
  under one parent: what the glTF exporter turns into EXT_mesh_gpu_instancing and Unity into shared meshes).

Every node and socket name used here was introspected on Blender 5.3.0. Node display names are stable
identifiers inside a tree only in English; the builders link by socket name on nodes they created themselves.
"""
import math

import bpy
from mathutils import Matrix

# Interface socket types by short name.
SOCKET_TYPES = {
    "GEOMETRY": "NodeSocketGeometry", "FLOAT": "NodeSocketFloat", "INT": "NodeSocketInt",
    "BOOL": "NodeSocketBool", "VECTOR": "NodeSocketVector", "OBJECT": "NodeSocketObject",
    "COLLECTION": "NodeSocketCollection", "MATERIAL": "NodeSocketMaterial", "ROTATION": "NodeSocketRotation",
}

# Gap between node columns when a builder lays out its tree (pure readability for people who open the file).
NODE_COLUMN_WIDTH = 220

# A full turn in radians, the upper bound of a random yaw.
FULL_TURN = 2.0 * math.pi

# Seed offsets so the scale, yaw and pick streams of one scatter are independent of each other.
SCALE_SEED_OFFSET = 1
YAW_SEED_OFFSET = 2
PICK_SEED_OFFSET = 3

# Instance indices are drawn from [0, this) and wrapped by Instance on Points onto the collection size.
PICK_INDEX_RANGE = 1 << 20

# XYZ Euler (radians) that turns Curve to Points' frame (Z = tangent) into the asset convention: -Y forward
# along the curve, +Z up. Derived from the measured frame and checked by re-measuring the instances.
CURVE_FRAME_TO_ASSET_EULER = (-math.pi / 2.0, 0.0, math.pi)


# --- building trees ------------------------------------------------------------------------------------------

def new_geometry_group(name: str, inputs: list, outputs=(("Geometry", "GEOMETRY"),)) -> bpy.types.GeometryNodeTree:
    """
    Creates (or clears and rebuilds) a Geometry Nodes group with its interface, ready to use as a modifier.

    :param name: Node group name. An existing group of that name is rebuilt in place, so a re-run of a build
        script never makes `.001` copies.
    :param inputs: [{"name", "type", "default"?, "min"?, "max"?, "field"?, "description"?}]; `type` is a key of
        SOCKET_TYPES; `field` True lets the input take a per-element attribute from the modifier.
    :param outputs: [(name, type)].
    :returns: The group, with a Group Input and a Group Output node.
    """
    tree = bpy.data.node_groups.get(name) or bpy.data.node_groups.new(name, "GeometryNodeTree")
    tree.nodes.clear()
    tree.interface.clear()
    tree.is_modifier = True
    for spec in inputs:
        socket = tree.interface.new_socket(spec["name"], in_out="INPUT", socket_type=SOCKET_TYPES[spec["type"]])
        if "default" in spec:
            socket.default_value = spec["default"]
        if "min" in spec:
            socket.min_value = spec["min"]
        if "max" in spec:
            socket.max_value = spec["max"]
        if spec.get("field"):
            socket.structure_type = "FIELD"
        if spec.get("description"):
            socket.description = spec["description"]
    for output_name, output_type in outputs:
        tree.interface.new_socket(output_name, in_out="OUTPUT", socket_type=SOCKET_TYPES[output_type])
    tree.nodes.new("NodeGroupInput").name = "Group Input"
    tree.nodes.new("NodeGroupOutput").name = "Group Output"
    return tree


def add_node(tree: bpy.types.NodeTree, node_type: str, column: int = 0, row: int = 0, **properties):
    """
    Adds a node and sets its properties (data_type, mode, operation, ...) before anything links to it, since
    those properties decide which sockets exist.

    :param tree: The node tree.
    :param node_type: bl_idname, e.g. "GeometryNodeDistributePointsOnFaces".
    :param column: Layout column (readability only).
    :param row: Layout row (readability only).
    :param properties: Node properties to set.
    :returns: The node.
    """
    node = tree.nodes.new(node_type)
    for key, value in properties.items():
        setattr(node, key, value)
    node.location = (column * NODE_COLUMN_WIDTH, -row * NODE_COLUMN_WIDTH * 0.8)
    return node


def _socket(sockets, name):
    """The enabled socket called `name` (disabled sockets of other modes share names), or an index."""
    if isinstance(name, int):
        return sockets[name]
    for socket in sockets:
        if socket.name == name and socket.enabled:
            return socket
    raise KeyError(f"no enabled socket '{name}'; have {[socket.name for socket in sockets if socket.enabled]}")


def link(tree: bpy.types.NodeTree, from_node, from_socket, to_node, to_socket) -> None:
    """
    Links an output to an input by socket name (or index).

    :raises KeyError: when either socket does not exist or is disabled.
    """
    tree.links.new(_socket(from_node.outputs, from_socket), _socket(to_node.inputs, to_socket))


def group_nodes(tree: bpy.types.NodeTree) -> tuple:
    """The (Group Input, Group Output) nodes of a group built by new_geometry_group."""
    return tree.nodes["Group Input"], tree.nodes["Group Output"]


def input_identifiers(tree: bpy.types.NodeTree) -> dict:
    """{interface input name: socket identifier}; the identifier is what the modifier stores values under."""
    return {item.name: item.identifier for item in tree.interface.items_tree
            if item.item_type == "SOCKET" and item.in_out == "INPUT"}


# --- driving modifiers ---------------------------------------------------------------------------------------

def add_modifier(obj: bpy.types.Object, tree: bpy.types.GeometryNodeTree, name=None) -> bpy.types.NodesModifier:
    """
    Adds a Geometry Nodes modifier running the group (or reuses the one of that name).

    :param obj: Mesh or curve object.
    :param tree: The node group.
    :param name: Modifier name (default the group's name).
    :returns: The modifier.
    """
    modifier_name = name or tree.name
    modifier = obj.modifiers.get(modifier_name) or obj.modifiers.new(modifier_name, "NODES")
    modifier.node_group = tree
    return modifier


def _input_item(modifier: bpy.types.NodesModifier, name: str):
    """The 5.3 modifier input item for an interface input name."""
    identifiers = input_identifiers(modifier.node_group)
    if name not in identifiers:
        raise KeyError(f"'{modifier.node_group.name}' has no input '{name}'; inputs: {sorted(identifiers)}")
    return getattr(modifier.properties.inputs, identifiers[name])


def set_input(modifier: bpy.types.NodesModifier, name: str, value) -> None:
    """
    Sets a modifier input to a value (5.3: `modifier.properties.inputs.<identifier>.value`).

    :param modifier: Geometry Nodes modifier.
    :param name: Interface input name.
    :param value: A number, vector, bool, or an ID (object, collection, material).
    """
    item = _input_item(modifier, name)
    if hasattr(item, "type") and item.type == "ATTRIBUTE":
        item.type = "VALUE"
    item.value = value
    modifier.id_data.update_tag()


def set_input_attribute(modifier: bpy.types.NodesModifier, name: str, attribute_name: str) -> None:
    """
    Feeds a field input from a named attribute of the object (a vertex group counts), e.g. a painted density
    mask. The input must have been created with `"field": True`.

    :param modifier: Geometry Nodes modifier.
    :param name: Interface input name.
    :param attribute_name: Vertex group or attribute on the modified object.
    """
    item = _input_item(modifier, name)
    item.type = "ATTRIBUTE"
    item.attribute_name = attribute_name
    modifier.id_data.update_tag()


def node_warnings(modifier: bpy.types.NodesModifier) -> list:
    """The modifier's node warnings after evaluation (a missing object, a wrong type); empty when clean."""
    bpy.context.evaluated_depsgraph_get()
    return [warning.message for warning in modifier.node_warnings]


# --- ready groups -------------------------------------------------------------------------------------------

def scatter_group(name: str = "BT_Scatter") -> bpy.types.GeometryNodeTree:
    """
    Scatters instances from a collection over the faces of the modified mesh.

    Inputs: Instances (collection; each direct child is one variant, picked at random per point), Density
    (points per square metre), Density Mask (0..1 field: a vertex group or attribute multiplies the density),
    Seed, Scale Min / Scale Max (uniform scale), Align To Normal (0 = upright, 1 = follows the surface),
    Random Yaw (spin about the instance's own up axis), Keep Surface (output the surface too), Realize
    (realise the instances into one mesh).

    Determinism: the points come from the seed and the mesh; scale, yaw and pick are hashed from each
    point's stable `id`, so the same seed on the same mesh gives the same placement on every run.

    :param name: Group name.
    :returns: The group.
    """
    tree = new_geometry_group(name, [
        {"name": "Geometry", "type": "GEOMETRY"},
        {"name": "Instances", "type": "COLLECTION", "description": "One variant per direct child object"},
        {"name": "Density", "type": "FLOAT", "default": 1.0, "min": 0.0, "description": "Points per square metre"},
        {"name": "Density Mask", "type": "FLOAT", "default": 1.0, "min": 0.0, "max": 1.0, "field": True},
        {"name": "Seed", "type": "INT", "default": 0},
        {"name": "Scale Min", "type": "FLOAT", "default": 0.8, "min": 0.001},
        {"name": "Scale Max", "type": "FLOAT", "default": 1.2, "min": 0.001},
        {"name": "Align To Normal", "type": "FLOAT", "default": 0.0, "min": 0.0, "max": 1.0},
        {"name": "Random Yaw", "type": "BOOL", "default": True},
        {"name": "Keep Surface", "type": "BOOL", "default": True},
        {"name": "Realize", "type": "BOOL", "default": False},
    ])
    group_input, group_output = group_nodes(tree)
    group_input.location = (-NODE_COLUMN_WIDTH, 0)

    density = add_node(tree, "ShaderNodeMath", 0, 1, operation="MULTIPLY")
    link(tree, group_input, "Density", density, 0)
    link(tree, group_input, "Density Mask", density, 1)
    distribute = add_node(tree, "GeometryNodeDistributePointsOnFaces", 1, 0, distribute_method="RANDOM")
    link(tree, group_input, "Geometry", distribute, "Mesh")
    link(tree, density, "Value", distribute, "Density")
    link(tree, group_input, "Seed", distribute, "Seed")

    rotation = _scatter_rotation(tree, group_input, distribute)
    scale = _seeded_random(tree, group_input, "FLOAT", SCALE_SEED_OFFSET, 2, 3)
    link(tree, group_input, "Scale Min", scale, "Min")
    link(tree, group_input, "Scale Max", scale, "Max")
    pick = _seeded_random(tree, group_input, "INT", PICK_SEED_OFFSET, 2, 4)
    pick.inputs["Min"].default_value = 0
    pick.inputs["Max"].default_value = PICK_INDEX_RANGE

    collection = add_node(tree, "GeometryNodeCollectionInfo", 1, 5, transform_space="ORIGINAL")
    link(tree, group_input, "Instances", collection, "Collection")
    collection.inputs["Separate Children"].default_value = True
    collection.inputs["Reset Children"].default_value = True

    instance = add_node(tree, "GeometryNodeInstanceOnPoints", 4, 0)
    link(tree, distribute, "Points", instance, "Points")
    link(tree, collection, "Instances", instance, "Instance")
    instance.inputs["Pick Instance"].default_value = True
    link(tree, pick, "Value", instance, "Instance Index")
    link(tree, rotation, "Rotation", instance, "Rotation")
    link(tree, scale, "Value", instance, "Scale")

    _finish_with_surface_and_realize(tree, group_input, group_output, instance, column=5)
    return tree


def _seeded_random(tree, group_input, data_type: str, seed_offset: int, column: int, row: int):
    """A Random Value node hashed from the point id and Seed + seed_offset (an independent stream)."""
    seed = add_node(tree, "ShaderNodeMath", column - 1, row, operation="ADD")
    link(tree, group_input, "Seed", seed, 0)
    seed.inputs[1].default_value = seed_offset
    random_value = add_node(tree, "FunctionNodeRandomValue", column, row, data_type=data_type)
    link(tree, seed, "Value", random_value, "Seed")
    return random_value


def _scatter_rotation(tree, group_input, distribute):
    """Rotation per point: up (Z) blended towards the surface normal, then a random spin about local Z."""
    align = add_node(tree, "FunctionNodeAlignRotationToVector", 2, 1, axis="Z", pivot_axis="AUTO")
    link(tree, group_input, "Align To Normal", align, "Factor")
    link(tree, distribute, "Normal", align, "Vector")
    yaw = _seeded_random(tree, group_input, "FLOAT", YAW_SEED_OFFSET, 2, 2)
    yaw_amount = add_node(tree, "ShaderNodeMath", 3, 2, operation="MULTIPLY")
    link(tree, yaw, "Value", yaw_amount, 0)
    link(tree, group_input, "Random Yaw", yaw_amount, 1)
    yaw.inputs["Max"].default_value = FULL_TURN
    yaw_vector = add_node(tree, "ShaderNodeCombineXYZ", 3, 3)
    link(tree, yaw_amount, "Value", yaw_vector, "Z")
    yaw_rotation = add_node(tree, "FunctionNodeEulerToRotation", 3, 4)
    link(tree, yaw_vector, "Vector", yaw_rotation, "Euler")
    spin = add_node(tree, "FunctionNodeRotateRotation", 4, 1, rotation_space="LOCAL")
    link(tree, align, "Rotation", spin, "Rotation")
    link(tree, yaw_rotation, "Rotation", spin, "Rotate By")
    return spin


def _finish_with_surface_and_realize(tree, group_input, group_output, instances_node, column: int) -> None:
    """Realize Instances (selection = the Realize input), joined with the source surface when kept."""
    realize = add_node(tree, "GeometryNodeRealizeInstances", column, 0)
    link(tree, instances_node, 0, realize, "Geometry")
    link(tree, group_input, "Realize", realize, "Selection")
    surface = add_node(tree, "GeometryNodeSwitch", column, 1, input_type="GEOMETRY")
    link(tree, group_input, "Keep Surface", surface, "Switch")
    link(tree, group_input, "Geometry", surface, "True")
    join = add_node(tree, "GeometryNodeJoinGeometry", column + 1, 0)
    link(tree, surface, "Output", join, "Geometry")
    link(tree, realize, "Geometry", join, "Geometry")
    group_output.location = ((column + 2) * NODE_COLUMN_WIDTH, 0)
    link(tree, join, "Geometry", group_output, "Geometry")


def sweep_group(name: str = "BT_Sweep") -> bpy.types.GeometryNodeTree:
    """
    Sweeps a profile curve along the modified path curve into a mesh with UVs in metres: roads, track
    surfaces, kerbs, rails, gutters, cables.

    Inputs: Profile (a curve object; its local X runs across the path, Y is up), Segment Length (metres
    between rings along the path; resample for even density instead of the curve's own resolution), Texture
    Length (metres of path per V tile), Up Is Z (orient the profile by world Z instead of minimum twist: keeps a
    road level on a curving, climbing path), Fill Caps, Shade Smooth.

    UVs: `UVMap` (corner domain) with U = the profile's own length in metres divided by Texture Length (so a
    6 m road and a 0.3 m kerb share one texel density), V = distance along the path / Texture Length.
    The path should be open; for a closed loop, open it at one point, sweep, then weld the two end rings
    (positions merge, the UVs keep their seam). Bank the road with the curve's tilt.

    :param name: Group name.
    :returns: The group.
    """
    tree = new_geometry_group(name, [
        {"name": "Geometry", "type": "GEOMETRY"},
        {"name": "Profile", "type": "OBJECT"},
        {"name": "Segment Length", "type": "FLOAT", "default": 1.0, "min": 0.01},
        {"name": "Texture Length", "type": "FLOAT", "default": 4.0, "min": 0.01},
        {"name": "Up Is Z", "type": "BOOL", "default": True},
        {"name": "Fill Caps", "type": "BOOL", "default": False},
        {"name": "Shade Smooth", "type": "BOOL", "default": True},
    ])
    group_input, group_output = group_nodes(tree)
    group_input.location = (-NODE_COLUMN_WIDTH, 0)

    resample = add_node(tree, "GeometryNodeResampleCurve", 0, 0)
    resample.inputs["Mode"].default_value = "Length"
    link(tree, group_input, "Geometry", resample, "Curve")
    link(tree, group_input, "Segment Length", resample, "Length")
    normal_z = add_node(tree, "GeometryNodeSetCurveNormal", 1, 0)
    normal_z.inputs["Mode"].default_value = "Z Up"
    choose_normal = add_node(tree, "GeometryNodeSwitch", 2, 0, input_type="GEOMETRY")
    link(tree, resample, "Curve", normal_z, "Curve")
    link(tree, group_input, "Up Is Z", choose_normal, "Switch")
    link(tree, resample, "Curve", choose_normal, "False")
    link(tree, normal_z, "Curve", choose_normal, "True")
    along = _store_spline_length(tree, choose_normal, "Output", "bt_path_length", column=3, row=0)

    profile_info = add_node(tree, "GeometryNodeObjectInfo", 0, 2, transform_space="ORIGINAL")
    link(tree, group_input, "Profile", profile_info, "Object")
    across = _store_spline_length(tree, profile_info, "Geometry", "bt_profile_length", column=3, row=2)

    sweep = add_node(tree, "GeometryNodeCurveToMesh", 5, 0)
    link(tree, along, "Geometry", sweep, "Curve")
    link(tree, across, "Geometry", sweep, "Profile Curve")
    link(tree, group_input, "Fill Caps", sweep, "Fill Caps")

    uv = _store_metre_uvs(tree, group_input, sweep, column=6)
    smooth = add_node(tree, "GeometryNodeSetShadeSmooth", 9, 0)
    link(tree, uv, "Geometry", smooth, "Mesh")
    link(tree, group_input, "Shade Smooth", smooth, "Shade Smooth")
    group_output.location = (10 * NODE_COLUMN_WIDTH, 0)
    link(tree, smooth, 0, group_output, "Geometry")
    return tree


def _store_spline_length(tree, source_node, source_socket, attribute: str, column: int, row: int):
    """Stores the length along each spline (metres from its start) as a point attribute."""
    parameter = add_node(tree, "GeometryNodeSplineParameter", column, row + 1)
    store = add_node(tree, "GeometryNodeStoreNamedAttribute", column + 1, row, data_type="FLOAT", domain="POINT")
    store.inputs["Name"].default_value = attribute
    link(tree, source_node, source_socket, store, "Geometry")
    link(tree, parameter, "Length", store, "Value")
    return store


def _store_metre_uvs(tree, group_input, sweep, column: int):
    """UVMap = (profile length, path length) / Texture Length, on face corners, from the stored attributes."""
    lengths = []
    for row, attribute in enumerate(("bt_profile_length", "bt_path_length")):
        read = add_node(tree, "GeometryNodeInputNamedAttribute", column, row + 1, data_type="FLOAT")
        read.inputs["Name"].default_value = attribute
        scaled = add_node(tree, "ShaderNodeMath", column + 1, row + 1, operation="DIVIDE")
        link(tree, read, "Attribute", scaled, 0)
        link(tree, group_input, "Texture Length", scaled, 1)
        lengths.append(scaled)
    combine = add_node(tree, "ShaderNodeCombineXYZ", column + 2, 1)
    link(tree, lengths[0], "Value", combine, "X")
    link(tree, lengths[1], "Value", combine, "Y")
    store = add_node(tree, "GeometryNodeStoreNamedAttribute", column + 2, 0, data_type="FLOAT2", domain="CORNER")
    store.inputs["Name"].default_value = "UVMap"
    link(tree, sweep, "Mesh", store, "Geometry")
    link(tree, combine, "Vector", store, "Value")
    return store


def curve_array_group(name: str = "BT_CurveArray") -> bpy.types.GeometryNodeTree:
    """
    Places one instance every Spacing metres along the modified curve, facing along it: fence posts, rail
    sleepers, lamp posts, barriers, bollards. A straight two-point curve makes a linear array.

    Inputs: Instance (object), Spacing (metres), Offset (metres sideways, along the curve normal: one side of a
    road), Up Is Z (keep instances upright on a climbing curve), Keep Curve (also output the curve), Realize.
    The instance's local -Y (the skill's forward) is turned to follow the curve.

    :param name: Group name.
    :returns: The group.
    """
    tree = new_geometry_group(name, [
        {"name": "Geometry", "type": "GEOMETRY"},
        {"name": "Instance", "type": "OBJECT"},
        {"name": "Spacing", "type": "FLOAT", "default": 2.0, "min": 0.01},
        {"name": "Offset", "type": "FLOAT", "default": 0.0},
        {"name": "Up Is Z", "type": "BOOL", "default": True},
        {"name": "Keep Surface", "type": "BOOL", "default": False},
        {"name": "Realize", "type": "BOOL", "default": False},
    ])
    group_input, group_output = group_nodes(tree)
    group_input.location = (-NODE_COLUMN_WIDTH, 0)

    normal_z = add_node(tree, "GeometryNodeSetCurveNormal", 0, 1)
    normal_z.inputs["Mode"].default_value = "Z Up"
    link(tree, group_input, "Geometry", normal_z, "Curve")
    choose_normal = add_node(tree, "GeometryNodeSwitch", 1, 0, input_type="GEOMETRY")
    link(tree, group_input, "Up Is Z", choose_normal, "Switch")
    link(tree, group_input, "Geometry", choose_normal, "False")
    link(tree, normal_z, "Curve", choose_normal, "True")
    points = add_node(tree, "GeometryNodeCurveToPoints", 2, 0, mode="LENGTH")
    link(tree, choose_normal, "Output", points, "Curve")
    link(tree, group_input, "Spacing", points, "Length")

    offset = _sideways_offset(tree, group_input, points, column=3)
    info = add_node(tree, "GeometryNodeObjectInfo", 3, 2, transform_space="ORIGINAL")
    info.inputs["As Instance"].default_value = True
    link(tree, group_input, "Instance", info, "Object")
    # Curve to Points' rotation maps local Z to the tangent and local X to the curve normal (measured on 5.3.0).
    # This local turn maps the asset's -Y forward onto the tangent and its +Z up onto the frame's up instead.
    forward_fix = add_node(tree, "FunctionNodeRotateRotation", 4, 1, rotation_space="LOCAL")
    link(tree, points, "Rotation", forward_fix, "Rotation")
    forward_fix.inputs["Rotate By"].default_value = CURVE_FRAME_TO_ASSET_EULER
    instance = add_node(tree, "GeometryNodeInstanceOnPoints", 5, 0)
    link(tree, offset, "Geometry", instance, "Points")
    link(tree, info, "Geometry", instance, "Instance")
    link(tree, forward_fix, "Rotation", instance, "Rotation")
    _finish_with_surface_and_realize(tree, group_input, group_output, instance, column=6)
    return tree


def _sideways_offset(tree, group_input, points, column: int):
    """Moves the points Offset metres along their curve normal (sideways for a Z-up frame)."""
    scale = add_node(tree, "ShaderNodeVectorMath", column, 1, operation="SCALE")
    link(tree, points, "Normal", scale, 0)
    link(tree, group_input, "Offset", scale, "Scale")
    move = add_node(tree, "GeometryNodeSetPosition", column, 0)
    link(tree, points, "Points", move, "Geometry")
    link(tree, scale, "Vector", move, "Offset")
    return move


# --- measuring ----------------------------------------------------------------------------------------------

def instance_count(obj: bpy.types.Object) -> int:
    """Number of top-level instances the object's evaluated geometry carries (0 once realised)."""
    geometry = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
    point_cloud = geometry.instances_pointcloud()
    return len(point_cloud.points) if point_cloud else 0


def instance_transforms(obj: bpy.types.Object) -> list:
    """
    Every instance the object generates, as (referenced data name, world matrix), sorted, so two runs can
    be compared value for value.

    :param obj: Object with a Geometry Nodes modifier.
    :returns: [(name, Matrix)], sorted by name and translation.
    """
    depsgraph = bpy.context.evaluated_depsgraph_get()
    found = []
    for instance in depsgraph.object_instances:
        if not instance.is_instance or instance.parent is None or instance.parent.original != obj:
            continue
        data = instance.object.data
        found.append((data.name if data else instance.object.name, instance.matrix_world.copy()))
    found.sort(key=lambda entry: (entry[0], tuple(round(value, 6) for value in entry[1].translation)))
    return found


# --- shipping -----------------------------------------------------------------------------------------------

def realize_group(name: str = "BT_Realize") -> bpy.types.GeometryNodeTree:
    """A group that only realises every instance (Group Input -> Realize Instances -> Group Output)."""
    existing = bpy.data.node_groups.get(name)
    if existing is not None:
        return existing
    tree = new_geometry_group(name, [{"name": "Geometry", "type": "GEOMETRY"}])
    group_in, group_out = group_nodes(tree)
    realize = add_node(tree, "GeometryNodeRealizeInstances", column=1)
    link(tree, group_in, "Geometry", realize, "Geometry")
    link(tree, realize, "Geometry", group_out, "Geometry")
    return tree


def realize_to_mesh(obj: bpy.types.Object) -> dict:
    """
    Bakes the whole modifier stack into the object's mesh with every instance realised (what an exporter that
    does not understand instances needs), and removes the modifiers. Measured on 5.3.0: applying a stack
    whose output still holds instances keeps only the mesh component and silently drops every instance, by
    `modifier_apply` (which applies one modifier at a time, so a Realize modifier further down comes too late)
    and by `meshes.new_from_object` alike. So a Realize Instances modifier goes on the end of the stack and the
    stack is evaluated once, as a whole.

    :param obj: Mesh object (curve objects: convert to mesh first).
    :returns: {"vertices", "faces"} after baking.
    """
    add_modifier(obj, realize_group(), name="Realize")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph), preserve_all_data_layers=True,
                                           depsgraph=depsgraph)
    previous = obj.data
    obj.modifiers.clear()
    obj.data = mesh
    mesh.name = previous.name
    if previous.users == 0:
        bpy.data.meshes.remove(previous)
    return {"vertices": len(mesh.vertices), "faces": len(mesh.polygons)}


def instances_to_objects(obj: bpy.types.Object, modifier_name: str, parent_name=None) -> dict:
    """
    Turns the object's instances into real objects that SHARE their mesh data (linked duplicates) under one
    new empty, and removes the modifier's instances from the source. This is the layout both engines want:
    the glTF exporter writes EXT_mesh_gpu_instancing for objects that share a mesh and a parent
    (`export_gpu_instances=True`; BabylonJS loads it as thin instances), and an FBX of linked duplicates
    imports into Unity as one mesh used by many renderers.

    :param obj: Object whose Geometry Nodes output is instances (Realize off).
    :param modifier_name: The modifier that makes the instances; it is removed afterwards, so the object keeps
        its own mesh (the surface) and the instances live on as objects.
    :param parent_name: Name of the new parent empty (default "<object>_Instances").
    :returns: {"parent", "objects", "meshes"}.
    """
    entries = instance_transforms(obj)
    parent = bpy.data.objects.new(parent_name or f"{obj.name}_Instances", None)
    for collection in obj.users_collection:
        collection.objects.link(parent)
    parent.matrix_world = Matrix.Identity(4)
    meshes = {}
    for index, (data_name, matrix) in enumerate(entries):
        mesh = meshes.get(data_name)
        if mesh is None:
            mesh = bpy.data.meshes.get(data_name)
            if mesh is None:
                raise KeyError(f"instance data '{data_name}' is not a mesh in this file")
            meshes[data_name] = mesh
        copy = bpy.data.objects.new(f"{data_name}_{index:04d}", mesh)
        for collection in obj.users_collection:
            collection.objects.link(copy)
        copy.parent = parent
        copy.matrix_world = matrix
    obj.modifiers.remove(obj.modifiers[modifier_name])
    bpy.context.view_layer.update()        # new objects join view_layer.objects (selection, export) on update
    return {"parent": parent.name, "objects": len(entries), "meshes": sorted(meshes)}
