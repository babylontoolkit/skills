"""
bt-blender game-ready outputs: LOD chains that keep the LOD0 shading, the measurement that proves it, and
collision proxies (convex hulls and boxes) named for the engines. Headless on Blender 5.3.

    import procedural_game_ready as game_ready

    lods = game_ready.lod_chain(obj, ratios=(0.5, 0.25))      # Name_LOD0, Name_LOD1, Name_LOD2 under an Empty "Name"
    print(game_ready.normal_deviation(lods[2], lods[0]))       # degrees: mean, p95, max
    hulls = game_ready.convex_hull_collider(lods[0], max_vertices=64)
    box = game_ready.box_collider(lods[0])

What is in it:
- lod_chain: decimated copies named <Name>_LOD<i> (Unity's importer builds an LOD Group from that suffix),
  with LOD0's custom normals transferred onto every level, so a lower level shades like LOD0 instead of
  re-smoothing its coarser faces (it lives in construction_kit and is re-exported here);
- normal_deviation: per-corner angle between a mesh's shading normals and a reference mesh's at the same
  surface point (mean, 95th percentile, max), for LODs, retopology and normal transfers;
- convex_hull_collider (UCX_<Name>_NN, one hull per loose part, vertex-limited), box_collider
  (UBX_<Name>_NN, oriented on the object's axes); both have no material and no UVs.
"""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import construction_kit as kit

# Data Transfer loop mapping for custom normals: the nearest corner of the nearest face, matched by face normal
# (the kit's value, used by lod_chain).
NORMAL_TRANSFER_MAPPING = kit.LOD_NORMAL_TRANSFER_MAPPING

# How far (share of the corner-to-face-centre distance) a corner sample moves into its own face before the
# lookup, so the sample lands on the correct side of a hard edge.
CORNER_NUDGE = 0.05

# Percentile reported with the mean and max deviation.
DEVIATION_PERCENTILE = 95

# Unity's convex MeshCollider takes at most 255 triangles; a hull of V vertices has 2V - 4 triangles.
UNITY_CONVEX_TRIANGLE_LIMIT = 255

# Loose parts smaller than this (metres, largest side) get no hull of their own.
MINIMUM_HULL_PART = 0.01

# Name prefixes for collision proxies (the industry convention; Unreal requires it, other tools ignore it).
CONVEX_PREFIX = "UCX"
BOX_PREFIX = "UBX"


# --- LODs -----------------------------------------------------------------------------------------------------

def triangle_count(obj: bpy.types.Object) -> int:
    """Triangles the mesh draws as."""
    return sum(len(polygon.vertices) - 2 for polygon in obj.data.polygons)


# LOD chains that keep LOD0's custom normals live in construction_kit (one copy); the name keeps working here.
lod_chain = kit.lod_chain


# --- normal deviation --------------------------------------------------------------------------------------------

def _world_mesh(obj: bpy.types.Object, depsgraph) -> dict:
    """
    The evaluated mesh as arrays, copied out before the temporary mesh is freed: world "vertices", world unit
    "normals" per corner, "corner_vertices" (vertex index per corner), and the triangulation as "triangle_loops"
    (three corner indices per triangle).
    """
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        matrix = np.array(obj.matrix_world)
        coordinates = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", coordinates)
        normals = np.empty(len(mesh.loops) * 3)
        mesh.corner_normals.foreach_get("vector", normals)
        corner_vertices = np.empty(len(mesh.loops), dtype=np.int64)
        mesh.loops.foreach_get("vertex_index", corner_vertices)
        mesh.calc_loop_triangles()
        triangle_loops = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("loops", triangle_loops)
    finally:
        evaluated.to_mesh_clear()
    world_normals = normals.reshape(-1, 3) @ np.linalg.inv(matrix[:3, :3])
    world_normals /= np.maximum(np.linalg.norm(world_normals, axis=1, keepdims=True), 1e-12)
    return {"vertices": coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3], "normals": world_normals,
            "corner_vertices": corner_vertices, "triangle_loops": triangle_loops.reshape(-1, 3)}


def _barycentric(point: np.ndarray, corners: np.ndarray) -> np.ndarray:
    """Barycentric weights of a point (on or near the triangle's plane) in a (3, 3) triangle."""
    edge_one, edge_two, to_point = corners[1] - corners[0], corners[2] - corners[0], point - corners[0]
    d11, d12, d22 = edge_one @ edge_one, edge_one @ edge_two, edge_two @ edge_two
    d1p, d2p = to_point @ edge_one, to_point @ edge_two
    denominator = d11 * d22 - d12 * d12
    if abs(denominator) < 1e-20:
        return np.array([1.0, 0.0, 0.0])
    second = (d22 * d1p - d12 * d2p) / denominator
    third = (d11 * d2p - d12 * d1p) / denominator
    return np.clip(np.array([1.0 - second - third, second, third]), 0.0, 1.0)


def normal_deviation(obj: bpy.types.Object, reference: bpy.types.Object) -> dict:
    """
    How far the shading of `obj` departs from `reference` (degrees). Every corner of `obj` is nudged into its
    own triangle (so it lands on the correct side of a hard edge); both meshes' shading normals are taken at
    that point, each interpolated across its triangle from the corner normals as the renderer interpolates
    them, and compared. Mean, 95th percentile and max over all corners; a mesh against itself gives 0.

    :param obj: The mesh to check (an LOD, a retopology).
    :param reference: The mesh it should shade like (LOD0, the source).
    :returns: {"mean", "p95", "max", "corners"}.
    """
    depsgraph = bpy.context.evaluated_depsgraph_get()
    target = _world_mesh(reference, depsgraph)
    checked = _world_mesh(obj, depsgraph)
    target_triangles = target["corner_vertices"][target["triangle_loops"]]
    tree = BVHTree.FromPolygons([Vector(vertex) for vertex in target["vertices"]], target_triangles.tolist())
    angles = []
    for loops in checked["triangle_loops"]:
        corners = checked["vertices"][checked["corner_vertices"][loops]]
        corner_normals = checked["normals"][loops]
        for position in range(len(corners)):
            own_weights = np.full(3, CORNER_NUDGE / 3.0)
            own_weights[position] += 1.0 - CORNER_NUDGE
            sample = own_weights @ corners
            location, _, triangle, _ = tree.find_nearest(Vector(sample))
            if triangle is None:
                continue
            weights = _barycentric(np.array(location), target["vertices"][target_triangles[triangle]])
            shading = weights @ target["normals"][target["triangle_loops"][triangle]]
            shading /= max(np.linalg.norm(shading), 1e-12)
            own = own_weights @ corner_normals
            own /= max(np.linalg.norm(own), 1e-12)
            cosine = float(np.clip(np.dot(own, shading), -1.0, 1.0))
            angles.append(math.degrees(math.acos(cosine)))
    values = np.array(angles)
    return {"mean": round(float(values.mean()), 3), "p95": round(float(np.percentile(values, DEVIATION_PERCENTILE)), 3),
            "max": round(float(values.max()), 3), "corners": len(values)}


# --- collision proxies -------------------------------------------------------------------------------------------

def _collider_object(name: str, edit_mesh: bmesh.types.BMesh, source: bpy.types.Object) -> bpy.types.Object:
    """A material-less, UV-less mesh object with the source's transform and parent."""
    # matrix_world is stale after a script sets .location until the view layer updates.
    bpy.context.view_layer.update()
    old = bpy.data.objects.get(name)
    if old is not None:
        bpy.data.objects.remove(old)
    mesh = bpy.data.meshes.new(name)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh)
    for collection in source.users_collection:
        collection.objects.link(obj)
    obj.parent = source.parent
    obj.matrix_world = source.matrix_world.copy()
    return obj


def _loose_parts(obj: bpy.types.Object) -> list:
    """Vertex coordinate arrays (object space) of each loose part of the evaluated mesh."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        coordinates = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", coordinates)
        points = coordinates.reshape(-1, 3)
        parent = list(range(len(points)))

        def root(index: int) -> int:
            while parent[index] != index:
                parent[index] = parent[parent[index]]
                index = parent[index]
            return index

        for edge in mesh.edges:
            first, second = root(edge.vertices[0]), root(edge.vertices[1])
            parent[first] = second
        groups = {}
        for index in range(len(points)):
            groups.setdefault(root(index), []).append(index)
        return [points[indices] for indices in groups.values()]
    finally:
        evaluated.to_mesh_clear()


def _farthest_point_subset(points: np.ndarray, count: int) -> np.ndarray:
    """`count` points spread over the set: start at the lowest-x point, then always add the farthest one."""
    chosen = [int(np.argmin(points[:, 0]))]
    distance = np.linalg.norm(points - points[chosen[0]], axis=1)
    while len(chosen) < min(count, len(points)):
        index = int(np.argmax(distance))
        chosen.append(index)
        distance = np.minimum(distance, np.linalg.norm(points - points[index], axis=1))
    return points[chosen]


def _hull_bmesh(points: np.ndarray) -> bmesh.types.BMesh:
    """The convex hull of a point set as a closed, triangulated bmesh (interior points removed)."""
    edit_mesh = bmesh.new()
    vertices = [edit_mesh.verts.new(point) for point in points]
    result = bmesh.ops.convex_hull(edit_mesh, input=vertices, use_existing_faces=False)
    leftovers = {element for element in result["geom_interior"] + result["geom_unused"]
                 if isinstance(element, bmesh.types.BMVert)}
    bmesh.ops.delete(edit_mesh, geom=list(leftovers), context="VERTS")
    bmesh.ops.triangulate(edit_mesh, faces=edit_mesh.faces[:])
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    return edit_mesh


def convex_hull_collider(obj: bpy.types.Object, max_vertices: int = 64, per_part: bool = True) -> list:
    """
    Convex hull proxies for physics, named UCX_<Name>_00, _01, ...: one hull per loose part (a concave
    asset made of convex pieces becomes a compound of exact hulls), or one hull around everything. A hull
    over `max_vertices` is rebuilt from a farthest-point subset of its vertices, which keeps the extremes, so it
    shrinks only between them. Unity's convex MeshCollider caps a hull at 255 triangles (129 vertices).

    :param obj: The mesh (its evaluated geometry, in object space; the proxies copy its transform).
    :param max_vertices: Vertex budget per hull.
    :param per_part: One hull per loose part (parts below MINIMUM_HULL_PART are skipped) or one in total.
    :returns: The hull objects.
    :raises ValueError: when max_vertices would exceed Unity's convex limit.
    """
    if 2 * max_vertices - 4 > UNITY_CONVEX_TRIANGLE_LIMIT:
        raise ValueError(f"max_vertices {max_vertices} gives more than {UNITY_CONVEX_TRIANGLE_LIMIT} triangles")
    base = kit.lod_base_name(obj.name)
    parts = _loose_parts(obj) if per_part else [np.concatenate(_loose_parts(obj))]
    hulls = []
    for points in parts:
        if np.ptp(points, axis=0).max() < MINIMUM_HULL_PART:
            continue
        edit_mesh = _hull_bmesh(points)
        if len(edit_mesh.verts) > max_vertices:
            hull_points = np.array([vertex.co[:] for vertex in edit_mesh.verts])
            edit_mesh.free()
            edit_mesh = _hull_bmesh(_farthest_point_subset(hull_points, max_vertices))
        hulls.append(_collider_object(f"{CONVEX_PREFIX}_{base}_{len(hulls):02d}", edit_mesh, obj))
    return hulls


def box_collider(obj: bpy.types.Object) -> bpy.types.Object:
    """
    A box proxy, UBX_<Name>_00, on the object's own axes around its evaluated geometry. A box is the cheapest
    shape in every physics engine; prefer it whenever it covers the asset well (crates, walls, steps).
    """
    points = np.concatenate(_loose_parts(obj))
    low, high = points.min(axis=0), points.max(axis=0)
    edit_mesh = bmesh.new()
    bmesh.ops.create_cube(edit_mesh, size=1.0)
    for vertex in edit_mesh.verts:
        vertex.co = Vector(low + (np.array(vertex.co) + 0.5) * (high - low))
    return _collider_object(f"{BOX_PREFIX}_{kit.lod_base_name(obj.name)}_00", edit_mesh, obj)
