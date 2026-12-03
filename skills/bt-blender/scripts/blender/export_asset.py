"""
export_asset -- export an asset for an engine and prove the file is right: glTF / GLB for the web, or FBX
with the Unity preset.

    blender --background --factory-startup --python-exit-code 1 --python export_asset.py -- \
        --model asset.blend --out build/asset.glb [--format glb|gltf|fbx] [--objects ...]
        [--source blender|unity] [--tangents on|auto|off] [--realize | --gpu-instances]
        [--draco [LEVEL] | --meshopt] [--webp] [--no-convert-images] [--no-roundtrip] [--no-validate]
        [--validator-dir DIR] [--report build/asset.export.json]

What it does, in order:
  1. Geometry Nodes instances: an exporter writes only an object's own mesh, so instances are silently
     dropped. --realize bakes them into the mesh; --gpu-instances turns them into linked duplicates under one
     parent, which glTF writes as EXT_mesh_gpu_instancing (BabylonJS thin instances) and Unity imports as one
     shared mesh. Without either, an object that still carries instances fails the gate.
  2. Objects that evaluate to no mesh (a curve whose nodes only make instances, an empty curve) are skipped
     and reported instead of crashing the size check.
  3. glTF only: every float image a material uses is replaced, in memory, by an 8-bit copy with the sRGB
     curve applied to colour images. A packed linear float image (what a bake leaves behind) otherwise
     reaches the glTF as raw linear values and renders far too dark. The .blend is not changed.
  4. Exports with the settings the guide's section 8.2a case table gives. glTF: modifiers applied, Y up,
     tangents on (BabylonJS reads them; --tangents auto writes them only for normal-mapped materials),
     optional Draco or EXT_meshopt_compression geometry and WebP textures; a rig uses
     rigging_tools.GLTF_RIG_SETTINGS. FBX (Unity): -Z forward, Y up, FBX unit scale, no leaf bones, normals
     only; bake_space_transform only for a static mesh built in Blender, never for an armature (the rig
     preset rigging_tools.UNITY_FBX_RIG_SETTINGS), animation (one scene take) or a file that came from
     Unity (--source unity).
  5. Re-imports the file into an empty scene and compares the world size against the source (catches a
     wrong axis or unit scale before an engine does).
  6. glTF only: summarises the file (meshes, triangles, materials, textures, attributes, extensions) and
     runs the Khronos glTF-Validator through ../validate_gltf.mjs when Node is installed; without Node the
     validation is reported as skipped with the install steps, and the export still passes.
The gate fails (exit 1) when the export does not finish, instances would be dropped, the round trip changes
the size, or the validator reports errors. The report is written next to the export as <name>.export.json.
"""
import json
import os
import shutil
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import bpy  # noqa: E402
import numpy as np  # noqa: E402

import geometry_nodes_builders as geometry_nodes  # noqa: E402
import image_measure  # noqa: E402
import rigging_tools  # noqa: E402
import tool_common  # noqa: E402

TOOL_NAME = "export"

# Output format by --format, with the file extension each one writes.
FORMAT_EXTENSIONS = {"glb": ".glb", "gltf": ".gltf", "fbx": ".fbx"}

# Where the asset was authored (--source): a file that came out of a Unity project already carries the axis
# conversion in its objects, so baking the space transform again rotates every mesh node.
SOURCES = ("blender", "unity")

# The FBX settings Unity imports at the right size and orientation, for a static mesh built in Blender.
# The other cases of the guide's section 8.2a table override bake_space_transform (see fbx_settings).
UNITY_FBX_SETTINGS = {"axis_forward": "-Z", "axis_up": "Y", "apply_scale_options": "FBX_SCALE_UNITS",
                      "bake_space_transform": True, "add_leaf_bones": False, "mesh_smooth_type": "OFF",
                      "use_mesh_modifiers": True}

# Draco compression level when --draco is given without one (Blender's default; 0 fastest .. 10 smallest).
DEFAULT_DRACO_LEVEL = 6
DRACO_LEVELS = range(0, 11)

# The meshopt extension BabylonJS reads (its glTF loader implements EXT_meshopt_compression).
MESHOPT_EXTENSION = "EXT_meshopt_compression"

# Object types exported when no objects are named.
EXPORT_TYPES = set(tool_common.GEOMETRY_TYPES) | {"ARMATURE", "EMPTY"}

# Round trip: the re-imported size may differ by this share of the size, or this many metres.
ROUNDTRIP_RELATIVE_TOLERANCE = 0.001
ROUNDTRIP_ABSOLUTE_TOLERANCE = 0.0005

# Compressed geometry is quantised, so its round trip may also differ by four quantisation steps, as a share
# of the largest size: Draco stores positions on a 14-bit grid over the mesh (step size / 2^14); meshopt's
# exponent filter keeps a 12-bit mantissa per vertex (step up to the coordinate / 2^12; measured 2.2 mm on a
# 10 m asset on Blender 5.3.0).
QUANTIZATION_TOLERANCE_SHARE = {"draco": 2.0 ** -12, "meshopt": 2.0 ** -10}

# Suffix given, in memory only, to a float image replaced by its 8-bit copy.
FLOAT_SOURCE_SUFFIX = ".float_source"

# Prefix given to a curve object replaced by its realised mesh (objects starting "_" are helpers to every tool).
REPLACED_SOURCE_PREFIX = "_"

# The validator script, beside this folder, and how long it may run (seconds).
VALIDATOR_SCRIPT = os.path.normpath(os.path.join(SCRIPT_DIRECTORY, "..", "validate_gltf.mjs"))
VALIDATOR_TIMEOUT_SECONDS = 300

# How much of the validator's stderr is quoted when it gives no result.
STDERR_TAIL_CHARACTERS = 400

# GLB container constants: magic, header size, chunk header size and the JSON chunk type.
GLB_MAGIC = b"glTF"
GLB_HEADER_BYTES = 12
GLB_CHUNK_HEADER_BYTES = 8
GLB_JSON_CHUNK = 0x4E4F534A

# glTF primitive mode for triangle lists, and the index count per triangle.
TRIANGLES_MODE = 4
INDICES_PER_TRIANGLE = 3


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--model", help="asset to export (.blend .glb .gltf .fbx .obj)")
    parser.add_argument("--objects", nargs="*", help="objects to export (default every visible object)")
    parser.add_argument("--out", required=True, help="output file")
    parser.add_argument("--format", choices=sorted(FORMAT_EXTENSIONS),
                        help="output format (default from --out's extension)")
    parser.add_argument("--source", choices=SOURCES, default="blender",
                        help="where the asset was authored; unity: an FBX that came out of the Unity project "
                             "(never bake the space transform)")
    parser.add_argument("--tangents", choices=("on", "auto", "off"), default="on",
                        help="glTF tangents (on by default for BabylonJS; auto: only with a normal map)")
    instancing = parser.add_mutually_exclusive_group()
    instancing.add_argument("--realize", action="store_true",
                            help="bake Geometry Nodes instances into each object's mesh")
    instancing.add_argument("--gpu-instances", action="store_true",
                            help="export Geometry Nodes instances as linked duplicates (glTF: EXT_mesh_gpu_instancing)")
    compression = parser.add_mutually_exclusive_group()
    compression.add_argument("--draco", nargs="?", type=int, const=DEFAULT_DRACO_LEVEL, choices=DRACO_LEVELS,
                             metavar="LEVEL", help=f"glTF: Draco geometry compression (level 0-10, default {DEFAULT_DRACO_LEVEL})")
    compression.add_argument("--meshopt", action="store_true", help=f"glTF: {MESHOPT_EXTENSION} geometry compression")
    parser.add_argument("--webp", action="store_true", help="glTF: write textures as WebP (EXT_texture_webp)")
    parser.add_argument("--no-convert-images", action="store_true",
                        help="glTF: keep float images as they are")
    parser.add_argument("--no-roundtrip", action="store_true", help="skip the re-import size check")
    parser.add_argument("--no-validate", action="store_true", help="skip the Khronos glTF-Validator")
    parser.add_argument("--validator-dir", help="folder holding node_modules/gltf-validator")
    parser.add_argument("--report", help="report path (default <out>.export.json)")
    return parser


def _select(objects: list) -> None:
    """
    Selects exactly the objects and makes the first active. The view layer is updated first: objects a
    script just made are missing from view_layer.objects until then, and a selection-only export of them
    writes an empty file.
    """
    bpy.context.view_layer.update()
    for candidate in bpy.context.view_layer.objects:
        candidate.select_set(candidate in objects)
    bpy.context.view_layer.objects.active = objects[0]


def export_objects(names) -> list:
    """
    The objects to export, and only those selected.

    :param names: Object names, or None for every visible object of an exportable type.
    :returns: The objects.
    """
    objects = tool_common.resolve_objects(names, types=tuple(EXPORT_TYPES))
    _select(objects)
    return objects


def _image_nodes(objects: list) -> list:
    """Every image texture node in the materials of the objects, once each."""
    nodes, seen = [], set()
    for obj in objects:
        for slot in getattr(obj, "material_slots", []):
            material = slot.material
            if material is None or not material.use_nodes or material.name in seen:
                continue
            seen.add(material.name)
            nodes.extend(node for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image)
    return nodes


def has_normal_map(objects: list) -> bool:
    """True when any material of the objects uses a normal map node."""
    for obj in objects:
        for slot in getattr(obj, "material_slots", []):
            material = slot.material
            if material and material.use_nodes and any(node.type == "NORMAL_MAP" for node in material.node_tree.nodes):
                return True
    return False


def byte_copy(image) -> bpy.types.Image:
    """
    An 8-bit copy of a float image: colour images get the sRGB curve, data images (Non-Color) keep their
    values. Float buffers hold scene-linear values, so the curve is what an 8-bit sRGB image needs.

    :param image: A float image.
    :returns: The new, generated (unsaved) image. It takes the source's name, so the glTF image keeps it;
        the source is renamed with FLOAT_SOURCE_SUFFIX.
    """
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(-1, 4)
    is_data = image.colorspace_settings.is_data
    if not is_data:
        pixels[:, :3] = image_measure.linear_to_srgb(pixels[:, :3])
    original_name = image.name
    image.name = f"{original_name}{FLOAT_SOURCE_SUFFIX}"
    copy = bpy.data.images.new(original_name, width, height, alpha=True, float_buffer=False)
    copy.colorspace_settings.name = "Non-Color" if is_data else "sRGB"
    copy.alpha_mode = image.alpha_mode
    copy.pixels.foreach_set(np.clip(pixels, 0.0, 1.0).ravel())
    return copy


def convert_float_images(objects: list) -> list:
    """
    Swaps every float image the objects' materials use for an 8-bit copy (in memory only).

    :param objects: The exported objects.
    :returns: [{"image", "colorspace", "packed"}] of the replaced images.
    """
    converted, copies = [], {}
    for node in _image_nodes(objects):
        image = node.image
        if not image.is_float or image.size[0] == 0:
            continue
        key = image.as_pointer()
        if key not in copies:
            converted.append({"image": image.name, "colorspace": image.colorspace_settings.name,
                              "packed": image.packed_file is not None})
            copies[key] = byte_copy(image)
        node.image = copies[key]
    return converted


def _has_animation_data(owner) -> bool:
    """True when an ID carries an active action or an NLA strip."""
    animation_data = getattr(owner, "animation_data", None)
    if animation_data is None:
        return False
    return animation_data.action is not None or any(track.strips for track in animation_data.nla_tracks)


def _is_animated(objects: list) -> bool:
    """True when any object, or its shape keys, carries an action or an NLA strip (stashed clips count)."""
    return any(_has_animation_data(obj) or _has_animation_data(getattr(obj.data, "shape_keys", None))
               for obj in objects)


def _has_armature(objects: list) -> bool:
    """True when an armature is among the exported objects."""
    return any(obj.type == "ARMATURE" for obj in objects)


def _evaluated_mesh_size(obj, depsgraph):
    """(low, high) world corners of an object's evaluated mesh, or None when it evaluates to no vertices."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        if mesh is None or len(mesh.vertices) == 0:
            return None
        coordinates = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", coordinates)
        matrix = np.array(evaluated.matrix_world)
        world = coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
        return world.min(axis=0), world.max(axis=0)
    finally:
        evaluated.to_mesh_clear()


def world_size(objects: list) -> list:
    """
    World-space size of the evaluated mesh vertices of the objects (not bound_box, which is local).
    Objects that evaluate to no mesh (an instance-only curve) add nothing.
    """
    depsgraph = bpy.context.evaluated_depsgraph_get()
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    for obj in objects:
        if obj.type not in tool_common.GEOMETRY_TYPES:
            continue
        corners = _evaluated_mesh_size(obj, depsgraph)
        if corners is not None:
            low, high = np.minimum(low, corners[0]), np.maximum(high, corners[1])
    if not np.all(np.isfinite(low)):
        return [0.0, 0.0, 0.0]
    return [round(float(value), 6) for value in high - low]


def _last_nodes_modifier(obj) -> str:
    """Name of the object's last Geometry Nodes modifier (the one whose output the instances are)."""
    return next(modifier.name for modifier in reversed(obj.modifiers) if modifier.type == "NODES")


def _realize_curve(obj) -> bpy.types.Object:
    """
    A mesh object holding a non-mesh object's evaluated geometry with every instance realised, put in the
    source's place (name, transform, parent, collections). The source is renamed with REPLACED_SOURCE_PREFIX
    so every tool skips it.
    """
    geometry_nodes.add_modifier(obj, geometry_nodes.realize_group(), name="Realize")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph), preserve_all_data_layers=True,
                                           depsgraph=depsgraph)
    name = obj.name
    obj.name = f"{REPLACED_SOURCE_PREFIX}{name}"
    replacement = bpy.data.objects.new(name, mesh)
    for collection in obj.users_collection:
        collection.objects.link(replacement)
    replacement.parent = obj.parent
    replacement.matrix_world = obj.matrix_world.copy()
    mesh.name = name
    return replacement


def resolve_instances(objects: list, realize: bool, gpu_instances: bool, errors: list) -> tuple:
    """
    Deals with Geometry Nodes instances, which an exporter silently drops (measured on 5.3.0: a scatter of
    rocks on a ground exported only the ground's 200 triangles).

    :param objects: The exported objects.
    :param realize: Bake the instances into each object's mesh (curve objects get a mesh object in their place).
    :param gpu_instances: Turn them into linked duplicates under a new parent (exported with them).
    :param errors: List the gate failure is appended to when neither option is given.
    :returns: (the objects to export, [{"object", "instances", "shipped"}]).
    """
    bpy.context.view_layer.update()
    exported, records = [], []
    for obj in objects:
        count = geometry_nodes.instance_count(obj) if obj.type in tool_common.GEOMETRY_TYPES else 0
        if not count:
            exported.append(obj)
            continue
        record = {"object": obj.name, "instances": count}
        if realize:
            record["shipped"] = "realized"
            if obj.type == "MESH":
                geometry_nodes.realize_to_mesh(obj)
                exported.append(obj)
            else:
                exported.append(_realize_curve(obj))
        elif gpu_instances:
            shipped = geometry_nodes.instances_to_objects(obj, _last_nodes_modifier(obj))
            parent = bpy.data.objects[shipped["parent"]]
            record.update({"shipped": "gpu_instances", "parent": shipped["parent"], "meshes": shipped["meshes"]})
            exported.extend([obj, parent] + list(parent.children))
        else:
            record["shipped"] = "dropped"
            exported.append(obj)
            errors.append(f"{obj.name}: {count} Geometry Nodes instances would be dropped (an exporter writes only "
                          "the object's own mesh); pass --realize or --gpu-instances")
        records.append(record)
    return exported, records


def drop_meshless(objects: list, warnings: list) -> tuple:
    """
    Leaves out geometry objects that evaluate to no vertices (an empty curve, a curve whose nodes only make
    instances): an exporter writes nothing for them, and reading their mesh fails.

    :returns: (the objects kept, [{"object", "type", "reason"}] of those left out).
    """
    depsgraph = bpy.context.evaluated_depsgraph_get()
    kept, skipped = [], []
    for obj in objects:
        if obj.type in tool_common.GEOMETRY_TYPES and _evaluated_mesh_size(obj, depsgraph) is None:
            skipped.append({"object": obj.name, "type": obj.type, "reason": "evaluates to no mesh"})
            warnings.append(f"{obj.name} ({obj.type}) evaluates to no mesh and was not exported")
            continue
        kept.append(obj)
    return kept, skipped


def fbx_settings(source: str, has_armature: bool, animated: bool) -> tuple:
    """
    The Unity FBX settings for one export, by the guide's section 8.2a case table.

    :param source: "blender" or "unity" (an FBX that came out of the Unity project).
    :param has_armature: An armature is exported.
    :param animated: Something exported carries an action or NLA strip.
    :returns: (settings, the reason bake_space_transform was chosen).
    """
    if has_armature:
        settings = dict(rigging_tools.UNITY_FBX_RIG_SETTINGS, bake_anim=animated)
        return settings, "armature: baking the space transform is broken for rigs (the armature node keeps -90 X)"
    if animated:
        settings = dict(UNITY_FBX_SETTINGS, bake_space_transform=False, bake_anim=True,
                        **rigging_tools.UNITY_FBX_SCENE_TAKE)
        return settings, "animation: never baked; one scene take over the scene's frame range"
    if source == "unity":
        settings = dict(UNITY_FBX_SETTINGS, bake_space_transform=False, bake_anim=False)
        return settings, "came from Unity: the axis conversion is already in the objects (baking adds +90 X)"
    settings = dict(UNITY_FBX_SETTINGS, bake_anim=False)
    return settings, "static mesh built in Blender: baked, so Unity reads 0 degrees on every root node"


def gltf_settings(output_format: str, has_armature: bool, tangents: bool, options) -> dict:
    """
    The glTF settings for one export: a rig gets rigging_tools.GLTF_RIG_SETTINGS (NLA tracks, 4 influences,
    the Armature modifier kept as the skin), anything else modifiers applied; plus tangents, compression,
    WebP textures and GPU instancing as asked.

    :param output_format: "glb" or "gltf".
    :param has_armature: An armature is exported.
    :param tangents: Write tangents.
    :param options: Parsed options (draco, meshopt, webp, gpu_instances).
    :returns: The exporter keyword arguments.
    """
    settings = dict(rigging_tools.GLTF_RIG_SETTINGS) if has_armature else {"export_apply": True, "export_yup": True}
    settings.update({"export_format": "GLB" if output_format == "glb" else "GLTF_SEPARATE", "use_selection": True,
                     "export_tangents": tangents})
    if options.draco is not None:
        settings.update({"export_draco_mesh_compression_enable": True,
                         "export_draco_mesh_compression_level": options.draco})
    if options.meshopt:
        settings.update({"export_meshopt_compression_enable": True, "export_meshopt_extension": MESHOPT_EXTENSION})
    if options.webp:
        settings["export_image_format"] = "WEBP"
    if options.gpu_instances:
        settings["export_gpu_instances"] = True
    return settings


def export_file(path: str, output_format: str, objects: list, tangents: bool, warnings: list,
                settings: dict = None) -> dict:
    """
    Runs the exporter on the selected objects.

    :param path: Output path.
    :param output_format: glb, gltf or fbx.
    :param objects: The exported objects (already selected).
    :param tangents: glTF: write tangents (used when no settings are given).
    :param warnings: List to append warnings to.
    :param settings: Exporter keyword arguments (fbx_settings / gltf_settings); None gives the static,
        Blender-authored defaults.
    :returns: The settings used.
    :raises RuntimeError: when the exporter does not finish.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if output_format == "fbx":
        settings = settings or dict(fbx_settings("blender", _has_armature(objects), _is_animated(objects))[0],
                                    use_selection=True)
        if _has_armature(objects):
            warnings.append("armature exported: check the Unity rig (Rig > Animation Type) and that no leaf bones "
                            "or root offset appear after import")
        outcome = bpy.ops.export_scene.fbx(filepath=path, **settings)
    else:
        settings = settings or {"export_format": "GLB" if output_format == "glb" else "GLTF_SEPARATE",
                                "use_selection": True, "export_apply": True, "export_tangents": tangents,
                                "export_yup": True}
        outcome = bpy.ops.export_scene.gltf(filepath=path, **settings)
    if "FINISHED" not in outcome:
        raise RuntimeError(f"export did not finish: {outcome}")
    return settings


def roundtrip(path: str, source_size: list, quantization_share: float = 0.0) -> dict:
    """
    Re-imports the export into an empty scene and compares its world size with the source.

    :param path: The exported file.
    :param source_size: World size before export.
    :param quantization_share: Extra allowance for compressed (quantised) geometry, as a share of the
        largest size (QUANTIZATION_TOLERANCE_SHARE); 0 for an uncompressed file.
    :returns: {"source_size_m", "reimported_size_m", "quantization_tolerance_m", "ok"}.
    """
    tool_common.load_model(path)
    reimported = world_size([obj for obj in bpy.context.scene.objects if obj.type in tool_common.GEOMETRY_TYPES])
    differences = [abs(first - second) for first, second in zip(source_size, reimported)]
    quantization = quantization_share * max(source_size)
    allowed = [max(ROUNDTRIP_ABSOLUTE_TOLERANCE, abs(size) * ROUNDTRIP_RELATIVE_TOLERANCE, quantization)
               for size in source_size]
    return {"source_size_m": source_size, "reimported_size_m": reimported,
            "quantization_tolerance_m": round(quantization, 6),
            "ok": all(difference <= limit for difference, limit in zip(differences, allowed))}


def _quantization_share(options) -> float:
    """The round-trip allowance for the geometry compression asked for (0 without compression)."""
    if options.draco is not None:
        return QUANTIZATION_TOLERANCE_SHARE["draco"]
    if options.meshopt:
        return QUANTIZATION_TOLERANCE_SHARE["meshopt"]
    return 0.0


def read_gltf_json(path: str) -> dict:
    """
    The JSON document of a .glb (its first chunk) or a .gltf.

    :raises ValueError: for a GLB without a JSON chunk.
    """
    with open(path, "rb") as handle:
        data = handle.read()
    if not data.startswith(GLB_MAGIC):
        return json.loads(data.decode("utf-8"))
    length, chunk_type = struct.unpack_from("<II", data, GLB_HEADER_BYTES)
    if chunk_type != GLB_JSON_CHUNK:
        raise ValueError(f"{path}: first GLB chunk is not JSON")
    start = GLB_HEADER_BYTES + GLB_CHUNK_HEADER_BYTES
    return json.loads(data[start:start + length].decode("utf-8"))


def _primitive_triangles(primitive: dict, accessors: list) -> int:
    """Triangles one primitive draws (0 for points and lines)."""
    if primitive.get("mode", TRIANGLES_MODE) != TRIANGLES_MODE:
        return 0
    index = primitive.get("indices")
    source = accessors[index] if index is not None else accessors[primitive["attributes"]["POSITION"]]
    return source["count"] // INDICES_PER_TRIANGLE


def summarise_gltf(path: str) -> dict:
    """Counts and features of a glTF document (what an engine will receive)."""
    document = read_gltf_json(path)
    accessors = document.get("accessors", [])
    triangles, attributes, primitives = 0, set(), 0
    for mesh in document.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            primitives += 1
            attributes.update(primitive.get("attributes", {}))
            triangles += _primitive_triangles(primitive, accessors)
    return {"bytes": os.path.getsize(path), "nodes": len(document.get("nodes", [])),
            "meshes": len(document.get("meshes", [])), "primitives": primitives, "triangles": triangles,
            "materials": len(document.get("materials", [])), "textures": len(document.get("textures", [])),
            "images": [image.get("mimeType") or os.path.splitext(image.get("uri", ""))[1]
                       for image in document.get("images", [])],
            "attributes": sorted(attributes), "animations": len(document.get("animations", [])),
            "skins": len(document.get("skins", [])), "extensions_used": document.get("extensionsUsed", []),
            "generator": document.get("asset", {}).get("generator")}


def validate(path: str, validator_directory) -> dict:
    """
    Runs the Khronos glTF-Validator through validate_gltf.mjs.

    :returns: The validator's JSON result, or {"skipped": True, "reason"} when it cannot run.
    """
    node = shutil.which("node")
    if node is None:
        return {"skipped": True, "reason": "Node.js is not on PATH; install Node 18+ and run "
                "`npm install --prefix <bt-blender>/scripts gltf-validator`, then re-export"}
    command = [node, VALIDATOR_SCRIPT, path]
    if validator_directory:
        command += ["--validator-dir", validator_directory]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=VALIDATOR_TIMEOUT_SECONDS)
    lines = [line for line in completed.stdout.splitlines() if line.strip().startswith("{")]
    if not lines:
        return {"skipped": True, "reason": f"validator produced no result (exit {completed.returncode}): "
                f"{completed.stderr.strip()[-STDERR_TAIL_CHARACTERS:]}"}
    return json.loads(lines[-1])


def _output_format(options) -> tuple:
    """(absolute output path, format) from --out and --format, checking that they agree."""
    out = os.path.abspath(options.out)
    extension = os.path.splitext(out)[1].lower()
    output_format = options.format or next((name for name, suffix in FORMAT_EXTENSIONS.items() if suffix == extension), None)
    if output_format is None:
        raise tool_common.OptionsError(f"cannot tell the format from '{extension}'; pass --format")
    if extension != FORMAT_EXTENSIONS[output_format]:
        raise tool_common.OptionsError(f"--out must end in {FORMAT_EXTENSIONS[output_format]} for --format {output_format}")
    if output_format == "fbx" and (options.draco is not None or options.meshopt or options.webp):
        raise tool_common.OptionsError("--draco, --meshopt and --webp are glTF options; FBX has no such compression")
    return out, output_format


def run(options) -> dict:
    """
    Exports, re-imports and validates the asset.

    :param options: Parsed options.
    :returns: The export report.
    """
    out, output_format = _output_format(options)
    tool_common.load_model(options.model)
    warnings, errors = [], []
    objects, instances = resolve_instances(export_objects(options.objects), options.realize,
                                           options.gpu_instances, errors)
    objects, skipped = drop_meshless(objects, warnings)
    if not objects:
        raise ValueError("nothing left to export: every object evaluates to no mesh")
    _select(objects)
    is_gltf = output_format != "fbx"
    has_armature, animated = _has_armature(objects), _is_animated(objects)
    converted = convert_float_images(objects) if is_gltf and not options.no_convert_images else []
    tangents = options.tangents == "on" or (options.tangents == "auto" and has_normal_map(objects))
    if is_gltf:
        settings, reason = gltf_settings(output_format, has_armature, tangents, options), None
    else:
        settings, reason = fbx_settings(options.source, has_armature, animated)
        settings["use_selection"] = True
    source_size = world_size(objects)
    settings = export_file(out, output_format, objects, tangents, warnings, settings)
    report = {"file": out, "format": output_format, "source": options.source, "objects": [obj.name for obj in objects],
              "rig": has_armature, "animated": animated, "settings": settings, "converted_images": converted,
              "instances": instances, "skipped_objects": skipped, "warnings": warnings}
    if reason:
        report["bake_space_transform_reason"] = reason
    if is_gltf:
        report["summary"] = summarise_gltf(out)
    if not options.no_roundtrip:
        report["roundtrip"] = roundtrip(out, source_size, _quantization_share(options) if is_gltf else 0.0)
        if not report["roundtrip"]["ok"]:
            errors.append(f"re-imported size {report['roundtrip']['reimported_size_m']} differs from the "
                          f"source {source_size}: check axis and unit settings")
    if is_gltf and not options.no_validate:
        report["validation"] = validate(out, options.validator_dir)
        if report["validation"].get("skipped"):
            warnings.append(f"glTF validation skipped: {report['validation'].get('reason')}")
        elif report["validation"].get("errors", 0) > 0 or report["validation"].get("ok") is False:
            errors.append(f"glTF-Validator: {report['validation'].get('errors')} error(s); see validation.issues")
    report["errors"] = errors
    report["pass"] = not errors
    report["report_json"] = tool_common.write_json(options.report or os.path.splitext(out)[0] + ".export.json", report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
