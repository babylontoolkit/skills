"""
bt-blender hard-surface panels: the cut and finishing operations professional hard-surface modellers use
on a cage or a mid-poly mesh, done on data (bmesh) so they run headless and give the same result every run.

    import construction_kit as kit
    import hard_surface_panels as panels

    plate = panels.grid_plate("Panel", 0.60, 0.40, 0.04, columns=6, rows=4)
    recess = panels.inset_recess(plate, panels.top_faces_in(plate, (-0.15, 0.15), (-0.10, 0.10)), 0.02, 0.012)
    kit.subdivision_cage(plate, levels=2, holding_corner_radius=0.004,
                         holding_edges=recess["rim_edges"] + recess["floor_edges"] + panels.outline_edges(plate))

What is in it:
- a cage to cut into: grid_plate (a slab with a quad grid on top, so every cut lands on existing loops);
- picking faces and edges by position (headless scripts cannot click): top_faces_in, edges_between,
  outline_edges;
- cuts that stay subdivision-friendly because they follow the grid: inset_recess (a recessed panel or
  hatch, vertical walls), panel_groove (a V panel line from two insets), round_hole (a socket whose side
  count is the grid patch's boundary count: 8 on a 2 x 2 patch, 16 on 4 x 4);
- the mid-poly route: boolean_cut (every cutter in one cut, volume-checked, rim edges found by material;
  it lives in construction_kit and is re-exported here, as are evaluated_volume and edges_between),
  mid_poly_finish (angle bevel with hardened normals, then face-area weighted normals), transfer_normals
  (copy smooth normals from an uncut proxy so shading flows around cuts).

Lengths are metres. Every function that changes topology returns edge or face indices valid for the mesh
it leaves behind, so the next step (holding loops, sharp design lines) can use them directly.
"""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Vector

import construction_kit as kit

# A face counts as facing up when its normal's Z is at least this.
UP_FACING = 0.9

# Two face sets touch along an edge when it is shared by one face of each.
EDGE_FACE_COUNT = 2

# Coplanar faces within this angle are merged after a boolean (dissolve_limit), in degrees, and the material
# slot the cutters bring into a boolean so the rim edges can be found afterwards (the kit's values).
BOOLEAN_CLEANUP_DEGREES = kit.BOOLEAN_CLEANUP_DEGREES
CUTTER_MATERIAL_SLOT = kit.CUTTER_MATERIAL_SLOT

# Mid-poly defaults: bevel angle limit in degrees, and the Weighted Normal modifier's weight (50 = neutral).
MID_POLY_ANGLE_DEGREES = 30.0
WEIGHTED_NORMAL_WEIGHT = 50

# Bevel profile shape that gives a circular (fillet) cross-section.
CIRCULAR_PROFILE = 0.5


# --- building and picking ------------------------------------------------------------------------------------

def grid_plate(name: str, width: float, depth: float, thickness: float, columns: int, rows: int) -> bpy.types.Object:
    """
    A slab with a regular quad grid on its top face: the cage that panel cuts are made into. The grid's
    lines are where cuts may start and end, so choose columns and rows so that every planned cut lands on
    grid lines (a hatch 0.30 m wide on a 0.60 m plate wants an even column count).

    :param name: Object and mesh name.
    :param width: Size along X in metres (centred on 0).
    :param depth: Size along Y in metres (centred on 0).
    :param thickness: Size along Z in metres (bottom at z = 0).
    :param columns: Grid faces along X.
    :param rows: Grid faces along Y.
    :returns: The new object, linked to the scene, with outward normals.
    :raises ValueError: for non-positive sizes or counts.
    """
    if min(width, depth, thickness) <= 0 or columns < 1 or rows < 1:
        raise ValueError("grid_plate needs positive sizes and at least one column and row")
    edit_mesh = bmesh.new()
    grid = [[edit_mesh.verts.new((-width / 2 + width * column / columns, -depth / 2 + depth * row / rows, 0.0))
             for column in range(columns + 1)] for row in range(rows + 1)]
    faces = [edit_mesh.faces.new((grid[row][column], grid[row][column + 1], grid[row + 1][column + 1], grid[row + 1][column]))
             for row in range(rows) for column in range(columns)]
    extruded = bmesh.ops.extrude_face_region(edit_mesh, geom=faces)
    lifted = [element for element in extruded["geom"] if isinstance(element, bmesh.types.BMVert)]
    bmesh.ops.translate(edit_mesh, verts=lifted, vec=(0.0, 0.0, thickness))
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    mesh = bpy.data.meshes.new(name)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def top_faces_in(obj: bpy.types.Object, x_range: tuple, y_range: tuple) -> list:
    """
    Indices of the up-facing faces whose centres lie inside a rectangle (object space): how a script picks
    the region of a cut.

    :param obj: Mesh object.
    :param x_range: (minimum, maximum) X in metres.
    :param y_range: (minimum, maximum) Y in metres.
    :returns: Face indices, ascending.
    """
    return [polygon.index for polygon in obj.data.polygons
            if polygon.normal.z >= UP_FACING
            and x_range[0] <= polygon.center.x <= x_range[1] and y_range[0] <= polygon.center.y <= y_range[1]]


# The line where two face regions meet; shared with construction_kit (one copy).
edges_between = kit.edges_between


def outline_edges(obj: bpy.types.Object, crease_degrees: float = 60.0) -> list:
    """
    Indices of the edges where the faces meet at more than `crease_degrees`: the outer corners of a slab
    or a box, which need holding loops before subdivision.

    :param obj: Mesh object.
    :param crease_degrees: Smallest dihedral angle (between face normals) that counts as a corner.
    :returns: Edge indices.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    limit = math.radians(crease_degrees)
    indices = [edge.index for edge in edit_mesh.edges
               if len(edge.link_faces) == EDGE_FACE_COUNT and edge.calc_face_angle(0.0) >= limit]
    edit_mesh.free()
    return indices


def _region_normal(faces: list) -> Vector:
    """Area-weighted average normal of a face region."""
    total = Vector()
    for face in faces:
        total += face.normal * face.calc_area()
    return total.normalized()


def _write_back(obj: bpy.types.Object, edit_mesh: bmesh.types.BMesh, edge_sets: dict, face_sets: dict) -> dict:
    """Indexes the bmesh, collects the named element sets as index lists, writes the mesh and frees the bmesh."""
    edit_mesh.verts.index_update()
    edit_mesh.edges.index_update()
    edit_mesh.faces.index_update()
    report = {name: sorted(edge.index for edge in edges) for name, edges in edge_sets.items()}
    report.update({name: sorted(face.index for face in faces) for name, faces in face_sets.items()})
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    obj.data.update()
    return report


def _faces_of(obj: bpy.types.Object, face_indices: list) -> tuple:
    """A bmesh of the object and the BMFace list for the indices."""
    if not face_indices:
        raise ValueError("no faces given: pick the region with top_faces_in first")
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    edit_mesh.faces.ensure_lookup_table()
    return edit_mesh, [edit_mesh.faces[index] for index in face_indices]


def _sink_region(edit_mesh: bmesh.types.BMesh, faces: list, depth: float) -> tuple:
    """Extrudes a face region straight down its normal by `depth`; returns (floor faces, wall faces)."""
    normal = _region_normal(faces)
    extruded = bmesh.ops.extrude_face_region(edit_mesh, geom=faces)
    floor = {element for element in extruded["geom"] if isinstance(element, bmesh.types.BMFace)}
    floor_verts = [element for element in extruded["geom"] if isinstance(element, bmesh.types.BMVert)]
    bmesh.ops.translate(edit_mesh, verts=floor_verts, vec=-normal * depth)
    # FACES (not FACES_ONLY) also removes the edges inside the old region, which would be left as wire edges.
    bmesh.ops.delete(edit_mesh, geom=[face for face in faces if face.is_valid], context="FACES")
    walls = {face for vertex in floor_verts for face in vertex.link_faces if face not in floor}
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    return floor, walls


# --- subdivision-friendly cuts -------------------------------------------------------------------------------

def inset_recess(obj: bpy.types.Object, face_indices: list, rim_width: float, depth: float) -> dict:
    """
    Cuts a recessed panel (hatch, access panel, vent bed) into a cage: the region is inset by `rim_width`,
    which leaves a quad ring of support topology around it, then sunk straight down by `depth`, so the
    walls are vertical. Give the returned rim and floor edges holding loops (subdivision_cage) or a bevel
    (mid-poly): the rim is the convex edge that catches the highlight, the floor edge the concave one.

    :param obj: Mesh object (a cage with grid topology, e.g. grid_plate).
    :param face_indices: The region's faces (one connected patch on a flat or gently curved surface).
    :param rim_width: Width of the support ring left between the region and the surrounding faces, metres.
        Keep it at least twice the holding-loop width you will use (radius / 0.57), so the loops do not
        collide.
    :param depth: How far the panel floor sinks, metres. Deeper than the holding-loop width.
    :returns: {"rim_edges", "floor_edges", "floor_faces", "wall_faces", "ring_faces"} as index lists.
    :raises ValueError: when no faces are given.
    """
    edit_mesh, faces = _faces_of(obj, face_indices)
    ring = set(bmesh.ops.inset_region(edit_mesh, faces=faces, thickness=rim_width, use_even_offset=True)["faces"])
    floor, walls = _sink_region(edit_mesh, faces, depth)
    return _write_back(obj, edit_mesh,
                       {"rim_edges": edges_between(edit_mesh, ring, walls), "floor_edges": edges_between(edit_mesh, walls, floor)},
                       {"floor_faces": floor, "wall_faces": walls, "ring_faces": ring})


def panel_groove(obj: bpy.types.Object, face_indices: list, width: float, depth: float) -> dict:
    """
    A V-shaped panel line around a region: two insets of half the width each, the first sinking the region
    by `depth` and the second lifting it back, so the region ends at its old height with a groove around
    it. This is the geometric panel line of a mid-poly or cage model; below about 2 screen pixels wide it
    aliases, so far-seen panel lines go into the normal map or a trim instead.

    :param obj: Mesh object.
    :param face_indices: The panel's faces.
    :param width: Groove width at the surface, metres.
    :param depth: Groove depth, metres.
    :returns: {"lip_edges" (both top edges of the groove), "bottom_edges", "groove_faces"}.
    :raises ValueError: when no faces are given.
    """
    edit_mesh, faces = _faces_of(obj, face_indices)
    outer_wall = set(bmesh.ops.inset_region(edit_mesh, faces=faces, thickness=width / 2.0, depth=-depth,
                                            use_even_offset=True)["faces"])
    inner_wall = set(bmesh.ops.inset_region(edit_mesh, faces=faces, thickness=width / 2.0, depth=depth,
                                            use_even_offset=True)["faces"])
    panel = set(faces)
    surround = {face for edge in edges_of_faces(outer_wall) for face in edge.link_faces} - outer_wall - inner_wall - panel
    lips = edges_between(edit_mesh, outer_wall, surround) + edges_between(edit_mesh, inner_wall, panel)
    return _write_back(obj, edit_mesh, {"lip_edges": lips, "bottom_edges": edges_between(edit_mesh, outer_wall, inner_wall)},
                       {"groove_faces": outer_wall | inner_wall})


def edges_of_faces(faces: set) -> set:
    """Every edge of a face set."""
    return {edge for face in faces for edge in face.edges}


def _boundary_loop(faces: list) -> list:
    """The ordered boundary vertices of a disc-shaped face region."""
    region = set(faces)
    boundary = [edge for edge in edges_of_faces(region) if sum(face in region for face in edge.link_faces) == 1]
    neighbours = {}
    for edge in boundary:
        first, second = edge.verts
        neighbours.setdefault(first, []).append(second)
        neighbours.setdefault(second, []).append(first)
    start = boundary[0].verts[0]
    loop, previous = [start], None
    while len(loop) < len(neighbours):
        following = next(vertex for vertex in neighbours[loop[-1]] if vertex is not previous and vertex not in loop[-2:])
        previous = loop[-1]
        loop.append(following)
    return loop


def round_hole(obj: bpy.types.Object, face_indices: list, radius: float, depth: float, rim_width: float) -> dict:
    """
    A round socket (bolt hole, lamp seat, port) cut without a boolean: the region is inset to leave a
    support ring, its boundary is projected onto a circle, and the disc is sunk by `depth`. The hole has as
    many sides as the region's boundary has vertices (a 2 x 2 patch gives 8, a 4 x 4 patch 16), so the
    ring between the square and the circle is all quads and subdivides without pinching.

    :param obj: Mesh object with grid topology.
    :param face_indices: A square-ish patch of faces (2 x 2 or 4 x 4 on the grid).
    :param radius: Hole radius in metres; the patch must be wider than 2 x (radius + rim_width).
    :param depth: Socket depth in metres.
    :param rim_width: Width of the inset ring, metres.
    :returns: {"rim_edges", "floor_edges", "floor_faces", "wall_faces", "ring_faces", "sides"}.
    :raises ValueError: when no faces are given.
    """
    edit_mesh, faces = _faces_of(obj, face_indices)
    ring = set(bmesh.ops.inset_region(edit_mesh, faces=faces, thickness=rim_width, use_even_offset=True)["faces"])
    normal = _region_normal(faces)
    loop = _boundary_loop(faces)
    centre = sum((vertex.co for vertex in loop), Vector()) / len(loop)
    inner = {vertex for face in faces for vertex in face.verts} - set(loop)
    reach = max((vertex.co - centre).length for vertex in loop)
    for vertex in loop:
        offset = vertex.co - centre
        offset -= normal * offset.dot(normal)
        vertex.co = centre + offset.normalized() * radius
    for vertex in inner:
        vertex.co = centre + (vertex.co - centre) * (radius / reach)
    floor, walls = _sink_region(edit_mesh, faces, depth)
    report = _write_back(obj, edit_mesh,
                         {"rim_edges": edges_between(edit_mesh, ring, walls), "floor_edges": edges_between(edit_mesh, walls, floor)},
                         {"floor_faces": floor, "wall_faces": walls, "ring_faces": ring})
    report["sides"] = len(loop)
    return report


# --- mid-poly route -----------------------------------------------------------------------------------------

# Volume-checked booleans live in construction_kit (one copy each); these names keep working here.
evaluated_volume = kit.evaluated_volume
boolean_cut = kit.boolean_cut


def mid_poly_finish(obj: bpy.types.Object, bevel_width: float, segments: int = 2,
                    angle_degrees: float = MID_POLY_ANGLE_DEGREES, weighted_normals: bool = True,
                    flat_vertex_group=None) -> list:
    """
    The mid-poly finish for FACETED parts: an angle-limited bevel with hardened normals on every edge
    sharper than `angle_degrees`, then face-area weighted normals so the big flats shade flat and the
    shading turns inside the bevel. Never use it on rolled or curved surfaces (every facet would read);
    restrict the weighted normals to the flat panels with `flat_vertex_group` when a part has both.

    :param obj: Mesh object, scale applied.
    :param bevel_width: Bevel width in metres; keep one width across the asset (0.5-2 % of the part size).
    :param segments: 1-2 for a machined chamfer, 3+ for a soft round.
    :param angle_degrees: Edges sharper than this are bevelled.
    :param weighted_normals: Add the Weighted Normal modifier.
    :param flat_vertex_group: Optional vertex group limiting the weighted normals to flat panels.
    :returns: The modifier names, in stack order.
    """
    bevel = obj.modifiers.new("Bevel", "BEVEL")
    bevel.limit_method, bevel.angle_limit = "ANGLE", math.radians(angle_degrees)
    bevel.width, bevel.segments, bevel.profile = bevel_width, segments, CIRCULAR_PROFILE
    bevel.use_clamp_overlap, bevel.harden_normals, bevel.miter_outer = True, True, "MITER_ARC"
    bevel.face_strength_mode = "FSTR_AFFECTED"
    names = [bevel.name]
    if weighted_normals:
        weighted = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
        weighted.mode, weighted.weight, weighted.keep_sharp = "FACE_AREA", WEIGHTED_NORMAL_WEIGHT, True
        weighted.use_face_influence = True
        if flat_vertex_group:
            weighted.vertex_group = flat_vertex_group
        names.append(weighted.name)
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    return names


def transfer_normals(obj: bpy.types.Object, source: bpy.types.Object) -> None:
    """
    Copies custom normals from an uncut, smooth twin onto a part that has been cut, so the shading keeps
    flowing over the surface around the cut instead of pinching toward the new edges (Data Transfer:
    face-corner custom normals, nearest corner and best matching face normal). Applied in place.

    :param obj: The cut part.
    :param source: The uncut part, same placement (a copy made before cutting).
    """
    modifier = obj.modifiers.new("KeepSmoothNormals", "DATA_TRANSFER")
    modifier.object = source
    modifier.use_loop_data = True
    modifier.data_types_loops = {"CUSTOM_NORMAL"}
    modifier.loop_mapping = "NEAREST_POLYNOR"
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    kit.apply_modifiers(obj)


def corner_radius_in_section(obj: bpy.types.Object, axis: str, position: float, corner: tuple,
                             interior_angle_degrees: float = 90.0, window=None) -> float:
    """
    Measures how big the roll on an edge is, on the evaluated mesh, as the radius of the circular fillet
    that cuts the corner equally deep: the section through `position` is cut, the distance d from the sharp
    corner to the nearest surface point is taken (it lies on the bisector), and r = d / (1 / sin(a / 2) - 1)
    for an interior angle a (d = 0.414 r at 90 degrees).

    A circle fit is the wrong tool on a subdivided edge: the limit curve is not a circle, so the fitted
    radius depends on which points count as "off the flats" (0.038-0.086 m for one 0.05 m corner on
    Blender 5.3.0). The equal-depth radius is exact for a true fillet and returned 0.00399 m at
    subdivision levels 1-3 for loops sized for 0.004 m.

    :param obj: Mesh object (modifiers are evaluated).
    :param axis: Section plane normal, "X", "Y" or "Z".
    :param position: Plane position, metres.
    :param corner: (u, v) of the sharp (unrounded) corner in the section's two other coordinates, in axis
        order (for "X": (y, z)).
    :param interior_angle_degrees: Angle between the two flats inside the material (90 for a box edge).
    :param window: Only points within this distance of the corner are considered (default: any).
    :returns: The equal-depth fillet radius in metres.
    :raises ValueError: when the section has no points near the corner.
    """
    points = kit.section_points(obj, position, axis)
    distances = np.linalg.norm(points - np.array(corner, dtype=np.float64), axis=1)
    if window is not None:
        distances = distances[distances <= window]
    if len(distances) == 0:
        raise ValueError(f"the section at {axis} = {position} has no points near {corner}")
    half_angle = math.radians(interior_angle_degrees) / 2.0
    return float(distances.min() / (1.0 / math.sin(half_angle) - 1.0))
