"""
assembly_check -- is the asset physically put together? Vision critics miss floating parts and gaps;
this measures them.

Every connected mesh island is a part. Parts are linked when they touch or intersect (within a contact
tolerance); anything not linked to the main body is reported FLOATING with the gap to its nearest part.
Contacts report how deep two parts sink into each other (0 = flush). An optional spec adds the asset's
contract: overall size, per-part size, required attachments ("the mirror must touch the door"), and
intended overlaps that should not be reported.

    blender --background --factory-startup --python-exit-code 1 --python assembly_check.py -- \
        --model asset.blend [--objects ...] [--spec assembly.json] [--contact-tolerance 0.001] [--root Body] [--out report.json]

Spec (all keys optional):
{
  "units": "m" | "cm" | "mm",
  "contact_tolerance": 0.001,
  "root": "Body",                                   object whose group is the main body
  "overall": {"dims": [x, y, z], "tolerance": 0.01},
  "parts": {"Mirror": {"dims": [x, y, z], "attached_to": ["Door"]}},
  "expect_embedded": [["Bolt*", "Plate"]]           fnmatch pairs whose overlap is intended
}

Portions adapted from calebrisc/blender-modeler (scripts/check_geometry.py, commit c8f2459)
-- Copyright (c) 2026 Cale Briscoe, MIT License:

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
  - the main body was the group holding the LOWEST part, so a small part hanging below the body (a
    bolt, an antenna) became the "body" and the real body was reported floating; it is now the group
    holding the largest part (or the spec's root object);
  - the inverted-normals test summed one signed volume over a whole object, so a mirrored object
    (negative scale) read as inverted and two islands could cancel out; it is now per part, corrected
    for mirroring, and taken about the part's own centre;
  - per-part spec sizes used object.dimensions (the local box), which is wrong for rotated objects;
    sizes now come from evaluated world-space vertices;
  - an `attached_to` naming an object that does not exist was silently skipped; it is now an error;
  - the bt-blender result contract and exit codes.
"""
import fnmatch
import math
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

import tool_common  # noqa: E402

TOOL_NAME = "assembly-check"

# Above this many islands an object counts as one part (arrays, text, scattered bolts).
MAX_ISLANDS_PER_OBJECT = 64

# Vertices sampled per part for distance queries.
MAX_SAMPLES = 3000

# Default contact tolerance as a share of the asset's diagonal, with a floor in metres.
TOLERANCE_FRACTION = 1e-3
MINIMUM_TOLERANCE = 1e-4

# Default size tolerance for spec dimensions: a share of the size, with a floor in metres.
SIZE_TOLERANCE_FRACTION = 0.05
MINIMUM_SIZE_TOLERANCE = 0.002

# Ray directions for the majority-vote inside test (off-axis on purpose) and the hit limit per ray.
RAY_DIRECTIONS = [Vector(direction).normalized() for direction in
                  ((0.0123, 0.0071, 1.0), (-0.0093, 0.0157, -1.0), (0.577, 0.5953, 0.5587))]
MAX_RAY_HITS = 256

# Ray-cast restart step past a hit: a share of the part's size, with a floor in metres.
RAY_STEP_FRACTION = 1e-6
MINIMUM_RAY_STEP = 1e-9

# Scale axes differing by more than this count as non-uniform.
SCALE_UNIFORMITY_TOLERANCE = 1e-4

# Main-body parts (nearest by box) searched for each floating part's closest gap.
GAP_SEARCH_CANDIDATES = 4

UNITS = {"m": 1.0, "cm": 100.0, "mm": 1000.0}


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--model", help="asset (.blend .glb .gltf .fbx .obj)")
    parser.add_argument("--objects", nargs="*", help="objects of the asset (default every visible mesh)")
    parser.add_argument("--spec", help="assembly spec JSON")
    parser.add_argument("--contact-tolerance", type=float, help="contact tolerance in metres (default 0.1 %% of the diagonal)")
    parser.add_argument("--root", help="object whose group is the main body (default: the largest part's)")
    parser.add_argument("--out", help="also write the report to this JSON file")
    return parser


def _evaluated_arrays(obj) -> dict:
    """The evaluated mesh in world space: vertices, edges, triangles and the polygon of each triangle."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        coordinates = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", coordinates)
        edges = np.empty(len(mesh.edges) * 2, dtype=np.int64)
        mesh.edges.foreach_get("vertices", edges)
        mesh.calc_loop_triangles()
        triangles = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("vertices", triangles)
        edge_use = np.zeros(len(mesh.edges), dtype=np.int64)
        loop_edges = np.empty(len(mesh.loops), dtype=np.int64)
        mesh.loops.foreach_get("edge_index", loop_edges)
        np.add.at(edge_use, loop_edges, 1)
        matrix = np.array(evaluated.matrix_world)
    finally:
        evaluated.to_mesh_clear()
    return {"coordinates": coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3], "edges": edges.reshape(-1, 2),
            "triangles": triangles.reshape(-1, 3), "edge_use": edge_use,
            "mirrored": float(np.linalg.det(matrix[:3, :3])) < 0.0}


def _component_labels(vertex_count: int, edges: np.ndarray) -> np.ndarray:
    """Connected-component label per vertex (union-find)."""
    parent = np.arange(vertex_count)

    def find(index):
        root = index
        while parent[root] != root:
            root = parent[root]
        while parent[index] != root:
            parent[index], index = root, parent[index]
        return root

    for first, second in edges:
        first_root, second_root = find(first), find(second)
        if first_root != second_root:
            parent[first_root] = second_root
    roots = np.array([find(index) for index in range(vertex_count)])
    return np.unique(roots, return_inverse=True)[1]


def _signed_volume(points: np.ndarray, triangles: np.ndarray, mirrored: bool) -> float:
    """Signed volume of a closed triangle set about its own centroid (positive = normals outward)."""
    centered = points - points.mean(axis=0)
    first, second, third = centered[triangles[:, 0]], centered[triangles[:, 1]], centered[triangles[:, 2]]
    volume = float(np.einsum("ij,ij->i", first, np.cross(second, third)).sum() / 6.0)
    return -volume if mirrored else volume


def make_parts(obj, arrays: dict, notes: list) -> list:
    """
    Splits one object into parts (its connected islands), each with a BVH tree, samples and health.

    :param obj: The object.
    :param arrays: Its evaluated world arrays.
    :param notes: Informational notes to append to.
    :returns: List of part dicts.
    """
    coordinates, triangles = arrays["coordinates"], arrays["triangles"]
    labels = _component_labels(len(coordinates), arrays["edges"]) if len(coordinates) else np.zeros(0, dtype=np.int64)
    island_count = int(labels.max()) + 1 if len(labels) else 0
    if island_count > MAX_ISLANDS_PER_OBJECT:
        notes.append(f"{obj.name}: {island_count} islands, treated as one part")
        labels = np.zeros(len(coordinates), dtype=np.int64)
    open_edges = arrays["edges"][arrays["edge_use"] != 2]
    open_vertices = set(open_edges.ravel().tolist())
    triangle_labels = labels[triangles[:, 0]] if len(triangles) else np.zeros(0, dtype=np.int64)
    parts = []
    for label in np.unique(triangle_labels):
        own = triangles[triangle_labels == label]
        vertex_indices = np.unique(own)
        remap = np.full(len(coordinates), -1, dtype=np.int64)
        remap[vertex_indices] = np.arange(len(vertex_indices))
        points = coordinates[vertex_indices]
        local = remap[own]
        closed = not any(index in open_vertices for index in vertex_indices.tolist())
        low, high = points.min(axis=0), points.max(axis=0)
        parts.append({"label": obj.name if len(np.unique(triangle_labels)) == 1 else f"{obj.name}[island {label}]",
                      "object": obj.name, "low": low, "high": high,
                      "samples": [Vector(point) for point in points[::max(1, len(points) // MAX_SAMPLES)]],
                      "tree": BVHTree.FromPolygons(points.tolist(), local.tolist(), epsilon=0.0),
                      "epsilon": max(float(np.linalg.norm(high - low)) * RAY_STEP_FRACTION, MINIMUM_RAY_STEP), "closed": closed,
                      "volume": _signed_volume(points, local, arrays["mirrored"]) if closed else None})
    return parts


def _box_gap(first: dict, second: dict) -> float:
    """Distance between two parts' world boxes (0 when they overlap)."""
    gaps = np.maximum(np.maximum(second["low"] - first["high"], first["low"] - second["high"]), 0.0)
    return float(np.linalg.norm(gaps))


def minimum_distance(first: dict, second: dict, tolerance: float) -> tuple:
    """
    Smallest vertex-to-surface distance between two parts, both directions.

    :returns: (distance, intersecting). Stops early once within tolerance.
    """
    if first["tree"].overlap(second["tree"]):
        return 0.0, True
    best = math.inf
    for source, target in ((first, second), (second, first)):
        for point in source["samples"]:
            hit = target["tree"].find_nearest(point)
            if hit[0] is not None and hit[3] < best:
                best = hit[3]
                if best <= tolerance:
                    return best, False
    return best, False


def _inside(part: dict, point: Vector) -> bool:
    """Ray-parity inside test against one part, majority of three rays (face normals are not trusted)."""
    votes = 0
    for direction in RAY_DIRECTIONS:
        hits, origin = 0, point
        for _ in range(MAX_RAY_HITS):
            location = part["tree"].ray_cast(origin, direction)[0]
            if location is None:
                break
            hits += 1
            origin = location + direction * part["epsilon"]
        votes += hits % 2
    return votes >= 2


def penetration_depth(first: dict, second: dict) -> float:
    """Approximately how deep two intersecting parts sink into each other (0 = just touching)."""
    depth = 0.0
    for source, target in ((first, second), (second, first)):
        if not target["closed"]:
            continue
        for point in source["samples"]:
            location, _, _, distance = target["tree"].find_nearest(point)
            if location is not None and distance > depth and _inside(target, point):
                depth = distance
    return depth


class _Groups:
    """Union-find over part indices."""

    def __init__(self, count: int):
        """:param count: Number of parts."""
        self.parent = list(range(count))

    def find(self, index: int) -> int:
        """Root of a part's group."""
        while self.parent[index] != index:
            self.parent[index] = self.parent[self.parent[index]]
            index = self.parent[index]
        return index

    def join(self, first: int, second: int) -> None:
        """Merges two parts' groups."""
        self.parent[self.find(first)] = self.find(second)


def _check_size(label: str, actual: np.ndarray, size_spec: dict, scale: float, errors: list) -> None:
    """Compares a world size against a spec's dims (in spec units) and records any axis out of tolerance."""
    wanted = size_spec.get("dims") or size_spec.get("size")
    if not wanted:
        return
    tolerance = size_spec.get("tolerance")
    off = []
    for axis, value, target in zip("XYZ", actual * scale, wanted):
        if target is None:
            continue
        default_allowed = max(MINIMUM_SIZE_TOLERANCE * scale, abs(target) * SIZE_TOLERANCE_FRACTION)
        allowed = tolerance if tolerance is not None else default_allowed
        if abs(value - target) > allowed:
            off.append(f"{axis} {value:.4f} vs {target:.4f}")
    if off:
        errors.append(f"{label} off spec: {'; '.join(off)}")


def _contacts(parts: list, tolerance: float, expected: list) -> tuple:
    """Links touching parts and lists every contact with its penetration depth."""
    groups = _Groups(len(parts))
    contacts = []

    def is_expected(first_name, second_name):
        return any((fnmatch.fnmatchcase(first_name, first) and fnmatch.fnmatchcase(second_name, second))
                   or (fnmatch.fnmatchcase(first_name, second) and fnmatch.fnmatchcase(second_name, first))
                   for first, second in expected)

    for i in range(len(parts)):
        for j in range(i + 1, len(parts)):
            if _box_gap(parts[i], parts[j]) > tolerance:
                continue
            distance, intersecting = minimum_distance(parts[i], parts[j], tolerance)
            if distance > tolerance:
                continue
            groups.join(i, j)
            depth = penetration_depth(parts[i], parts[j]) if intersecting else 0.0
            contacts.append({"a": parts[i]["label"], "b": parts[j]["label"],
                             "objects": [parts[i]["object"], parts[j]["object"]],
                             "depth_m": round(depth, 5), "expected": is_expected(parts[i]["object"], parts[j]["object"])})
    return groups, contacts


def _floating_groups(parts: list, groups: _Groups, root_index: int) -> list:
    """Every group not joined to the main body, with its closest gap to the main body."""
    root = groups.find(root_index)
    main_parts = [index for index in range(len(parts)) if groups.find(index) == root]
    detached = {}
    for index in range(len(parts)):
        if groups.find(index) != root:
            detached.setdefault(groups.find(index), []).append(index)
    floating = []
    for members in detached.values():
        best, best_part, best_main = math.inf, members[0], main_parts[0]
        for member in members:
            nearest = sorted(main_parts, key=lambda index: _box_gap(parts[member], parts[index]))
            for candidate in nearest[:GAP_SEARCH_CANDIDATES]:
                distance, _ = minimum_distance(parts[member], parts[candidate], 0.0)
                if distance < best:
                    best, best_part, best_main = distance, member, candidate
        center = (parts[best_part]["low"] + parts[best_part]["high"]) / 2.0
        floating.append({"parts": [parts[member]["label"] for member in members], "gap_m": round(best, 5),
                         "closest": parts[best_part]["label"], "to": parts[best_main]["label"],
                         "center": [round(float(value), 4) for value in center]})
    return floating


def run(options) -> dict:
    """
    Builds the part graph and checks it against the spec.

    :param options: Parsed options.
    :returns: The assembly report.
    """
    spec = tool_common.load_json(options.spec) if options.spec else {}
    units = spec.get("units", "m")
    if units not in UNITS:
        raise ValueError(f"unknown units '{units}'; use one of {sorted(UNITS)}")
    scale = UNITS[units]
    tool_common.load_model(options.model)
    objects = tool_common.resolve_objects(options.objects, types=tuple(tool_common.GEOMETRY_TYPES))
    errors, warnings, notes, parts, health = [], [], [], [], {}
    for obj in objects:
        arrays = _evaluated_arrays(obj)
        object_parts = make_parts(obj, arrays, notes)
        if not object_parts:
            errors.append(f"{obj.name}: no faces after modifiers (an empty boolean result?)")
            continue
        parts.extend(object_parts)
        low = np.min([part["low"] for part in object_parts], axis=0)
        high = np.max([part["high"] for part in object_parts], axis=0)
        health[obj.name] = {"parts": len(object_parts), "world_size": [round(float(value), 5) for value in high - low]}
        inverted = [part["label"] for part in object_parts if part["volume"] is not None and part["volume"] < 0]
        if inverted:
            errors.append(f"{obj.name}: closed part(s) with inverted normals {inverted}")
        if obj.modifiers and max(obj.scale) - min(obj.scale) > SCALE_UNIFORMITY_TOLERANCE and min(obj.scale) > 0:
            warnings.append(f"{obj.name}: non-uniform scale {[round(v, 4) for v in obj.scale]} with modifiers; "
                            "bevels and solidify come out uneven - apply the scale")
    if not parts:
        return {"pass": False, "errors": errors or ["no checkable geometry"], "warnings": warnings, "notes": notes}
    low = np.min([part["low"] for part in parts], axis=0)
    high = np.max([part["high"] for part in parts], axis=0)
    diagonal = float(np.linalg.norm(high - low))
    tolerance = options.contact_tolerance or (spec["contact_tolerance"] / scale if "contact_tolerance" in spec
                                else max(MINIMUM_TOLERANCE, diagonal * TOLERANCE_FRACTION))
    groups, contacts = _contacts(parts, tolerance, [tuple(pair) for pair in spec.get("expect_embedded", [])])
    root_name = options.root or spec.get("root")
    if root_name and root_name not in {part["object"] for part in parts}:
        raise tool_common.OptionsError(f"root object '{root_name}' is not part of the checked objects")
    root_candidates = [index for index, part in enumerate(parts) if not root_name or part["object"] == root_name]
    root_index = max(root_candidates, key=lambda index: float(np.linalg.norm(parts[index]["high"] - parts[index]["low"])))
    floating = _floating_groups(parts, groups, root_index)
    for group in floating:
        errors.append(f"FLOATING: {group['parts']} is not connected to the main body; closest gap "
                      f"{group['gap_m']} m between {group['closest']} and {group['to']}")
    if "overall" in spec:
        _check_size("overall size", high - low, spec["overall"], scale, errors)
    checked = set(health)
    for name, part_spec in (spec.get("parts") or {}).items():
        if name not in checked:
            errors.append(f"missing part from spec: '{name}'")
            continue
        _check_size(f"{name} size", np.array(health[name]["world_size"]), part_spec, scale, errors)
        for other in part_spec.get("attached_to", []):
            if other not in checked:
                errors.append(f"{name}: attached_to names '{other}', which is not part of the asset")
            elif not any(set(contact["objects"]) == {name, other} for contact in contacts):
                errors.append(f"NOT ATTACHED: {name} should touch {other}")
    report = {"pass": not errors, "errors": errors, "warnings": warnings, "notes": notes,
              "contact_tolerance_m": tolerance, "overall_size_m": [round(float(value), 5) for value in high - low],
              "parts": len(parts), "main_body": parts[root_index]["label"], "floating": floating,
              "contacts": contacts, "objects": health}
    if options.out:
        report["report_json"] = tool_common.write_json(options.out, report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
