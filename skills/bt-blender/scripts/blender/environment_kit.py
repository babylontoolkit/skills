"""
bt-blender environment kit: modular pieces on a grid, the UVs a kit needs (world-scaled tiling UV0 and a
non-overlapping lightmap UV1), collision proxies, and the kit gate, headless.

    import environment_kit as env

    wall = env.prism_piece("Wall_2m", [((0, 0), (2, 0), (2, 0.2), (0, 0.2))], height=3.0)
    env.drop_hidden_faces(wall, below=0.0)
    env.box_uv(wall, metres_per_tile=2.0)
    env.lightmap_uv(wall, resolution=256, margin_pixels=4)
    print(env.kit_report([wall], grid=1.0))

Conventions: metres, Z up. A piece's pivot (object origin) sits on the walking surface (Z = 0 where a
character stands: walls stand on it, floor slabs hang below it) and on the grid, in one of two places the
kit chooses once and keeps:

- "corner": the footprint's minimum X and Y. The piece extends along +X and +Y; positions are plain grid
  multiples, but a piece turned 90 degrees must move by its own width to stay in its cell.
- "centre": the middle of the footprint (Bethesda's floor-level, centred pivot). A piece turns in place,
  and the snap step is half the footprint.

Lengths along the tiling axes are whole multiples of the grid; a thickness (a wall's depth) is less than
one cell. Unity snaps these pivots on the same grid and composes the level; Blender only makes the pieces.

Two helpers here are thin wrappers kept for existing scripts: lightmap_uv calls uv_layout.add_lightmap_uv
(the skill's one lightmap UV helper) and convex_proxy calls procedural_game_ready.convex_hull_collider (the
one collider builder, UCX_ naming). New code should call those directly.
"""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector, noise

import procedural_game_ready as game_ready
import uv_layout

# Footprint corners are welded when they agree to this many decimal places (micrometres).
WELD_DIGITS = 6

# Lengths and positions closer than this to a grid line count as on it, metres.
GRID_TOLERANCE = 0.001

# Texel density spread allowed across a kit, as a share of the kit median (Beyond Extent / common practice).
TEXEL_DENSITY_SPREAD = 0.25

# Lightmap UVs: Smart UV Project angle (degrees) that splits a box at its corners but keeps a flat run whole
# (uv_layout's value; lightmap_uv projects with it).
LIGHTMAP_ANGLE_DEGREES = uv_layout.LIGHTMAP_SMART_ANGLE_DEGREES

# UV coordinates match (same island across an edge) within this distance.
UV_MATCH = 1e-6

# A UV triangle with less twice-area than this is degenerate and covers no texel.
DEGENERATE_AREA = 1e-12

# Axis names, for reports.
AXIS_NAMES = ("X", "Y", "Z")

# Unity's MeshCollider accepts at most this many triangles on a convex collider, which a hull of this many
# vertices reaches (2V - 4 triangles).
UNITY_CONVEX_TRIANGLES = 255
UNITY_CONVEX_VERTICES = (UNITY_CONVEX_TRIANGLES + 4) // 2

# Pivot conventions kit_report accepts.
PIVOT_CONVENTIONS = ("corner", "centre")

# The smallest lightmap region worth packing for, texels across.
MINIMUM_LIGHTMAP_TEXELS = 16

# Terrain seams: shared border vertices agree within these (metres, degrees).
SEAM_HEIGHT_TOLERANCE = 1e-5
SEAM_ANGLE_TOLERANCE_DEGREES = 0.5

# A face pointing down has a normal Z below this.
DOWN_FACING_Z = -0.99


# --- building pieces ------------------------------------------------------------------------------------------

def prism_piece(name: str, quads: list, height: float, base: float = 0.0) -> bpy.types.Object:
    """
    A kit piece extruded from a footprint made of quads (a wall run, an L corner, a pillar, a floor slab
    when `height` is negative): the quads are welded where they share corners, extruded by `height`, and
    the object origin stays at (0, 0, 0), the footprint corner. Quads keep the caps free of n-gons.

    :param name: Piece name (Kit_Type_Size: "Wall_2m", "Floor_2x2", "Corner_Out").
    :param quads: [((x, y) * 4)] counter-clockwise footprint quads, metres.
    :param height: Extrusion along Z, metres (negative hangs below `base`, for floor slabs).
    :param base: Z of the footprint, metres.
    :returns: The new object, closed, normals outward.
    """
    edit_mesh = bmesh.new()
    corners = {}
    faces = []
    for quad in quads:
        verts = []
        for x, y in quad:
            key = (round(x, WELD_DIGITS), round(y, WELD_DIGITS))
            if key not in corners:
                corners[key] = edit_mesh.verts.new((x, y, base))
            verts.append(corners[key])
        faces.append(edit_mesh.faces.new(verts))
    extruded = bmesh.ops.extrude_face_region(edit_mesh, geom=faces)
    moved = [element for element in extruded["geom"] if isinstance(element, bmesh.types.BMVert)]
    bmesh.ops.translate(edit_mesh, verts=moved, vec=(0.0, 0.0, height))
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    mesh = bpy.data.meshes.new(name)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def drop_hidden_faces(obj: bpy.types.Object, below=None, facing_down: bool = True) -> int:
    """
    Deletes faces no camera can see once the piece is placed: a wall's underside standing on the floor, a
    floor slab's underside. They cost triangles and lightmap space, and a wall's bottom lying on a floor's
    top is a back-to-back pair QA flags.

    :param obj: Mesh object.
    :param below: Only faces whose centre Z is at or below this (object space); None for any height.
    :param facing_down: Only faces whose normal points down.
    :returns: Faces removed.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    hidden = [face for face in edit_mesh.faces
              if (not facing_down or face.normal.z < DOWN_FACING_Z)
              and (below is None or face.calc_center_median().z <= below + GRID_TOLERANCE)]
    bmesh.ops.delete(edit_mesh, geom=hidden, context="FACES")
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    obj.data.update()
    return len(hidden)


# --- UVs ------------------------------------------------------------------------------------------------------

def box_uv(obj: bpy.types.Object, metres_per_tile: float, uv_name: str = "UVMap") -> None:
    """
    World-scaled tiling UVs (UV0): every face is projected along its dominant axis in object space, one
    texture repeat per `metres_per_tile`. Because every piece's pivot sits on the grid and the tile size
    divides the grid, the texture continues across the seam between two snapped pieces (no visible
    joint), and texel density is identical on every piece of the kit.

    :param obj: Mesh object (pivot on the kit grid).
    :param metres_per_tile: World size of one texture repeat (a 1024 px texture at 512 px/m = 2 m).
    :param uv_name: UV map name; created as the first map if missing.
    """
    mesh = obj.data
    layer = mesh.uv_layers.get(uv_name) or mesh.uv_layers.new(name=uv_name)
    coordinates = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", coordinates)
    positions = coordinates.reshape(-1, 3)
    for polygon in mesh.polygons:
        axis = int(np.argmax(np.abs(np.array(polygon.normal))))
        sign = 1.0 if polygon.normal[axis] >= 0 else -1.0
        for loop_index in polygon.loop_indices:
            x, y, z = positions[mesh.loops[loop_index].vertex_index]
            # U runs to the viewer's right on every side face, so text and grain read the right way round.
            u, v = ((sign * y, z), (-sign * x, z), (x, y))[axis]
            layer.data[loop_index].uv = (u / metres_per_tile, v / metres_per_tile)


def lightmap_resolution(obj: bpy.types.Object, texels_per_metre: float) -> int:
    """
    The texels a piece gets across its lightmap region, the way a lightmapper sizes it: the square root of
    its world surface area times the scene's lightmap resolution (Unity's Lightmap Resolution, texels per
    unit). Pack the lightmap UVs for THIS size, so the margin in texels is right where it is baked.

    :param obj: Mesh object.
    :param texels_per_metre: The scene's lightmap resolution (x the object's Scale In Lightmap).
    :returns: Texels across, at least 16.
    """
    mesh = obj.data
    mesh.calc_loop_triangles()
    matrix = obj.matrix_world
    area = 0.0
    for triangle in mesh.loop_triangles:
        corners = [matrix @ mesh.vertices[index].co for index in triangle.vertices]
        area += (corners[1] - corners[0]).cross(corners[2] - corners[0]).length / 2.0
    return max(int(math.ceil(math.sqrt(area) * texels_per_metre)), MINIMUM_LIGHTMAP_TEXELS)


def lightmap_uv(obj: bpy.types.Object, resolution: int, margin_pixels: float = 4.0,
                uv_name: str = "Lightmap") -> dict:
    """
    A non-overlapping lightmap UV set as the SECOND UV map (Unity reads it as UV2, glTF as TEXCOORD_1), and
    its report. A thin wrapper: uv_layout.add_lightmap_uv(method="smart") makes the map (Smart UV Project
    splits at hard corners and keeps flat runs whole, which a tiling UV0 cannot give), then lightmap_report
    checks it at the piece's lightmap resolution. UV0 stays the active and render map.

    :param obj: Mesh object.
    :param resolution: Texels across the piece's lightmap region (the lightmap's size x the piece's share).
    :param margin_pixels: Margin per chart side in texels, so charts end about twice this apart (2 at least;
        4 survives block compression). The report checks the gap against this same number.
    :param uv_name: Name of the lightmap map.
    :returns: lightmap_report of the result.
    """
    uv_layout.add_lightmap_uv(obj, name=uv_name, lightmap_size=resolution, margin_pixels=margin_pixels,
                              method="smart")
    return lightmap_report(obj, resolution, margin_pixels, uv_name)


def _uv_islands(edit_mesh: bmesh.types.BMesh, layer) -> list:
    """Island id per face: faces joined by an edge whose two corners have the same UVs on both sides."""
    parent = list(range(len(edit_mesh.faces)))

    def root(index: int) -> int:
        """Union-find root with path halving."""
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for edge in edit_mesh.edges:
        if len(edge.link_faces) != 2:
            continue
        first, second = edge.link_faces
        if all((_corner_uv(first, vertex, layer) - _corner_uv(second, vertex, layer)).length < UV_MATCH for vertex in edge.verts):
            parent[root(first.index)] = root(second.index)
    return [root(face.index) for face in edit_mesh.faces]


def _corner_uv(face: bmesh.types.BMFace, vertex: bmesh.types.BMVert, layer):
    """The UV of a face's corner at a vertex."""
    return next(loop[layer].uv for loop in face.loops if loop.vert is vertex)


def _rasterise_triangle(points: np.ndarray, resolution: int) -> tuple:
    """Texel cells whose centres lie inside a UV triangle: (rows, columns) arrays."""
    scaled = points * resolution
    low = np.clip(np.floor(scaled.min(axis=0)).astype(int), 0, resolution - 1)
    high = np.clip(np.ceil(scaled.max(axis=0)).astype(int), 0, resolution)
    columns, rows = np.meshgrid(np.arange(low[0], high[0]) + 0.5, np.arange(low[1], high[1]) + 0.5)
    a, b, c = scaled
    denominator = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(denominator) < DEGENERATE_AREA:
        return np.array([], int), np.array([], int)
    weight_a = ((b[1] - c[1]) * (columns - c[0]) + (c[0] - b[0]) * (rows - c[1])) / denominator
    weight_b = ((c[1] - a[1]) * (columns - c[0]) + (a[0] - c[0]) * (rows - c[1])) / denominator
    inside = (weight_a >= 0) & (weight_b >= 0) & (weight_a + weight_b <= 1)
    return (rows[inside] - 0.5).astype(int), (columns[inside] - 0.5).astype(int)


def _dilate(mask: np.ndarray, pixels: int) -> np.ndarray:
    """Square dilation of a boolean mask by `pixels` texels."""
    grown = mask.copy()
    for _ in range(pixels):
        shifted = grown.copy()
        shifted[1:, :] |= grown[:-1, :]
        shifted[:-1, :] |= grown[1:, :]
        shifted[:, 1:] |= grown[:, :-1]
        shifted[:, :-1] |= grown[:, 1:]
        grown = shifted
    return grown


def lightmap_report(obj: bpy.types.Object, resolution: int, margin_pixels: float = 2.0, uv_name: str = "Lightmap") -> dict:
    """
    Checks a lightmap UV set at the resolution it will be baked at: charts in 0..1, no texel covered by two
    triangles, and every chart at least `margin_pixels` texels from every other chart.

    :param obj: Mesh object.
    :param resolution: Texels across the piece's lightmap region.
    :param margin_pixels: Minimum gap between charts in texels. Texel-centre sampling can read a chart one
        texel smaller than it is, so the check allows one texel: charts must be at least margin - 1 empty
        texels apart on the raster.
    :param uv_name: The lightmap UV map.
    :returns: {"pass", "charts", "out_of_range", "overlap_texels", "too_close_texels", "coverage_percent"}.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    edit_mesh.faces.index_update()
    layer = edit_mesh.loops.layers.uv[uv_name]
    islands = _uv_islands(edit_mesh, layer)
    coverage = np.zeros((resolution, resolution), dtype=np.int32)
    owner = np.full((resolution, resolution), -1, dtype=np.int64)
    out_of_range = 0
    for face in edit_mesh.faces:
        uvs = np.array([tuple(loop[layer].uv) for loop in face.loops])
        out_of_range += int(np.any((uvs < -UV_MATCH) | (uvs > 1.0 + UV_MATCH)))
        for corner in range(1, len(uvs) - 1):
            rows, columns = _rasterise_triangle(uvs[[0, corner, corner + 1]], resolution)
            coverage[rows, columns] += 1
            owner[rows, columns] = islands[face.index]
    edit_mesh.free()
    too_close = 0
    for island in set(islands):
        grown = _dilate(owner == island, max(int(math.ceil(margin_pixels)) - 1, 0))
        too_close += int(np.count_nonzero(grown & (owner >= 0) & (owner != island)))
    overlap = int(np.count_nonzero(coverage > 1))
    return {"pass": out_of_range == 0 and overlap == 0 and too_close == 0, "charts": len(set(islands)),
            "out_of_range": out_of_range, "overlap_texels": overlap, "too_close_texels": too_close,
            "coverage_percent": round(100.0 * np.count_nonzero(coverage) / coverage.size, 1)}


def texel_density(obj: bpy.types.Object, texture_pixels: int, uv_name=None) -> float:
    """
    Texel density of a UV map in pixels per metre: sqrt(UV area / world area) x texture size.

    :param obj: Mesh object.
    :param texture_pixels: Texture width the map is used with.
    :param uv_name: UV map (default the first).
    :returns: Pixels per metre, or 0.0 without UVs or area.
    """
    mesh = obj.data
    if not mesh.uv_layers:
        return 0.0
    layer = mesh.uv_layers[uv_name] if uv_name else mesh.uv_layers[0]
    mesh.calc_loop_triangles()
    matrix = obj.matrix_world
    world_area = uv_area = 0.0
    for triangle in mesh.loop_triangles:
        corners = [matrix @ mesh.vertices[index].co for index in triangle.vertices]
        uvs = [layer.data[index].uv for index in triangle.loops]
        world_area += (corners[1] - corners[0]).cross(corners[2] - corners[0]).length / 2.0
        uv_area += abs((uvs[1] - uvs[0]).cross(uvs[2] - uvs[0])) / 2.0
    return math.sqrt(uv_area / world_area) * texture_pixels if world_area > 0 and uv_area > 0 else 0.0


# --- collision ----------------------------------------------------------------------------------------------

def convex_proxy(obj: bpy.types.Object, name=None) -> dict:
    """
    A convex collision proxy around a piece (one hull around all of it), for the rare piece a primitive
    collider in Unity cannot fit. A thin wrapper over procedural_game_ready.convex_hull_collider (one hull,
    at most UNITY_CONVEX_VERTICES vertices, so it always fits Unity's 255-triangle convex limit), shown as a
    wire and hidden from renders. Prefer Box / Capsule colliders on the prefab, and a set of convex pieces
    (convex_hull_collider with per_part=True) for concave shapes.

    :param obj: Mesh object.
    :param name: Proxy name (default UCX_<name>_00, the convention collision importers recognise).
    :returns: {"object", "triangles", "fits_unity_convex"}.
    :raises ValueError: when the piece is too small for a hull.
    """
    hulls = game_ready.convex_hull_collider(obj, max_vertices=UNITY_CONVEX_VERTICES, per_part=False)
    if not hulls:
        raise ValueError(f"{obj.name} is smaller than {game_ready.MINIMUM_HULL_PART} m: no hull made")
    proxy = hulls[0]
    if name:
        proxy.name = name
        proxy.data.name = name
    proxy.display_type = "WIRE"
    proxy.hide_render = True
    triangles = len(proxy.data.polygons)
    return {"object": proxy.name, "triangles": triangles, "fits_unity_convex": triangles <= UNITY_CONVEX_TRIANGLES}


# --- terrain tiles -------------------------------------------------------------------------------------------

def rolling_hills(amplitude: float, wavelength: float, octaves: int = 3, offset=(0.0, 0.0)):
    """
    A height field in WORLD coordinates (fractal Perlin noise): sampled by every tile at its own world
    positions, so neighbouring tiles agree exactly along their shared border.

    :param amplitude: Peak height, metres.
    :param wavelength: Size of the largest hills, metres.
    :param octaves: Noise octaves (more = rougher).
    :param offset: World offset into the noise, metres (a different landscape per value).
    :returns: height(x, y) -> metres.
    """
    def height(x: float, y: float) -> float:
        """Terrain height at a world position."""
        position = Vector(((x + offset[0]) / wavelength, (y + offset[1]) / wavelength, 0.0))
        return amplitude * noise.fractal(position, 1.0, 2.0, octaves, noise_basis="PERLIN_ORIGINAL")
    return height


def _field_normal(height, x: float, y: float, step: float) -> Vector:
    """The height field's normal at a world position, by central differences one grid step wide."""
    slope_x = (height(x + step, y) - height(x - step, y)) / (2.0 * step)
    slope_y = (height(x, y + step) - height(x, y - step)) / (2.0 * step)
    return Vector((-slope_x, -slope_y, 1.0)).normalized()


def terrain_tile(name: str, origin: tuple, size: float, cells: int, height) -> bpy.types.Object:
    """
    One square terrain tile of a tiled landscape: a quad grid whose heights AND normals come from a world
    height field, so a row of tiles meets with no step and no shading crease. (Normals computed per tile
    from its own faces would differ along every border: the faces beyond the edge are missing.) The tile's
    pivot is its corner on the grid, at Z = 0.

    :param name: Object name ("Terrain_0_0").
    :param origin: World (x, y) of the tile's corner, on the kit grid.
    :param size: Tile size, metres.
    :param cells: Quads per side.
    :param height: height(x, y) in world metres (rolling_hills or your own).
    :returns: The tile, smooth-shaded with custom normals.
    """
    step = size / cells
    columns = cells + 1
    vertices = [(column * step, row * step, height(origin[0] + column * step, origin[1] + row * step))
                for row in range(columns) for column in range(columns)]
    faces = [(row * columns + column, row * columns + column + 1, (row + 1) * columns + column + 1, (row + 1) * columns + column)
             for row in range(cells) for column in range(cells)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.normals_split_custom_set_from_vertices(
        [tuple(_field_normal(height, origin[0] + x, origin[1] + y, step)) for x, y, _ in vertices])
    mesh.update()
    tile = bpy.data.objects.new(name, mesh)
    tile.location = (origin[0], origin[1], 0.0)
    bpy.context.scene.collection.objects.link(tile)
    return tile


def _border_samples(obj: bpy.types.Object) -> dict:
    """World (x, y) of every vertex, rounded, to (z, corner normal) for one object."""
    matrix = obj.matrix_world
    normals = {}
    for loop, normal in zip(obj.data.loops, obj.data.corner_normals):
        normals.setdefault(loop.vertex_index, normal.vector.copy())
    samples = {}
    for vertex in obj.data.vertices:
        world = matrix @ vertex.co
        key = (round(world.x / GRID_TOLERANCE), round(world.y / GRID_TOLERANCE))
        samples[key] = (world.z, (matrix.to_3x3() @ normals[vertex.index]).normalized())
    return samples


def seam_report(first: bpy.types.Object, second: bpy.types.Object) -> dict:
    """
    Checks that two neighbouring terrain tiles (or road and terrain pieces) meet cleanly: every vertex they
    share in plan has the same height (no crack) and the same shading normal (no crease line).

    :param first: One tile.
    :param second: Its neighbour.
    :returns: {"pass", "shared_vertices", "max_height_gap_m", "max_normal_angle_degrees"}.
    """
    first_samples, second_samples = _border_samples(first), _border_samples(second)
    shared = set(first_samples) & set(second_samples)
    gaps = [abs(first_samples[key][0] - second_samples[key][0]) for key in shared]
    angles = [math.degrees(first_samples[key][1].angle(second_samples[key][1], 0.0)) for key in shared]
    largest_gap, largest_angle = max(gaps, default=0.0), max(angles, default=0.0)
    return {"pass": bool(shared) and largest_gap <= SEAM_HEIGHT_TOLERANCE and largest_angle <= SEAM_ANGLE_TOLERANCE_DEGREES,
            "shared_vertices": len(shared), "max_height_gap_m": round(largest_gap, 6),
            "max_normal_angle_degrees": round(largest_angle, 3)}


# --- the kit gate -------------------------------------------------------------------------------------------

def _on_grid(value: float, grid: float) -> bool:
    """True when a length or position is a whole multiple of the grid."""
    return abs(value / grid - round(value / grid)) * grid <= GRID_TOLERANCE


def _pivot_errors(low, high, grid: float, pivot: str) -> list:
    """
    Where the piece lies against its pivot, per plan axis. Along a tiling axis (one grid cell or longer)
    the footprint starts at the pivot ("corner") or is centred on it ("centre"). Along a thin axis (a wall's
    depth) the piece sits flush with a cell edge ("corner") or inside the centred footprint, whose half size
    is half the longest plan extent ("centre": a wall set in from the footprint edge, Ian London's 0.125 m).
    """
    errors = []
    footprint_half = max(float(high[0] - low[0]), float(high[1] - low[1]), grid) / 2.0
    for axis in range(2):
        name, start, end = AXIS_NAMES[axis], float(low[axis]), float(high[axis])
        tiling = end - start >= grid - GRID_TOLERANCE
        if pivot == "corner" and tiling and abs(start) > GRID_TOLERANCE:
            errors.append(f"pivot is not at the footprint corner: {name} starts at {start:.4f}")
        elif pivot == "corner" and not tiling and not (_on_grid(start, grid) or _on_grid(end, grid)):
            errors.append(f"thin side is not flush with a cell edge: {name} {start:.4f}..{end:.4f}")
        elif pivot == "centre" and tiling and abs(start + end) > 2.0 * GRID_TOLERANCE:
            errors.append(f"pivot is not at the footprint centre: {name} runs {start:.4f}..{end:.4f}")
        elif pivot == "centre" and not tiling and max(abs(start), abs(end)) > footprint_half + GRID_TOLERANCE:
            errors.append(f"thin side leaves the centred footprint: {name} {start:.4f}..{end:.4f}")
    if abs(low[2]) > GRID_TOLERANCE and abs(high[2]) > GRID_TOLERANCE:
        errors.append(f"Z = 0 is neither the piece's base nor its top (z {low[2]:.4f}..{high[2]:.4f})")
    return errors


def _piece_errors(obj: bpy.types.Object, grid: float, pivot: str) -> tuple:
    """Errors and local extents of one piece: transforms applied, pivot placed, sizes and placement on the grid."""
    errors = []
    location, rotation, scale = obj.matrix_world.decompose()
    if any(abs(component - 1.0) > 1e-4 for component in scale) or rotation.angle > 1e-4:
        errors.append("rotation / scale not applied")
    coordinates = np.empty(len(obj.data.vertices) * 3)
    obj.data.vertices.foreach_get("co", coordinates)
    local = coordinates.reshape(-1, 3)
    low, high = local.min(axis=0), local.max(axis=0)
    errors += _pivot_errors(low, high, grid, pivot)
    for axis, extent in zip(AXIS_NAMES, high - low):
        if extent >= grid - GRID_TOLERANCE and not _on_grid(float(extent), grid):
            errors.append(f"{axis} length {extent:.4f} m is not a multiple of the {grid} m grid")
    if not all(_on_grid(float(component), grid) for component in location):
        errors.append(f"placed off the grid at {tuple(round(component, 4) for component in location)}")
    return errors, (high - low)


def kit_report(objects: list, grid: float, texture_pixels: int = 1024, pivot: str = "corner") -> dict:
    """
    The modular kit gate: every piece snaps on the grid. Per piece: transforms applied, pivot on the walking
    surface at the kit's convention (footprint corner or centre), every tiling length a multiple of the grid
    (thicknesses under one cell are allowed), placement on the grid, triangles, and UV0 texel density within
    25 % of the kit median (a piece off the kit density shows as a seam in resolution beside another).

    :param objects: The kit's pieces.
    :param grid: Grid size in metres (1 m, 0.5 m, or the footprint / 2).
    :param texture_pixels: Texture size UV0 is used with, for the texel density.
    :param pivot: "corner" or "centre" (see the module notes).
    :returns: {"pass", "grid_m", "pivot", "median_px_per_m", "pieces": {name: {...}}}.
    :raises ValueError: for an unknown pivot convention.
    """
    if pivot not in PIVOT_CONVENTIONS:
        raise ValueError(f"pivot must be one of {PIVOT_CONVENTIONS}")
    pieces = {}
    for obj in objects:
        errors, extents = _piece_errors(obj, grid, pivot)
        obj.data.calc_loop_triangles()
        pieces[obj.name] = {"extents_m": [round(float(value), 4) for value in extents], "errors": errors,
                            "triangles": len(obj.data.loop_triangles),
                            "texel_px_per_m": round(texel_density(obj, texture_pixels), 1)}
    densities = [piece["texel_px_per_m"] for piece in pieces.values() if piece["texel_px_per_m"] > 0]
    median = float(np.median(densities)) if densities else 0.0
    for piece in pieces.values():
        if median and abs(piece["texel_px_per_m"] - median) > TEXEL_DENSITY_SPREAD * median:
            piece["errors"].append(f"texel density {piece['texel_px_per_m']} px/m is over 25 % off the kit's {median:.1f}")
    return {"pass": not any(piece["errors"] for piece in pieces.values()), "grid_m": grid, "pivot": pivot,
            "median_px_per_m": round(median, 1), "pieces": pieces}
