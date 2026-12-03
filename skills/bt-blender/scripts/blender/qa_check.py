"""
qa_check -- asset QA gate: the defects that ship unnoticed from AI-built and hand-built models.

Checks the objects of ONE asset together (an island far from every other part is "floating"):
  - z-fighting: coplanar, overlapping faces facing the same way (and back-to-back hidden faces);
  - floating parts: islands not connected, through contact, to the main body (enclosed parts such as
    eyes inside a head are reported separately);
  - normals: closed parts that are inside out, and edges whose faces wind inconsistently (flipped faces);
  - topology: non-manifold, boundary, degenerate, duplicate and loose geometry, n-gons;
  - transforms: unapplied or negative scale;
  - UVs: missing map, zero-area faces, overlap, out of range, on the active map or the one --uv-map names
    (a lightmap UV1 is gated with --uv-map 1); --allow-uv-overlap lists objects whose map overlaps on
    purpose (tiling or palette UV0), so their overlap is a warning;
  - skin weights: unweighted vertices, more than four influences;
  - materials: faces on empty or missing slots, unused slots, missing texture files, data maps (roughness,
    metallic, normal) tagged sRGB, colour maps tagged Non-Color.
Each check is an error, a warning or skipped per profile; any error fails the gate (exit 1).

    blender --background --factory-startup --python-exit-code 1 --python qa_check.py -- \
        --model asset.blend [--objects Body Wheel] [--profile web|game|render|print]
        [--allow-floating Decal GlowCard] [--uv-map UVLightmap|1] [--allow-uv-overlap Wall Floor]
        [--plane-distance 0.001] [--contact-tolerance 0.002] [--no-modifiers] [--out qa.json]

Portions adapted from EL4CTEO/blender-skills (skills/blender-asset-qa/scripts/qa_check.py, commit e21818b)
-- Copyright (c) 2026 EL4CTEO, MIT License:

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.

Fixed in this port:
  - a cluster of detached parts that only touch each other was "attached" (each one touched something);
    parts now have to connect to the main body through a contact graph;
  - the duplicate-vertex count halved per-vertex hits, so three coincident vertices counted as one;
  - the UV overlap raster counted a texel centre lying exactly on an edge shared by two faces as inside
    both (every diagonal of a triangulated grid read as overlap); edges are now half-open;
  - the enclosed-part parity test used one ray, which a hit on a shared edge counts twice; it is now a
    majority of three rays;
  - UV overlap was only ever a warning, even for game profiles where it breaks bakes and lightmaps;
    severity now follows the profile, and a `web` profile was added;
  - intended floaters (decals, glow cards) can be allowed by name instead of switching profile;
  - a part whose nearby-contact search found a neighbour skipped the intersection test, so sibling parts
    that touch each other and pierce the main body (branches of a tree) were all reported floating; every
    part with triangles is now tested for intersection too;
  - standalone: no shared helper module, the bt-blender result contract and exit codes.
"""
import math
import os
import sys
from collections import Counter, defaultdict

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402
from mathutils.kdtree import KDTree  # noqa: E402

import tool_common  # noqa: E402

TOOL_NAME = "qa-check"

ERROR, WARNING = "error", "warning"

# Severity of every check per profile (None skips it).
PROFILES = {
    "web": {"zfighting": ERROR, "floating": ERROR, "inside_out": ERROR, "inconsistent_normals": ERROR,
            "nonmanifold": WARNING, "boundary": WARNING, "degenerate": ERROR, "duplicates": WARNING,
            "ngons": WARNING, "scale": ERROR, "uv": ERROR, "uv_overlap": ERROR, "weights": ERROR,
            "materials": ERROR},
    "game": {"zfighting": ERROR, "floating": ERROR, "inside_out": ERROR, "inconsistent_normals": ERROR,
             "nonmanifold": WARNING, "boundary": None, "degenerate": ERROR, "duplicates": WARNING,
             "ngons": WARNING, "scale": ERROR, "uv": ERROR, "uv_overlap": WARNING, "weights": ERROR,
             "materials": ERROR},
    "render": {"zfighting": ERROR, "floating": ERROR, "inside_out": WARNING, "inconsistent_normals": WARNING,
               "nonmanifold": None, "boundary": None, "degenerate": WARNING, "duplicates": WARNING,
               "ngons": None, "scale": WARNING, "uv": WARNING, "uv_overlap": WARNING, "weights": WARNING,
               "materials": ERROR},
    "print": {"zfighting": ERROR, "floating": ERROR, "inside_out": ERROR, "inconsistent_normals": ERROR,
              "nonmanifold": ERROR, "boundary": ERROR, "degenerate": ERROR, "duplicates": ERROR,
              "ngons": None, "scale": WARNING, "uv": None, "uv_overlap": None, "weights": None,
              "materials": None},
}

# Option defaults: z-fighting plane distance and contact tolerance (metres), and the triangle count above
# which the pairwise z-fighting and floating checks are skipped.
DEFAULT_PLANE_DISTANCE = 0.001
DEFAULT_CONTACT_TOLERANCE = 0.002
DEFAULT_MAX_TRIANGLES = 300000

# An asset whose lowest point is further than this from z = 0 (metres) does not rest on the ground.
GROUND_TOLERANCE = 0.001

# Doubled UV areas below this count as zero-area faces; island volumes below minus this are inside out.
ZERO_UV_AREA = 1e-12
INSIDE_OUT_VOLUME = 1e-12

# Keeps the edge-crossing division finite for horizontal edges (which never span a cell centre).
DIVISION_GUARD = 1e-30

# Principled BSDF inputs and node types that read data, not colour: their images must be Non-Color.
DATA_INPUTS = {"Roughness", "Metallic", "Normal", "Alpha", "Specular IOR Level", "Coat Weight", "Coat Roughness",
               "Transmission Weight", "Subsurface Weight", "Anisotropic", "Sheen Weight", "IOR"}
DATA_NODES = {"NORMAL_MAP", "BUMP", "DISPLACEMENT", "VECTOR_DISPLACEMENT"}

# How many nodes downstream an image's use is followed.
NODE_SEARCH_DEPTH = 4

# UV raster resolution (cells per side) and the largest face count rasterised before sampling.
UV_RASTER_SIZE = 128
UV_SAMPLE_FACES = 30000

# Deform weights at or below this do not count as an influence; scale this close to 1 counts as applied.
MINIMUM_DEFORM_WEIGHT = 1e-4
SCALE_TOLERANCE = 1e-4

# Z-fighting: triangles with a normal shorter than this are degenerate and skipped; each triangle is sampled
# at its centre and this far (0..1) towards each corner; at most this many pairs are listed per kind.
MINIMUM_NORMAL_LENGTH = 0.5
CORNER_SAMPLE_FRACTION = 0.6
MAX_REPORTED_PAIRS = 20

# How far outside an edge (in its plane) a point may lie and still count as inside the triangle.
INSIDE_TRIANGLE_TOLERANCE = 1e-9

# UV coordinates this far outside 0..1 count as out of range.
UV_RANGE_TOLERANCE = 1e-4

# UV overlap above this percent of the used area is reported.
UV_OVERLAP_PERCENT = 5.0

# Thresholds: degenerate face area (m^2), zero-length edge (m), coincident vertices (m), z-fight
# parallelism (normal dot product), and the vertex sample per island for contact queries.
DEGENERATE_AREA = 1e-10
ZERO_EDGE_LENGTH = 1e-7
DUPLICATE_DISTANCE = 1e-5
PARALLEL_DOT = 0.999
CONTACT_SAMPLES = 400

# Ray directions for the enclosed-part parity vote (deliberately off-axis), and the hit step.
PARITY_RAYS = [Vector(direction).normalized() for direction in
               ((0.137, 0.271, 0.953), (-0.412, 0.135, -0.901), (0.577, -0.595, 0.559))]
RAY_STEP = 1e-5
MAX_RAY_HITS = 64


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--model", help="asset (.blend .glb .gltf .fbx .obj)")
    parser.add_argument("--objects", nargs="*", help="objects of the asset (default every visible mesh)")
    parser.add_argument("--profile", default="web", choices=sorted(PROFILES))
    parser.add_argument("--plane-distance", type=float, default=DEFAULT_PLANE_DISTANCE,
                        help="z-fighting plane distance, metres")
    parser.add_argument("--contact-tolerance", type=float, default=DEFAULT_CONTACT_TOLERANCE,
                        help="contact tolerance for detached parts, metres")
    parser.add_argument("--allow-floating", nargs="*", default=[], help="objects whose parts may float")
    parser.add_argument("--no-modifiers", action="store_true", help="check the base meshes, not the evaluated ones")
    parser.add_argument("--no-uv", action="store_true", help="skip the UV checks")
    parser.add_argument("--uv-map", help="UV map to check, by name or index (default the active map; "
                                         "e.g. 1 for a lightmap UV1)")
    parser.add_argument("--allow-uv-overlap", nargs="*", default=[],
                        help="objects whose UVs overlap on purpose (tiling or palette UV0): overlap is a warning")
    parser.add_argument("--max-triangles", type=int, default=DEFAULT_MAX_TRIANGLES,
                        help="above this, z-fighting and floating checks are skipped")
    parser.add_argument("--out", help="also write the report to this JSON file")
    return parser


class Findings:
    """Collects findings with the profile's severity for each check."""

    def __init__(self, profile: str):
        """
        :param profile: Profile name from PROFILES.
        """
        self.severity = PROFILES[profile]
        self.items = []

    def add(self, check: str, message: str, severity=None) -> None:
        """
        Records a finding unless the profile skips the check.

        :param check: Check key from the profile table.
        :param message: Human-readable description.
        :param severity: Force a severity instead of the profile's.
        """
        level = severity or self.severity.get(check)
        if level is not None:
            self.items.append({"check": check, "severity": level, "message": message})

    def messages(self, level: str) -> list:
        """Messages of one severity."""
        return [item["message"] for item in self.items if item["severity"] == level]


def _downstream_uses(socket, depth: int = NODE_SEARCH_DEPTH) -> set:
    """(node type, input name) pairs a node output reaches through up to `depth` nodes."""
    uses = set()
    for link in socket.links:
        node = link.to_node
        uses.add((node.type, link.to_socket.name))
        if depth and node.type not in DATA_NODES and node.type != "BSDF_PRINCIPLED":
            for output in node.outputs:
                uses |= _downstream_uses(output, depth - 1)
    return uses


def _image_node_issues(material, node) -> list:
    """[(is_error, message)] for one image texture node."""
    image = node.image
    if image is None:
        if node.outputs["Color"].is_linked or node.outputs["Alpha"].is_linked:
            return [(False, f"{material.name}: image node {node.name!r} has no image")]
        return []
    issues = []
    if image.source == "FILE" and not image.packed_file and not os.path.exists(bpy.path.abspath(image.filepath)):
        issues.append((True, f"{material.name}: missing texture file {image.filepath!r}"))
    uses = _downstream_uses(node.outputs["Color"])
    data_uses = sorted({name for node_type, name in uses if node_type == "BSDF_PRINCIPLED" and name in DATA_INPUTS}
                       | {node_type.lower() for node_type, _ in uses if node_type in DATA_NODES})
    if data_uses and not image.colorspace_settings.is_data:
        issues.append((True, f"{material.name}: {image.name} feeds {data_uses} but is "
                             f"{image.colorspace_settings.name} (must be Non-Color)"))
    if image.colorspace_settings.is_data and ("BSDF_PRINCIPLED", "Base Color") in uses:
        issues.append((False, f"{material.name}: {image.name} is Non-Color but drives Base Color (washed out)"))
    return issues


def material_issues(obj) -> list:
    """
    Material slot and texture problems of one object.

    :param obj: Mesh object.
    :returns: [(is_error, message)].
    """
    mesh, slots = obj.data, obj.material_slots
    if not mesh.polygons:
        return []
    indices = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("material_index", indices)
    used = set(int(index) for index in np.unique(indices))
    issues = []
    empty = sorted(index for index in used if index >= len(slots) or slots[index].material is None)
    if empty or not slots:
        issues.append((True, f"{obj.name}: faces use empty or missing material slot(s) {empty or [0]} "
                             "(they render grey or untextured in engines)"))
    unused = [slot.name or str(index) for index, slot in enumerate(slots) if index not in used]
    if unused:
        issues.append((False, f"{obj.name}: unused material slot(s) {unused} (extra draw calls in some exporters)"))
    for index in sorted(used):
        material = slots[index].material if index < len(slots) else None
        if material is None or not material.node_tree:
            continue
        for node in material.node_tree.nodes:
            if node.type == "TEX_IMAGE":
                issues.extend(_image_node_issues(material, node))
    return issues


def _world_bmesh(obj, use_modifiers: bool) -> bmesh.types.BMesh:
    """The (evaluated) mesh in world space; a mirrored object's winding is flipped back as exporters do."""
    edit_mesh = bmesh.new()
    if use_modifiers:
        edit_mesh.from_object(obj, bpy.context.evaluated_depsgraph_get())
    else:
        edit_mesh.from_mesh(obj.data)
    edit_mesh.transform(obj.matrix_world)
    if obj.matrix_world.determinant() < 0:
        bmesh.ops.reverse_faces(edit_mesh, faces=edit_mesh.faces[:])
    edit_mesh.verts.ensure_lookup_table()
    edit_mesh.faces.ensure_lookup_table()
    return edit_mesh


def _vertex_islands(edit_mesh) -> list:
    """Connected-component id per vertex (union-find over edges)."""
    parent = list(range(len(edit_mesh.verts)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for edge in edit_mesh.edges:
        first, second = find(edge.verts[0].index), find(edge.verts[1].index)
        if first != second:
            parent[first] = second
    roots = [find(index) for index in range(len(edit_mesh.verts))]
    renumber = {root: number for number, root in enumerate(dict.fromkeys(roots))}
    return [renumber[root] for root in roots]


def _duplicate_vertex_count(edit_mesh) -> int:
    """Vertices that coincide with an earlier one (a cluster of n coincident vertices counts n - 1)."""
    tree = KDTree(len(edit_mesh.verts))
    for vertex in edit_mesh.verts:
        tree.insert(vertex.co, vertex.index)
    tree.balance()
    duplicates = 0
    for vertex in edit_mesh.verts:
        if any(index < vertex.index for _, index, _ in tree.find_range(vertex.co, DUPLICATE_DISTANCE)):
            duplicates += 1
    return duplicates


def topology_metrics(edit_mesh) -> dict:
    """Counts of the topology problems of one world-space bmesh."""
    edge_face_counts = Counter(len(edge.link_faces) for edge in edit_mesh.edges)
    directed = Counter((loop.vert.index, loop.link_loop_next.vert.index) for face in edit_mesh.faces for loop in face.loops)
    return {"vertices": len(edit_mesh.verts), "faces": len(edit_mesh.faces),
            "triangles": sum(len(face.verts) - 2 for face in edit_mesh.faces),
            "ngons": sum(1 for face in edit_mesh.faces if len(face.verts) > 4),
            "boundary_edges": edge_face_counts.get(1, 0),
            "nonmanifold_edges": sum(count for faces, count in edge_face_counts.items() if faces > 2),
            "wire_edges": edge_face_counts.get(0, 0),
            "loose_vertices": sum(1 for vertex in edit_mesh.verts if not vertex.link_edges),
            "degenerate_faces": sum(1 for face in edit_mesh.faces if face.calc_area() < DEGENERATE_AREA),
            "zero_length_edges": sum(1 for edge in edit_mesh.edges if edge.calc_length() < ZERO_EDGE_LENGTH),
            "inconsistent_normals_edges": sum(1 for count in directed.values() if count > 1),
            "duplicate_vertices": _duplicate_vertex_count(edit_mesh)}


def _rasterise_uv_face(points: list, size: int):
    """Cell range and inside mask of one UV polygon on the raster (half-open edges), or None."""
    u_values, v_values = [point.x for point in points], [point.y for point in points]
    u_start, u_end = max(0, int(min(u_values) * size)), min(size, int(max(u_values) * size) + 1)
    v_start, v_end = max(0, int(min(v_values) * size)), min(size, int(max(v_values) * size) + 1)
    if u_start >= u_end or v_start >= v_end:
        return None
    cell_x, cell_y = np.meshgrid((np.arange(u_start, u_end) + 0.5) / size, (np.arange(v_start, v_end) + 0.5) / size,
                                 indexing="ij")
    inside = np.zeros(cell_x.shape, dtype=bool)
    previous = points[-1]
    # Even-odd crossing test: a texel centre on an edge belongs to exactly one side, never to both faces.
    for current in points:
        spans = (current.y > cell_y) != (previous.y > cell_y)
        crossing = (previous.x - current.x) * (cell_y - current.y) / (previous.y - current.y + DIVISION_GUARD) + current.x
        inside ^= spans & (cell_x < crossing)
        previous = current
    return (u_start, u_end, v_start, v_end), inside


def _uv_layer_name(mesh, uv_map):
    """The name of the UV map to check: the active one, or the one named or numbered by uv_map (None if absent)."""
    if uv_map is None:
        return mesh.uv_layers.active.name if mesh.uv_layers.active else mesh.uv_layers[0].name
    if str(uv_map).isdigit():
        index = int(uv_map)
        return mesh.uv_layers[index].name if index < len(mesh.uv_layers) else None
    return uv_map if uv_map in mesh.uv_layers else None


def uv_metrics(obj, uv_map=None) -> dict:
    """
    UV map statistics of the base mesh on a coarse raster: a cell is used when its centre lies in a face,
    overlapped when it lies in two or more.

    :param obj: Mesh object.
    :param uv_map: UV map name or index (as a string or int), or None for the active map.
    :returns: {"uv_maps"} plus "uv_map" and the out-of-range, zero-area, overlap and coverage figures when the
        map exists, or "uv_map_missing" when the asked map does not.
    """
    mesh = obj.data
    if not mesh.uv_layers:
        return {"uv_maps": 0}
    layer_name = _uv_layer_name(mesh, uv_map)
    if layer_name is None:
        return {"uv_maps": len(mesh.uv_layers), "uv_map_missing": str(uv_map)}
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(mesh)
    layer = edit_mesh.loops.layers.uv[layer_name]
    size = UV_RASTER_SIZE
    owner = np.full((size, size), -1, dtype=np.int64)
    overlapped = np.zeros((size, size), dtype=bool)
    out_of_range = total = zero_area = 0
    step = max(1, len(edit_mesh.faces) // UV_SAMPLE_FACES)
    for face in list(edit_mesh.faces)[::step]:
        points = [loop[layer].uv.copy() for loop in face.loops]
        total += len(points)
        low, high = -UV_RANGE_TOLERANCE, 1.0 + UV_RANGE_TOLERANCE
        out_of_range += sum(1 for point in points if not (low <= point.x <= high and low <= point.y <= high))
        doubled_area = sum(points[i].x * points[(i + 1) % len(points)].y - points[(i + 1) % len(points)].x * points[i].y
                           for i in range(len(points)))
        if abs(doubled_area) < ZERO_UV_AREA:
            zero_area += 1
            continue
        raster = _rasterise_uv_face(points, size)
        if raster is None:
            continue
        (u_start, u_end, v_start, v_end), inside = raster
        cells = (slice(u_start, u_end), slice(v_start, v_end))
        window, overlap_window = owner[cells], overlapped[cells]
        overlap_window |= inside & (window >= 0) & (window != face.index)
        window[inside & (window < 0)] = face.index
    edit_mesh.free()
    used = int((owner >= 0).sum())
    return {"uv_maps": len(mesh.uv_layers), "uv_map": layer_name,
            "uv_out_of_range_percent": round(100.0 * out_of_range / max(total, 1), 2),
            "uv_zero_area_faces": zero_area, "uv_overlap_percent": round(100.0 * int(overlapped.sum()) / max(used, 1), 2),
            "uv_coverage_percent": round(100.0 * used / size / size, 1)}


def weight_metrics(obj) -> dict:
    """Unweighted vertices and vertices over four deform influences, for armature-deformed meshes."""
    armature = next((modifier for modifier in obj.modifiers if modifier.type == "ARMATURE" and modifier.object), None)
    if not armature or not obj.vertex_groups:
        return {}
    deform_bones = {bone.name for bone in armature.object.data.bones if bone.use_deform}
    deform_groups = {group.index for group in obj.vertex_groups if group.name in deform_bones}
    unweighted = over_four = 0
    for vertex in obj.data.vertices:
        influences = [group for group in vertex.groups if group.group in deform_groups and group.weight > MINIMUM_DEFORM_WEIGHT]
        unweighted += not influences
        over_four += len(influences) > 4
    return {"unweighted_vertices": unweighted, "vertices_over_4_influences": over_four}


def _report_object(obj, metrics: dict, findings: Findings, allow_uv_overlap: bool = False) -> None:
    """Turns one object's metrics into findings; with allow_uv_overlap its UV overlap is only a warning."""
    name = obj.name
    if not metrics["faces"]:
        findings.add("degenerate", f"{name}: mesh has no faces", ERROR)
    if metrics["inside_out_islands"]:
        findings.add("inside_out", f"{name}: {metrics['inside_out_islands']} closed part(s) with normals pointing inward")
    if metrics["inconsistent_normals_edges"]:
        findings.add("inconsistent_normals", f"{name}: {metrics['inconsistent_normals_edges']} edges between faces "
                                             "with opposite winding (flipped faces)")
    if metrics["nonmanifold_edges"] or metrics["wire_edges"]:
        findings.add("nonmanifold", f"{name}: non-manifold edges={metrics['nonmanifold_edges']} wire={metrics['wire_edges']}")
    if metrics["boundary_edges"]:
        findings.add("boundary", f"{name}: {metrics['boundary_edges']} open boundary edges (not watertight)")
    if metrics["degenerate_faces"] or metrics["zero_length_edges"]:
        findings.add("degenerate", f"{name}: degenerate faces={metrics['degenerate_faces']} "
                                   f"zero-length edges={metrics['zero_length_edges']}")
    if metrics["duplicate_vertices"] or metrics["loose_vertices"]:
        findings.add("duplicates", f"{name}: duplicate vertices={metrics['duplicate_vertices']} "
                                   f"loose vertices={metrics['loose_vertices']}")
    if metrics["ngons"]:
        findings.add("ngons", f"{name}: {metrics['ngons']} n-gons")
    scale = metrics["scale"]
    if any(abs(value - 1.0) > SCALE_TOLERANCE for value in scale):
        findings.add("scale", f"{name}: unapplied scale {scale}")
    if scale[0] * scale[1] * scale[2] < 0:
        findings.add("scale", f"{name}: negative scale (flips normals on export)", ERROR)
    if metrics.get("unweighted_vertices"):
        findings.add("weights", f"{name}: {metrics['unweighted_vertices']} vertices with no deform weights")
    if metrics.get("vertices_over_4_influences"):
        findings.add("weights", f"{name}: {metrics['vertices_over_4_influences']} vertices with more than 4 bone influences")
    if "uv_maps" not in metrics:
        return
    if metrics["uv_maps"] == 0:
        findings.add("uv", f"{name}: no UV map")
        return
    if "uv_map_missing" in metrics:
        findings.add("uv", f"{name}: no UV map '{metrics['uv_map_missing']}' ({metrics['uv_maps']} map(s))")
        return
    if metrics["uv_zero_area_faces"]:
        findings.add("uv", f"{name}: {metrics['uv_zero_area_faces']} zero-area UV faces")
    if metrics["uv_overlap_percent"] > UV_OVERLAP_PERCENT:
        allowed = " (allowed: --allow-uv-overlap)" if allow_uv_overlap else ""
        findings.add("uv_overlap", f"{name}: ~{metrics['uv_overlap_percent']}% of {metrics['uv_map']} overlaps "
                                   f"(only fine when mirrored or stacked on purpose; bakes and lightmaps break){allowed}",
                     WARNING if allow_uv_overlap else None)


def _closed_island_volumes(edit_mesh, islands: list) -> tuple:
    """Signed volume and closedness per island, each volume taken about a point of its own island."""
    volume, closed = defaultdict(float), defaultdict(lambda: True)
    for edge in edit_mesh.edges:
        if len(edge.link_faces) != 2:
            closed[islands[edge.verts[0].index]] = False
    # A volume about the world origin cancels in float32 for small parts far from it (3 mm parts 2 m out
    # read inside out), so each island's volume is taken about one of its own vertices.
    reference = {}
    for vertex in edit_mesh.verts:
        reference.setdefault(islands[vertex.index], vertex.co.copy())
    triangulated = edit_mesh.copy()
    bmesh.ops.triangulate(triangulated, faces=triangulated.faces[:])
    for face in triangulated.faces:
        island = islands[face.verts[0].index]
        first, second, third = (vertex.co - reference[island] for vertex in face.verts)
        volume[island] += first.dot(second.cross(third)) / 6.0
    return volume, closed, triangulated


def gather(objects: list, use_modifiers: bool, uv: bool, findings: Findings, uv_map=None,
           allow_uv_overlap=()) -> dict:
    """
    Measures every object and collects the world-space triangles and islands of the whole asset.

    :param uv_map: UV map to check, by name or index (None: the active map).
    :param allow_uv_overlap: Names of objects whose UV overlap is intended (reported as a warning).
    :returns: {"objects": per-object metrics, "vertices", "triangles", "triangle_owners", "islands", "lowest_z"}.
    """
    vertices, triangles, triangle_owners, island_info, per_object = [], [], [], {}, {}
    lowest = math.inf
    for object_index, obj in enumerate(objects):
        edit_mesh = _world_bmesh(obj, use_modifiers)
        islands = _vertex_islands(edit_mesh)
        island_count = max(islands) + 1 if islands else 0
        base_vertex, base_island = len(vertices), len(island_info)
        vertices.extend(vertex.co.copy() for vertex in edit_mesh.verts)
        if edit_mesh.verts:
            lowest = min(lowest, min(vertex.co.z for vertex in edit_mesh.verts))
        metrics = topology_metrics(edit_mesh)
        metrics["islands"] = island_count
        volume, closed, triangulated = _closed_island_volumes(edit_mesh, islands)
        for face in triangulated.faces:
            triangles.append(tuple(base_vertex + vertex.index for vertex in face.verts))
            triangle_owners.append((object_index, base_island + islands[face.verts[0].index], face.normal.copy()))
        triangulated.free()
        metrics["inside_out_islands"] = sum(1 for island in range(island_count)
                                            if closed[island] and volume[island] < -INSIDE_OUT_VOLUME)
        members = defaultdict(list)
        for vertex_index, island in enumerate(islands):
            members[island].append(vertex_index)
        for island, indices in members.items():
            points = np.array([tuple(edit_mesh.verts[index].co) for index in indices])
            low, high = points.min(axis=0), points.max(axis=0)
            island_info[base_island + island] = {"object": obj.name, "vertices": [base_vertex + index for index in indices],
                                                 "center": Vector((low + high) / 2.0),
                                                 "size": float(np.linalg.norm(high - low)), "triangles": []}
        edit_mesh.free()
        metrics["scale"] = [round(value, 4) for value in obj.scale]
        metrics["materials"] = len(obj.material_slots)
        for is_error, message in material_issues(obj):
            findings.add("materials", message, None if is_error else WARNING)
        metrics.update(weight_metrics(obj))
        if uv:
            metrics.update(uv_metrics(obj, uv_map))
        _report_object(obj, metrics, findings, obj.name in allow_uv_overlap)
        per_object[obj.name] = metrics
    for triangle_index, (_, island, _) in enumerate(triangle_owners):
        island_info[island]["triangles"].append(triangle_index)
    return {"objects": per_object, "vertices": vertices, "triangles": triangles, "triangle_owners": triangle_owners,
            "islands": island_info,
            "lowest_z": lowest}


def _point_in_triangle(point, first, second, third, normal) -> bool:
    """Whether a point (already on the triangle's plane) lies inside it."""
    for start, end in ((first, second), (second, third), (third, first)):
        if (end - start).cross(point - start).dot(normal) < -INSIDE_TRIANGLE_TOLERANCE:
            return False
    return True


def find_zfighting(data: dict, triangle_tree: BVHTree, objects: list, plane_distance: float) -> tuple:
    """
    Coplanar overlapping triangle pairs within `plane_distance`: same-facing pairs z-fight, opposite-facing pairs are
    hidden back-to-back faces.

    :returns: (z-fighting summary, back-to-back summary), each [{"where", "triangle_pairs"}].
    """
    vertices, triangles, triangle_owners = data["vertices"], data["triangles"], data["triangle_owners"]
    vertex_sets = [set(triangle) for triangle in triangles]
    fighting, back_to_back = set(), set()
    for triangle_index, triangle in enumerate(triangles):
        first, second, third = (vertices[index] for index in triangle)
        normal = triangle_owners[triangle_index][2]
        if normal.length < MINIMUM_NORMAL_LENGTH:
            continue
        center = (first + second + third) / 3.0
        samples = [center] + [center.lerp(corner, CORNER_SAMPLE_FRACTION) for corner in (first, second, third)]
        for sample in samples:
            for _, _, other, _ in triangle_tree.find_nearest_range(sample, plane_distance):
                if other is None or other == triangle_index or vertex_sets[triangle_index] & vertex_sets[other]:
                    continue
                other_normal = triangle_owners[other][2]
                alignment = normal.dot(other_normal)
                if abs(alignment) < PARALLEL_DOT:
                    continue
                corners = [vertices[index] for index in triangles[other]]
                projected = sample - other_normal * other_normal.dot(sample - corners[0])
                if _point_in_triangle(projected, *corners, other_normal):
                    pair = (min(triangle_index, other), max(triangle_index, other))
                    (fighting if alignment > 0 else back_to_back).add(pair)

    def describe(pairs):
        counts = Counter()
        for first_index, second_index in pairs:
            first_name = objects[triangle_owners[first_index][0]].name
            second_name = objects[triangle_owners[second_index][0]].name
            counts[f"{first_name}<->{second_name}" if first_name != second_name else first_name] += 1
        return [{"where": where, "triangle_pairs": count} for where, count in counts.most_common(MAX_REPORTED_PAIRS)]

    return describe(fighting), describe(back_to_back)


def _contact_graph(data: dict, triangle_tree: BVHTree, tolerance: float) -> dict:
    """
    Island -> set of islands it touches or intersects. Both tests run for every island: a part that touches
    one neighbour can still be joined to the body only by intersecting it (two branches touching each other
    and both sunk into the trunk), so finding a contact must not skip the intersection test.
    """
    vertices, triangles = data["vertices"], data["triangles"]
    triangle_island = [meta[1] for meta in data["triangle_owners"]]
    neighbours = defaultdict(set)
    for island, info in data["islands"].items():
        island_vertices = info["vertices"]
        for vertex_index in island_vertices[::max(1, len(island_vertices) // CONTACT_SAMPLES)]:
            for _, _, triangle, _ in triangle_tree.find_nearest_range(vertices[vertex_index], tolerance):
                if triangle is not None and triangle_island[triangle] != island:
                    neighbours[island].add(triangle_island[triangle])
                    neighbours[triangle_island[triangle]].add(island)
        if not info["triangles"]:
            continue
        own_tree = BVHTree.FromPolygons(vertices, [triangles[triangle] for triangle in info["triangles"]], epsilon=0.0)
        for _, other in own_tree.overlap(triangle_tree):
            if triangle_island[other] != island:
                neighbours[island].add(triangle_island[other])
                neighbours[triangle_island[other]].add(island)
    return neighbours


def _is_enclosed(info: dict, triangle_tree: BVHTree, triangle_island: list, island: int) -> bool:
    """Majority vote of three parity rays from the island's centre through the other islands."""
    votes = 0
    for direction in PARITY_RAYS:
        hits, origin = 0, info["center"].copy()
        for _ in range(MAX_RAY_HITS):
            location, _, triangle, _ = triangle_tree.ray_cast(origin, direction)
            if location is None:
                break
            if triangle_island[triangle] != island:
                hits += 1
            origin = location + direction * RAY_STEP
        votes += hits % 2
    return votes >= 2


def find_floating(data: dict, triangle_tree: BVHTree, tolerance: float, allowed: set) -> tuple:
    """
    Islands not connected to the main body (the largest island) through the contact graph, split into
    floating parts and parts enclosed inside another closed part.

    :returns: (floating, enclosed) lists of {"object", "island_vertices", "center"}.
    """
    islands = data["islands"]
    if len(islands) < 2:
        return [], []
    neighbours = _contact_graph(data, triangle_tree, tolerance)
    main_body = max(islands, key=lambda island: islands[island]["size"])
    connected, frontier = {main_body}, [main_body]
    while frontier:
        for neighbour in neighbours[frontier.pop()]:
            if neighbour not in connected:
                connected.add(neighbour)
                frontier.append(neighbour)
    triangle_island = [meta[1] for meta in data["triangle_owners"]]
    floating, enclosed = [], []
    for island, info in islands.items():
        if island in connected or info["object"] in allowed:
            continue
        record = {"object": info["object"], "island_vertices": len(info["vertices"]),
                  "center": [round(value, 4) for value in info["center"]]}
        (enclosed if _is_enclosed(info, triangle_tree, triangle_island, island) else floating).append(record)
    return floating, enclosed


def run(options) -> dict:
    """
    Runs every check on the asset.

    :param options: Parsed options.
    :returns: The QA report.
    """
    tool_common.load_model(options.model)
    objects = tool_common.resolve_objects(options.objects)
    findings = Findings(options.profile)
    data = gather(objects, not options.no_modifiers, not options.no_uv, findings, options.uv_map,
                  set(options.allow_uv_overlap))
    report = {"profile": options.profile, "objects": data["objects"], "zfighting": [], "back_to_back": [],
              "floating": [], "enclosed": [], "skipped": []}
    if len(data["triangles"]) > options.max_triangles:
        report["skipped"] = ["zfighting", "floating"]
        findings.add("zfighting", f"{len(data['triangles'])} triangles > --max-triangles {options.max_triangles}: "
                                  "z-fighting and floating checks skipped", WARNING)
    elif data["triangles"]:
        triangle_tree = BVHTree.FromPolygons(data["vertices"], data["triangles"], epsilon=0.0)
        report["zfighting"], report["back_to_back"] = find_zfighting(data, triangle_tree, objects, options.plane_distance)
        for entry in report["zfighting"]:
            findings.add("zfighting", f"z-fighting: {entry['where']} "
                                      f"({entry['triangle_pairs']} overlapping coplanar triangle pairs)")
        for entry in report["back_to_back"]:
            findings.add("zfighting", f"hidden back-to-back faces: {entry['where']} ({entry['triangle_pairs']} pairs); "
                                      "delete them to save triangles", WARNING)
        report["floating"], report["enclosed"] = find_floating(data, triangle_tree, options.contact_tolerance,
                                                               set(options.allow_floating))
        for part in report["floating"]:
            findings.add("floating", f"floating part in {part['object']} "
                                     f"({part['island_vertices']} vertices at {part['center']})")
        if report["enclosed"]:
            findings.add("floating", f"{len(report['enclosed'])} part(s) fully enclosed, not touching (eyes, internals?): "
                                     f"{sorted({part['object'] for part in report['enclosed']})[:5]}", WARNING)
    lowest = None if data["lowest_z"] == math.inf else round(data["lowest_z"], 4)
    report["ground_z"] = lowest
    if lowest is not None and abs(lowest) > max(options.contact_tolerance, GROUND_TOLERANCE):
        findings.add("scale", f"lowest point z={lowest}: the asset does not rest on the ground plane z=0", WARNING)
    report.update({"pass": not findings.messages(ERROR), "errors": findings.messages(ERROR),
                   "warnings": findings.messages(WARNING), "findings": findings.items})
    if options.out:
        report["report_json"] = tool_common.write_json(options.out, report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
