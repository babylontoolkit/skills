"""
bt-blender construction kit: build professional forms in headless Blender from measurements instead of
stacking primitives. Import it from a build script:

    import sys; sys.path.insert(0, "<skilldir>/scripts/blender")
    import construction_kit as kit

    kit.clear_default_scene()
    section = kit.rounded_section(0.42, 0.30, 0.06, 0.02, segments=5)
    body = kit.loft("Body", [(y, section) for y in (-0.5, 0.0, 0.5)])

What is in it, by form language:
- rounded, flowing forms: rounded_section + loft (sections with per-station corner radii; quad caps),
  profile_spin, curve_tube, design_line_cage (a quad cage on named design lines, sharpness per line) +
  cage_audit (poles, non-quads, edge ratio), subdivision_cage (holding loops, creases, shrink correction),
  sdf_inflate (moulded parts from one side-view mask);
- faceted / boxy forms: bevel_edges (multi-segment, weight-limited, hardened normals);
- finishing: shade_smooth (sharp only on design lines), weld (keeps split normals), mirror,
  apply_modifiers (realises Geometry Nodes instances first, so none are dropped), smart_unwrap;
- shared part operations the domain modules build on: boolean_cut (every cutter in one volume-checked
  cut, rim edges returned), radial_array (copies round an axis), lod_chain (decimated LODs that keep
  LOD0's custom normals);
- measuring: world_vertices, section_points, section_extent, evaluated_volume, edges_between;
- blueprint and traces: load_blueprint (the reference views as image planes, from the `blueprint` tool),
  load_traces (traced outlines and design curves, from the `trace` tool; records the curves read) and
  stamp_traces (marks the parts built on them with the curves the build read; a spec's "require_traces"
  gates on the stamp and on the geometry following the traces).

Everything works on data (bmesh, mesh attributes, modifiers) except smart_unwrap, which needs the UV
operator. Lengths are metres; Blender is Z-up and the model faces -Y (glTF / BabylonJS forward).

Technique credits (ideas re-expressed, no code copied): the loft / profile_spin / curve_tube toolbox and
apply_modifiers follow majidmanzarpour/blender-game-skills (build_template.py); the rounded-rectangle
section with keystone follows NASA OpenVSP's cross-section definitions. sdf_inflate ports the
superellipse inflate field of colinurbs/claude-modeling-skills -- see sdf_inflate for its notice.
"""
import math
import os
import warnings

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

import geometry_nodes_builders as gn
import reference_traces

# A corner radius of 0 becomes a fillet this share of the section size, so every section keeps the same
# point count for lofting. Mark that edge sharp if it must read crisp.
MINIMUM_RADIUS_FRACTION = 0.001

# Tangent points stop this share short of a neighbouring point, so no two section points coincide.
TANGENT_CLEARANCE = 0.001

# Positions closer than this (metres) count as on the plane / on the axis.
GEOMETRY_EPSILON = 1e-9

# Default iteration limit and convergence tolerance of the subdivision shrink correction.
SHRINK_ITERATIONS = 4
SHRINK_TOLERANCE_PERCENT = 0.5

# Relative scale step used to measure how the stations respond to each other during shrink correction.
SHRINK_RESPONSE_STEP = 0.01

# Holding loops: a two-segment bevel at profile 1.0 rolls the subdivided corner to a radius of
# HOLDING_RADIUS_PER_WIDTH x the loop width at every subdivision level, and keeps the outer size exact.
# (Measured on Blender 5.3.0; a one-segment loop gave 2.3x to 5.2x the width, depending on the width.)
HOLDING_SEGMENTS = 2
HOLDING_PROFILE = 1.0
HOLDING_RADIUS_PER_WIDTH = 0.57

# Clamp Overlap check: the loops are re-evaluated at this share of their width (never clamped), and a loop
# narrower than this share of the asked width counts as clamped. At most this many fold spots are reported.
HOLDING_PROBE_SHARE = 0.01
HOLDING_CLAMP_RATIO = 0.999
MAXIMUM_REPORTED_FOLDS = 5

# A bevel vertex that moves less than this (metres) between widths is not part of the bevel.
HOLDING_TRAVEL_EPSILON = 1e-9

# Booleans: coplanar faces within this angle are merged after the cut (degrees), and the material slot the
# cutters bring into the cut so its rim can be found.
BOOLEAN_CLEANUP_DEGREES = 1.0
CUTTER_MATERIAL_SLOT = 1

# Two face sets touch along an edge shared by one face of each.
EDGE_FACE_COUNT = 2

# LOD chains: Data Transfer loop mapping for LOD0's custom normals (nearest corner of the nearest face,
# matched by face normal), and the suffix Unity's importer builds an LOD Group from.
LOD_NORMAL_TRANSFER_MAPPING = "POLYINTERP_NEAREST"
LOD_SUFFIX = "_LOD"

# Largest number of voxels sdf_inflate evaluates; a finer voxel needs a smaller part or a bigger budget.
SDF_MAXIMUM_VOXELS = 12_000_000

# Default sdf_inflate resolution: the part's longest dimension divided by this.
SDF_DEFAULT_DIVISIONS = 120

# Empty voxels kept around the sdf_inflate part on every side, so the surface closes inside the grid.
SDF_PADDING_VOXELS = 2

# Cap styles of loft and curve_tube. A quad cap puts its grid corners where the ring turns most, measured
# across this share of the ring's vertex count on either side (so a rounded corner's middle beats its ends);
# turning sums are compared to this many decimals, so a tie goes to the most nearly square grid.
CAP_STYLES = ("quad", "fan")
CAP_CORNER_WINDOW_SHARE = 1.0 / 8.0
CAP_SCORE_DECIMALS = 6

# Design-line cages: a crease at or above CREASE_CRISP is a crisp line (also marked sharp); each fairing pass
# moves a line's interior points this share of the way towards their neighbours' mean; a regular cage vertex
# has four edges, and every cage face is a quad.
CREASE_CRISP = 1.0
FAIRING_STEP = 0.25
CAGE_REGULAR_VALENCE = 4
QUAD_CORNERS = 4

# Knot spacing exponent of a centripetal Catmull-Rom spline (0.5; 0 is uniform, 1 is chordal).
CENTRIPETAL_EXPONENT = 0.5

AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2}

# Collection the `blueprint` tool puts the reference image planes, view cameras and reference box in.
BLUEPRINT_COLLECTION = "_Blueprint"


# --- scene -------------------------------------------------------------------------------------------------

def clear_default_scene() -> None:
    """
    Empties the scene. `--factory-startup` loads the default Cube, Camera and Light; a build that keeps
    them ships a stray cube, and every "all meshes" measurement includes it.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _link_new_object(name: str, mesh: bpy.types.Mesh) -> bpy.types.Object:
    """Creates an object for a mesh and links it to the scene collection."""
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _object_from_bmesh(name: str, edit_mesh: bmesh.types.BMesh) -> bpy.types.Object:
    """Writes a bmesh into a new mesh object (freeing the bmesh) and links it to the scene."""
    mesh = bpy.data.meshes.new(name)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    return _link_new_object(name, mesh)


# --- sections and lofts ---------------------------------------------------------------------------------------

def _fillet(corner: np.ndarray, toward_previous: np.ndarray, toward_next: np.ndarray, radius: float,
            segments: int) -> list:
    """
    Points of a circular fillet replacing a corner, from the tangent point on the incoming edge to the
    tangent point on the outgoing edge.

    :param corner: The sharp corner (2,).
    :param toward_previous: Unit direction from the corner to the previous point.
    :param toward_next: Unit direction from the corner to the next point.
    :param radius: Fillet radius (already clamped to fit).
    :param segments: Arc segments; segments + 1 points are returned.
    :returns: List of (x, z) tuples.
    """
    half_angle = math.acos(float(np.clip(toward_previous @ toward_next, -1.0, 1.0))) / 2.0
    tangent_distance = radius / math.tan(half_angle)
    start = corner + toward_previous * tangent_distance
    end = corner + toward_next * tangent_distance
    bisector = toward_previous + toward_next
    bisector /= np.linalg.norm(bisector)
    center = corner + bisector * (radius / math.sin(half_angle))
    start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
    end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
    sweep = (end_angle - start_angle + math.pi) % (2.0 * math.pi) - math.pi
    return [(float(center[0] + radius * math.cos(start_angle + sweep * step / segments)),
             float(center[1] + radius * math.sin(start_angle + sweep * step / segments)))
            for step in range(segments + 1)]


def _radius_limit(half_angle: float, tangent_room: float) -> float:
    """Largest fillet radius whose tangent points fit within the given room along both edges."""
    return tangent_room * math.tan(half_angle)


def rounded_section(width: float, height: float, corner_radius_top: float, corner_radius_bottom: float,
                    segments: int = 5, keystone: float = 1.0) -> list:
    """
    A closed rounded-trapezoid cross-section (OpenVSP "rounded rectangle" with keystone), for lofting
    rounded hard-surface bodies. Radii are dimensional (metres), not fractions, so they can be set straight
    from a corner-radius measurement. The section spans x = -width/2 .. width/2 at its widest and
    z = 0 .. height; move it with translate_section.

    Every section with the same `segments` has the same point count and the same start point (top
    centre, then clockwise towards +x), so any such sections loft together.

    :param width: Widest width in metres (the top width when keystone <= 1, else the bottom width).
    :param height: Height in metres.
    :param corner_radius_top: Radius where the top rolls into the sides, metres. Clamped to fit.
    :param corner_radius_bottom: Radius of the lower corners, metres. Clamped to fit.
    :param segments: Arc segments per corner (5 per 90 degrees keeps the silhouette error under a
        pixel for most game views).
    :param keystone: Bottom width / top width. Below 1 narrows the bottom, above 1 narrows the top.
    :returns: Closed list of (x, z) points; the last point does not repeat the first.
    :raises ValueError: for non-positive sizes, segments or keystone.
    """
    if width <= 0 or height <= 0 or segments < 1 or keystone <= 0:
        raise ValueError("rounded_section needs width > 0, height > 0, segments >= 1 and keystone > 0")
    top_half = width / 2.0 if keystone <= 1.0 else width / (2.0 * keystone)
    bottom_half = width / 2.0 * keystone if keystone <= 1.0 else width / 2.0
    top_corner = np.array([top_half, height])
    bottom_corner = np.array([bottom_half, 0.0])
    side = bottom_corner - top_corner
    side_length = float(np.linalg.norm(side))
    side_down = side / side_length
    minimum_radius = MINIMUM_RADIUS_FRACTION * min(width, height)
    room = 1.0 - TANGENT_CLEARANCE

    top_half_angle = math.acos(float(np.clip(np.array([-1.0, 0.0]) @ side_down, -1.0, 1.0))) / 2.0
    bottom_half_angle = math.acos(float(np.clip(-side_down @ np.array([-1.0, 0.0]), -1.0, 1.0))) / 2.0
    top_radius = max(corner_radius_top, minimum_radius)
    bottom_radius = max(corner_radius_bottom, minimum_radius)
    # Each corner may use the whole flat beside it, and the side is shared in proportion to the demand.
    top_tangent = top_radius / math.tan(top_half_angle)
    bottom_tangent = bottom_radius / math.tan(bottom_half_angle)
    side_share = min(1.0, room * side_length / (top_tangent + bottom_tangent))
    top_radius = min(top_radius * side_share, _radius_limit(top_half_angle, room * top_half))
    bottom_radius = min(bottom_radius * side_share, _radius_limit(bottom_half_angle, room * bottom_half))

    top_arc = _fillet(top_corner, np.array([-1.0, 0.0]), side_down, top_radius, segments)
    bottom_arc = _fillet(bottom_corner, -side_down, np.array([-1.0, 0.0]), bottom_radius, segments)
    right_half = [(0.0, float(height))] + top_arc + bottom_arc + [(0.0, 0.0)]
    left_half = [(-x, z) for x, z in reversed(top_arc + bottom_arc)]
    return right_half + left_half


def translate_section(points: list, x: float = 0.0, z: float = 0.0) -> list:
    """
    Moves a section, e.g. to set a station's floor height.

    :param points: (x, z) points.
    :param x: Offset along X in metres.
    :param z: Offset along Z in metres.
    :returns: The moved points.
    """
    return [(point_x + x, point_z + z) for point_x, point_z in points]


def _ring_faces(edit_mesh: bmesh.types.BMesh, first_ring: list, second_ring: list) -> list:
    """Quad strip between two closed rings of equal length."""
    count = len(first_ring)
    return [edit_mesh.faces.new((first_ring[i], first_ring[(i + 1) % count], second_ring[(i + 1) % count], second_ring[i]))
            for i in range(count)]


def _turning_angles(points: np.ndarray, window: int) -> np.ndarray:
    """How far a closed polyline turns at each point, measured between the points `window` steps either side."""
    incoming = points - np.roll(points, window, axis=0)
    outgoing = np.roll(points, -window, axis=0) - points
    lengths = np.maximum(np.linalg.norm(incoming, axis=1) * np.linalg.norm(outgoing, axis=1), GEOMETRY_EPSILON)
    return np.arccos(np.clip(np.einsum("ij,ij->i", incoming, outgoing) / lengths, -1.0, 1.0))


def _quad_cap_layout(points: np.ndarray) -> tuple:
    """
    Where a quad grid cap puts its four corners on a ring of even length: the start index and the two side
    lengths (opposite sides are equal), chosen so the corners sit on the ring's sharpest turns, the most
    nearly square grid winning a tie.
    """
    count = len(points)
    turning = _turning_angles(points, max(1, round(count * CAP_CORNER_WINDOW_SHARE)))
    half = count // 2
    best_score, best_layout = None, None
    for start in range(count):
        for columns in range(1, half):
            rows = half - columns
            corners = [start, start + columns, start + half, start + half + columns]
            score = (round(float(turning[[corner % count for corner in corners]].sum()), CAP_SCORE_DECIMALS),
                     -abs(columns - rows))
            if best_score is None or score > best_score:
                best_score, best_layout = score, (start, columns, rows)
    return best_layout


def _quad_cap(edit_mesh: bmesh.types.BMesh, ring: list) -> None:
    """
    Closes a ring of even length with a grid of quads (a Coons patch between its four sides), so the cap
    has no pole: the four grid corners on the rim get valence 3 and every other vertex valence 4.
    """
    count = len(ring)
    start, columns, rows = _quad_cap_layout(np.array([vertex.co for vertex in ring]))
    ordered = ring[start:] + ring[:start]
    grid = [[None] * (rows + 1) for _ in range(columns + 1)]
    for i in range(columns + 1):
        grid[i][0] = ordered[i]
        grid[i][rows] = ordered[2 * columns + rows - i]
    for j in range(rows + 1):
        grid[columns][j] = ordered[columns + j]
        grid[0][j] = ordered[(count - j) % count]
    corner_00, corner_10 = grid[0][0].co, grid[columns][0].co
    corner_01, corner_11 = grid[0][rows].co, grid[columns][rows].co
    for i in range(1, columns):
        across = i / columns
        for j in range(1, rows):
            along = j / rows
            position = ((1.0 - along) * grid[i][0].co + along * grid[i][rows].co
                        + (1.0 - across) * grid[0][j].co + across * grid[columns][j].co
                        - ((1.0 - across) * (1.0 - along) * corner_00 + across * (1.0 - along) * corner_10
                           + (1.0 - across) * along * corner_01 + across * along * corner_11))
            grid[i][j] = edit_mesh.verts.new(position)
    for i in range(columns):
        for j in range(rows):
            edit_mesh.faces.new((grid[i][j], grid[i + 1][j], grid[i + 1][j + 1], grid[i][j + 1]))


def _fan_cap(edit_mesh: bmesh.types.BMesh, ring: list) -> None:
    """Closes a ring with a triangle fan around its centroid (one pole of valence len(ring))."""
    center = edit_mesh.verts.new(sum((vertex.co for vertex in ring), Vector()) / len(ring))
    for i in range(len(ring)):
        edit_mesh.faces.new((ring[i], ring[(i + 1) % len(ring)], center))


def _cap(edit_mesh: bmesh.types.BMesh, ring: list, cap_style: str) -> None:
    """
    Closes a ring flat and marks its rim edges sharp: a quad grid for "quad" when the ring has an even
    number of vertices, otherwise a triangle fan.
    """
    if cap_style == "quad" and len(ring) % 2 == 0:
        _quad_cap(edit_mesh, ring)
    else:
        _fan_cap(edit_mesh, ring)
    for i in range(len(ring)):
        edit_mesh.edges.get((ring[i], ring[(i + 1) % len(ring)])).smooth = False


def _check_cap_style(cap_style: str) -> None:
    """Raises ValueError for a cap style the kit does not know."""
    if cap_style not in CAP_STYLES:
        raise ValueError(f"cap_style must be one of {CAP_STYLES}; got {cap_style!r}")


def loft(name: str, stations: list, cap_ends: bool = True, cap_style: str = "quad") -> bpy.types.Object:
    """
    Lofts cross-sections placed at stations along Y into one closed, smooth-shaded quad body. Build the
    sections from measurements (width from the top view, height from the side view, corner radii from the
    front view) and put a station at every place the form changes. Consecutive sections are joined
    straight (no interpolating curve), so the body never bulges past a measured station.

    :param name: Object and mesh name.
    :param stations: List of (y, section_points); section_points are (x, z) tuples, all sections with
        the same count and the same start point (rounded_section guarantees both). Y must increase.
    :param cap_ends: Close both ends with flat caps (their rims are marked sharp).
    :param cap_style: "quad" (default): a grid of quads with its four corners on the section's sharpest
        turns, so a loft used as a subdivision cage has no pole at its ends (sections with an odd point count
        fall back to the fan). "fan": a triangle fan round the centroid, the cheapest cap for a loft that
        ships unsubdivided; under subdivision its pole of valence n dents the surface, and holding loops on
        its thin spokes clamp every loop on the part (measured on 5.3.0: 7.0 mm loops cut to 5.5 mm). Put
        holding loops on a cap's rim, never inside it.
    :returns: The new object, linked to the scene.
    :raises ValueError: with fewer than two stations, unequal point counts, non-increasing Y or an unknown
        cap style.
    """
    _check_cap_style(cap_style)
    if len(stations) < 2:
        raise ValueError("loft needs at least two stations")
    counts = {len(points) for _, points in stations}
    if len(counts) != 1:
        raise ValueError(f"every section needs the same point count; got {sorted(counts)}")
    positions = [y for y, _ in stations]
    if any(later <= earlier for earlier, later in zip(positions, positions[1:])):
        raise ValueError("station Y positions must strictly increase")
    edit_mesh = bmesh.new()
    rings = [[edit_mesh.verts.new((x, y, z)) for x, z in points] for y, points in stations]
    for first_ring, second_ring in zip(rings, rings[1:]):
        _ring_faces(edit_mesh, first_ring, second_ring)
    if cap_ends:
        _cap(edit_mesh, rings[0], cap_style)
        _cap(edit_mesh, rings[-1], cap_style)
    for face in edit_mesh.faces:
        face.smooth = True
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    return _object_from_bmesh(name, edit_mesh)


def _axis_point(radius: float, height: float, angle: float, axis: str) -> tuple:
    """A point of a lathe ring: radius and angle around the axis, height along it."""
    across, along = radius * math.cos(angle), radius * math.sin(angle)
    if axis == "Z":
        return across, along, height
    if axis == "Y":
        return across, height, along
    return height, across, along


def profile_spin(name: str, profile_points: list, steps: int = 32, axis: str = "Z") -> bpy.types.Object:
    """
    Lathes a profile around an axis: wheels, rims, tyres, knobs, bottles, nozzles, lamp bodies.
    Points on the axis (radius 0) become single pole vertices, so a closed profile gives a closed solid
    with no collapsed faces. Such a pole has valence `steps` and is ringed by triangles: harmless on a lathe
    that ships as built, but never put one under subdivision_cage (it wrinkles the surface). A turned part
    that will be subdivided is a loft of circular sections along the axis, whose ends loft caps with quads.

    :param name: Object and mesh name.
    :param profile_points: List of (radius, height) in metres, in order along the profile.
    :param steps: Segments around the axis (use multiples of 4 or 8; more for large on-screen circles).
    :param axis: "X", "Y" or "Z".
    :returns: The new smooth-shaded object.
    :raises ValueError: for an unknown axis, fewer than two points or fewer than three steps.
    """
    if axis not in AXIS_INDEX:
        raise ValueError("axis must be 'X', 'Y' or 'Z'")
    if len(profile_points) < 2 or steps < 3:
        raise ValueError("profile_spin needs at least two profile points and three steps")
    edit_mesh = bmesh.new()
    rings = []
    for radius, height in profile_points:
        if radius <= GEOMETRY_EPSILON:
            rings.append(edit_mesh.verts.new(_axis_point(0.0, height, 0.0, axis)))
        else:
            rings.append([edit_mesh.verts.new(_axis_point(radius, height, 2.0 * math.pi * i / steps, axis))
                          for i in range(steps)])
    for first, second in zip(rings, rings[1:]):
        first_is_pole, second_is_pole = not isinstance(first, list), not isinstance(second, list)
        if first_is_pole and second_is_pole:
            continue
        if first_is_pole:
            for i in range(steps):
                edit_mesh.faces.new((first, second[(i + 1) % steps], second[i]))
        elif second_is_pole:
            for i in range(steps):
                edit_mesh.faces.new((first[i], first[(i + 1) % steps], second))
        else:
            _ring_faces(edit_mesh, first, second)
    for face in edit_mesh.faces:
        face.smooth = True
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    return _object_from_bmesh(name, edit_mesh)


def _lerp_at(parameter: float, start_knot: float, end_knot: float, start_point: np.ndarray,
             end_point: np.ndarray) -> np.ndarray:
    """Linear blend of two points by where `parameter` sits between their knots."""
    span = end_knot - start_knot
    return (end_knot - parameter) / span * start_point + (parameter - start_knot) / span * end_point


def _centripetal_catmull_rom(points: np.ndarray, samples_per_segment: int) -> np.ndarray:
    """
    Samples a centripetal Catmull-Rom spline through every point (it passes through them exactly and does
    not overshoot or loop on uneven spacing, unlike the uniform form or auto Bezier handles). Each span is
    evaluated with the Barry-Goldman pyramid of linear blends.
    """
    padded = np.vstack((2.0 * points[0] - points[1], points, 2.0 * points[-1] - points[-2]))
    samples = []
    for index in range(1, len(padded) - 2):
        control = padded[index - 1:index + 3]
        knots = [0.0]
        for first, second in zip(control, control[1:]):
            knots.append(knots[-1] + max(np.linalg.norm(second - first) ** CENTRIPETAL_EXPONENT, GEOMETRY_EPSILON))
        for step in range(samples_per_segment):
            parameter = knots[1] + (knots[2] - knots[1]) * step / samples_per_segment
            level_one = [_lerp_at(parameter, knots[i], knots[i + 1], control[i], control[i + 1]) for i in range(3)]
            level_two = [_lerp_at(parameter, knots[i], knots[i + 2], level_one[i], level_one[i + 1]) for i in range(2)]
            samples.append(_lerp_at(parameter, knots[1], knots[2], level_two[0], level_two[1]))
    samples.append(points[-1])
    return np.array(samples)


def _transport_frames(path: np.ndarray) -> list:
    """Parallel-transport (normal, binormal) frames along a polyline, so tube rings do not twist."""
    tangents = np.gradient(path, axis=0)
    tangents /= np.maximum(np.linalg.norm(tangents, axis=1, keepdims=True), GEOMETRY_EPSILON)
    least_aligned = np.eye(3)[int(np.argmin(np.abs(tangents[0])))]
    normal = np.cross(tangents[0], least_aligned)
    normal /= np.linalg.norm(normal)
    frames = []
    for index, tangent in enumerate(tangents):
        if index:
            rotation = Vector(tangents[index - 1]).rotation_difference(Vector(tangent))
            normal = np.array(rotation @ Vector(normal))
            normal -= tangent * (normal @ tangent)
            normal /= np.linalg.norm(normal)
        frames.append((normal, np.cross(tangent, normal)))
    return frames


def curve_tube(name: str, points: list, radius, resolution: int = 8, path_subdivisions: int = 4,
               cap_ends: bool = True, cap_style: str = "quad") -> bpy.types.Object:
    """
    A smooth tube through traced centre-line points: struts, rails, pipes, cables, handles, roll hoops.
    The path is a centripetal Catmull-Rom spline through every point (traced points stay exact), and the
    rings are parallel-transported so the tube does not twist.

    :param name: Object and mesh name.
    :param points: At least two (x, y, z) centre-line points in metres.
    :param radius: Tube radius in metres, or one radius per point (a taper).
    :param resolution: Vertices around the tube.
    :param path_subdivisions: Path samples per span between two points (1 = straight spans).
    :param cap_ends: Close both ends with flat caps (rims marked sharp).
    :param cap_style: "quad" (default; an even resolution gets a quad grid cap, an odd one a fan) or "fan"
        (see loft).
    :returns: The new smooth-shaded mesh object.
    :raises ValueError: with fewer than two points, a radius list of the wrong length, resolution < 3 or an
        unknown cap style.
    """
    _check_cap_style(cap_style)
    path_points = np.array(points, dtype=np.float64)
    if len(path_points) < 2 or resolution < 3:
        raise ValueError("curve_tube needs at least two points and a resolution of at least 3")
    radii = np.full(len(path_points), float(radius)) if np.isscalar(radius) else np.array(radius, dtype=np.float64)
    if len(radii) != len(path_points):
        raise ValueError("give one radius, or one radius per point")
    path = _centripetal_catmull_rom(path_points, max(1, path_subdivisions))
    sample_radii = np.interp(np.linspace(0.0, len(path_points) - 1, len(path)), np.arange(len(path_points)), radii)
    edit_mesh = bmesh.new()
    rings = []
    for center, ring_radius, (normal, binormal) in zip(path, sample_radii, _transport_frames(path)):
        rings.append([edit_mesh.verts.new(center + ring_radius * (math.cos(2.0 * math.pi * i / resolution) * normal
                                                           + math.sin(2.0 * math.pi * i / resolution) * binormal))
                      for i in range(resolution)])
    for first_ring, second_ring in zip(rings, rings[1:]):
        _ring_faces(edit_mesh, first_ring, second_ring)
    if cap_ends:
        _cap(edit_mesh, rings[0], cap_style)
        _cap(edit_mesh, rings[-1], cap_style)
    for face in edit_mesh.faces:
        face.smooth = True
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    return _object_from_bmesh(name, edit_mesh)


# --- design-line cages ------------------------------------------------------------------------------------------

def _fair_line(points: np.ndarray, passes: int) -> np.ndarray:
    """Fairs a polyline along its length: each pass moves every interior point FAIRING_STEP of the way
    towards the mean of its neighbours; the end points stay where they were traced."""
    faired = points.copy()
    for _ in range(passes):
        faired[1:-1] += FAIRING_STEP * (faired[:-2] - 2.0 * faired[1:-1] + faired[2:])
    return faired


def design_line_cage(name: str, lines: dict, row_names=None, creases=None, holding=None,
                     fair_passes: int = 0) -> tuple:
    """
    A sparse quad cage laid on named design lines, the professional start for a rounded panel: the lines
    the reference shows (crisp edge, fold, highlight crest, seam, silhouette) are traced as 3D polylines
    first, and the cage is the grid of quads between them, so every cage edge runs along a design line and
    every line is an edge chain. Each line gets its own sharpness: a crease (1.0 crisp, 0.6-0.8 a fold) or
    a holding-loop weight. Feed the result to subdivision_cage.

    :param name: Object and mesh name.
    :param lines: {line name: points}, in order across the panel; every line is (rows, 3) points sampled at
        the same stations, so point r of each line lies on station r. Faces wind so the normal is (next line
        - line) x (next station - station): order the lines so it points out of the part.
    :param row_names: Names of the stations, in order; default "row0", "row1", ...
    :param creases: {line or station name: crease 0..1}. 1.0 also marks the chain sharp (sharp_edge
        survives subdivision, so the crisp lines are still known after apply_modifiers).
    :param holding: {line or station name: bevel weight 0..1}. subdivision_cage sizes its loops from the
        largest radius, and a weight w gives a chain loops w times as wide.
    :param fair_passes: Fairing passes along each line before the cage is built (the curve smoothing CAD
        modellers do before surfacing); lines creased 1.0 keep their traced points.
    :returns: (object, {"lines": {name: [edge indices]}, "rows": {name: [edge indices]}, "audit":
        cage_audit(object)}). The faces are smooth.
    :raises ValueError: for fewer than two lines or stations, lines of unequal length, a station name
        list of the wrong length, a name used twice, or a sharpness given for an unknown name.
    """
    names = list(lines)
    traced = [np.asarray(lines[line], dtype=np.float64) for line in names]
    station_count = len(traced[0]) if traced else 0
    if len(names) < 2 or station_count < 2 or any(points.shape != (station_count, 3) for points in traced):
        raise ValueError("design_line_cage needs at least two lines of the same (stations >= 2, 3) shape")
    stations = list(row_names) if row_names is not None else [f"row{index}" for index in range(station_count)]
    if len(stations) != station_count:
        raise ValueError(f"give one row name per station ({station_count}); got {len(stations)}")
    if len(set(names) | set(stations)) != len(names) + len(stations):
        raise ValueError("every line and station name must be unique")
    creases, holding = dict(creases or {}), dict(holding or {})
    unknown = (set(creases) | set(holding)) - set(names) - set(stations)
    if unknown:
        raise ValueError(f"no line or station named {sorted(unknown)}")
    crisp = {chain for chain, value in creases.items() if value >= CREASE_CRISP}
    if fair_passes:
        traced = [points if line in crisp else _fair_line(points, fair_passes) for line, points in zip(names, traced)]

    edit_mesh = bmesh.new()
    grid = [[edit_mesh.verts.new(point) for point in points] for points in traced]
    for line in range(len(names) - 1):
        for station in range(station_count - 1):
            face = edit_mesh.faces.new((grid[line][station], grid[line + 1][station],
                                        grid[line + 1][station + 1], grid[line][station + 1]))
            face.smooth = True
    chains = {line_name: [edit_mesh.edges.get((grid[line][station], grid[line][station + 1]))
                          for station in range(station_count - 1)] for line, line_name in enumerate(names)}
    chains.update({station_name: [edit_mesh.edges.get((grid[line][station], grid[line + 1][station]))
                                  for line in range(len(names) - 1)]
                   for station, station_name in enumerate(stations)})
    for chain in crisp:
        for edge in chains[chain]:
            edge.smooth = False
    edit_mesh.edges.index_update()
    indices = {chain: [edge.index for edge in edges] for chain, edges in chains.items()}
    obj = _object_from_bmesh(name, edit_mesh)
    if creases:
        set_edge_values(obj, "crease_edge", {index: value for chain, value in creases.items() for index in indices[chain]})
    if holding:
        set_edge_values(obj, "bevel_weight_edge", {index: value for chain, value in holding.items() for index in indices[chain]})
    return obj, {"lines": {line: indices[line] for line in names},
                 "rows": {station: indices[station] for station in stations}, "audit": cage_audit(obj)}


def cage_audit(obj: bpy.types.Object) -> dict:
    """
    The topology checks a subdivision cage must pass before it is subdivided. Poles (interior vertices
    with other than four edges) are listed with their world positions: each must sit on a flat area or
    behind an opening, never on a roll a highlight crosses, and a panel carries a few at most. The edge
    ratio compares the two edges that carry a loop through a vertex; keep it under about 1.5 on rolled zones,
    or the highlight bunches. Boundary vertices are skipped (a mirror seam is a boundary until mirrored).

    :param obj: The cage (mesh object).
    :returns: {"faces", "non_quads", "poles": [{"vertex", "valence", "position"}], "max_edge_ratio",
        "max_edge_ratio_at": world position or None}.
    """
    matrix = obj.matrix_world
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    poles, worst_ratio, worst_at = [], 1.0, None
    try:
        for vertex in edit_mesh.verts:
            if vertex.is_boundary or not vertex.link_faces:
                continue
            if len(vertex.link_edges) != CAGE_REGULAR_VALENCE:
                poles.append({"vertex": vertex.index, "valence": len(vertex.link_edges),
                              "position": [round(value, 4) for value in matrix @ vertex.co]})
                continue
            for edge in vertex.link_edges:
                sharing = set(edge.link_faces)
                opposite = [other for other in vertex.link_edges
                            if other is not edge and not sharing.intersection(other.link_faces)]
                if len(opposite) != 1:
                    continue
                shorter, longer = sorted((edge.calc_length(), opposite[0].calc_length()))
                ratio = longer / max(shorter, GEOMETRY_EPSILON)
                if ratio > worst_ratio:
                    worst_ratio, worst_at = ratio, [round(value, 4) for value in matrix @ vertex.co]
        non_quads = sum(1 for face in edit_mesh.faces if len(face.verts) != QUAD_CORNERS)
        face_count = len(edit_mesh.faces)
    finally:
        edit_mesh.free()
    return {"faces": face_count, "non_quads": non_quads, "poles": poles,
            "max_edge_ratio": round(worst_ratio, 3), "max_edge_ratio_at": worst_at}


# --- edge attributes, subdivision, bevel, shading -----------------------------------------------------------

def set_edge_values(obj: bpy.types.Object, attribute: str, values: dict) -> None:
    """
    Writes per-edge float values (bevel_weight_edge, crease_edge) on a mesh, creating the attribute.

    :param obj: Mesh object.
    :param attribute: Attribute name, e.g. "bevel_weight_edge" or "crease_edge".
    :param values: {edge index: value 0..1}.
    :raises IndexError: for an edge index outside the mesh.
    """
    mesh = obj.data
    layer = mesh.attributes.get(attribute) or mesh.attributes.new(attribute, "FLOAT", "EDGE")
    edge_count = len(mesh.edges)
    for index, value in values.items():
        if not 0 <= index < edge_count:
            raise IndexError(f"edge {index} is outside {obj.name} ({edge_count} edges)")
        layer.data[index].value = float(value)


def _edge_value_map(edges_or_values) -> dict:
    """Accepts a list of edge indices (value 1.0) or a {index: value} dict."""
    if isinstance(edges_or_values, dict):
        return dict(edges_or_values)
    return {int(index): 1.0 for index in edges_or_values}


def _positive_edge_count(obj: bpy.types.Object, attribute: str) -> int:
    """How many edges carry a value above 0 in a float edge attribute (0 when the attribute is missing)."""
    layer = obj.data.attributes.get(attribute)
    if layer is None:
        return 0
    values = np.empty(len(layer.data), dtype=np.float32)
    layer.data.foreach_get("value", values)
    return int(np.count_nonzero(values > 0.0))


def _evaluated_world_mesh(obj: bpy.types.Object) -> tuple:
    """(world vertices (N, 3), edges (E, 2)) of an object with its modifiers applied (empty without a mesh)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    if mesh is None:
        # An object whose evaluated geometry holds no mesh (a curve whose nodes only make instances).
        evaluated.to_mesh_clear()
        return np.zeros((0, 3)), np.zeros((0, 2), dtype=np.int64)
    try:
        coordinates = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", coordinates)
        edges = np.empty(len(mesh.edges) * 2, dtype=np.int64)
        mesh.edges.foreach_get("vertices", edges)
        matrix = np.array(evaluated.matrix_world)
    finally:
        evaluated.to_mesh_clear()
    vertices = coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    return vertices, edges.reshape(-1, 2)


def world_vertices(obj: bpy.types.Object, evaluated: bool = True) -> np.ndarray:
    """
    World-space vertex positions. Measure with these, never with bound_box: an object's bound_box is its
    local box, so on a rotated object its world corners overstate the size (a 45-degree sphere of 1 m
    reads 1.41 m).

    :param obj: Any object Blender can turn into a mesh.
    :param evaluated: Include modifiers (True) or read the base mesh only.
    :returns: (N, 3) float64 array in metres.
    """
    if evaluated:
        return _evaluated_world_mesh(obj)[0]
    coordinates = np.empty(len(obj.data.vertices) * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", coordinates)
    matrix = np.array(obj.matrix_world)
    return coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]


def section_points(objects, position: float, axis: str = "Y") -> np.ndarray:
    """
    Where the evaluated mesh edges cross a plane: the cross-section outline (unordered) at a station.

    :param objects: An object or a list of objects.
    :param position: Plane position along the axis, metres.
    :param axis: "X", "Y" or "Z": the plane's normal.
    :returns: (M, 2) array of the two other world coordinates, in axis order (for Y: x and z).
    """
    axis_index = AXIS_INDEX[axis]
    other_axes = [index for index in range(3) if index != axis_index]
    collected = []
    for obj in objects if isinstance(objects, (list, tuple)) else [objects]:
        vertices, edges = _evaluated_world_mesh(obj)
        offsets = vertices[:, axis_index] - position
        start, end = offsets[edges[:, 0]], offsets[edges[:, 1]]
        crossing = (start * end) < 0.0
        fraction = start[crossing] / (start[crossing] - end[crossing])
        first, second = vertices[edges[crossing, 0]], vertices[edges[crossing, 1]]
        collected.append((first + (second - first) * fraction[:, None])[:, other_axes])
        collected.append(vertices[np.abs(offsets) <= GEOMETRY_EPSILON][:, other_axes])
    return np.concatenate(collected) if collected else np.zeros((0, 2))


def section_extent(objects, position: float, axis: str = "Y", measure_axis: str = "X"):
    """
    The extent of a cross-section along one axis: the exact silhouette width or height a straight view
    shows at that station.

    :param objects: An object or a list of objects.
    :param position: Station position along `axis`, metres.
    :param axis: The station axis (plane normal).
    :param measure_axis: The axis to measure along (must differ from `axis`).
    :returns: (minimum, maximum) in metres, or None when the plane misses the mesh.
    :raises ValueError: when both axes are the same.
    """
    if measure_axis == axis:
        raise ValueError("measure_axis must differ from the station axis")
    points = section_points(objects, position, axis)
    if len(points) == 0:
        return None
    other_axes = [name for name in ("X", "Y", "Z") if name != axis]
    column = points[:, other_axes.index(measure_axis)]
    return float(column.min()), float(column.max())


def _station_measurements(obj: bpy.types.Object, targets: list, axis: str) -> list:
    """Measures the evaluated mesh at each shrink target: extents and centres across the two other axes."""
    measurements = []
    for target in targets:
        points = section_points(obj, target["position"], axis)
        if len(points) == 0:
            raise ValueError(f"the evaluated mesh does not reach station {target['position']} along {axis}")
        low, high = points.min(axis=0), points.max(axis=0)
        measurements.append({"size": high - low, "center": (high + low) / 2.0})
    return measurements


def _target_sizes(target: dict, axis: str) -> list:
    """Target extents across the two non-station axes ("width" is along X or Y, "height" along Z)."""
    if axis == "Z":
        return [target.get("width"), target.get("depth")]
    return [target.get("width"), target.get("height")]


def _shrink_errors(targets: list, measurements: list, axis: str) -> list:
    """Per-station percent errors of the measured extents against the targets (None where no target)."""
    errors = []
    for target, measured in zip(targets, measurements):
        sizes = _target_sizes(target, axis)
        errors.append([None if wanted is None else 100.0 * (measured["size"][slot] - wanted) / wanted
                       for slot, wanted in enumerate(sizes)])
    return errors


def _cage_world(obj: bpy.types.Object) -> np.ndarray:
    """The cage's base-mesh vertices in world space, (N, 3)."""
    local = np.empty(len(obj.data.vertices) * 3)
    obj.data.vertices.foreach_get("co", local)
    matrix = np.array(obj.matrix_world)
    return local.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]


def _set_cage_world(obj: bpy.types.Object, world: np.ndarray) -> None:
    """Writes world-space positions back to the cage's base mesh and re-evaluates it."""
    inverse = np.linalg.inv(np.array(obj.matrix_world))
    obj.data.vertices.foreach_set("co", (world @ inverse[:3, :3].T + inverse[:3, 3]).ravel())
    obj.data.update()
    bpy.context.view_layer.update()


def _scaled_cage(world: np.ndarray, positions: np.ndarray, factors: np.ndarray, centers: np.ndarray,
                 axis: str) -> np.ndarray:
    """
    Scales cage vertices about their station centres, each factor interpolated between the stations along
    the station axis (held constant beyond the end stations).

    :param world: Cage vertices (N, 3), world space.
    :param positions: Station positions, ascending.
    :param factors: (2, stations) scale per non-station axis and station.
    :param centers: (2, stations) section centre per non-station axis and station.
    :param axis: Station axis.
    :returns: The scaled vertices.
    """
    axis_index = AXIS_INDEX[axis]
    scaled = world.copy()
    for slot, world_axis in enumerate(index for index in range(3) if index != axis_index):
        factor = np.interp(world[:, axis_index], positions, factors[slot])
        center = np.interp(world[:, axis_index], positions, centers[slot])
        scaled[:, world_axis] = center + (world[:, world_axis] - center) * factor
    return scaled


def _station_sizes(obj: bpy.types.Object, targets: list, axis: str) -> tuple:
    """(sizes (2, stations), centres (2, stations)) of the evaluated mesh at the targets."""
    measurements = _station_measurements(obj, targets, axis)
    return (np.array([measured["size"] for measured in measurements]).T,
            np.array([measured["center"] for measured in measurements]).T)


def _station_response(obj: bpy.types.Object, targets: list, axis: str, world: np.ndarray,
                      positions: np.ndarray, sizes: np.ndarray, centers: np.ndarray) -> np.ndarray:
    """
    How every station's evaluated size moves when one station's cage scale changes (a finite-difference
    Jacobian). Subdivision is linear in the cage, so neighbouring stations are coupled but predictable.

    :returns: (2, stations, stations) array: d size[slot][row] / d factor[slot][column].
    """
    count = len(targets)
    response = np.zeros((2, count, count))
    for column in range(count):
        factors = np.ones((2, count))
        factors[:, column] += SHRINK_RESPONSE_STEP
        _set_cage_world(obj, _scaled_cage(world, positions, factors, centers, axis))
        perturbed, _ = _station_sizes(obj, targets, axis)
        response[:, :, column] = (perturbed - sizes) / SHRINK_RESPONSE_STEP
    _set_cage_world(obj, world)
    return response


def _newton_factors(targets: list, axis: str, sizes: np.ndarray, response: np.ndarray) -> np.ndarray:
    """Scale factors that bring every targeted size to its target at once (least squares per axis)."""
    count = len(targets)
    factors = np.ones((2, count))
    for slot in range(2):
        wanted = [_target_sizes(target, axis)[slot] for target in targets]
        rows = [index for index, value in enumerate(wanted) if value is not None]
        if not rows:
            continue
        shortfall = np.array([wanted[index] for index in rows]) - sizes[slot, rows]
        step = np.linalg.lstsq(response[slot][np.ix_(rows, rows)], shortfall, rcond=None)[0]
        factors[slot, rows] += step
    return factors


def _largest_error(errors: list) -> float:
    """The largest absolute percent error over every targeted extent."""
    return max((abs(value) for station in errors for value in station if value is not None), default=0.0)


def _correct_shrinkage(obj: bpy.types.Object, targets: list, axis: str, max_iterations: int,
                       tolerance_percent: float) -> dict:
    """
    Scales the cage, station by station, until the subdivided result meets the station targets. Each round
    measures how every station responds to every station's scale and solves for all factors together
    (a Newton step), so a waist between two wider stations does not oscillate.
    """
    targets = sorted(targets, key=lambda target: target["position"])
    positions = np.array([target["position"] for target in targets], dtype=np.float64)
    bpy.context.view_layer.update()
    measurements = _station_measurements(obj, targets, axis)
    errors = _shrink_errors(targets, measurements, axis)
    initial_error = _largest_error(errors)
    iterations = 0
    while _largest_error(errors) > tolerance_percent and iterations < max_iterations:
        world = _cage_world(obj)
        sizes, centers = _station_sizes(obj, targets, axis)
        response = _station_response(obj, targets, axis, world, positions, sizes, centers)
        _set_cage_world(obj, _scaled_cage(world, positions, _newton_factors(targets, axis, sizes, response),
                                          centers, axis))
        iterations += 1
        measurements = _station_measurements(obj, targets, axis)
        errors = _shrink_errors(targets, measurements, axis)
    final_error = _largest_error(errors)
    stations = [{"position": target["position"],
                 "measured": [round(float(value), 5) for value in measured["size"]],
                 "error_percent": [None if value is None else round(float(value), 3) for value in station_errors]}
                for target, measured, station_errors in zip(targets, measurements, errors)]
    return {"iterations": iterations, "converged": bool(final_error <= tolerance_percent),
            "initial_max_error_percent": round(float(initial_error), 3),
            "final_max_error_percent": round(float(final_error), 3),
            "stations": stations}


def _evaluated_faces(obj: bpy.types.Object) -> tuple:
    """(world vertices (N, 3), face normals (F, 3), face centres (F, 3)) of the evaluated mesh."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        coordinates = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", coordinates)
        normals = np.empty(len(mesh.polygons) * 3, dtype=np.float64)
        mesh.polygons.foreach_get("normal", normals)
        centers = np.empty(len(mesh.polygons) * 3, dtype=np.float64)
        mesh.polygons.foreach_get("center", centers)
        matrix = np.array(evaluated.matrix_world)
    finally:
        evaluated.to_mesh_clear()
    rotation, translation = matrix[:3, :3], matrix[:3, 3]
    return (coordinates.reshape(-1, 3) @ rotation.T + translation, normals.reshape(-1, 3) @ rotation.T,
            centers.reshape(-1, 3) @ rotation.T + translation)


def _holding_check(obj: bpy.types.Object, holding: bpy.types.BevelModifier, subdivision: bpy.types.SubsurfModifier,
                   width: float) -> dict:
    """
    Measures the holding loops the Bevel modifier really makes. Clamp Overlap is global: one feature too
    narrow for its loops shrinks the loop width, and so the radius, on every edge of the part. The stack is
    evaluated without subdivision at a tiny probe width (never clamped), at the full width unclamped and at
    the full width as set. Bevel vertices move linearly with the width, so the clamped travel over the free
    travel gives the effective width; faces that turn over between the probe and the unclamped full width
    are the narrow spots.

    :param obj: The cage.
    :param holding: Its holding-loop Bevel modifier.
    :param subdivision: Its Subdivision modifier (switched off for the measurement, then restored).
    :param width: The loop width asked for, metres.
    :returns: {"loop_width", "effective_loop_width", "effective_corner_radius", "clamped", "folds",
        "fold_centers"}; the effective values are None when the topology changed between evaluations.
    """
    clamp_setting = holding.use_clamp_overlap
    subdivision.show_viewport = False
    try:
        set_vertices, _, _ = _evaluated_faces(obj)
        holding.use_clamp_overlap = False
        free_vertices, free_normals, _ = _evaluated_faces(obj)
        probe_width = width * HOLDING_PROBE_SHARE
        holding.width = probe_width
        probe_vertices, probe_normals, probe_centers = _evaluated_faces(obj)
    finally:
        holding.width = width
        holding.use_clamp_overlap = clamp_setting
        subdivision.show_viewport = True
        bpy.context.view_layer.update()
    report = {"loop_width": round(width, 6), "effective_loop_width": None, "effective_corner_radius": None,
              "clamped": None, "folds": 0, "fold_centers": []}
    if not (len(set_vertices) == len(free_vertices) == len(probe_vertices)) or len(probe_normals) != len(free_normals):
        return report
    folded = np.flatnonzero(np.einsum("ij,ij->i", probe_normals, free_normals) < 0.0)
    report["folds"] = int(len(folded))
    report["fold_centers"] = [[round(float(value), 4) for value in center]
                              for center in probe_centers[folded[:MAXIMUM_REPORTED_FOLDS]]]
    free_travel = free_vertices - probe_vertices
    set_travel = set_vertices - probe_vertices
    lengths = np.einsum("ij,ij->i", free_travel, free_travel)
    moving = lengths > HOLDING_TRAVEL_EPSILON ** 2
    if not moving.any():
        return report
    ratios = np.einsum("ij,ij->i", set_travel[moving], free_travel[moving]) / lengths[moving]
    effective = probe_width + (width - probe_width) * float(np.clip(ratios.min(), 0.0, 1.0))
    report.update({"effective_loop_width": round(effective, 6),
                   "effective_corner_radius": round(effective * HOLDING_RADIUS_PER_WIDTH, 6),
                   "clamped": bool(effective < width * HOLDING_CLAMP_RATIO)})
    return report


def _warn_holding(obj: bpy.types.Object, check: dict) -> None:
    """Warns when Clamp Overlap shrank the loops, or when unclamped loops fold over."""
    if check["clamped"]:
        warnings.warn(f"subdivision_cage({obj.name}): Clamp Overlap cut every holding loop from "
                      f"{check['loop_width']} m to {check['effective_loop_width']} m (corner radius "
                      f"{check['effective_corner_radius']} m); a feature narrower than twice the loop width sits "
                      f"near {check['fold_centers']}. Widen it, or give its edges a lower bevel weight.",
                      RuntimeWarning, stacklevel=3)
    elif check["folds"]:
        warnings.warn(f"subdivision_cage({obj.name}): with Clamp Overlap off, {check['folds']} faces fold over "
                      f"near {check['fold_centers']}: the loops are wider than the feature they sit on.",
                      RuntimeWarning, stacklevel=3)


def subdivision_cage(obj: bpy.types.Object, levels: int = 1, holding_loop_width=None, crease_edges=None,
                     shrink_targets=None, holding_edges=None, station_axis: str = "Y",
                     max_iterations: int = SHRINK_ITERATIONS,
                     tolerance_percent: float = SHRINK_TOLERANCE_PERCENT, holding_corner_radius=None,
                     clamp_overlap: bool = True) -> dict:
    """
    Turns a light quad cage into a smooth subdivision surface for blends and junctions (pods, cheeks,
    intakes): optional holding loops (a weight-limited Bevel modifier before the subdivision, two segments
    at profile 1.0, so the subdivided corner radius is HOLDING_RADIUS_PER_WIDTH x the loop width at any
    level and the outer size does not move), optional creases, then Catmull-Clark on the
    limit surface. Subdivision shrinks convex cages; with shrink_targets the cage is scaled at the
    stations until the subdivided surface meets the measured sizes. Each round solves every station
    together (neighbouring stations pull on each other through the subdivision), so one round normally
    converges and max_iterations is a safety limit.

    Clamp Overlap is global in the Bevel modifier: one feature narrower than twice the loop width shrinks
    every loop on the part (measured on 5.3.0: radii 0.0040 -> 0.0034 m from one 12 mm wall). The loops are
    measured after they are added, and a RuntimeWarning names the effective width and where the narrow
    spot is; "holding_check" in the result carries the same numbers.

    Modifiers stay live; call apply_modifiers when the shape is final.

    :param obj: The cage (mesh object).
    :param levels: Subdivision levels (1 is the usual game compromise).
    :param holding_loop_width: Distance of holding loops from their edges, metres; None for no loops.
        The corner radius comes out at 0.57 x this width; prefer holding_corner_radius.
    :param crease_edges: Edge indices (crease 1.0) or {index: crease 0..1}; soft folds read better at 0.6-0.8.
        Creases already on the cage (a `crease_edge` attribute written by set_edge_values, design_line_cage
        or a bmesh layer) are kept, and the subdivision honours every crease above 0 whether or not this is
        given.
    :param shrink_targets: List of {"position": station coordinate, "width": metres, "height": metres}
        (either size may be omitted). For a Y station axis width is along X and height along Z; for an X
        axis width is along Y; for a Z axis give "width" (X) and "depth" (Y).
    :param holding_edges: Edges that get holding loops (bevel weight 1.0); None keeps existing weights.
    :param station_axis: Axis the stations are placed along.
    :param max_iterations: Correction rounds at most.
    :param tolerance_percent: Converged when every targeted extent is within this percent.
    :param holding_corner_radius: Target corner radius in metres (the measured reference radius); the
        loop width is set to radius / HOLDING_RADIUS_PER_WIDTH. Give this or holding_loop_width.
    :param clamp_overlap: Keep the Bevel modifier's Clamp Overlap (the safe default). Turn it off only once
        "holding_check" reports no folds, so a narrow feature can no longer shrink the other radii.
    :returns: {"modifiers": [names], "holding_loop_width": metres or None, "creased_edges": count of cage
        edges with a crease above 0, "shrink": report or None, "holding_check": {"loop_width",
        "effective_loop_width", "effective_corner_radius", "clamped", "folds", "fold_centers"} or None}.
    :raises ValueError: when holding loops are asked for but no edge is weighted, or both sizes are given.
    """
    if holding_corner_radius is not None:
        if holding_loop_width is not None:
            raise ValueError("give holding_loop_width or holding_corner_radius, not both")
        holding_loop_width = holding_corner_radius / HOLDING_RADIUS_PER_WIDTH
    if holding_edges is not None:
        set_edge_values(obj, "bevel_weight_edge", _edge_value_map(holding_edges))
    if crease_edges:
        set_edge_values(obj, "crease_edge", _edge_value_map(crease_edges))
    creased_edges = _positive_edge_count(obj, "crease_edge")
    modifier_names = []
    if holding_loop_width:
        if not _positive_edge_count(obj, "bevel_weight_edge"):
            raise ValueError("holding loops need weighted edges: pass holding_edges or set bevel_weight_edge")
        holding = obj.modifiers.new("HoldingLoops", "BEVEL")
        holding.limit_method = "WEIGHT"
        holding.width = holding_loop_width
        holding.segments = HOLDING_SEGMENTS
        holding.profile = HOLDING_PROFILE
        holding.use_clamp_overlap = clamp_overlap
        modifier_names.append(holding.name)
    subdivision = obj.modifiers.new("Subdivision", "SUBSURF")
    subdivision.levels = levels
    subdivision.render_levels = levels
    subdivision.use_limit_surface = True
    subdivision.quality = 3
    subdivision.use_creases = creased_edges > 0
    subdivision.boundary_smooth = "PRESERVE_CORNERS"
    modifier_names.append(subdivision.name)
    for face in obj.data.polygons:
        face.use_smooth = True
    holding_check = None
    if holding_loop_width:
        holding_check = _holding_check(obj, obj.modifiers[modifier_names[0]], subdivision, holding_loop_width)
        _warn_holding(obj, holding_check)
    shrink = None
    if shrink_targets:
        shrink = _correct_shrinkage(obj, shrink_targets, station_axis, max_iterations, tolerance_percent)
    return {"modifiers": modifier_names, "holding_loop_width": holding_loop_width or None,
            "creased_edges": creased_edges, "shrink": shrink, "holding_check": holding_check}


def bevel_edges(obj: bpy.types.Object, edge_indices_or_weight, width: float, segments: int,
                profile: float = 0.5, harden_normals: bool = True) -> bpy.types.BevelModifier:
    """
    A weight-limited, multi-segment Bevel modifier for boxy parts. Bevel only design edges, sized from
    the measured corner radius (width = radius, 3-4 segments for soft rounds, 1-2 for machined chamfers).
    Harden Normals keeps the neighbouring flats flat while the bevel shades smoothly into them.

    :param obj: Mesh object.
    :param edge_indices_or_weight: Edge indices to bevel (they get bevel weight 1.0), or a threshold
        0..1: edges whose existing bevel_weight_edge is at least this are bevelled at full width and lower
        weights are cleared.
    :param width: Bevel width in metres.
    :param segments: Segments across the bevel.
    :param profile: 0.5 is circular; higher bulges out, lower pinches in.
    :param harden_normals: Keep neighbouring flat faces flat-shaded (needs smooth faces).
    :returns: The Bevel modifier.
    :raises ValueError: when no edge ends up selected for bevelling.
    """
    if isinstance(edge_indices_or_weight, (int, float)) and not isinstance(edge_indices_or_weight, bool):
        weights = obj.data.attributes.get("bevel_weight_edge")
        existing = {} if weights is None else {index: item.value for index, item in enumerate(weights.data)}
        threshold = float(edge_indices_or_weight)
        set_edge_values(obj, "bevel_weight_edge",
                        {index: 1.0 if value >= threshold else 0.0 for index, value in existing.items()})
    else:
        set_edge_values(obj, "bevel_weight_edge", _edge_value_map(edge_indices_or_weight))
    weights = obj.data.attributes["bevel_weight_edge"]
    if not any(item.value > 0.0 for item in weights.data):
        raise ValueError("no edges selected for bevelling")
    for face in obj.data.polygons:
        face.use_smooth = True
    bevel = obj.modifiers.new("Bevel", "BEVEL")
    bevel.limit_method = "WEIGHT"
    bevel.width = width
    bevel.segments = segments
    bevel.profile = profile
    bevel.harden_normals = harden_normals
    bevel.use_clamp_overlap = True
    bevel.miter_outer = "MITER_ARC"
    return bevel


def _clear_custom_normals(obj: bpy.types.Object) -> None:
    """Removes custom split normals (stored as the `custom_normal` corner attribute in Blender 5.x)."""
    mesh = obj.data
    if not mesh.has_custom_normals:
        return
    if "custom_normal" in mesh.attributes:
        mesh.attributes.remove(mesh.attributes["custom_normal"])
        return
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj],
                                   selected_editable_objects=[obj]):
        bpy.ops.mesh.customdata_custom_splitnormals_clear()


def shade_smooth(obj: bpy.types.Object, design_line_edges=None, sharp_angle_degrees=None) -> dict:
    """
    Smooth shading for rounded forms: every face smooth, every edge smooth except the design lines.
    Clears custom normals first, so stale ones cannot fight the new shading. Never put Face-Area
    weighted normals on a curved surface: they flatten every facet.

    :param obj: Mesh object.
    :param design_line_edges: Edge indices to mark sharp (crisp design lines), or None.
    :param sharp_angle_degrees: Also mark edges sharper than this dihedral angle - only for genuinely
        faceted forms. None keeps rounded forms free of angle splits.
    :returns: {"smooth_faces", "sharp_edges"}. Zero sharp edges on a part with design cuts means the
        marking missed them.
    """
    mesh = obj.data
    _clear_custom_normals(obj)
    design_lines = set(design_line_edges or ())
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(mesh)
    for face in edit_mesh.faces:
        face.smooth = True
    sharp_count = 0
    angle_limit = None if sharp_angle_degrees is None else math.radians(sharp_angle_degrees)
    for edge in edit_mesh.edges:
        is_sharp = edge.index in design_lines
        if angle_limit is not None and len(edge.link_faces) == 2:
            is_sharp = is_sharp or edge.calc_face_angle(0.0) > angle_limit
        edge.smooth = not is_sharp
        sharp_count += is_sharp
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    return {"smooth_faces": len(mesh.polygons), "sharp_edges": sharp_count}


def _corner_keys(mesh: bpy.types.Mesh) -> tuple:
    """A position per face corner, nudged towards its face centre, so every corner has its own key."""
    keys, corner_indices = [], []
    for polygon in mesh.polygons:
        center = polygon.center
        for loop_index in polygon.loop_indices:
            position = mesh.vertices[mesh.loops[loop_index].vertex_index].co
            keys.append(position.lerp(center, 0.25))
            corner_indices.append(loop_index)
    return keys, corner_indices


def weld(obj: bpy.types.Object, distance: float, keep_normals: bool = True) -> dict:
    """
    Merges vertices closer than `distance` (Merge by Distance) without losing the shading. Hard shading
    that came from split edges turns smooth when the split vertices merge (a split cube welds into a
    blob); with keep_normals every face corner gets its previous normal back as a custom normal.

    :param obj: Mesh object (apply its transforms first if the distance is meant in world units).
    :param distance: Merge distance in the mesh's local units.
    :param keep_normals: Restore the pre-weld corner normals.
    :returns: {"removed_vertices", "kept_normals"}.
    """
    mesh = obj.data
    before = len(mesh.vertices)
    tree, normals = None, []
    if keep_normals and mesh.polygons:
        keys, corner_indices = _corner_keys(mesh)
        normals = [mesh.corner_normals[index].vector.copy() for index in corner_indices]
        tree = KDTree(len(keys))
        for key_index, key in enumerate(keys):
            tree.insert(key, key_index)
        tree.balance()
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(mesh)
    bmesh.ops.remove_doubles(edit_mesh, verts=edit_mesh.verts[:], dist=distance)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    if tree is not None:
        restored = [None] * len(mesh.loops)
        keys, corner_indices = _corner_keys(mesh)
        for key, loop_index in zip(keys, corner_indices):
            restored[loop_index] = tuple(normals[tree.find(key)[1]])
        mesh.normals_split_custom_set(restored)
    return {"removed_vertices": before - len(mesh.vertices), "kept_normals": tree is not None}


# --- modifiers and UVs ---------------------------------------------------------------------------------------

def mirror(obj: bpy.types.Object, axis: str = "X", merge_distance: float = 0.0001) -> bpy.types.MirrorModifier:
    """
    Mirrors a half-built part across its local axis, welding and clipping at the centre line. Check the
    reference is actually symmetric before relying on it.

    :param obj: Mesh object (model one half, on the positive side of the axis).
    :param axis: "X", "Y" or "Z".
    :param merge_distance: Centre-line weld distance in metres.
    :returns: The Mirror modifier.
    """
    modifier = obj.modifiers.new("Mirror", "MIRROR")
    modifier.use_axis = [name == axis for name in ("X", "Y", "Z")]
    modifier.use_clip = True
    modifier.use_mirror_merge = True
    modifier.merge_threshold = merge_distance
    return modifier


def apply_modifiers(obj: bpy.types.Object) -> bpy.types.Object:
    """
    Bakes the modifier stack into the mesh without operators. Keeps every data layer (vertex groups,
    UVs, attributes) and the mesh's name, so a re-run does not create `.001` names. A stack whose output
    holds Geometry Nodes instances is realised first: `new_from_object` (like `modifier_apply`) keeps only
    the mesh component and silently drops every instance (measured on 5.3.0).

    :param obj: Mesh object.
    :returns: The same object.
    """
    if gn.instance_count(obj):
        gn.realize_to_mesh(obj)
        return obj
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    baked = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
    old_mesh = obj.data
    mesh_name = old_mesh.name
    obj.modifiers.clear()
    obj.data = baked
    if old_mesh.users == 0:
        bpy.data.meshes.remove(old_mesh)
    baked.name = mesh_name
    return obj


# --- shared part operations: booleans, radial arrays, LODs --------------------------------------------------

def evaluated_volume(obj: bpy.types.Object) -> float:
    """Signed volume of the object's evaluated (modifiers applied) mesh, cubic metres."""
    edit_mesh = bmesh.new()
    edit_mesh.from_object(obj, bpy.context.evaluated_depsgraph_get())
    volume = edit_mesh.calc_volume(signed=True)
    edit_mesh.free()
    return volume


def edges_between(edit_mesh: bmesh.types.BMesh, first_faces: set, second_faces: set) -> list:
    """
    Edges shared by one face of each set: the line where two regions meet (a cut rim, a floor corner).

    :param edit_mesh: The bmesh the faces belong to.
    :param first_faces: A set of BMFace.
    :param second_faces: Another set of BMFace.
    :returns: The BMEdge list.
    """
    return [edge for edge in edit_mesh.edges if len(edge.link_faces) == EDGE_FACE_COUNT
            and any(face in first_faces for face in edge.link_faces)
            and any(face in second_faces for face in edge.link_faces)]


def _recalculate_normals(obj: bpy.types.Object) -> None:
    """Points every face of a closed mesh outward (a flipped cutter face empties a MANIFOLD boolean)."""
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()


def _tag_cutters(cutters: list, cutter_material: bpy.types.Material) -> bpy.types.Collection:
    """Puts the cutters in one hidden collection with their own material, normals recalculated."""
    collection = bpy.data.collections.new("_Cutters")
    bpy.context.scene.collection.children.link(collection)
    for cutter in cutters:
        _recalculate_normals(cutter)
        cutter.data.materials.clear()
        cutter.data.materials.append(cutter_material)
        for parent in list(cutter.users_collection):
            parent.objects.unlink(cutter)
        collection.objects.link(cutter)
        cutter.hide_render = True
        cutter.display_type = "WIRE"
    return collection


def boolean_cut(obj: bpy.types.Object, cutters: list, solver: str = "EXACT") -> dict:
    """
    Cuts every cutter out of a part in ONE boolean (a chain of booleans leaves slivers between cuts),
    applies it, checks the volume went down, merges coplanar slivers, and returns the rim edges so they
    can be bevelled. The rim is found by material: the cutters carry a second material into the cut, the
    edges between target faces and cutter faces are the rim, and the cutter faces are then given the
    target's material back. Cutters must be closed and overlap the part on every axis they cut through.

    :param obj: Target mesh object (one material slot or none).
    :param cutters: Closed mesh objects; they are moved into a hidden `_Cutters` collection.
    :param solver: "EXACT" (robust, the default), "MANIFOLD" (fast, closed meshes only) or "FLOAT".
    :returns: {"rim_edges": edge indices, "volume_before", "volume_after"}.
    :raises RuntimeError: when the boolean did not remove volume (a flipped or non-overlapping cutter).
    """
    if not obj.data.materials:
        obj.data.materials.append(bpy.data.materials.new(f"{obj.name}_Material"))
    cutter_material = bpy.data.materials.new("_CutterFaces")
    collection = _tag_cutters(cutters, cutter_material)
    before = evaluated_volume(obj)
    modifier = obj.modifiers.new("Cut", "BOOLEAN")
    modifier.operation, modifier.operand_type, modifier.collection = "DIFFERENCE", "COLLECTION", collection
    modifier.solver, modifier.material_mode = solver, "TRANSFER"
    after = evaluated_volume(obj)
    if not 0.0 < after < before:
        raise RuntimeError(f"boolean did not cut: volume {before:.6f} -> {after:.6f}")
    apply_modifiers(obj)
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    bmesh.ops.dissolve_limit(edit_mesh, angle_limit=math.radians(BOOLEAN_CLEANUP_DEGREES),
                             verts=edit_mesh.verts[:], edges=edit_mesh.edges[:])
    cut_faces = {face for face in edit_mesh.faces if face.material_index == CUTTER_MATERIAL_SLOT}
    rim = edges_between(edit_mesh, cut_faces, set(edit_mesh.faces) - cut_faces)
    for face in cut_faces:
        face.material_index = 0
    edit_mesh.edges.index_update()
    rim_indices = sorted(edge.index for edge in rim)
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    obj.data.update()
    obj.data.materials.pop(index=CUTTER_MATERIAL_SLOT)
    return {"rim_edges": rim_indices, "volume_before": round(before, 9), "volume_after": round(after, 9)}


def radial_array(obj: bpy.types.Object, count: int, axis: str = "X") -> None:
    """
    Repeats a part `count` times around its object's origin (tread blocks, spokes, bolts, fan blades):
    an Array modifier whose offset object is an empty turned by 360 / count, then applied. Build the one
    part at its place on the circle, with the object origin on the rotation axis.

    :param obj: Mesh object, origin on the axis.
    :param count: Copies around the full circle.
    :param axis: "X", "Y" or "Z" (local).
    """
    # matrix_world is stale after a script sets .location until the view layer updates; the pivot is placed
    # from it, so read it fresh.
    bpy.context.view_layer.update()
    pivot = bpy.data.objects.new(f"_{obj.name}_ArrayPivot", None)
    bpy.context.scene.collection.objects.link(pivot)
    pivot.matrix_world = obj.matrix_world @ Matrix.Rotation(2.0 * math.pi / count, 4, axis)
    array = obj.modifiers.new("RadialArray", "ARRAY")
    array.count = count
    array.use_relative_offset = False
    array.use_object_offset = True
    array.offset_object = pivot
    apply_modifiers(obj)
    bpy.data.objects.remove(pivot)


def lod_base_name(name: str) -> str:
    """The name without a trailing _LOD<n> (the name an LOD set is addressed by)."""
    head, separator, tail = name.rpartition(LOD_SUFFIX)
    return head if separator and tail.isdigit() else name


def _triangle_count(obj: bpy.types.Object) -> int:
    """Triangles the mesh draws as."""
    return sum(len(polygon.vertices) - 2 for polygon in obj.data.polygons)


def copy_object(obj: bpy.types.Object, name: str) -> bpy.types.Object:
    """A full copy (own mesh data) linked to the object's collections."""
    copy = obj.copy()
    copy.data = obj.data.copy()
    copy.name = name
    copy.data.name = name
    for collection in obj.users_collection:
        collection.objects.link(copy)
    return copy


def _parent_levels(levels: list, base: str) -> bpy.types.Object:
    """Parents the levels to an Empty named `base` placed at LOD0's origin, keeping their world transforms."""
    bpy.context.view_layer.update()
    old = bpy.data.objects.get(base)
    if old is not None and old.type == "EMPTY":
        bpy.data.objects.remove(old)
    root = bpy.data.objects.new(base, None)
    for collection in levels[0].users_collection:
        collection.objects.link(root)
    root.matrix_world = levels[0].matrix_world.copy()
    for level in levels:
        world = level.matrix_world.copy()
        level.parent = root
        level.matrix_world = world
    return root


def lod_chain(obj: bpy.types.Object, ratios=(0.5, 0.25), transfer_normals: bool = True,
              parent: bool = True, name_source: bool = True) -> list:
    """
    Builds LOD1.. from LOD0 by collapse decimation and names the set <Name>_LOD0, <Name>_LOD1, ... . Each level
    receives LOD0's shading by a Data Transfer of custom normals (corner normals, nearest face corner), so the
    silhouette simplifies while the lighting stays put; without it, a level re-smooths its own faces and pops
    when it switches. Every level gets the same materials (the same draw-call cost each). The Decimate ratio
    counts triangles, so each level's ratio is taken against LOD0's triangle count.

    :param obj: The full-detail mesh (modifiers are applied first).
    :param ratios: Triangle ratio of each lower level against LOD0 (Unity's own guidance: each level about half
        the previous one).
    :param transfer_normals: Copy LOD0's corner normals onto every level.
    :param parent: Parent the levels to an Empty named <Name> at LOD0's origin (Unity puts the LOD Group on the
        FBX root; in glTF the Empty becomes the node a loader addresses the set by).
    :param name_source: Rename the source <Name>_LOD0 (False keeps its name; the levels are still <Name>_LOD1..).
    :returns: [LOD0, LOD1, ...].
    """
    apply_modifiers(obj)
    base = lod_base_name(obj.name)
    if name_source:
        obj.name = f"{base}{LOD_SUFFIX}0"
        obj.data.name = obj.name
    levels = [obj]
    source_triangles = _triangle_count(obj)
    for level, ratio in enumerate(ratios, start=1):
        lod = copy_object(obj, f"{base}{LOD_SUFFIX}{level}")
        decimate = lod.modifiers.new("Decimate", "DECIMATE")
        decimate.decimate_type = "COLLAPSE"
        decimate.ratio = ratio * source_triangles / max(_triangle_count(lod), 1)
        decimate.use_collapse_triangulate = True
        if transfer_normals:
            transfer = lod.modifiers.new("LOD0 normals", "DATA_TRANSFER")
            transfer.object = obj
            transfer.use_loop_data = True
            transfer.data_types_loops = {"CUSTOM_NORMAL"}
            transfer.loop_mapping = LOD_NORMAL_TRANSFER_MAPPING
        apply_modifiers(lod)
        levels.append(lod)
    if parent:
        _parent_levels(levels, base)
    return levels


def smart_unwrap(obj: bpy.types.Object, angle_limit_degrees: float = 66.0, island_margin: float = 0.02) -> None:
    """
    Gives a mesh a quick Smart UV Project layout (enough for QA and checker renders; use bt-unwrap for a
    production layout and texture).

    :param obj: Mesh object.
    :param angle_limit_degrees: Faces bending more than this start a new island.
    :param island_margin: Gap between islands, in UV units.
    :raises RuntimeError: when the operator does not finish.
    """
    view_layer = bpy.context.view_layer
    for candidate in view_layer.objects:
        candidate.select_set(candidate == obj)
    view_layer.objects.active = obj
    with bpy.context.temp_override(object=obj, active_object=obj, selected_objects=[obj],
                                   selected_editable_objects=[obj]):
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        outcome = bpy.ops.uv.smart_project(angle_limit=math.radians(angle_limit_degrees), island_margin=island_margin)
        bpy.ops.object.mode_set(mode="OBJECT")
    if "FINISHED" not in outcome:
        raise RuntimeError(f"smart UV project did not finish: {outcome}")


# --- SDF inflate ---------------------------------------------------------------------------------------------
#
# The inflate field below is ported from colinurbs/claude-modeling-skills
# (skills/reference-modeling/scripts/sdf_mesher.py) -- Copyright (c) 2026 Colin Urban, MIT License:
#
#     Permission is hereby granted, free of charge, to any person obtaining a copy
#     of this software and associated documentation files (the "Software"), to deal
#     in the Software without restriction, including without limitation the rights
#     to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
#     copies of the Software, and to permit persons to whom the Software is
#     furnished to do so, subject to the following conditions:
#
#     The above copyright notice and this permission notice shall be included in all
#     copies or substantial portions of the Software.
#
#     THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
#     IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
#     FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
#     AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
#     LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
#     OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
#     SOFTWARE.
#
# Changes: runs inside Blender with numpy only (no scipy / scikit-image): signed distances come from a
# KD-tree over the outline, the surface is extracted with surface nets (quads) instead of marching
# cubes, and lengths are metres throughout.

def _as_field(value, shape: tuple) -> np.ndarray:
    """A scalar or (height, width) array as a float32 field of the mask's shape."""
    if np.isscalar(value):
        return np.full(shape, float(value), dtype=np.float32)
    field = np.asarray(value, dtype=np.float32)
    if field.shape != shape:
        raise ValueError(f"field shape {field.shape} does not match the mask {shape}")
    return field


def _outline_tree(mask: np.ndarray, pixels_per_metre: float, origin_column: float, origin_row: float) -> KDTree:
    """KD-tree of the mask outline (midpoints between inside and outside pixels) in world (y, z)."""
    padded = np.pad(mask, 1)
    points = []
    for row_shift, column_shift in ((0, 1), (1, 0)):
        first = padded[:padded.shape[0] - row_shift, :padded.shape[1] - column_shift]
        second = padded[row_shift:, column_shift:]
        rows, columns = np.nonzero(first != second)
        # The shared side of the two differing pixels, in unpadded continuous pixel coordinates: a
        # left/right pair meets on a column line at a row centre, an up/down pair on a row line.
        points.append(np.column_stack((columns - 0.5 * (1 - column_shift), rows - 0.5 * (1 - row_shift))))
    outline = np.concatenate(points)
    tree = KDTree(len(outline))
    for index, (column, row) in enumerate(outline):
        tree.insert(((column - origin_column) / pixels_per_metre, (origin_row - row) / pixels_per_metre, 0.0), index)
    tree.balance()
    return tree


def _signed_distance(mask: np.ndarray, tree: KDTree, grid_y: np.ndarray, grid_z: np.ndarray,
                     pixels_per_metre: float, origin_column: float, origin_row: float) -> np.ndarray:
    """Signed distance (metres, positive inside) from grid points to the mask outline."""
    columns = np.clip(np.floor(origin_column + grid_y * pixels_per_metre).astype(int), 0, mask.shape[1] - 1)
    rows = np.clip(np.floor(origin_row - grid_z * pixels_per_metre).astype(int), 0, mask.shape[0] - 1)
    inside = mask[rows, columns]
    distances = np.array([tree.find((y, z, 0.0))[2] for y, z in zip(grid_y.ravel(), grid_z.ravel())])
    return np.where(inside.ravel(), distances, -distances).reshape(grid_y.shape)


def _sample_field(field: np.ndarray, grid_y: np.ndarray, grid_z: np.ndarray, pixels_per_metre: float,
                  origin_column: float, origin_row: float) -> np.ndarray:
    """Nearest-pixel lookup of an image-aligned field at world (y, z) grid points."""
    columns = np.clip(np.floor(origin_column + grid_y * pixels_per_metre).astype(int), 0, field.shape[1] - 1)
    rows = np.clip(np.floor(origin_row - grid_z * pixels_per_metre).astype(int), 0, field.shape[0] - 1)
    return field[rows, columns]


def _surface_nets(field: np.ndarray, origin: np.ndarray, step: float) -> tuple:
    """
    Extracts the zero level set of a sampled field (negative inside) as a quad mesh: one vertex per
    boundary cell at the average of its edge crossings, one quad per crossing grid edge.
    """
    cells_shape = tuple(size - 1 for size in field.shape)
    vertex_sum = np.zeros(cells_shape + (3,))
    vertex_count = np.zeros(cells_shape)
    crossings = []
    for axis in range(3):
        low = np.take(field, np.arange(field.shape[axis] - 1), axis=axis)
        high = np.take(field, np.arange(1, field.shape[axis]), axis=axis)
        crossing = (low < 0) != (high < 0)
        indices = np.column_stack(np.nonzero(crossing))
        fraction = low[crossing] / (low[crossing] - high[crossing])
        points = indices.astype(np.float64)
        points[:, axis] += fraction
        others = [(axis + 1) % 3, (axis + 2) % 3]
        cell_sets = []
        for first_offset, second_offset in ((-1, -1), (0, -1), (0, 0), (-1, 0)):
            cells = indices.copy()
            cells[:, others[0]] += first_offset
            cells[:, others[1]] += second_offset
            cell_sets.append(cells)
            valid = np.all((cells >= 0) & (cells < np.array(cells_shape)), axis=1)
            np.add.at(vertex_sum, tuple(cells[valid].T), points[valid])
            np.add.at(vertex_count, tuple(cells[valid].T), 1.0)
        crossings.append((cell_sets, low[crossing] < 0))
    occupied = vertex_count > 0
    vertex_index = np.full(cells_shape, -1, dtype=np.int64)
    vertex_index[occupied] = np.arange(int(occupied.sum()))
    vertices = vertex_sum[occupied] / vertex_count[occupied][:, None] * step + origin
    faces = []
    for cell_sets, low_inside in crossings:
        corner_indices = np.column_stack([vertex_index[tuple(cells.T)] for cells in cell_sets])
        complete = np.all(corner_indices >= 0, axis=1)
        # Quads wind counter-clockwise around +axis; flip where the inside is on the high side.
        oriented = np.where(low_inside[:, None], corner_indices, corner_indices[:, ::-1])
        faces.append(oriented[complete])
    return vertices, np.concatenate(faces)


def sdf_inflate(name: str, mask: np.ndarray, pixels_per_metre: float, width, corner_radius, exponent=2.5,
                origin_pixel=None, voxel_size=None, rounding_mask=None, recess_depth=None,
                field_blur_pixels: float = 0.0) -> bpy.types.Object:
    """
    Inflates a moulded part from one side-view mask: the section across the part is a superellipse whose
    width, edge-rounding reach and squareness come from per-pixel fields, so width and roundness change
    smoothly along the part (housings, grips, shells, cast parts). The mask is the right view (image
    right = world +Y, image up = +Z); the part is inflated symmetrically along X.

    Near the outline the section is (|x| / a)^p + v^p = 1 with a = width / 2, v = max(r - d, 0) / r and d
    the signed distance to the outline; that field is C1 across x = 0, so the silhouette equator is clean.
    The result is dense and smooth: decimate it, or use it as a shrinkwrap / bake target for a quad loft.

    :param name: Object and mesh name.
    :param mask: Boolean (height, width) side-view mask, row 0 at the top.
    :param pixels_per_metre: Mask scale.
    :param width: Full part width in metres: a scalar or a field of the mask's shape.
    :param corner_radius: How far in from the outline the rounding reaches, metres (scalar or field).
    :param exponent: Superellipse exponent: 2 is round, 4+ boxy with a small fillet (scalar or field).
    :param origin_pixel: (column, row) of world y = 0, z = 0; default the mask's bottom-left corner.
    :param voxel_size: Sampling step in metres; default the largest dimension / 120.
    :param rounding_mask: Mask the rounding is measured against. Extend it past edges that must be cut
        flat (where the part meets another part); the solid is still clipped to `mask` there.
    :param recess_depth: Field of crisp recesses (metres) subtracted from the width, not blurred.
    :param field_blur_pixels: Gaussian blur of the width / radius / exponent fields, so regions blend.
    :returns: The new smooth-shaded quad mesh object.
    :raises ValueError: for an empty mask, mismatched fields or a grid over the voxel budget.
    """
    import image_measure

    mask = np.asarray(mask, dtype=bool)
    if not mask.any():
        raise ValueError("sdf_inflate needs a non-empty mask")
    shape = mask.shape
    origin_column, origin_row = origin_pixel if origin_pixel is not None else (0.0, float(shape[0]))
    width_field, radius_field, exponent_field = (
        image_measure.gaussian_blur(_as_field(value, shape), field_blur_pixels)
        for value in (width, corner_radius, exponent))
    if recess_depth is not None:
        width_field = width_field - _as_field(recess_depth, shape)
    bounds = image_measure.subject_bounds(mask)
    y_range = ((bounds[0] - origin_column) / pixels_per_metre, (bounds[2] - origin_column) / pixels_per_metre)
    z_range = ((origin_row - bounds[3]) / pixels_per_metre, (origin_row - bounds[1]) / pixels_per_metre)
    half_width = float(width_field[mask].max()) / 2.0
    step = voxel_size or max(y_range[1] - y_range[0], z_range[1] - z_range[0], 2.0 * half_width) / SDF_DEFAULT_DIVISIONS
    padding = SDF_PADDING_VOXELS * step
    # The extra half step makes np.arange include the far padded end.
    axes = [np.arange(low - padding, high + padding + 0.5 * step, step)
            for low, high in ((-half_width, half_width), y_range, z_range)]
    voxel_count = len(axes[0]) * len(axes[1]) * len(axes[2])
    if voxel_count > SDF_MAXIMUM_VOXELS:
        raise ValueError(f"{voxel_count} voxels is over the budget of {SDF_MAXIMUM_VOXELS}; use a larger voxel_size")
    grid_y, grid_z = np.meshgrid(axes[1], axes[2], indexing="ij")
    frame = (pixels_per_metre, origin_column, origin_row)
    round_against = mask if rounding_mask is None else np.asarray(rounding_mask, dtype=bool)
    distance = _signed_distance(round_against, _outline_tree(round_against, *frame), grid_y, grid_z, *frame)
    half = np.maximum(_sample_field(width_field, grid_y, grid_z, *frame) / 2.0, step / 2.0)
    radius = np.maximum(_sample_field(radius_field, grid_y, grid_z, *frame), GEOMETRY_EPSILON)
    power = np.maximum(_sample_field(exponent_field, grid_y, grid_z, *frame), 1.0)
    reach = np.maximum(radius - distance, 0.0) / radius
    across = np.abs(axes[0])[:, None, None] / half[None, :, :]
    field = across ** power[None, :, :] + (reach ** power)[None, :, :] - 1.0
    if rounding_mask is not None:
        clip_distance = _signed_distance(mask, _outline_tree(mask, *frame), grid_y, grid_z, *frame)
        cap_gradient = float(np.mean(power)) / float(np.mean(half))
        field = np.maximum(field, (-clip_distance * cap_gradient)[None, :, :])
    field[0], field[-1], field[:, 0], field[:, -1], field[:, :, 0], field[:, :, -1] = (1.0,) * 6
    origin = np.array([axes[0][0], axes[1][0], axes[2][0]])
    vertices, faces = _surface_nets(field, origin, step)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices.tolist(), [], faces.tolist())
    mesh.validate()
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    for face in edit_mesh.faces:
        face.smooth = True
    pinched = any(len(edge.link_faces) != 2 for edge in edit_mesh.edges)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    obj = _link_new_object(name, mesh)
    if pinched:
        _close_pinches(obj, step)
    return obj


def _close_pinches(obj: bpy.types.Object, step: float) -> None:
    """
    Surface nets gives one vertex per cell, so where two sheets of surface pass through one cell (at a
    sharp corner of the outline) the mesh pinches into a non-manifold edge. A voxel remesh at the same
    resolution rebuilds a closed, manifold quad surface without visibly changing the shape.
    """
    remesh = obj.modifiers.new("ClosePinches", "REMESH")
    remesh.mode = "VOXEL"
    remesh.voxel_size = step
    remesh.use_smooth_shade = True
    apply_modifiers(obj)


# --- blueprint and traces ----------------------------------------------------------------------------------

def load_blueprint(path: str) -> bpy.types.Collection:
    """
    Appends the blueprint made by the `blueprint` tool (the reference images as planes at world scale in their
    view planes, an orthographic camera per view and the wire box at the known dimensions) into the current
    scene, so a build script models over the references. Every blueprint object's name starts with "_", so no
    tool measures or exports it.

    :param path: The blueprint .blend.
    :returns: The linked-in blueprint collection.
    :raises FileNotFoundError: when the file does not exist.
    :raises ValueError: when the file holds no blueprint collection.
    """
    absolute = os.path.abspath(path)
    if not os.path.isfile(absolute):
        raise FileNotFoundError(f"blueprint not found: {absolute} (run the blueprint tool first)")
    with bpy.data.libraries.load(absolute, link=False) as (source, target):
        if BLUEPRINT_COLLECTION not in source.collections:
            raise ValueError(f"{absolute} has no '{BLUEPRINT_COLLECTION}' collection")
        target.collections = [BLUEPRINT_COLLECTION]
    collection = target.collections[0]
    bpy.context.scene.collection.children.link(collection)
    return collection


def load_traces(path: str) -> reference_traces.TraceSet:
    """
    Reads the `trace` tool's traces.json: named design curves as (N, 3) world points (`.curve(name)`,
    `.curves`), each view's outline on its plane (`.outline(view)`, `.outline_points(view, depth)`), and
    station lookups (`.outline_boundary(view, axis, value, side)`, `.outline_extent(view, axis, value)`).
    Every curve and view read is recorded (`.accessed_curves`, `.accessed_views`). Lay blockout sections, cage
    lines and loft rails on these, then `stamp_traces(parts, path, curves_used=traces.accessed_curves)`.

    :param path: traces.json.
    :returns: The TraceSet.
    """
    return reference_traces.load_traces(path)


def stamp_traces(objects, path: str, curves_used=None, views_used=None) -> str:
    """
    Marks parts as built on a traces file: writes its SHA-256 to each object's `bt_traces` custom property and
    the curves and views the build read to `bt_traces_provenance`. Call it from the build script, on the parts
    it just built from the traces, never from a separate stamping step. When a spec carries "require_traces",
    `world-gate` and `measure-stations` fail any measured part whose stamp is missing or stale, or whose geometry
    leaves the traced outlines or the curves the spec's "trace_adherence" lists; a stamp without curves is
    reported as an attestation only, and fails when the spec lists "trace_adherence".

    :param objects: The parts.
    :param path: traces.json.
    :param curves_used: The curve names the build read: pass `traces.accessed_curves`.
    :param views_used: The traced views whose outlines it read (`traces.accessed_views`); default: the views
        the used curves were picked in or paired with.
    :returns: The SHA-256 written.
    :raises KeyError: for a curve or view the traces file does not have.
    """
    return reference_traces.stamp_objects(objects, path, curves_used, views_used)
