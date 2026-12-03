"""
bt-blender UV layout: seams, unwraps, packing in pixels, texel density, lightmap UVs, and the measurements
that prove a layout is shippable, all headless on Blender 5.3.

    import uv_layout

    uv_layout.mark_seams_from_sharp(obj)                           # every hard edge is a seam
    uv_layout.unwrap(obj, texture_size=2048, margin_pixels=16)     # angle-based, from the marked seams
    uv_layout.set_texel_density(obj, 512, 2048)                    # 512 px per metre on every island
    uv_layout.pack(obj, 2048, margin_pixels=16, scale=False)       # arrange without rescaling
    uv_layout.add_lightmap_uv(obj, lightmap_size=512, margin_pixels=4)
    print(uv_layout.texel_density(obj, 2048), uv_layout.overlap(obj, "UVLightmap", 1024))

What is in it:
- seams and unwraps: mark_seams_from_sharp, unwrap (ANGLE_BASED / CONFORMAL / MINIMUM_STRETCH from seams),
  box_project (world-scale planar UVs for tiling and trim materials);
- packing: pack (margins given in pixels at the texture size), add_lightmap_uv (a second, non-overlapping
  map for baked lighting; Unity reads it as Mesh.uv2, glTF as TEXCOORD_1; the one lightmap helper of the
  skill: environment_kit.lightmap_uv calls it);
- measuring: islands, texel_density (px per metre per island), set_texel_density, overlap (texels claimed by
  two islands), self_overlap (texels claimed by two triangles, folds inside an island included),
  island_gap_pixels, bounds.

The UV operators act on the active UV map in Edit Mode; every function here sets that up itself (full context
override) and restores the active map. Measurements read mesh data only.
"""
import math

import bmesh
import bpy
import numpy as np

# Default unwrap angle for seams from hard edges: edges sharper than this between faces become seams.
DEFAULT_SEAM_ANGLE_DEGREES = 60.0

# Two corners share a UV island when their UVs differ by less than this (UV units).
UV_WELD_TOLERANCE = 1e-6

# Faces with less world area than this (square metres) are left out of density statistics.
MINIMUM_WORLD_AREA = 1e-12

# Largest search, in pixels, for the closest gap between two islands.
MAXIMUM_GAP_SEARCH_PIXELS = 64

# How add_lightmap_uv makes its islands: "copy" the first map's islands, "smart" project them from the faces,
# or "auto" (copy, and fall back to smart when the copied layout overlaps itself, as a tiling UV0 does).
LIGHTMAP_METHODS = ("auto", "copy", "smart")

# Smart UV Project angle for lightmap islands (degrees): splits a box at its corners, keeps a flat run whole.
LIGHTMAP_SMART_ANGLE_DEGREES = 66.0

# Packing shape of the quick probe pack "auto" gives the copied layout before it measures the folds, so a
# layout it then throws away never gets the slow pack: on an 8-face L piece (Blender 5.3.0) CONCAVE took
# 17.9 s on the folded copy and 6.3 s on the smart islands; AABB took under 0.01 s on either.
LIGHTMAP_PROBE_SHAPE = "AABB"


# --- context helpers ------------------------------------------------------------------------------------------

class _EditUV:
    """Context manager: the object alone in Edit Mode, all faces selected, with `uv_name` the active UV map."""

    def __init__(self, obj: bpy.types.Object, uv_name=None):
        """:param obj: Mesh object. :param uv_name: UV map to act on (created if missing), or None for the active one."""
        self.obj = obj
        self.uv_name = uv_name
        self.previous_active = None
        self.override = None

    def __enter__(self):
        """Selects the object, activates the UV map and enters Edit Mode with every face selected."""
        layers = self.obj.data.uv_layers
        self.previous_active = layers.active.name if layers.active else None
        if self.uv_name:
            layer = layers.get(self.uv_name) or layers.new(name=self.uv_name)
            layers.active = layer
        elif not layers:
            layers.new(name="UVMap")
        view_layer = bpy.context.view_layer
        for candidate in view_layer.objects:
            candidate.select_set(candidate == self.obj)
        view_layer.objects.active = self.obj
        self.override = bpy.context.temp_override(object=self.obj, active_object=self.obj,
                                                  selected_objects=[self.obj], selected_editable_objects=[self.obj])
        self.override.__enter__()
        _check(bpy.ops.object.mode_set(mode="EDIT"), "mode_set EDIT")
        _check(bpy.ops.mesh.select_all(action="SELECT"), "select_all")
        _check(bpy.ops.uv.select_all(action="SELECT"), "uv select_all")
        return self

    def __exit__(self, *exception):
        """Returns to Object Mode and restores the previously active UV map."""
        bpy.ops.object.mode_set(mode="OBJECT")
        self.override.__exit__(*exception)
        if self.previous_active and self.previous_active in self.obj.data.uv_layers:
            self.obj.data.uv_layers.active = self.obj.data.uv_layers[self.previous_active]
        return False


def _check(outcome: set, what: str) -> None:
    """Raises when an operator did not finish (operators return CANCELLED instead of raising)."""
    if "FINISHED" not in outcome:
        raise RuntimeError(f"{what} returned {outcome}")


# --- seams and unwraps ----------------------------------------------------------------------------------------

def mark_seams_from_sharp(obj: bpy.types.Object, angle_degrees=DEFAULT_SEAM_ANGLE_DEGREES) -> int:
    """
    Marks a UV seam on every edge that is shaded hard: edges already marked sharp, edges whose faces meet at
    more than `angle_degrees` (None: marked sharp edges only), and open boundaries. A tangent-space normal map
    needs a UV split wherever the vertex normals split, or the bake shows seams and gradients.

    :param obj: Mesh object.
    :param angle_degrees: Dihedral limit, or None.
    :returns: Number of seam edges.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    limit = None if angle_degrees is None else math.radians(angle_degrees)
    count = 0
    for edge in edit_mesh.edges:
        is_seam = not edge.smooth or len(edge.link_faces) != 2
        if limit is not None and len(edge.link_faces) == 2:
            is_seam = is_seam or edge.calc_face_angle(0.0) > limit
        edge.seam = is_seam
        count += is_seam
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    return count


def unwrap(obj: bpy.types.Object, texture_size: int = 2048, margin_pixels: float = 16.0, method: str = "ANGLE_BASED",
           uv_name=None) -> None:
    """
    Unwraps from the marked seams, then packs. ANGLE_BASED suits hard surface, CONFORMAL keeps straight
    edges straighter, MINIMUM_STRETCH (SLIM) gives the least area distortion on organic shapes.

    :param obj: Mesh object with seams marked.
    :param texture_size: Texture width in pixels the margin is measured at.
    :param margin_pixels: Margin around each island in pixels (islands end about twice this apart).
    :param method: Unwrap method.
    :param uv_name: UV map (default the active one).
    """
    with _EditUV(obj, uv_name):
        _check(bpy.ops.uv.unwrap(method=method, fill_holes=True, correct_aspect=True, margin_method="FRACTION",
                                 margin=margin_pixels / texture_size), "uv.unwrap")
    pack(obj, texture_size, margin_pixels, uv_name=uv_name)


def box_project(obj: bpy.types.Object, metres_per_tile: float, uv_name: str = "UVMap") -> None:
    """
    World-scale planar UVs: each face is projected along its dominant normal axis, one UV unit per
    `metres_per_tile` metres. Walls get V up (world Z). Every object projected this way has the same texel
    density, which is what tiling and trim-sheet materials need; UVs run past 0..1 by design.

    :param obj: Mesh object (its world transform is applied to the projection).
    :param metres_per_tile: Metres per UV unit.
    :param uv_name: UV map to write (created if missing).
    """
    mesh = obj.data
    layer = mesh.uv_layers.get(uv_name) or mesh.uv_layers.new(name=uv_name)
    matrix = obj.matrix_world
    normal_matrix = matrix.to_3x3().inverted_safe().transposed()
    for polygon in mesh.polygons:
        normal = (normal_matrix @ polygon.normal).normalized()
        axis = max(range(3), key=lambda index: abs(normal[index]))
        for loop_index in polygon.loop_indices:
            world = matrix @ mesh.vertices[mesh.loops[loop_index].vertex_index].co
            layer.data[loop_index].uv = _planar_uv(world, normal, axis, metres_per_tile)


def _planar_uv(world, normal, axis: int, metres_per_tile: float) -> tuple:
    """UV of a world point on a face whose dominant normal axis is `axis` (0 X, 1 Y, 2 Z)."""
    if axis == 2:
        return (world.x / metres_per_tile, world.y * math.copysign(1.0, normal.z) / metres_per_tile)
    if axis == 0:
        return (world.y * math.copysign(1.0, normal.x) / metres_per_tile, world.z / metres_per_tile)
    return (-world.x * math.copysign(1.0, normal.y) / metres_per_tile, world.z / metres_per_tile)


# --- packing --------------------------------------------------------------------------------------------------

def pack(obj: bpy.types.Object, texture_size: int, margin_pixels: float, uv_name=None, scale: bool = True,
         rotate: bool = True, shape: str = "CONCAVE") -> None:
    """
    Packs the islands into 0..1 with a margin given in pixels at the texture size (FRACTION margin: a fixed
    share of the UV square, whatever the island scale). The margin is per island side, so neighbouring
    islands end up about twice `margin_pixels` apart and the outer islands `margin_pixels` from the border:
    pass the bake padding, and the gutter between islands comes out at twice it.

    :param obj: Mesh object.
    :param texture_size: Texture width in pixels.
    :param margin_pixels: Margin around each island in pixels.
    :param uv_name: UV map (default the active one).
    :param scale: Scale the islands to fill the square (False keeps a texel density set beforehand).
    :param rotate: Allow quarter turns (texel rows stay aligned with the island's straight edges); turn off
        for trim sheets and lettering.
    :param shape: CONCAVE (default: tightest, about 10 % more coverage on organic islands, seconds per call),
        AABB (a tenth of a second; as tight on boxy islands; use it while iterating) or CONVEX (measured no
        tighter than AABB and as slow as CONCAVE).
    :raises ValueError: with scale=False, when the islands do not fit in 0..1 at their current density.
    """
    with _EditUV(obj, uv_name):
        _check(bpy.ops.uv.pack_islands(rotate=rotate, rotate_method="CARDINAL", scale=scale, margin_method="FRACTION",
                                       margin=margin_pixels / texture_size, shape_method=shape), "uv.pack_islands")
    if not scale:
        highest = max(bounds(obj, uv_name)["max"])
        if highest > 1.0 + UV_WELD_TOLERANCE:
            raise ValueError(f"{obj.name}: the islands need {highest:.2f} UV squares at this texel density; lower "
                             f"the density by {1.0 / highest:.2f}x or raise the texture size")


def add_lightmap_uv(obj: bpy.types.Object, name: str = "UVLightmap", lightmap_size: int = 512,
                    margin_pixels: float = 4.0, shape: str = "CONCAVE", method: str = "auto") -> str:
    """
    Adds a second UV map for baked lighting: islands at one texel density, packed without overlap with a pixel
    margin at the lightmap's resolution. The first map stays the active and render map, so it remains
    TEXCOORD_0 / UV0.

    The islands come from the first map ("copy": its seams already sit on hard edges, where a lightmap needs
    them too) or from the faces ("smart": Smart UV Project at 66 degrees, which needs no first map). A tiling
    or box-projected first map can fold over itself inside one island; copied, it overlapped by 349-448
    texels on modular kit pieces (Blender 5.3.0). "auto" copies, packs the copy quickly (AABB), measures the
    overlap and re-projects with "smart" when there is any; a mesh with no first map always gets "smart".

    :param obj: Mesh object (with a first UV map for "copy").
    :param name: Name of the lightmap UV map.
    :param lightmap_size: Lightmap resolution the object will get (pixels across its atlas region).
    :param margin_pixels: Margin around each island in lightmap pixels. It is applied per island side, so
        neighbouring islands end about twice this apart (texels of neighbouring charts must never touch, or
        light bleeds between them).
    :param shape: Packing shape, as in pack().
    :param method: "auto" (default), "copy" or "smart".
    :returns: The UV map name.
    :raises ValueError: for an unknown method, or "copy" on a mesh without a first UV map.
    """
    if method not in LIGHTMAP_METHODS:
        raise ValueError(f"unknown lightmap method '{method}'; use one of {LIGHTMAP_METHODS}")
    layers = obj.data.uv_layers
    has_first_map = bool(layers)
    if not has_first_map:
        if method == "copy":
            raise ValueError(f"{obj.name} has no UV map to derive a lightmap layout from")
        layers.new(name="UVMap")
    texture_name = layers[0].name
    if method == "copy":
        _copy_first_map(obj, name)
        _average_and_pack(obj, name, lightmap_size, margin_pixels, shape, smart_project=False)
    elif method == "smart" or not has_first_map or _copy_folds(obj, name, lightmap_size, margin_pixels):
        _average_and_pack(obj, name, lightmap_size, margin_pixels, shape, smart_project=True)
    elif shape != LIGHTMAP_PROBE_SHAPE:
        pack(obj, lightmap_size, margin_pixels, uv_name=name, shape=shape)
    # Layer references go stale when layers are added or Edit Mode is left: look them up again by name.
    texture_layer = obj.data.uv_layers[texture_name]
    obj.data.uv_layers.active = texture_layer
    texture_layer.active_render = True
    return name


def _copy_first_map(obj: bpy.types.Object, name: str) -> None:
    """Copies the first UV map's coordinates into the map `name` (created if missing)."""
    layers = obj.data.uv_layers
    values = np.empty(len(obj.data.loops) * 2, dtype=np.float32)
    layers[0].data.foreach_get("uv", values)
    lightmap = layers.get(name) or layers.new(name=name, do_init=False)
    lightmap.data.foreach_set("uv", values)


def _copy_folds(obj: bpy.types.Object, name: str, lightmap_size: int, margin_pixels: float) -> bool:
    """
    Copies the first map into `name`, evens and packs it with the quick LIGHTMAP_PROBE_SHAPE, and tells whether
    the copy still overlaps itself (packing moves whole islands, so only folds inside an island remain).
    """
    _copy_first_map(obj, name)
    _average_and_pack(obj, name, lightmap_size, margin_pixels, LIGHTMAP_PROBE_SHAPE, smart_project=False)
    return self_overlap(obj, name, lightmap_size) > 0


def _average_and_pack(obj: bpy.types.Object, name: str, lightmap_size: int, margin_pixels: float, shape: str,
                      smart_project: bool) -> None:
    """Optionally re-projects the map `name` (Smart UV Project), evens its texel density and packs it."""
    with _EditUV(obj, name):
        if smart_project:
            _check(bpy.ops.uv.smart_project(angle_limit=math.radians(LIGHTMAP_SMART_ANGLE_DEGREES), island_margin=0.0),
                   "uv.smart_project")
        _check(bpy.ops.uv.average_islands_scale(), "uv.average_islands_scale")
        _check(bpy.ops.uv.pack_islands(rotate=True, rotate_method="CARDINAL", scale=True, margin_method="FRACTION",
                                       margin=margin_pixels / lightmap_size, shape_method=shape),
               "uv.pack_islands")


# --- measuring ------------------------------------------------------------------------------------------------

def _uv_array(obj: bpy.types.Object, uv_name=None) -> np.ndarray:
    """(corner count, 2) UVs of a map."""
    layer = obj.data.uv_layers[uv_name] if uv_name else obj.data.uv_layers.active
    if layer is None:
        raise ValueError(f"{obj.name} has no UV map {uv_name or ''}".strip())
    values = np.empty(len(obj.data.loops) * 2, dtype=np.float64)
    layer.data.foreach_get("uv", values)
    return values.reshape(-1, 2)


def islands(obj: bpy.types.Object, uv_name=None) -> list:
    """
    UV islands as lists of face indices: faces are joined across an edge only when both its corners carry
    the same UVs on the two faces (a seam or a cut splits them).

    :returns: [[face index, ...], ...], largest first.
    """
    mesh = obj.data
    uvs = _uv_array(obj, uv_name)
    parent = list(range(len(mesh.polygons)))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    edge_sides = {}
    for polygon in mesh.polygons:
        corners = list(polygon.loop_indices)
        for position, loop_index in enumerate(corners):
            next_loop = corners[(position + 1) % len(corners)]
            first, second = mesh.loops[loop_index].vertex_index, mesh.loops[next_loop].vertex_index
            key = (min(first, second), max(first, second))
            uv_by_vertex = {first: uvs[loop_index], second: uvs[next_loop]}
            edge_sides.setdefault(key, []).append((polygon.index, uv_by_vertex))
    for (first, second), sides in edge_sides.items():
        for (face_a, uv_a), (face_b, uv_b) in zip(sides, sides[1:]):
            same_first = np.abs(uv_a[first] - uv_b[first]).max() < UV_WELD_TOLERANCE
            same_second = np.abs(uv_a[second] - uv_b[second]).max() < UV_WELD_TOLERANCE
            if same_first and same_second:
                parent[root(face_a)] = root(face_b)
    groups = {}
    for polygon in mesh.polygons:
        groups.setdefault(root(polygon.index), []).append(polygon.index)
    return sorted(groups.values(), key=len, reverse=True)


def _face_areas(obj: bpy.types.Object, uv_name=None) -> tuple:
    """(world area per face in m^2, UV area per face) from the triangulated mesh."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    uvs = _uv_array(obj, uv_name)
    matrix = np.array(obj.matrix_world)
    coordinates = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", coordinates)
    world = coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    world_area = np.zeros(len(mesh.polygons))
    uv_area = np.zeros(len(mesh.polygons))
    for triangle in mesh.loop_triangles:
        first, second, third = (world[index] for index in triangle.vertices)
        world_area[triangle.polygon_index] += 0.5 * np.linalg.norm(np.cross(second - first, third - first))
        uv_first, uv_second, uv_third = (uvs[index] for index in triangle.loops)
        edge_one, edge_two = uv_second - uv_first, uv_third - uv_first
        uv_area[triangle.polygon_index] += 0.5 * abs(edge_one[0] * edge_two[1] - edge_two[0] * edge_one[1])
    return world_area, uv_area


def texel_density(obj: bpy.types.Object, texture_size: int, uv_name=None) -> dict:
    """
    Texel density in pixels per metre: sqrt(UV area / world area) x texture size, per island and overall
    (area-weighted). The spread (largest / smallest island) is what a consistent asset keeps near 1.

    :param obj: Mesh object (its world scale counts).
    :param texture_size: Texture width in pixels.
    :param uv_name: UV map (default the active one).
    :returns: {"mean", "min", "max", "spread", "islands": [px/m per island]}.
    """
    world_area, uv_area = _face_areas(obj, uv_name)
    densities = []
    for island in islands(obj, uv_name):
        island_world = world_area[island].sum()
        if island_world > MINIMUM_WORLD_AREA:
            densities.append(math.sqrt(uv_area[island].sum() / island_world) * texture_size)
    total_world = world_area.sum()
    mean = math.sqrt(uv_area.sum() / total_world) * texture_size if total_world > MINIMUM_WORLD_AREA else 0.0
    smallest = min(densities) if densities else 0.0
    return {"mean": round(mean, 2), "min": round(smallest, 2), "max": round(max(densities, default=0.0), 2),
            "spread": round(max(densities, default=0.0) / smallest, 3) if smallest else None,
            "islands": [round(value, 2) for value in densities]}


def set_texel_density(obj: bpy.types.Object, target_pixels_per_metre: float, texture_size: int, uv_name=None) -> int:
    """
    Scales every island about its own UV centre to the target density (pack afterwards with scale=False).

    :param obj: Mesh object.
    :param target_pixels_per_metre: Wanted density.
    :param texture_size: Texture width in pixels.
    :param uv_name: UV map (default the active one).
    :returns: Number of islands scaled.
    """
    layer = obj.data.uv_layers[uv_name] if uv_name else obj.data.uv_layers.active
    world_area, uv_area = _face_areas(obj, uv_name)
    uvs = _uv_array(obj, uv_name)
    polygons = obj.data.polygons
    scaled = 0
    for island in islands(obj, uv_name):
        island_world, island_uv = world_area[island].sum(), uv_area[island].sum()
        if island_world <= MINIMUM_WORLD_AREA or island_uv <= 0.0:
            continue
        factor = target_pixels_per_metre / (math.sqrt(island_uv / island_world) * texture_size)
        corners = [loop for face in island for loop in polygons[face].loop_indices]
        center = uvs[corners].mean(axis=0)
        uvs[corners] = center + (uvs[corners] - center) * factor
        scaled += 1
    layer.data.foreach_set("uv", uvs.astype(np.float32).ravel())
    return scaled


def _island_masks(obj: bpy.types.Object, uv_name, resolution: int) -> list:
    """One boolean raster per island: texel centres inside any of its UV triangles."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    uvs = _uv_array(obj, uv_name) * resolution
    face_island = {}
    for island_index, island in enumerate(islands(obj, uv_name)):
        for face in island:
            face_island[face] = island_index
    masks = [np.zeros((resolution, resolution), dtype=bool) for _ in range(len(set(face_island.values())))]
    for triangle in mesh.loop_triangles:
        _fill_triangle(masks[face_island[triangle.polygon_index]], uvs[list(triangle.loops)])
    return masks


def _triangle_cells(corners: np.ndarray, size: int, strict: bool = False):
    """
    The texels whose centres lie inside a triangle given in pixel coordinates, as (window, inside): the
    raster window (row slice, column slice) and a boolean array over it. With strict, centres exactly on an
    edge are left out, so two triangles that only share an edge never claim the same texel. None for a
    degenerate triangle.
    """
    low = np.clip(np.floor(corners.min(axis=0) - 0.5).astype(int), 0, size - 1)
    high = np.clip(np.ceil(corners.max(axis=0) + 0.5).astype(int), 0, size - 1)
    xs, ys = np.meshgrid(np.arange(low[0], high[0] + 1) + 0.5, np.arange(low[1], high[1] + 1) + 0.5)
    (ax, ay), (bx, by), (cx, cy) = corners
    area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
    if abs(area) < 1e-12:
        return None
    first = ((bx - xs) * (cy - ys) - (cx - xs) * (by - ys)) / area
    second = ((cx - xs) * (ay - ys) - (ax - xs) * (cy - ys)) / area
    third = 1.0 - first - second
    if strict:
        inside = (first > 0) & (second > 0) & (third > 0)
    else:
        inside = (first >= 0) & (second >= 0) & (third >= 0)
    return (slice(low[1], high[1] + 1), slice(low[0], high[0] + 1)), inside


def _fill_triangle(mask: np.ndarray, corners: np.ndarray) -> None:
    """Sets the texels whose centres lie inside (or on) a triangle given in pixel coordinates."""
    cells = _triangle_cells(corners, mask.shape[0])
    if cells is not None:
        window, inside = cells
        mask[window] |= inside


def self_overlap(obj: bpy.types.Object, uv_name=None, resolution: int = 1024) -> int:
    """
    Texels covered by two or more triangles of a UV map: overlap between islands AND inside one island that
    folds over itself (what a box-projected or tiling map does where two faces land on the same UVs).
    overlap() compares islands only. Texel centres exactly on a shared edge belong to neither triangle, so a
    clean layout reads 0.

    :returns: The number of texels claimed more than once.
    """
    mesh = obj.data
    mesh.calc_loop_triangles()
    uvs = _uv_array(obj, uv_name) * resolution
    claims = np.zeros((resolution, resolution), dtype=np.int32)
    for triangle in mesh.loop_triangles:
        cells = _triangle_cells(uvs[list(triangle.loops)], resolution, strict=True)
        if cells is not None:
            window, inside = cells
            claims[window] += inside
    return int((claims > 1).sum())


def overlap(obj: bpy.types.Object, uv_name=None, resolution: int = 1024) -> dict:
    """
    Texels claimed by more than one island (a lightmap or a unique bake needs none) and texels outside 0..1.

    :returns: {"overlap_texels", "covered_texels", "overlap_ratio", "outside_unit_square"}.
    """
    masks = _island_masks(obj, uv_name, resolution)
    claims = np.sum(masks, axis=0) if masks else np.zeros((resolution, resolution))
    uvs = _uv_array(obj, uv_name)
    outside = bool((uvs < -1e-6).any() or (uvs > 1.0 + 1e-6).any())
    covered = int((claims > 0).sum())
    overlapping = int((claims > 1).sum())
    return {"overlap_texels": overlapping, "covered_texels": covered,
            "overlap_ratio": round(overlapping / covered, 6) if covered else 0.0, "outside_unit_square": outside}


def island_gap_pixels(obj: bpy.types.Object, uv_name=None, resolution: int = 1024) -> int:
    """
    The closest any two islands come, in texels at `resolution` (Chebyshev distance, found by growing every
    island one texel at a time until two meet). Exact for odd gaps and one texel low for even ones, so it never
    reports more room than there is. Compare it with the bake margin: islands closer than twice the padding
    bleed into each other as the texture is mip-mapped.

    :returns: The gap in pixels (0 = touching or overlapping), or MAXIMUM_GAP_SEARCH_PIXELS when none met.
    """
    masks = _island_masks(obj, uv_name, resolution)
    if len(masks) < 2:
        return MAXIMUM_GAP_SEARCH_PIXELS
    labels = np.full((resolution, resolution), -1, dtype=np.int32)
    for index, mask in enumerate(masks):
        if (labels[mask] >= 0).any():
            return 0
        labels[mask] = index
    for grown in range(MAXIMUM_GAP_SEARCH_PIXELS + 1):
        if _labels_touch(labels):
            return max(0, 2 * grown - 1)
        labels = _grow_labels(labels)
    return MAXIMUM_GAP_SEARCH_PIXELS


def _neighbour_shifts(labels: np.ndarray):
    """Yields the label image shifted by each of the 8 neighbour offsets (-1 where shifted in from outside)."""
    height, width = labels.shape
    for shift_y in (-1, 0, 1):
        for shift_x in (-1, 0, 1):
            if shift_x == 0 and shift_y == 0:
                continue
            shifted = np.full_like(labels, -1)
            shifted[max(0, shift_y):height - max(0, -shift_y), max(0, shift_x):width - max(0, -shift_x)] = \
                labels[max(0, -shift_y):height - max(0, shift_y), max(0, -shift_x):width - max(0, shift_x)]
            yield shifted


def _labels_touch(labels: np.ndarray) -> bool:
    """True when two different labels are 8-neighbours somewhere."""
    return any(bool(((shifted >= 0) & (labels >= 0) & (shifted != labels)).any())
               for shifted in _neighbour_shifts(labels))


def _grow_labels(labels: np.ndarray) -> np.ndarray:
    """Grows every label one texel into its empty 8-neighbours."""
    grown = labels.copy()
    for shifted in _neighbour_shifts(labels):
        empty = (grown < 0) & (shifted >= 0)
        grown[empty] = shifted[empty]
    return grown


def bounds(obj: bpy.types.Object, uv_name=None) -> dict:
    """{"min": [u, v], "max": [u, v]} of a UV map."""
    uvs = _uv_array(obj, uv_name)
    return {"min": [round(float(value), 6) for value in uvs.min(axis=0)],
            "max": [round(float(value), 6) for value in uvs.max(axis=0)]}
