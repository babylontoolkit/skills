"""
bt-blender PBR materials: Principled BSDF materials wired the way the glTF exporter, BabylonJS and Unity read
them, a Cycles bake of any node material to base colour / ORM / normal textures with the right encodings, and
channel packing for each engine. Headless on Blender 5.3.

    import materials_pbr as pbr

    maps = pbr.bake_maps(obj, "build/textures", "Crate", size=1024, margin_pixels=8)
    material = pbr.textured_material("Crate", maps["base_color"], maps["orm"], maps["normal"])
    pbr.replace_materials(obj, material)
    pbr.save_png(pbr.unity_metallic_smoothness(maps["orm_pixels"]), "build/textures/Crate_MetallicSmoothness.png")

What is in it:
- colour: srgb_to_linear, linear_to_srgb (exact IEC 61966-2-1 curves, numpy);
- materials: principled_material (constant values, colours given in sRGB), textured_material (base colour sRGB,
  ORM Non-Color through Separate Color, occlusion through the glTF Material Output group, tangent-space normal
  map), gltf_material_output, replace_materials;
- baking: bake_maps (every channel through an Emission override and EMIT, normals through NORMAL, AO through
  AO; float targets, then 8-bit PNGs encoded here, so no colour management guesses), bake_channel;
- packing: pack_orm, unity_metallic_smoothness (URP / Built-in Metallic map), hdrp_mask_map, save_png,
  load_pixels.

Pixel arrays are (height, width, 4) float32, rows bottom-up as Blender stores them, values linear 0..1 unless a
name says sRGB.
"""
import os

import bpy
import numpy as np

# Image colour spaces on 5.3 (OpenColorIO names).
COLOR_SPACE_SRGB = "sRGB"
COLOR_SPACE_DATA = "Non-Color"

# The node group name and sockets the glTF exporter reads for occlusion (Blender manual, glTF 2.0 add-on).
GLTF_OUTPUT_GROUP = "glTF Material Output"
GLTF_OCCLUSION_SOCKET = "Occlusion"

# sRGB transfer function constants (IEC 61966-2-1).
SRGB_LINEAR_LIMIT = 0.0031308
SRGB_ENCODED_LIMIT = 0.04045
SRGB_SLOPE = 12.92
SRGB_GAMMA = 2.4
SRGB_OFFSET = 0.055

# Cycles samples per bake kind: emission and normals are exact at one sample per texel; AO is a Monte Carlo
# estimate and needs many.
EMIT_SAMPLES = 1
NORMAL_SAMPLES = 1
AO_SAMPLES = 128

# Flat tangent-space normal (+Z) and full occlusion, used when a channel is not baked.
FLAT_NORMAL = (0.5, 0.5, 1.0, 1.0)
NO_OCCLUSION = 1.0

# Node spacing for generated materials (cosmetic: the node editor layout).
NODE_COLUMN = 300
NODE_ROW = 280


# --- colour -----------------------------------------------------------------------------------------------------

def srgb_to_linear(values):
    """sRGB-encoded 0..1 values (a colour picker, a hex code / 255, a PNG byte / 255) to linear."""
    encoded = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    return np.where(encoded <= SRGB_ENCODED_LIMIT, encoded / SRGB_SLOPE,
                    ((encoded + SRGB_OFFSET) / (1.0 + SRGB_OFFSET)) ** SRGB_GAMMA)


def linear_to_srgb(values):
    """Linear 0..1 values to sRGB encoding (what a base colour or emissive PNG stores)."""
    linear = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    return np.where(linear <= SRGB_LINEAR_LIMIT, linear * SRGB_SLOPE,
                    (1.0 + SRGB_OFFSET) * linear ** (1.0 / SRGB_GAMMA) - SRGB_OFFSET)


# --- materials ----------------------------------------------------------------------------------------------------

def _principled(material: bpy.types.Material) -> bpy.types.Node:
    """The material's Principled BSDF (new materials on 5.3 already have one and a Material Output)."""
    node = next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if node is None:
        raise ValueError(f"material {material.name} has no Principled BSDF")
    return node


def _output(material: bpy.types.Material) -> bpy.types.Node:
    """The active Material Output node."""
    outputs = [node for node in material.node_tree.nodes if node.type == "OUTPUT_MATERIAL"]
    active = next((node for node in outputs if node.is_active_output), None)
    if active is None and not outputs:
        raise ValueError(f"material {material.name} has no Material Output")
    return active or outputs[0]


def principled_material(name: str, base_color_srgb=(0.8, 0.8, 0.8), metallic: float = 0.0, roughness: float = 0.5,
                        emission_srgb=None, emission_strength: float = 1.0, alpha: float = 1.0,
                        double_sided: bool = False) -> bpy.types.Material:
    """
    A constant-valued Principled BSDF material (replaces one of the same name). Colours are given as picked
    (sRGB, e.g. hex / 255) and converted to the linear values the sockets take; the glTF exporter writes the
    socket values as baseColorFactor / emissiveFactor, which glTF defines as linear.

    :param name: Material name.
    :param base_color_srgb: (r, g, b) sRGB 0..1.
    :param metallic: 0 for dielectrics, 1 for raw metal; avoid values between except on blends.
    :param roughness: 0 mirror .. 1 matte.
    :param emission_srgb: (r, g, b) sRGB 0..1, or None for no emission.
    :param emission_strength: Emission multiplier (exported through KHR_materials_emissive_strength above 1).
    :param alpha: Opacity; below 1 the material is set to blended rendering.
    :param double_sided: Render back faces (glTF doubleSided). Off by default: closed game meshes never show
        their insides, and a new Blender material is double-sided, which costs fill rate in the engine.
    :returns: The material.
    """
    old = bpy.data.materials.get(name)
    if old is not None:
        bpy.data.materials.remove(old)
    material = bpy.data.materials.new(name)
    material.use_backface_culling = not double_sided
    shader = _principled(material)
    shader.inputs["Base Color"].default_value = (*srgb_to_linear(base_color_srgb), 1.0)
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Alpha"].default_value = alpha
    if emission_srgb is not None:
        shader.inputs["Emission Color"].default_value = (*srgb_to_linear(emission_srgb), 1.0)
        shader.inputs["Emission Strength"].default_value = emission_strength
    if alpha < 1.0:
        material.surface_render_method = "BLENDED"
    return material


def gltf_material_output(material: bpy.types.Material) -> bpy.types.Node:
    """
    Adds (once) the custom node group the glTF exporter reads occlusion from: a group named
    "glTF Material Output" with a float input "Occlusion". Blender never renders it; it only carries the AO
    texture into the file's occlusionTexture.

    :returns: The group node in the material.
    """
    group = bpy.data.node_groups.get(GLTF_OUTPUT_GROUP)
    if group is None:
        group = bpy.data.node_groups.new(GLTF_OUTPUT_GROUP, "ShaderNodeTree")
        group.interface.new_socket(GLTF_OCCLUSION_SOCKET, in_out="INPUT", socket_type="NodeSocketFloat")
    tree = material.node_tree
    existing = next((node for node in tree.nodes if node.type == "GROUP" and node.node_tree == group), None)
    if existing is not None:
        return existing
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.location = (_output(material).location.x, _output(material).location.y - NODE_ROW)
    return node


def _image_node(tree, image_path: str, color_space: str, column: int, row: int) -> bpy.types.Node:
    """An Image Texture node loading `image_path` (reused if already loaded) in the given colour space."""
    image = bpy.data.images.load(os.path.abspath(image_path), check_existing=True)
    image.colorspace_settings.name = color_space
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.location = (column * NODE_COLUMN, row * NODE_ROW)
    return node


def textured_material(name: str, base_color_path: str, orm_path: str = None, normal_path: str = None,
                      emission_path: str = None, normal_strength: float = 1.0, uv_name: str = None,
                      double_sided: bool = False):
    """
    A Principled material on baked textures, wired so the glTF exporter writes a standard texture set:
    base colour sRGB -> baseColorTexture; ORM Non-Color -> Separate Color, G -> Roughness, B -> Metallic,
    R -> glTF Material Output "Occlusion" (exported as metallicRoughnessTexture and occlusionTexture on the
    SAME image: one texture, three channels); normal Non-Color -> Normal Map (tangent space) -> normalTexture.

    :param name: Material name (replaced if it exists).
    :param base_color_path: Base colour PNG (sRGB-encoded).
    :param orm_path: ORM PNG (R occlusion, G roughness, B metallic, linear), or None for constants.
    :param normal_path: Tangent-space normal PNG (+Y up, OpenGL), or None.
    :param emission_path: Emissive PNG (sRGB), or None.
    :param normal_strength: Normal Map strength (exported as normalTexture.scale).
    :param uv_name: UV map for the normal map's tangents (default: the render UV map).
    :param double_sided: Render back faces (glTF doubleSided); off for closed meshes.
    :returns: The material.
    """
    old = bpy.data.materials.get(name)
    if old is not None:
        bpy.data.materials.remove(old)
    material = bpy.data.materials.new(name)
    material.use_backface_culling = not double_sided
    tree = material.node_tree
    shader = _principled(material)
    links = tree.links
    base = _image_node(tree, base_color_path, COLOR_SPACE_SRGB, -3, 1)
    links.new(base.outputs["Color"], shader.inputs["Base Color"])
    if orm_path:
        orm = _image_node(tree, orm_path, COLOR_SPACE_DATA, -3, 0)
        split = tree.nodes.new("ShaderNodeSeparateColor")
        split.location = (-2 * NODE_COLUMN, 0)
        links.new(orm.outputs["Color"], split.inputs["Color"])
        links.new(split.outputs["Green"], shader.inputs["Roughness"])
        links.new(split.outputs["Blue"], shader.inputs["Metallic"])
        links.new(split.outputs["Red"], gltf_material_output(material).inputs[GLTF_OCCLUSION_SOCKET])
    if normal_path:
        normal = _image_node(tree, normal_path, COLOR_SPACE_DATA, -3, -1)
        normal_map = tree.nodes.new("ShaderNodeNormalMap")
        normal_map.location = (-NODE_COLUMN, -NODE_ROW)
        normal_map.space = "TANGENT"
        normal_map.uv_map = uv_name or ""
        normal_map.inputs["Strength"].default_value = normal_strength
        links.new(normal.outputs["Color"], normal_map.inputs["Color"])
        links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    if emission_path:
        emission = _image_node(tree, emission_path, COLOR_SPACE_SRGB, -3, -2)
        links.new(emission.outputs["Color"], shader.inputs["Emission Color"])
        shader.inputs["Emission Strength"].default_value = 1.0
    return material


def replace_materials(obj: bpy.types.Object, material: bpy.types.Material) -> None:
    """Puts one material in every face's place: one slot, so one draw call per mesh."""
    mesh = obj.data
    mesh.polygons.foreach_set("material_index", np.zeros(len(mesh.polygons), dtype=np.int32))
    mesh.materials.clear()
    mesh.materials.append(material)


# --- baking -----------------------------------------------------------------------------------------------------

def _scene_for_baking(samples: int) -> None:
    """Cycles on the CPU (headless-safe), with the sample count for this bake kind."""
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False


def _float_image(name: str, size: int) -> bpy.types.Image:
    """A float bake target. Non-Color, so Cycles writes the raw (linear) values and nothing is converted."""
    old = bpy.data.images.get(name)
    if old is not None:
        bpy.data.images.remove(old)
    image = bpy.data.images.new(name, size, size, alpha=True, float_buffer=True)
    image.colorspace_settings.name = COLOR_SPACE_DATA
    return image


def _with_target(obj: bpy.types.Object, image: bpy.types.Image) -> list:
    """Adds the target image node to every material slot and makes it the active node; returns the nodes."""
    targets = []
    for slot in obj.material_slots:
        if slot.material is None:
            continue
        tree = slot.material.node_tree
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        node.select = True
        tree.nodes.active = node
        targets.append((tree, node))
    return targets


def _emission_override(material: bpy.types.Material, channel: str):
    """
    Routes one Principled input (whatever feeds it, or its constant) through an Emission shader into the
    output, so an EMIT bake records it exactly, unlit. Returns an undo record for _restore().
    """
    tree = material.node_tree
    shader = _principled(material)
    output = _output(material)
    socket = shader.inputs[channel]
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.inputs["Strength"].default_value = 1.0
    if socket.is_linked:
        tree.links.new(socket.links[0].from_socket, emission.inputs["Color"])
    else:
        value = socket.default_value
        emission.inputs["Color"].default_value = tuple(value) if hasattr(value, "__len__") else (value, value, value, 1.0)
    previous = output.inputs["Surface"].links[0].from_socket if output.inputs["Surface"].is_linked else None
    tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    return tree, output, emission, previous


def _restore(record) -> None:
    """Undoes _emission_override."""
    tree, output, emission, previous = record
    tree.nodes.remove(emission)
    if previous is not None:
        tree.links.new(previous, output.inputs["Surface"])


def bake_channel(obj: bpy.types.Object, kind: str, size: int, margin_pixels: int, uv_name: str = None,
                 channel: str = None) -> np.ndarray:
    """
    Bakes one channel of the object's own materials into a float image and returns its pixels.

    :param obj: Mesh object with a non-overlapping UV map.
    :param kind: "EMIT_CHANNEL" (a Principled input through the Emission override; give `channel`), "NORMAL"
        (tangent space, +Y up) or "AO".
    :param size: Texture size in pixels (square).
    :param margin_pixels: Bake margin (edge padding) in pixels, extended from the island borders.
    :param uv_name: UV map to bake into (made active for the bake; default the active one).
    :param channel: Principled input name for EMIT_CHANNEL, e.g. "Base Color", "Roughness", "Metallic".
    :returns: (size, size, 4) float32 linear pixels.
    """
    layers = obj.data.uv_layers
    previous_uv = layers.active.name if layers.active else None
    if uv_name:
        layers.active = layers[uv_name]
    image = _float_image(f"_bake_{obj.name}_{kind}_{channel or ''}", size)
    targets = _with_target(obj, image)
    overrides = []
    try:
        if kind == "EMIT_CHANNEL":
            overrides = [_emission_override(slot.material, channel) for slot in obj.material_slots if slot.material]
            _scene_for_baking(EMIT_SAMPLES)
            bake_type = "EMIT"
        elif kind == "NORMAL":
            _scene_for_baking(NORMAL_SAMPLES)
            bake_type = "NORMAL"
        elif kind == "AO":
            _scene_for_baking(AO_SAMPLES)
            bake_type = "AO"
        else:
            raise ValueError(f"unknown bake kind {kind}")
        with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj],
                                       selected_editable_objects=[obj]):
            outcome = bpy.ops.object.bake(type=bake_type, normal_space="TANGENT", normal_r="POS_X",
                                          normal_g="POS_Y", normal_b="POS_Z", margin=margin_pixels,
                                          margin_type="EXTEND", use_clear=True, target="IMAGE_TEXTURES")
        if "FINISHED" not in outcome:
            raise RuntimeError(f"bake {bake_type} returned {outcome}")
        pixels = np.empty(size * size * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        return pixels.reshape(size, size, 4)
    finally:
        for record in overrides:
            _restore(record)
        for tree, node in targets:
            tree.nodes.remove(node)
        bpy.data.images.remove(image)
        if previous_uv:
            obj.data.uv_layers.active = obj.data.uv_layers[previous_uv]


def bake_maps(obj: bpy.types.Object, folder: str, prefix: str, size: int = 1024, margin_pixels: int = 16,
              uv_name: str = None, bake_ao: bool = False) -> dict:
    """
    Bakes the object's node materials into a glTF texture set and writes it as 8-bit PNGs:
    `<prefix>_BaseColor.png` (sRGB-encoded here), `<prefix>_ORM.png` (R occlusion, G roughness, B metallic,
    linear) and `<prefix>_Normal.png` (tangent space, +Y up, linear). Every channel is baked into a float image
    and encoded by this function, so the bytes on disk do not depend on colour management settings.

    :param obj: Mesh object, unwrapped without overlaps, with its materials assigned.
    :param folder: Output folder (created).
    :param prefix: File name prefix.
    :param size: Texture size.
    :param margin_pixels: Edge padding in pixels (16 at 2048, 8 at 1024, 4 at 512).
    :param uv_name: UV map to bake into.
    :param bake_ao: Bake ambient occlusion into R (slow: AO_SAMPLES per texel); otherwise R = 1 (none).
    :returns: {"base_color", "orm", "normal": paths, "orm_pixels", "base_color_linear": arrays}.
    """
    os.makedirs(folder, exist_ok=True)
    base_linear = bake_channel(obj, "EMIT_CHANNEL", size, margin_pixels, uv_name, "Base Color")
    roughness = bake_channel(obj, "EMIT_CHANNEL", size, margin_pixels, uv_name, "Roughness")[..., 0]
    metallic = bake_channel(obj, "EMIT_CHANNEL", size, margin_pixels, uv_name, "Metallic")[..., 0]
    occlusion = bake_channel(obj, "AO", size, margin_pixels, uv_name)[..., 0] if bake_ao else None
    normal = bake_channel(obj, "NORMAL", size, margin_pixels, uv_name)
    orm = pack_orm(occlusion, roughness, metallic)
    base_srgb = np.concatenate([linear_to_srgb(base_linear[..., :3]), np.ones(base_linear.shape[:2] + (1,))], axis=2)
    normal[..., 3] = 1.0
    paths = {"base_color": os.path.join(folder, f"{prefix}_BaseColor.png"),
             "orm": os.path.join(folder, f"{prefix}_ORM.png"),
             "normal": os.path.join(folder, f"{prefix}_Normal.png")}
    save_png(base_srgb, paths["base_color"])
    save_png(orm, paths["orm"])
    save_png(normal, paths["normal"])
    return {**paths, "orm_pixels": orm, "base_color_linear": base_linear}


# --- packing ----------------------------------------------------------------------------------------------------

def pack_orm(occlusion, roughness, metallic) -> np.ndarray:
    """
    glTF / BabylonJS ORM: R occlusion, G roughness, B metallic, A 1. Each input is a (height, width) array,
    or None (occlusion: 1, no darkening).
    """
    shape = np.shape(roughness)
    occlusion = np.full(shape, NO_OCCLUSION) if occlusion is None else occlusion
    return np.stack([occlusion, roughness, metallic, np.ones(shape)], axis=2).astype(np.float32)


def unity_metallic_smoothness(orm: np.ndarray) -> np.ndarray:
    """
    Unity URP / Built-in Lit "Metallic Map" from an ORM array: R metallic, G and B 0, A smoothness
    (1 - roughness; the material's Smoothness Source must be Metallic Alpha). Occlusion goes in its own map.
    """
    result = np.zeros_like(orm)
    result[..., 0] = orm[..., 2]
    result[..., 3] = 1.0 - orm[..., 1]
    return result


def hdrp_mask_map(orm: np.ndarray, detail_mask=None) -> np.ndarray:
    """Unity HDRP Lit "Mask Map": R metallic, G occlusion, B detail mask (default 1), A smoothness."""
    result = np.empty_like(orm)
    result[..., 0] = orm[..., 2]
    result[..., 1] = orm[..., 0]
    result[..., 2] = 1.0 if detail_mask is None else detail_mask
    result[..., 3] = 1.0 - orm[..., 1]
    return result


def save_png(pixels: np.ndarray, path: str) -> str:
    """
    Writes an (height, width, 4) array of 0..1 values as an 8-bit RGBA PNG, byte = round(value x 255), with no
    colour conversion: encode colour maps first (linear_to_srgb), leave data maps as they are.

    :returns: The path.
    """
    height, width = pixels.shape[:2]
    image = bpy.data.images.new(f"_save_{os.path.basename(path)}", width, height, alpha=True, float_buffer=False)
    image.colorspace_settings.name = COLOR_SPACE_DATA
    image.pixels.foreach_set(np.clip(pixels, 0.0, 1.0).astype(np.float32).ravel())
    image.filepath_raw = os.path.abspath(path)
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)
    return path


def load_pixels(path: str) -> np.ndarray:
    """Reads a PNG's stored values (bytes / 255, no colour conversion) as an (height, width, 4) array."""
    image = bpy.data.images.load(os.path.abspath(path), check_existing=False)
    image.colorspace_settings.name = COLOR_SPACE_DATA
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    return pixels.reshape(height, width, 4)
