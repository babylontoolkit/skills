"""
bt-blender retopology tools: headless remeshing, retopology and the topology measurements that tell a
deforming game mesh from a sculpt. Import from a build script run with `bt-blender.mjs run`:

    import retopology_tools as retopo
    retopo.voxel_remesh(sculpt, voxel_size=0.012)                 # fuse parts, even density, manifold
    report = retopo.quadriflow(sculpt, target_triangles=4800)     # quads to a triangle budget
    retopo.shrinkwrap_fit(cage, sculpt, offset=0.001)              # hand-built cage onto a high poly
    print(retopo.topology_report(cage, joints=[(0.2, 0, 1.1)]))    # poles, ngons, manifold, poles at joints

Everything works on data or with a full context override; every operator's return value is checked.
Lengths are metres.
"""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

# QuadriFlow is approximate: it lands within about 10 % of the asked quad count. Asking this share of the
# budget leaves room, and quadriflow() retries lower when the result is still over.
QUADRIFLOW_BUDGET_SHARE = 0.92
QUADRIFLOW_RETRIES = 4
QUADRIFLOW_RETRY_SHRINK = 0.9

# A vertex counts as a pole when its valence is not 4 (interior vertices only).
REGULAR_VALENCE = 4

# Edges shorter than this (metres) are degenerate; QuadriFlow refuses meshes that have them.
DEGENERATE_EDGE_LENGTH = 1e-4

# QuadriFlow refuses edges under 1e-4 (in object units) as degenerate, so a small part (a 17 cm figure with
# a 1 mm voxel remesh, Blender 5.3.0) is CANCELLED as "not manifold". quadriflow() solves such meshes at
# this size (largest dimension, metres) and scales the result back.
QUADRIFLOW_SOLVE_SIZE = 2.0

# QuadriFlow's symmetry mode leaves the two halves unwelded on the mirror plane (Blender 5.3.0: 144 open
# edges on a character, seam vertices up to 2.7 mm off the plane at the 2 m solve size). Open-edge vertices
# this close to the plane (metres, at the solve size) are snapped onto it and welded afterwards.
MIRROR_SEAM_DISTANCE = 0.01
SEAM_WELD_DISTANCE = 1e-5


def _override(obj: bpy.types.Object) -> dict:
    """A full single-object context override (a partial one cancels some operators quietly)."""
    return {"object": obj, "active_object": obj, "selected_objects": [obj], "selected_editable_objects": [obj]}


def _make_active(obj: bpy.types.Object) -> None:
    """
    Selects only `obj` and makes it active; some operators read the view layer, not the override. The view
    layer is updated first, because objects a script just linked are not in view_layer.objects until then.
    """
    bpy.context.view_layer.update()
    for other in bpy.context.view_layer.objects:
        other.select_set(other == obj)
    bpy.context.view_layer.objects.active = obj


def _run(operator, obj: bpy.types.Object, **settings) -> None:
    """Runs an object operator on `obj` and raises when it does not finish (operators never raise)."""
    _make_active(obj)
    with bpy.context.temp_override(**_override(obj)):
        outcome = operator(**settings)
    if "FINISHED" not in outcome:
        raise RuntimeError(f"{operator.idname()} returned {outcome} on {obj.name}")


def triangle_count(obj: bpy.types.Object) -> int:
    """Triangles the mesh exports as (each n-gon counts n - 2)."""
    return sum(len(polygon.vertices) - 2 for polygon in obj.data.polygons)


def manifold_report(obj: bpy.types.Object) -> dict:
    """
    What QuadriFlow, booleans and bone-heat weighting need from a mesh: every edge shared by exactly two
    faces with consistent winding, no wire edges, no degenerate edges.

    :returns: {"non_manifold_edges", "boundary_edges", "wire_edges", "degenerate_edges", "inconsistent_edges",
        "manifold"}.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    boundary = sum(1 for edge in edit_mesh.edges if edge.is_boundary)
    wire = sum(1 for edge in edit_mesh.edges if edge.is_wire)
    over_shared = sum(1 for edge in edit_mesh.edges if len(edge.link_faces) > 2)
    degenerate = sum(1 for edge in edit_mesh.edges if edge.calc_length() < DEGENERATE_EDGE_LENGTH)
    inconsistent = sum(1 for edge in edit_mesh.edges if len(edge.link_faces) == 2 and not edge.is_contiguous)
    edit_mesh.free()
    return {"non_manifold_edges": boundary + wire + over_shared, "boundary_edges": boundary, "wire_edges": wire,
            "degenerate_edges": degenerate, "inconsistent_edges": inconsistent,
            "manifold": boundary + wire + over_shared + inconsistent == 0}


def voxel_remesh(obj: bpy.types.Object, voxel_size: float, fix_poles: bool = True,
                 preserve_volume: bool = True) -> dict:
    """
    Rebuilds the surface on a voxel grid: fuses intersecting parts into one closed, manifold shell with
    even quads. It destroys UVs, vertex groups, shape keys and multires levels, so do it before any of
    those exist. Voxel size sets the smallest detail that survives (about 2 voxels).

    :param obj: Mesh object (modifiers are ignored: apply them first).
    :param voxel_size: Grid size in metres (1/150 to 1/250 of the height for a character base).
    :param fix_poles: Fewer poles, better flow (needs adaptivity 0, which is used here).
    :param preserve_volume: Re-project onto the original so thin parts keep their size.
    :returns: {"vertices", "triangles", "manifold"}.
    :raises ValueError: for a non-positive voxel size.
    """
    if voxel_size <= 0:
        raise ValueError("voxel_size must be positive")
    mesh = obj.data
    mesh.remesh_voxel_size = voxel_size
    mesh.remesh_voxel_adaptivity = 0.0
    mesh.use_remesh_fix_poles = fix_poles
    mesh.use_remesh_preserve_volume = preserve_volume
    _run(bpy.ops.object.voxel_remesh, obj)
    return {"vertices": len(obj.data.vertices), "triangles": triangle_count(obj),
            "manifold": manifold_report(obj)["manifold"]}


def quadriflow(obj: bpy.types.Object, target_triangles: int, symmetry_axes: tuple = (), seed: int = 0,
               preserve_sharp: bool = False, smooth_normals: bool = True) -> dict:
    """
    QuadriFlow quad remesh to a triangle budget. QuadriFlow is approximate, so the request is made under
    budget and repeated lower until the result fits. Needs a manifold, consistently wound input with no
    degenerate edges: run voxel_remesh first (it also removes intersections, which QuadriFlow does not).

    Headless, give the face count: the RATIO / EDGE modes are converted to a face count only by the
    operator's UI pop-up.

    :param obj: Mesh object (no Multires modifier, Object Mode).
    :param target_triangles: The budget; the result is at or under it (quads count as 2 triangles).
    :param symmetry_axes: e.g. ("X",): remesh one half and mirror it (the mesh must be symmetric about the
        object's origin plane).
    :param seed: Layout seed; another seed gives another quad layout.
    :param preserve_sharp: Keep edges marked sharp.
    :param smooth_normals: Smooth-shade the result.
    :returns: {"triangles", "quads", "other_faces", "attempts", "seed", "manifold", "symmetric",
        "solved_at_scale"}; "symmetric" is False when the mirrored solve never welded and the whole mesh
        was solved instead.
    :raises RuntimeError: when the input is not manifold, or every attempt fails, stays over budget or
        leaves an open seam (a non-manifold result is retried with the next seed).
    """
    check = manifold_report(obj)
    if check["non_manifold_edges"] or check["inconsistent_edges"]:
        raise RuntimeError(f"QuadriFlow needs a manifold mesh; voxel_remesh first: {check}")
    solve_scale = _solver_scale(obj)
    if solve_scale != 1.0:
        obj.data.transform(Matrix.Scale(solve_scale, 4))
    try:
        try:
            result = _quadriflow_to_budget(obj, target_triangles, symmetry_axes, seed, preserve_sharp, smooth_normals)
            result["symmetric"] = bool(symmetry_axes)
        except RuntimeError:
            if not symmetry_axes:
                raise
            # Some shapes (a seam running along a thin crest or a pinch on the mirror plane) never weld:
            # solve the whole mesh instead. The topology is then only approximately mirrored.
            result = _quadriflow_to_budget(obj, target_triangles, (), seed, preserve_sharp, smooth_normals)
            result["symmetric"] = False
    finally:
        if solve_scale != 1.0:
            obj.data.transform(Matrix.Scale(1.0 / solve_scale, 4))
            obj.data.update()
    result["solved_at_scale"] = round(solve_scale, 4)
    return result


def _solver_scale(obj: bpy.types.Object) -> float:
    """Scale that brings a small mesh to QUADRIFLOW_SOLVE_SIZE (1.0 when it is already that large)."""
    coordinates = np.empty(len(obj.data.vertices) * 3)
    obj.data.vertices.foreach_get("co", coordinates)
    size = float(np.ptp(coordinates.reshape(-1, 3), axis=0).max()) if len(coordinates) else 0.0
    return QUADRIFLOW_SOLVE_SIZE / size if 0.0 < size < QUADRIFLOW_SOLVE_SIZE else 1.0


def _quadriflow_to_budget(obj: bpy.types.Object, target_triangles: int, symmetry_axes: tuple, seed: int,
                          preserve_sharp: bool, smooth_normals: bool) -> dict:
    """Runs QuadriFlow, retrying with fewer faces until the result is within the triangle budget."""
    mesh = obj.data
    for axis in "XYZ":
        setattr(mesh, f"use_mirror_{axis.lower()}", axis in symmetry_axes)
    source = mesh.copy()
    request = int(target_triangles / 2 * QUADRIFLOW_BUDGET_SHARE)
    attempt_seed = seed
    for attempt in range(1, QUADRIFLOW_RETRIES + 1):
        _run(bpy.ops.object.quadriflow_remesh, obj, target_faces=request, mode="FACES",
             use_mesh_symmetry=bool(symmetry_axes), use_preserve_sharp=preserve_sharp,
             use_preserve_boundary=False, smooth_normals=smooth_normals, seed=attempt_seed)
        if symmetry_axes:
            _weld_mirror_seam(obj, symmetry_axes)
        triangles = triangle_count(obj)
        manifold = manifold_report(obj)["manifold"]
        if triangles <= target_triangles and manifold:
            bpy.data.meshes.remove(source)
            quads = sum(1 for polygon in obj.data.polygons if len(polygon.vertices) == REGULAR_VALENCE)
            return {"triangles": triangles, "quads": quads, "other_faces": len(obj.data.polygons) - quads,
                    "attempts": attempt, "seed": attempt_seed, "manifold": manifold}
        old_mesh = obj.data
        obj.data = source.copy()
        bpy.data.meshes.remove(old_mesh)
        if triangles > target_triangles:
            request = int(request * QUADRIFLOW_RETRY_SHRINK)
        else:
            attempt_seed += 1  # a different quad layout usually welds cleanly
    bpy.data.meshes.remove(source)
    raise RuntimeError(f"QuadriFlow gave no manifold result within {target_triangles} triangles "
                       f"after {QUADRIFLOW_RETRIES} attempts")


def _weld_mirror_seam(obj: bpy.types.Object, axes: tuple) -> int:
    """
    QuadriFlow's symmetric mode mirrors one solved half but leaves the two halves unwelded along the plane
    (144 open edges on a biped, the partners up to 2.7 mm apart at the 2 m solve size). The open-edge
    vertices near the plane are snapped onto it and merged with their partners. Only open-edge vertices
    move: snapping interior vertices that happen to lie near the plane fuses unrelated edges (4-face edges).

    :returns: How many vertices merged.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    axis_indices = ["XYZ".index(axis) for axis in axes]
    open_vertices = {vertex for edge in edit_mesh.edges if edge.is_boundary for vertex in edge.verts}
    on_plane = []
    for vertex in open_vertices:
        for index in axis_indices:
            if abs(vertex.co[index]) <= MIRROR_SEAM_DISTANCE:
                vertex.co[index] = 0.0
                on_plane.append(vertex)
    before = len(edit_mesh.verts)
    # Every vertex takes part: QuadriFlow also leaves the odd coincident pair on the plane away from the seam.
    bmesh.ops.remove_doubles(edit_mesh, verts=edit_mesh.verts[:], dist=SEAM_WELD_DISTANCE)
    merged = before - len(edit_mesh.verts)
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    return merged


def decimate_to(obj: bpy.types.Object, target_triangles: int, symmetry_axis: str = None) -> dict:
    """
    Collapse-decimates a mesh to a triangle budget (LODs, bake sources, static props). It keeps UVs and
    the silhouette but gives triangles with no edge flow: never use it as the topology of a deforming mesh.

    :param obj: Mesh object.
    :param target_triangles: Budget; the ratio is computed from the current triangle count.
    :param symmetry_axis: "X", "Y" or "Z" to keep the result symmetric.
    :returns: {"before", "after"} triangle counts.
    """
    before = triangle_count(obj)
    modifier = obj.modifiers.new("Decimate", "DECIMATE")
    modifier.decimate_type = "COLLAPSE"
    modifier.ratio = min(1.0, target_triangles / max(before, 1))
    modifier.use_collapse_triangulate = True
    if symmetry_axis:
        modifier.use_symmetry = True
        modifier.symmetry_axis = symmetry_axis
    _apply_modifier(obj, modifier.name)
    return {"before": before, "after": triangle_count(obj)}


def _apply_modifier(obj: bpy.types.Object, name: str) -> None:
    """Applies one modifier by name with a full override, raising when it is cancelled."""
    _run(bpy.ops.object.modifier_apply, obj, modifier=name)


def shrinkwrap_fit(low: bpy.types.Object, high: bpy.types.Object, offset: float = 0.0,
                   method: str = "NEAREST_SURFACEPOINT", wrap_mode: str = "OUTSIDE_SURFACE",
                   vertex_group: str = None, apply: bool = True) -> bpy.types.ShrinkwrapModifier:
    """
    Projects a hand-built low-poly cage (a loft, a skin cage, an edited QuadriFlow result) onto the high
    poly: the headless form of retopology by snapping to the surface. The cage keeps its edge loops; only
    the vertex positions move onto the high poly's surface.

    :param low: The retopology mesh (its loops are what you designed).
    :param high: The sculpt / high poly to fit.
    :param offset: Distance kept outside the surface, metres (a little helps a bake cage).
    :param method: NEAREST_SURFACEPOINT (default, retopo), TARGET_PROJECT (smoother, slower), PROJECT,
        NEAREST_VERTEX.
    :param wrap_mode: OUTSIDE_SURFACE keeps the offset outward; ON_SURFACE, ABOVE_SURFACE also work.
    :param vertex_group: Only move this group's vertices (keep a seam ring or an eye rim fixed).
    :param apply: Bake the result into the mesh.
    :returns: The modifier (already applied when apply=True, then no longer on the object).
    """
    modifier = low.modifiers.new("Shrinkwrap", "SHRINKWRAP")
    modifier.target = high
    modifier.wrap_method = method
    if method != "NEAREST_VERTEX":
        modifier.wrap_mode = wrap_mode
    modifier.offset = offset
    if vertex_group:
        modifier.vertex_group = vertex_group
    if apply:
        _apply_modifier(low, modifier.name)
    return modifier


def relax(obj: bpy.types.Object, iterations: int = 5, factor: float = 0.5, keep_on: bpy.types.Object = None) -> None:
    """
    Evens out the spacing of a retopology mesh (Laplacian smoothing of positions), then snaps it back onto
    `keep_on` so relaxing never shrinks the form. Run it after a shrinkwrap pass that bunched vertices.

    :param obj: Mesh object.
    :param iterations: Smoothing passes.
    :param factor: 0..1 per pass.
    :param keep_on: The high poly to re-project onto (None: plain smoothing, which shrinks convex forms).
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    for _ in range(iterations):
        bmesh.ops.smooth_vert(edit_mesh, verts=[vertex for vertex in edit_mesh.verts if not vertex.is_boundary],
                              factor=factor, use_axis_x=True, use_axis_y=True, use_axis_z=True)
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    if keep_on is not None:
        shrinkwrap_fit(obj, keep_on, method="NEAREST_SURFACEPOINT", wrap_mode="ON_SURFACE")


# --- headless detail: multires levels, displacement maps ------------------------------------------------------

def multires_subdivide(obj: bpy.types.Object, levels: int, mode: str = "CATMULL_CLARK") -> int:
    """
    Adds a Multires modifier and subdivides it `levels` times. Sculpt-mode brushes do not run headless, so
    the top level is filled by multires_reshape from a displaced copy instead of by strokes.

    :param obj: Mesh object (closed, all quads is best: every level multiplies the faces by 4).
    :param levels: Subdivision levels to add (3 turns a 5k-triangle base into about 320k).
    :param mode: "CATMULL_CLARK" (smooth), "SIMPLE" (keeps the shape) or "LINEAR".
    :returns: The modifier's total levels.
    :raises RuntimeError: when a subdivide step does not finish.
    """
    modifier = obj.modifiers.get("Multires") or obj.modifiers.new("Multires", "MULTIRES")
    for _ in range(levels):
        _run(bpy.ops.object.multires_subdivide, obj, modifier=modifier.name, mode=mode)
    return modifier.total_levels


def multires_reshape(obj: bpy.types.Object, shaped: bpy.types.Object) -> None:
    """
    Copies the vertex positions of `shaped` into the top level of `obj`'s Multires modifier. `shaped` must
    have exactly the top level's topology: make it from a copy of `obj` with a Subdivision modifier of the
    same levels applied, then displace it.

    :raises RuntimeError: when the reshape does not finish (different topology is the usual cause).
    """
    _make_active(obj)
    shaped.select_set(True)
    override = {"object": obj, "active_object": obj, "selected_objects": [obj, shaped],
                "selected_editable_objects": [obj, shaped]}
    with bpy.context.temp_override(**override):
        outcome = bpy.ops.object.multires_reshape(modifier=obj.modifiers["Multires"].name)
    if "FINISHED" not in outcome:
        raise RuntimeError(f"multires_reshape returned {outcome}: is {shaped.name} the top level's topology?")


def height_image(name: str, heights: np.ndarray) -> bpy.types.Image:
    """
    A float, Non-Color image from a (rows, columns) array of heights in 0..1 (0.5 is no displacement with
    the Displace modifier's default mid level). Row 0 is the bottom of the image (V = 0).
    """
    rows, columns = heights.shape
    image = bpy.data.images.new(name, columns, rows, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    pixels = np.dstack([heights, heights, heights, np.ones_like(heights)]).astype(np.float32)
    image.pixels.foreach_set(pixels.ravel())
    return image


def displace(obj: bpy.types.Object, texture: bpy.types.Texture, strength: float, coordinates: str = "UV",
             vertex_group: str = None, mid_level: float = 0.5) -> bpy.types.Modifier:
    """
    Adds a Displace modifier along the normals: a procedural texture with LOCAL coordinates, or an image on
    UVs. A vertex group limits it to a region (the headless stand-in for a masked brush stroke).

    :param obj: Dense mesh object.
    :param texture: bpy.data.textures entry (VORONOI, CLOUDS, MUSGRAVE-like noise, or IMAGE).
    :param strength: Metres at full texture value.
    :param coordinates: "UV", "LOCAL", "GLOBAL" or "OBJECT".
    :param vertex_group: Mask group name, or None for the whole mesh.
    :param mid_level: Texture value that leaves the surface where it is.
    :returns: The modifier (apply it with construction_kit.apply_modifiers).
    """
    modifier = obj.modifiers.new(texture.name, "DISPLACE")
    modifier.texture = texture
    modifier.texture_coords = coordinates
    modifier.strength = strength
    modifier.mid_level = mid_level
    if vertex_group:
        modifier.vertex_group = vertex_group
    return modifier


def _distances_to(points: np.ndarray, target: bpy.types.Object) -> np.ndarray:
    """Distance (metres) from world-space points to the evaluated surface of an object."""
    from mathutils.bvhtree import BVHTree

    tree = BVHTree.FromObject(target, bpy.context.evaluated_depsgraph_get())
    to_local = target.matrix_world.inverted()
    scale = max(target.matrix_world.to_scale())
    distances = []
    for point in points:
        nearest = tree.find_nearest(to_local @ Vector(point))
        distances.append(nearest[3] * scale if nearest[0] is not None else math.inf)
    return np.array(distances)


def _world_points(obj: bpy.types.Object, limit: int) -> np.ndarray:
    """Up to `limit` evaluated world-space vertices of an object, evenly subsampled."""
    import construction_kit

    points = construction_kit.world_vertices(obj)
    step = max(1, len(points) // limit)
    return points[::step]


def surface_deviation(low: bpy.types.Object, high: bpy.types.Object, sample_limit: int = 20000) -> dict:
    """
    How closely a low poly follows a high poly, both ways (world space, metres):
    - low to high: how far the low poly's vertices sit off the high surface (0 after a shrinkwrap);
    - high to low: how far the high surface sits from the low poly, the silhouette and volume a bake has to
      cover. The cage extrusion must exceed the high-to-low maximum.

    :param low: Retopology mesh.
    :param high: Sculpt / high poly.
    :param sample_limit: Most vertices sampled on each side.
    :returns: {"low_to_high": {"mean_m", "p95_m", "max_m"}, "high_to_low": {...}}.
    """
    def summary(values: np.ndarray) -> dict:
        return {"mean_m": round(float(values.mean()), 6), "p95_m": round(float(np.percentile(values, 95)), 6),
                "max_m": round(float(values.max()), 6)}

    return {"low_to_high": summary(_distances_to(_world_points(low, sample_limit), high)),
            "high_to_low": summary(_distances_to(_world_points(high, sample_limit), low))}


def topology_report(obj: bpy.types.Object, joints: list = (), joint_radius: float = 0.04) -> dict:
    """
    The topology numbers a character mesh is reviewed on: face types, poles (interior vertices whose
    valence is not 4), manifold state, and poles that sit inside a deformation zone (within
    `joint_radius` of a joint pivot), where they pinch when the joint bends.

    :param obj: Mesh object.
    :param joints: World-space joint pivots to keep poles away from (elbows, knees, shoulders, hips).
    :param joint_radius: Radius of each deformation zone, metres.
    :returns: {"triangles", "quads", "tris", "ngons", "poles", "poles_by_valence", "poles_at_joints",
        "manifold", "non_manifold_edges"}.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    edit_mesh.transform(obj.matrix_world)
    sides = [len(face.verts) for face in edit_mesh.faces]
    poles, by_valence = [], {}
    for vertex in edit_mesh.verts:
        if vertex.is_boundary or vertex.is_wire:
            continue
        valence = len(vertex.link_edges)
        if valence != REGULAR_VALENCE:
            poles.append(vertex.co.copy())
            by_valence[valence] = by_valence.get(valence, 0) + 1
    edit_mesh.free()
    at_joints = 0
    if poles and joints:
        tree = KDTree(len(poles))
        for index, position in enumerate(poles):
            tree.insert(position, index)
        tree.balance()
        at_joints = len({index for joint in joints for _, index, _ in tree.find_range(joint, joint_radius)})
    manifold = manifold_report(obj)
    return {"triangles": triangle_count(obj), "quads": sides.count(4), "tris": sides.count(3),
            "ngons": sum(1 for count in sides if count > 4), "poles": len(poles),
            "poles_by_valence": dict(sorted(by_valence.items())), "poles_at_joints": at_joints,
            "manifold": manifold["manifold"], "non_manifold_edges": manifold["non_manifold_edges"]}


# --- baking high to low ---------------------------------------------------------------------------------------

# Cycles samples for a geometry bake (normals and positions need one; AO needs many).
BAKE_SAMPLES = {"NORMAL": 1, "AO": 64}

# A correctly baked tangent-space normal map averages close to (0.5, 0.5, 1.0); blue below this means
# missed rays, flipped faces, or a map that is not a tangent-space normal map.
NORMAL_MAP_MIN_MEAN_BLUE = 0.78


def _bake_material(low: bpy.types.Object, image: bpy.types.Image) -> list:
    """Puts the bake target image node, active, into every material slot of the low poly (adding one when
    the low poly has none); returns the nodes added so they can be removed afterwards."""
    if not low.data.materials:
        low.data.materials.append(bpy.data.materials.new(low.name + "_Bake"))
    added = []
    for material in low.data.materials:
        tree = material.node_tree
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        tree.nodes.active = node
        added.append((tree, node))
    return added


def bake_high_to_low(low: bpy.types.Object, high: bpy.types.Object, size: int = 1024, bake_type: str = "NORMAL",
                     cage_extrusion: float = 0.02, max_ray_distance: float = 0.04, margin: int = 16,
                     cage_object: bpy.types.Object = None) -> bpy.types.Image:
    """
    Bakes the high poly onto the low poly's active UV map with Cycles (selected-to-active): a tangent-space
    normal map (OpenGL / +Y green, what glTF, BabylonJS and Unity read) or ambient occlusion. Rays start
    `cage_extrusion` outside the low poly (or from `cage_object`, an inflated copy with the same topology)
    and travel up to `max_ray_distance`. The default extrusion of 0 is a broken bake.

    :param low: Low poly with non-overlapping UVs, scale applied.
    :param high: High poly that the low poly encloses closely.
    :param size: Square image size in pixels.
    :param bake_type: "NORMAL" or "AO".
    :param cage_extrusion: Metres; larger than the furthest the high poly stands out of the low.
    :param max_ray_distance: Metres; about twice the extrusion.
    :param margin: Padding in pixels (16 at 2K, 8 at 1K, 4 at 512).
    :param cage_object: Optional cage mesh.
    :returns: A float image holding the bake (save it, or convert it to 8-bit sRGB / keep Non-Color data).
    :raises RuntimeError: when the bake does not finish.
    """
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = BAKE_SAMPLES.get(bake_type, 16)
    scene.cycles.device = "CPU"
    image = bpy.data.images.new(f"{low.name}_{bake_type.lower()}", size, size, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    added = _bake_material(low, image)
    settings = {"type": bake_type, "use_selected_to_active": True, "cage_extrusion": cage_extrusion,
                "max_ray_distance": max_ray_distance, "margin": margin, "margin_type": "ADJACENT_FACES",
                "normal_space": "TANGENT", "normal_r": "POS_X", "normal_g": "POS_Y", "normal_b": "POS_Z",
                "use_clear": True}
    if cage_object is not None:
        settings.update(use_cage=True, cage_object=cage_object.name)
    bpy.context.view_layer.update()
    for other in bpy.context.view_layer.objects:
        other.select_set(other in (low, high))
    bpy.context.view_layer.objects.active = low
    with bpy.context.temp_override(object=low, active_object=low, selected_objects=[low, high],
                                   selected_editable_objects=[low, high]):
        outcome = bpy.ops.object.bake(**settings)
    for tree, node in added:
        tree.nodes.remove(node)
    if "FINISHED" not in outcome:
        raise RuntimeError(f"bake returned {outcome}")
    return image


def _image_array(image: bpy.types.Image) -> np.ndarray:
    """(height, width, 4) float array of an image, row 0 at the bottom (Blender's order)."""
    pixels = np.empty(len(image.pixels), dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(image.size[1], image.size[0], 4)


def normal_map_stats(image: bpy.types.Image, low: bpy.types.Object = None) -> dict:
    """
    Sanity numbers for a baked tangent-space normal map, over the texels inside the UV islands when `low`
    is given (else the whole image): the mean colour (expect about 0.5, 0.5, 1.0) and the share of texels
    whose blue is under 0.5 (rays that missed or hit back faces).

    :returns: {"mean_rgb", "low_blue_share", "texels", "pass"}.
    """
    pixels = _image_array(image)
    mask = np.ones(pixels.shape[:2], dtype=bool) if low is None else _uv_mask(low, pixels.shape[1], pixels.shape[0])
    inside = pixels[mask][:, :3]
    mean = inside.mean(axis=0)
    low_blue = float((inside[:, 2] < 0.5).mean())
    return {"mean_rgb": [round(float(value), 4) for value in mean], "low_blue_share": round(low_blue, 5),
            "texels": int(mask.sum()), "pass": bool(mean[2] >= NORMAL_MAP_MIN_MEAN_BLUE and low_blue < 0.01)}


def _uv_mask(obj: bpy.types.Object, width: int, height: int) -> np.ndarray:
    """Boolean (height, width) mask of the texels covered by the object's UV faces (row 0 at the bottom)."""
    import image_measure

    uv_loops = obj.data.uv_layers.active.data
    mask = np.zeros((height, width), dtype=bool)
    for polygon in obj.data.polygons:
        points = np.array([tuple(uv_loops[index].uv) for index in polygon.loop_indices]) * (width, height)
        mask |= image_measure.fill_polygon(height, width, points)
    return mask


def _sample(pixels: np.ndarray, uv_point) -> np.ndarray:
    """Bilinear sample of a (rows, columns, 4) image at a UV coordinate."""
    height, width = pixels.shape[:2]
    column, row = uv_point[0] * width - 0.5, uv_point[1] * height - 0.5
    left, bottom_row = int(np.floor(column)), int(np.floor(row))
    column_fraction, row_fraction = column - left, row - bottom_row
    left, right = np.clip([left, left + 1], 0, width - 1)
    bottom_row, top_row = np.clip([bottom_row, bottom_row + 1], 0, height - 1)
    lower = pixels[bottom_row, left] * (1 - column_fraction) + pixels[bottom_row, right] * column_fraction
    upper = pixels[top_row, left] * (1 - column_fraction) + pixels[top_row, right] * column_fraction
    return lower * (1 - row_fraction) + upper * row_fraction


def _inside_polygon(point: np.ndarray, polygon: np.ndarray) -> bool:
    """Even-odd test of a 2D point against a polygon (UV face)."""
    inside = False
    count = len(polygon)
    for index in range(count):
        (start_u, start_v), (end_u, end_v) = polygon[index], polygon[(index + 1) % count]
        if (start_v > point[1]) != (end_v > point[1]):
            crossing = start_u + (point[1] - start_v) * (end_u - start_u) / (end_v - start_v)
            if point[0] < crossing:
                inside = not inside
    return inside


def normal_seam_report(low: bpy.types.Object, image: bpy.types.Image, high: bpy.types.Object,
                       inset_pixels: float = 2.0, limit_degrees: float = 5.0) -> dict:
    """
    Checks a tangent-space normal map along its UV seams, where bake and tangent errors show in an engine.
    Along every UV seam edge (at a quarter, half and three quarters of its length) the map is sampled just
    inside each of the two islands and decoded exactly as a shader does: through the MikkTSpace tangent
    frame interpolated at that point (OpenGL, +Y green). Each decoded normal is compared with the high
    poly's smooth normal where the bake ray from that point lands. A clean bake decodes to the high poly's
    normal on both sides of every seam, so nothing shows; a wrong green channel, a different tangent basis,
    missed rays or skew all show up as error. Samples that would land outside their own UV face (a sliver
    thinner than the inset) are skipped.

    Tangents come from Blender's MikkTSpace, the frame glTF asks for and Unity uses; ship them in the file
    (export_tangents) for BabylonJS, which otherwise derives its own frame in the shader.

    :param low: Low poly with the UV map the image was baked to (active).
    :param image: The baked tangent-space normal map.
    :param high: The high poly it was baked from.
    :param inset_pixels: How far inside each island to sample.
    :param limit_degrees: Errors above this count as visible.
    :returns: {"seam_samples", "error_median_degrees", "error_p95_degrees", "error_over_limit_share"}.
    """
    mesh = low.data
    mesh.calc_tangents(uvmap=mesh.uv_layers.active.name)
    uv_loops = mesh.uv_layers.active.data
    pixels = _image_array(image)
    inset = inset_pixels / image.size[0]
    truth = (_SmoothSurface(high), high.matrix_world.inverted() @ low.matrix_world,
             (low.matrix_world.inverted() @ high.matrix_world).to_3x3())
    corners_by_edge = {}
    for polygon in mesh.polygons:
        loops = list(polygon.loop_indices)
        outline = np.array([tuple(uv_loops[index].uv) for index in loops])
        for position, loop_index in enumerate(loops):
            next_index = loops[(position + 1) % len(loops)]
            key = tuple(sorted((mesh.loops[loop_index].vertex_index, mesh.loops[next_index].vertex_index)))
            corners_by_edge.setdefault(key, []).append((loop_index, next_index, outline, loops))
    errors = []
    for corners in corners_by_edge.values():
        if len(corners) != 2 or _shares_uvs(uv_loops, corners):
            continue
        for fraction in (0.25, 0.5, 0.75):
            for corner in corners:
                side = _seam_side_normal(mesh, uv_loops, pixels, corner, fraction, inset)
                if side is not None:
                    decoded, point, ray = side
                    errors.append(_angle(decoded, _true_normal(truth, point, ray)))
    mesh.free_tangents()
    values = np.array(errors) if errors else np.zeros(1)
    return {"seam_samples": len(errors), "error_median_degrees": round(float(np.median(values)), 3),
            "error_p95_degrees": round(float(np.percentile(values, 95)), 3),
            "error_over_limit_share": round(float((values > limit_degrees).mean()), 4)}


def _angle(first: np.ndarray, second: np.ndarray) -> float:
    """Angle in degrees between two unit vectors."""
    return math.degrees(math.acos(float(np.clip(np.dot(first, second), -1.0, 1.0))))


class _SmoothSurface:
    """The high poly's evaluated triangles with their smooth (corner) normals, for ray casts that return the
    interpolated normal a baker sees, not the flat facet normal."""

    def __init__(self, obj: bpy.types.Object):
        """Copies the evaluated mesh's triangles, positions and corner normals and builds a BVH over them."""
        from mathutils.bvhtree import BVHTree

        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.to_mesh()
        try:
            mesh.calc_loop_triangles()
            self.positions = [vertex.co.copy() for vertex in mesh.vertices]
            self.triangles = [tuple(triangle.vertices) for triangle in mesh.loop_triangles]
            self.normals = [[mesh.corner_normals[loop].vector.copy() for loop in triangle.loops]
                            for triangle in mesh.loop_triangles]
        finally:
            evaluated.to_mesh_clear()
        self.tree = BVHTree.FromPolygons(self.positions, self.triangles, epsilon=0.0)

    def normal_at(self, hit) -> Vector:
        """Barycentric blend of the hit triangle's corner normals at the hit location."""
        location, _, index, _ = hit
        corners = [self.positions[vertex] for vertex in self.triangles[index]]
        weights = _barycentric(location, *corners)
        blended = sum((normal * weight for normal, weight in zip(self.normals[index], weights)), Vector())
        return blended.normalized()


def _barycentric(point: Vector, first: Vector, second: Vector, third: Vector) -> tuple:
    """Barycentric weights of a point (on the triangle's plane) for its three corners."""
    edge_one, edge_two, offset = second - first, third - first, point - first
    dot_11, dot_12, dot_22 = edge_one.dot(edge_one), edge_one.dot(edge_two), edge_two.dot(edge_two)
    dot_o1, dot_o2 = offset.dot(edge_one), offset.dot(edge_two)
    denominator = dot_11 * dot_22 - dot_12 * dot_12
    if abs(denominator) < 1e-20:
        return (1.0, 0.0, 0.0)
    second_weight = (dot_22 * dot_o1 - dot_12 * dot_o2) / denominator
    third_weight = (dot_11 * dot_o2 - dot_12 * dot_o1) / denominator
    return (1.0 - second_weight - third_weight, second_weight, third_weight)


def _true_normal(truth: tuple, point: np.ndarray, direction: np.ndarray) -> np.ndarray:
    """
    The high poly's smooth normal where a bake ray from a low-poly surface point lands (cast along the low
    poly's normal, both ways, the nearer hit wins; the nearest surface point when both miss), in the low
    poly's object space.
    """
    surface, to_high, to_low = truth
    origin = to_high @ Vector(point)
    axis = (to_high.to_3x3() @ Vector(direction)).normalized()
    hits = [hit for hit in (surface.tree.ray_cast(origin, axis), surface.tree.ray_cast(origin, -axis))
            if hit[0] is not None]
    hit = min(hits, key=lambda item: item[3]) if hits else surface.tree.find_nearest(origin)
    result = np.array(to_low @ surface.normal_at(hit))
    return result / np.linalg.norm(result)


def _shares_uvs(uv_loops, corners: list) -> bool:
    """True when both faces use the same UV coordinates along the edge (not a seam)."""
    (first_a, second_a), (first_b, second_b) = corners[0][:2], corners[1][:2]
    pairs = ((first_a, second_b), (second_a, first_b))
    return all((uv_loops[left].uv - uv_loops[right].uv).length < 1e-6 for left, right in pairs)


def _seam_side_normal(mesh: bpy.types.Mesh, uv_loops, pixels: np.ndarray, corner: tuple, fraction: float,
                      inset: float):
    """
    (decoded object-space normal, object-space surface point, interpolated low-poly normal) just inside one
    face along a seam edge, or None when the face is a sliver thinner than the inset. The tangent frame is
    interpolated at the sample point from the face's corners, as a shader interpolates vertex attributes.
    """
    first, second, outline, loops = corner
    start, end = np.array(uv_loops[first].uv), np.array(uv_loops[second].uv)
    on_edge = start + (end - start) * fraction
    direction = end - start
    inward = np.array([-direction[1], direction[0]])
    inward /= max(np.linalg.norm(inward), 1e-12)
    if not _inside_polygon(on_edge + inward * inset, outline):
        inward = -inward
    sample_uv = on_edge + inward * inset
    if not _inside_polygon(sample_uv, outline):
        return None
    weights = _uv_weights(loops, outline, sample_uv)
    point = sum(weight * np.array(mesh.vertices[mesh.loops[loop].vertex_index].co) for loop, weight in weights)
    normal = sum(weight * np.array(mesh.corner_normals[loop].vector) for loop, weight in weights)
    tangent = sum(weight * np.array(mesh.loops[loop].tangent) for loop, weight in weights)
    sign = mesh.loops[weights[0][0]].bitangent_sign
    return _decode(_sample(pixels, sample_uv), tangent, normal, sign), point, normal / np.linalg.norm(normal)


def _uv_weights(loops: list, outline: np.ndarray, sample_uv: np.ndarray) -> list:
    """[(loop index, barycentric weight)] of a UV point in the fan triangle of the face that holds it."""
    for index in range(1, len(loops) - 1):
        corners = outline[[0, index, index + 1]]
        matrix = np.array([corners[1] - corners[0], corners[2] - corners[0]]).T
        if abs(np.linalg.det(matrix)) < 1e-14:
            continue
        second, third = np.linalg.solve(matrix, sample_uv - corners[0])
        if second >= -1e-6 and third >= -1e-6 and second + third <= 1.0 + 1e-6:
            return [(loops[0], 1.0 - second - third), (loops[index], second), (loops[index + 1], third)]
    return [(loop, 1.0 / len(loops)) for loop in loops]


def _decode(texel: np.ndarray, tangent: np.ndarray, normal: np.ndarray, sign: float) -> np.ndarray:
    """Object-space normal from a tangent-space texel (OpenGL / +Y green) and an interpolated frame."""
    normal = normal / np.linalg.norm(normal)
    tangent = tangent - normal * np.dot(tangent, normal)
    tangent /= np.linalg.norm(tangent)
    bitangent = sign * np.cross(normal, tangent)
    local = texel[:3] * 2.0 - 1.0
    decoded = tangent * local[0] + bitangent * local[1] + normal * local[2]
    return decoded / np.linalg.norm(decoded)
