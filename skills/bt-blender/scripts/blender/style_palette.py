"""
bt-blender style palette: the low-poly palette-atlas look (one small texture of flat colour cells, one
material, one draw per asset) and a value check for a palette, headless.

    import style_palette as palette

    image = palette.palette_image("Palette_Kit", colours, path="/absolute/path/palette.png")
    material = palette.palette_material("Kit_Palette", image)
    palette.paint_faces(obj, faces, colour_index=3)
    palette.flat_shade(obj)
    print(palette.value_report(colours))

Every asset of a style shares the same atlas layout, so swapping the image re-skins the whole kit, and
any number of assets draw with one material. Faces are mapped into a cell's middle half, so filtering and
mip-mapping never pull in a neighbouring colour.
"""
import math

import bpy
import numpy as np

# Pixels per colour cell, and cells per atlas row (8 x 8 cells of 4 px = a 32 px atlas).
CELL_PIXELS = 4
ATLAS_COLUMNS = 8

# Share of a cell's width a painted face's UVs may use (centred), so bilinear filtering stays inside it.
CELL_USE = 0.5

# CIE L* constants (D65): the linear-light threshold and the cube-root branch.
LSTAR_EPSILON = 216.0 / 24389.0
LSTAR_KAPPA = 24389.0 / 27.0

# A face normal with a Z component above this is near vertical, so its UV frame uses X instead of Z.
NEAR_VERTICAL_Z = 0.9

# Smallest face extent the UV scaling divides by, so a degenerate face cannot divide by zero.
MINIMUM_EXTENT = 1e-9

# Rec. 709 luminance weights of linear red, green and blue.
LUMINANCE_WEIGHTS = (0.2126, 0.7152, 0.0722)


def _srgb_to_linear(channel: float) -> float:
    """One sRGB channel (0..1) to linear light."""
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def lightness(colour: tuple) -> float:
    """
    Perceived lightness L* (0 black .. 100 white) of an sRGB colour: the 'value' an artist means.

    :param colour: (r, g, b) in sRGB 0..1.
    :returns: L*.
    """
    luminance = sum(weight * _srgb_to_linear(channel) for weight, channel in zip(LUMINANCE_WEIGHTS, colour))
    return 116.0 * luminance ** (1.0 / 3.0) - 16.0 if luminance > LSTAR_EPSILON else luminance * LSTAR_KAPPA


def value_report(colours: list, focal_indices=(), minimum_focal_contrast: float = 20.0) -> dict:
    """
    The value structure of a palette: lightness of every colour, the spread, and whether each focal colour
    (gameplay pickups, the player, hazards) stands at least `minimum_focal_contrast` L* away from every
    non-focal colour that covers large areas. A palette that only reads in colour fails the greyscale test.

    :param colours: [(r, g, b)] sRGB 0..1.
    :param focal_indices: Indices of the colours that must pop.
    :param minimum_focal_contrast: Required L* distance of focal colours from the rest.
    :returns: {"lightness", "spread", "focal": [{"index", "closest_other", "contrast", "ok"}], "pass"}.
    """
    values = [round(lightness(colour), 1) for colour in colours]
    others = [value for index, value in enumerate(values) if index not in focal_indices]
    focal = []
    for index in focal_indices:
        closest = min(others, key=lambda other: abs(other - values[index])) if others else values[index]
        contrast = abs(closest - values[index])
        focal.append({"index": index, "closest_other": closest, "contrast": round(contrast, 1), "ok": contrast >= minimum_focal_contrast})
    return {"lightness": values, "spread": round(max(values) - min(values), 1), "focal": focal,
            "pass": all(entry["ok"] for entry in focal)}


def palette_image(name: str, colours: list, path=None, cell_pixels: int = CELL_PIXELS,
                  columns: int = ATLAS_COLUMNS) -> bpy.types.Image:
    """
    A palette atlas: one flat cell per colour, row 0 at the bottom (UV V up). Save it as PNG and give the
    engine texture point (nearest) filtering, or keep the cells at least 4 px so linear filtering of the
    middle half never blends neighbours.

    :param name: Image name.
    :param colours: [(r, g, b)] sRGB 0..1; at most columns x columns.
    :param path: Optional PNG path to save to.
    :param cell_pixels: Pixels per cell side.
    :param columns: Cells per row (the atlas is square).
    :returns: The image.
    :raises ValueError: when there are more colours than cells.
    """
    if len(colours) > columns * columns:
        raise ValueError(f"{len(colours)} colours do not fit {columns} x {columns} cells")
    size = columns * cell_pixels
    pixels = np.ones((size, size, 4), dtype=np.float32)
    for index, colour in enumerate(colours):
        row, column = divmod(index, columns)
        pixels[row * cell_pixels:(row + 1) * cell_pixels, column * cell_pixels:(column + 1) * cell_pixels, :3] = colour
    image = bpy.data.images.new(name, size, size, alpha=False)
    image.pixels.foreach_set(pixels.ravel())
    if path:
        image.filepath_raw = path
        image.file_format = "PNG"
        image.save()
    return image


def palette_material(name: str, image: bpy.types.Image, roughness: float = 0.8) -> bpy.types.Material:
    """
    The one material every palette-painted asset shares: the atlas into Base Color with closest-pixel
    interpolation, no metal, one roughness.

    :param name: Material name.
    :param image: The palette atlas.
    :param roughness: Roughness for the whole style (stylised palettes usually read best matte, 0.6-0.9).
    :returns: The material.
    """
    material = bpy.data.materials.new(name)
    tree = material.node_tree
    shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image, texture.interpolation = image, "Closest"
    tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = 0.0
    return material


def paint_faces(obj: bpy.types.Object, face_indices, colour_index: int, columns: int = ATLAS_COLUMNS,
                uv_name: str = "UVMap") -> None:
    """
    Paints faces one palette colour by mapping their UVs into the middle half of that colour's cell
    (each face keeps its own shape, scaled down, so no UV face has zero area).

    :param obj: Mesh object.
    :param face_indices: Faces to paint (any iterable of indices).
    :param colour_index: Palette cell.
    :param columns: Cells per atlas row (must match palette_image).
    :param uv_name: UV map, created if missing.
    """
    mesh = obj.data
    layer = mesh.uv_layers.get(uv_name) or mesh.uv_layers.new(name=uv_name)
    row, column = divmod(colour_index, columns)
    cell = 1.0 / columns
    centre = np.array([(column + 0.5) * cell, (row + 0.5) * cell])
    for index in face_indices:
        polygon = mesh.polygons[index]
        normal = np.array(polygon.normal)
        tangent = np.cross(normal, [0.0, 0.0, 1.0] if abs(normal[2]) < NEAR_VERTICAL_Z else [1.0, 0.0, 0.0])
        tangent /= np.linalg.norm(tangent)
        bitangent = np.cross(normal, tangent)
        corners = np.array([[np.dot(mesh.vertices[mesh.loops[loop].vertex_index].co, axis) for axis in (tangent, bitangent)]
                            for loop in polygon.loop_indices])
        corners -= corners.mean(axis=0)
        reach = max(float(np.abs(corners).max()), MINIMUM_EXTENT)
        for loop, corner in zip(polygon.loop_indices, corners):
            layer.data[loop].uv = tuple(centre + corner / reach * cell * CELL_USE / 2.0)


def flat_shade(obj: bpy.types.Object) -> int:
    """
    The faceted low-poly look: every face flat-shaded. Each face then needs its own vertices on export
    (a flat-shaded mesh ships about 3-4x the vertices of a smooth one), which is the price of the style.

    :param obj: Mesh object.
    :returns: Faces set flat.
    """
    mesh = obj.data
    mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons))
    mesh.update()
    return len(mesh.polygons)


def silhouette_pixel_height(asset_height: float, distance: float, vertical_fov_degrees: float, screen_height: int) -> float:
    """
    How many pixels tall an asset is on screen: what review-render's --pixel-height should be. A feature
    has to be about 10 px or more at this size to read; below that it belongs in the texture or nowhere.

    :param asset_height: The asset's height in metres.
    :param distance: Camera distance, metres.
    :param vertical_fov_degrees: Camera vertical field of view.
    :param screen_height: Screen height in pixels.
    :returns: On-screen height in pixels.
    """
    visible_height = 2.0 * distance * math.tan(math.radians(vertical_fov_degrees) / 2.0)
    return asset_height / visible_height * screen_height
