"""
bt-blender procedural generators: seeded, deterministic bpy / bmesh generators for game props and set
dressing, and the bookkeeping that makes a variation set reproducible.

    import procedural_generators as procedural

    rocks = [procedural.rock(f"Rock_{seed:03d}", seed) for seed in (1, 2, 3)]
    manifest = procedural.variation_manifest(rocks, {"generator": "rock"})

What is in it:
- randomness: SeededRandom (only Random.random() is used, the one call Python guarantees reproducible across
  versions; streams are split by label with SHA-256, never with hash(), which changes per process);
- generators: rock (planar cleavage cuts + fractal displacement, voxel remesh, decimated to a budget, grounded),
  building (bay-grid facade with recessed windows, parapet, embedded roof greebles, three material slots,
  world-scale box UVs), space_colonization (Runions et al. 2007 tree skeletons), lsystem_expand +
  lsystem_skeleton (bracketed, optionally stochastic L-systems with a 3D turtle), skin_skeleton (tubes with
  pipe-model radii), closed_track_centerline + road_ribbon (a closed racing line and a banked road strip with
  metre UVs);
- determinism: geometry_fingerprint (SHA-256 of the evaluated mesh), variation_manifest (seed, parameters,
  versions and fingerprint of every variant).

Lengths are metres, Blender Z up, -Y forward; every generator returns a new object with its origin at the
bottom centre (ground contact at Z = 0) unless it says otherwise.
"""
import hashlib
import math
import random as python_random
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector, noise
from mathutils.kdtree import KDTree

import construction_kit as kit
import uv_layout

# Decimal places kept when fingerprinting coordinates (0.1 micrometre): below float noise between runs,
# far above any real change.
FINGERPRINT_DECIMALS = 7

# Bytes of a SHA-256 digest turned into a child seed.
CHILD_SEED_BYTES = 8

# Rock: icosphere subdivisions of the starting blob, voxel resolution (divisions of the smallest dimension),
# and the noise lacunarity and gain.
ROCK_SPHERE_SUBDIVISIONS = 5
ROCK_VOXEL_DIVISIONS = 40
ROCK_NOISE_LACUNARITY = 2.0
ROCK_NOISE_GAIN = 0.5

# Rock shading: edges sharper than this become hard (the cleavage facets); rounder ones stay smooth.
ROCK_SHARP_ANGLE_DEGREES = 50.0

# Building: frame width around each window, how deep a greeble sinks into the roof (so it touches instead
# of floating or z-fighting), and the greeble size range in metres.
WINDOW_FRAME_WIDTH = 0.12
GREEBLE_EMBED_DEPTH = 0.02
GREEBLE_SIZE_RANGE = (0.6, 1.6)
GREEBLE_HEIGHT_RANGE = (0.4, 1.0)

# Rooftop units keep this gap (metres) from each other and from the parapet; a unit that cannot be placed
# after this many tries is left out.
GREEBLE_CLEARANCE = 0.3
GREEBLE_PLACEMENT_ATTEMPTS = 24

# Building material slots, in order (material_index values).
BUILDING_SLOTS = ("Wall", "Glass", "Trim")

# Pipe model exponent for branch radii: r_parent^n = sum(r_child^n); 2 conserves area (da Vinci), 3 matches
# measured trees better at the tips; 2.5 sits between.
PIPE_MODEL_EXPONENT = 2.5

# A side branch starts inside its parent at this share of its own radius (see skin_skeleton).
BRANCH_BASE_SCALE = 0.5

# A growth step whose summed pull is shorter than this is a tie between opposite attraction points; skip it.
GROWTH_TIE_EPSILON = 1e-6

# Road: centripetal Catmull-Rom exponent and the up vector the road's side direction is taken against.
CENTRIPETAL_EXPONENT = 0.5
WORLD_UP = Vector((0.0, 0.0, 1.0))

# Merge distance that welds a closed road's duplicated seam ring (positions only; UVs keep their seam).
SEAM_WELD_DISTANCE = 1e-5


# --- randomness ---------------------------------------------------------------------------------------------

class SeededRandom:
    """
    Deterministic random numbers for generators. Everything derives from `random.Random(seed).random()`,
    the one method Python promises gives the same sequence for the same seed across versions (`randint`,
    `choice`, `shuffle` and `gauss` may change). Independent streams come from `child(label)`, so adding a
    new random call in one part of a generator does not shift every number in the others.
    """

    def __init__(self, seed: int):
        """:param seed: Any integer; record it with the asset."""
        self.seed = int(seed)
        self._generator = python_random.Random(self.seed)

    def child(self, label: str) -> "SeededRandom":
        """
        An independent stream for one part of a generator.

        :param label: Stream name, e.g. "cuts" or "windows".
        :returns: A SeededRandom seeded from SHA-256(seed, label) - stable across processes and versions.
        """
        digest = hashlib.sha256(f"{self.seed}:{label}".encode("utf-8")).digest()
        return SeededRandom(int.from_bytes(digest[:CHILD_SEED_BYTES], "big"))

    def random(self) -> float:
        """A float in [0, 1)."""
        return self._generator.random()

    def uniform(self, low: float, high: float) -> float:
        """A float in [low, high)."""
        return low + (high - low) * self.random()

    def integer(self, low: int, high: int) -> int:
        """An integer in [low, high], both included."""
        return low + min(int(self.random() * (high - low + 1)), high - low)

    def chance(self, probability: float) -> bool:
        """True with the given probability."""
        return self.random() < probability

    def choice(self, items):
        """One item of a non-empty sequence."""
        return items[self.integer(0, len(items) - 1)]

    def unit_vector(self) -> Vector:
        """A direction uniformly distributed over the sphere."""
        height = self.uniform(-1.0, 1.0)
        angle = self.uniform(0.0, 2.0 * math.pi)
        ring = math.sqrt(max(0.0, 1.0 - height * height))
        return Vector((ring * math.cos(angle), ring * math.sin(angle), height))

    def point_in_ellipsoid(self, center, radii) -> Vector:
        """A point uniformly distributed inside an axis-aligned ellipsoid (rejection sampling)."""
        while True:
            sample = Vector((self.uniform(-1, 1), self.uniform(-1, 1), self.uniform(-1, 1)))
            if sample.length_squared <= 1.0:
                return Vector(center) + Vector((sample.x * radii[0], sample.y * radii[1], sample.z * radii[2]))


# --- shared helpers -----------------------------------------------------------------------------------------

def _mesh_object(name: str, edit_mesh: bmesh.types.BMesh) -> bpy.types.Object:
    """Writes a bmesh into a new mesh object linked to the scene (replacing one of that name), freeing the bmesh."""
    old = bpy.data.objects.get(name)
    if old is not None:
        old_mesh = old.data if old.type == "MESH" else None
        bpy.data.objects.remove(old)
        if old_mesh is not None and old_mesh.users == 0:
            bpy.data.meshes.remove(old_mesh)
    mesh = bpy.data.meshes.new(name)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _ground(obj: bpy.types.Object, sink: float = 0.0) -> None:
    """Moves the mesh so its lowest point sits at Z = -sink and its XY bounds are centred on the origin."""
    coordinates = np.empty(len(obj.data.vertices) * 3)
    obj.data.vertices.foreach_get("co", coordinates)
    points = coordinates.reshape(-1, 3)
    center = (points.min(axis=0) + points.max(axis=0)) / 2.0
    offset = Vector((-center[0], -center[1], -points[:, 2].min() - sink))
    obj.data.transform(Matrix.Translation(offset))
    obj.data.update()


def assign_slots(obj: bpy.types.Object, slot_names) -> list:
    """
    Gives the object one material per slot name, reusing materials of the same name (so variants share
    materials and batch together). Slots are filled in place: `materials.clear()` would also reset every
    face's material index to 0.

    :returns: The materials, in slot order.
    """
    materials = []
    for slot_index, slot_name in enumerate(slot_names):
        material = bpy.data.materials.get(slot_name) or bpy.data.materials.new(slot_name)
        if slot_index < len(obj.data.materials):
            obj.data.materials[slot_index] = material
        else:
            obj.data.materials.append(material)
        materials.append(material)
    return materials


# --- rock ---------------------------------------------------------------------------------------------------

def rock(name: str, seed: int, size=(1.0, 0.8, 0.6), cuts: int = 7, cut_depth=(0.08, 0.3),
         noise_scale: float = 1.6, noise_strength: float = 0.08, octaves: int = 4, target_triangles: int = 1200,
         material: str = "Rock", sink: float = 0.0) -> bpy.types.Object:
    """
    A boulder: an ellipsoid cleaved by random planes (the flat fracture faces that read as rock rather than
    blob), roughened with fractal noise along the normals, voxel-remeshed into even, manifold topology,
    decimated to a triangle budget, shaded hard on the fracture edges only, unwrapped, and grounded (origin at
    the bottom centre). Rocks sit in the ground rather than balance on it: bury them when placing (a scatter
    offset), or pass `sink` to bake the burial into the asset.

    :param name: Object name (an existing object of that name is replaced).
    :param seed: Variation seed.
    :param size: Bounding size in metres before cuts (x, y, z).
    :param cuts: Number of cleavage planes.
    :param cut_depth: Range of how deep each plane cuts, as a share of the radius along its normal.
    :param noise_scale: Noise frequency per metre (bigger = smaller lumps).
    :param noise_strength: Displacement amplitude in metres at unit size (scaled by the rock's mean radius).
    :param octaves: Fractal octaves.
    :param target_triangles: Triangle budget after decimation (what the engine draws).
    :param material: Material slot name.
    :param sink: Metres the base goes below Z = 0 (about 5 % of the height reads as embedded).
    :returns: The rock object.
    """
    stream = SeededRandom(seed)
    radii = Vector(size) / 2.0
    edit_mesh = bmesh.new()
    bmesh.ops.create_icosphere(edit_mesh, subdivisions=ROCK_SPHERE_SUBDIVISIONS, radius=1.0)
    for vertex in edit_mesh.verts:
        vertex.co = Vector((vertex.co.x * radii.x, vertex.co.y * radii.y, vertex.co.z * radii.z))
    _cleave(edit_mesh, radii, stream.child("cuts"), cuts, cut_depth)
    _displace(edit_mesh, stream.child("noise"), noise_scale, noise_strength * sum(radii) / 3.0, octaves)
    obj = _mesh_object(name, edit_mesh)
    remesh = obj.modifiers.new("Remesh", "REMESH")
    remesh.mode = "VOXEL"
    remesh.voxel_size = min(size) / ROCK_VOXEL_DIVISIONS
    kit.apply_modifiers(obj)
    decimate = obj.modifiers.new("Decimate", "DECIMATE")
    decimate.decimate_type = "COLLAPSE"
    decimate.ratio = min(1.0, target_triangles / max(_triangle_count(obj), 1))
    kit.apply_modifiers(obj)
    _ground(obj, sink=sink)
    kit.shade_smooth(obj, sharp_angle_degrees=ROCK_SHARP_ANGLE_DEGREES)
    assign_slots(obj, [material])
    kit.smart_unwrap(obj, angle_limit_degrees=ROCK_SHARP_ANGLE_DEGREES, island_margin=0.01)
    obj["bt_seed"] = seed
    obj["bt_generator"] = "rock"
    return obj


def _triangle_count(obj: bpy.types.Object) -> int:
    """Triangles the mesh draws as (an n-gon is n - 2)."""
    return sum(len(polygon.vertices) - 2 for polygon in obj.data.polygons)


def _cleave(edit_mesh, radii: Vector, stream: SeededRandom, cuts: int, cut_depth) -> None:
    """Flattens everything beyond `cuts` random planes onto them (fracture faces). The underside is spared."""
    for _ in range(cuts):
        normal = stream.unit_vector()
        if normal.z < -0.5:                           # the buried underside keeps its shape
            normal.z = -normal.z
        reach = math.sqrt((normal.x * radii.x) ** 2 + (normal.y * radii.y) ** 2 + (normal.z * radii.z) ** 2)
        plane = reach * (1.0 - stream.uniform(*cut_depth))
        for vertex in edit_mesh.verts:
            beyond = vertex.co.dot(normal) - plane
            if beyond > 0.0:
                vertex.co -= normal * beyond


def _displace(edit_mesh, stream: SeededRandom, frequency: float, amplitude: float, octaves: int) -> None:
    """Moves each vertex along its normal by fractal Perlin noise sampled at a seed-dependent offset."""
    offset = Vector((stream.uniform(-500, 500), stream.uniform(-500, 500), stream.uniform(-500, 500)))
    edit_mesh.normal_update()
    moves = []
    for vertex in edit_mesh.verts:
        sample = vertex.co * frequency + offset
        value = noise.fractal(sample, ROCK_NOISE_GAIN, ROCK_NOISE_LACUNARITY, octaves, noise_basis="PERLIN_ORIGINAL")
        moves.append(vertex.normal * (value * amplitude))
    for vertex, move in zip(edit_mesh.verts, moves):
        vertex.co += move


# --- building -----------------------------------------------------------------------------------------------

def building(name: str, seed: int, width_range=(8.0, 14.0), depth_range=(8.0, 14.0), floors_range=(2, 6),
             floor_height: float = 3.2, bay_width: float = 2.6, window_size=(1.4, 1.7), window_depth: float = 0.18,
             window_chance: float = 0.85, parapet_height: float = 0.6, parapet_width: float = 0.3,
             greebles_range=(1, 4), texture_metres: float = 4.0) -> bpy.types.Object:
    """
    A low-rise block: a closed wall shell on a bay grid (corners shared, so it is manifold), windows inset
    and recessed per bay, a parapet roof well, and rooftop units sunk a little into the roof deck. Materials:
    slot 0 Wall, 1 Glass, 2 Trim (frames and parapet cap). UVs are world-scale box projection
    (`texture_metres` per tile), so every variant has the same texel density on a tiling or trim material.

    :param name: Object name (replaced if it exists).
    :param seed: Variation seed.
    :param width_range: Footprint width range in metres (snapped to whole bays).
    :param depth_range: Footprint depth range in metres (snapped to whole bays).
    :param floors_range: Floor count range, both included.
    :param floor_height: Metres per floor.
    :param bay_width: Facade bay width in metres.
    :param window_size: Window (width, height) in metres.
    :param window_depth: How far the glass sits behind the wall.
    :param window_chance: Probability that an upper-floor bay has a window.
    :param parapet_height: Roof well depth in metres.
    :param parapet_width: Parapet wall thickness in metres.
    :param greebles_range: Rooftop unit count range.
    :param texture_metres: Metres per UV tile.
    :returns: The building object.
    """
    stream = SeededRandom(seed)
    shape = stream.child("shape")
    bays_x = max(2, round(shape.uniform(*width_range) / bay_width))
    bays_y = max(2, round(shape.uniform(*depth_range) / bay_width))
    floors = shape.integer(*floors_range)
    edit_mesh = bmesh.new()
    rings = _wall_rings(edit_mesh, bays_x, bays_y, floors, bay_width, floor_height)
    wall_faces = _wall_faces(edit_mesh, rings)
    edit_mesh.normal_update()                      # bmesh insets offset along face normals: compute them first
    _cut_windows(edit_mesh, wall_faces, stream.child("windows"), bay_width, floor_height, window_size,
                 window_depth, window_chance)
    roof = _roof(edit_mesh, rings[-1], parapet_width, parapet_height)
    bottom = edit_mesh.faces.new(list(reversed(rings[0])))
    bottom.material_index = 0
    roof_height = floors * floor_height - parapet_height
    _roof_units(edit_mesh, roof, stream.child("greebles"), greebles_range, roof_height)
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    obj = _mesh_object(name, edit_mesh)
    assign_slots(obj, BUILDING_SLOTS)
    kit.shade_smooth(obj, sharp_angle_degrees=30.0)
    uv_layout.box_project(obj, texture_metres)
    obj["bt_seed"] = seed
    obj["bt_generator"] = "building"
    return obj


def _perimeter(bays_x: int, bays_y: int, bay_width: float) -> list:
    """Counter-clockwise footprint points on the bay grid, centred on the origin, corners shared."""
    half_x, half_y = bays_x * bay_width / 2.0, bays_y * bay_width / 2.0
    points = [(-half_x + i * bay_width, -half_y) for i in range(bays_x)]
    points += [(half_x, -half_y + i * bay_width) for i in range(bays_y)]
    points += [(half_x - i * bay_width, half_y) for i in range(bays_x)]
    points += [(-half_x, half_y - i * bay_width) for i in range(bays_y)]
    return points


def _wall_rings(edit_mesh, bays_x: int, bays_y: int, floors: int, bay_width: float, floor_height: float) -> list:
    """One ring of perimeter vertices per floor line."""
    perimeter = _perimeter(bays_x, bays_y, bay_width)
    return [[edit_mesh.verts.new((x, y, level * floor_height)) for x, y in perimeter] for level in range(floors + 1)]


def _wall_faces(edit_mesh, rings: list) -> list:
    """One quad per bay per floor; returns [(floor, face)]."""
    faces = []
    for floor, (lower, upper) in enumerate(zip(rings, rings[1:])):
        count = len(lower)
        for i in range(count):
            face = edit_mesh.faces.new((lower[i], lower[(i + 1) % count], upper[(i + 1) % count], upper[i]))
            face.material_index = 0
            faces.append((floor, face))
    return faces


def _cut_windows(edit_mesh, wall_faces, stream: SeededRandom, bay_width: float, floor_height: float,
                 window_size, window_depth: float, window_chance: float) -> None:
    """Insets a window into chosen bays (ground floor: every other bay, as shop fronts) and recesses the glass."""
    side_inset = max(WINDOW_FRAME_WIDTH, (bay_width - window_size[0]) / 2.0)
    vertical_inset = max(WINDOW_FRAME_WIDTH, (floor_height - window_size[1]) / 2.0)
    inset = min(side_inset, vertical_inset)
    for floor, face in wall_faces:
        has_window = _alternate_bay(face, bay_width) if floor == 0 else stream.chance(window_chance)
        if not has_window:
            continue
        result = bmesh.ops.inset_individual(edit_mesh, faces=[face], thickness=inset, depth=-window_depth,
                                            use_even_offset=True)
        face.material_index = 1
        for frame in result["faces"]:
            frame.material_index = 2


def _alternate_bay(face, bay_width: float) -> bool:
    """True on every other bay along each facade, read from the bay's position, not from creation order."""
    center = face.calc_center_median()
    bay_index = math.floor((center.x + center.y) / bay_width)
    return bay_index % 2 == 0


def _roof(edit_mesh, top_ring: list, parapet_width: float, parapet_height: float):
    """
    Caps the shell with a parapet: a flat inset ring on top (Trim, the coping), then a straight drop into the
    roof well (Wall, vertical inner faces), whose floor is the roof deck. Returns the deck face.
    """
    cap = edit_mesh.faces.new(top_ring)
    cap.normal_update()
    coping = bmesh.ops.inset_individual(edit_mesh, faces=[cap], thickness=parapet_width, depth=0.0,
                                        use_even_offset=True)
    for face in coping["faces"]:
        face.material_index = 2
    cap.normal_update()
    well = bmesh.ops.inset_individual(edit_mesh, faces=[cap], thickness=0.0, depth=-parapet_height)
    for face in well["faces"]:
        face.material_index = 0
    cap.material_index = 0
    return cap


def _roof_units(edit_mesh, roof_face, stream: SeededRandom, count_range, roof_height: float) -> None:
    """
    Adds rooftop boxes (vents, AC units) sunk GREEBLE_EMBED_DEPTH into the deck, inside the deck and apart
    from each other (overlapping boxes would leave coplanar faces that z-fight). Candidates that collide are
    redrawn up to GREEBLE_PLACEMENT_ATTEMPTS times each, then skipped. The buried bottom face is deleted: it
    can never be seen, and it would sit back-to-back with the deck.
    """
    xs = [vertex.co.x for vertex in roof_face.verts]
    ys = [vertex.co.y for vertex in roof_face.verts]
    placed = []
    for _ in range(stream.integer(*count_range)):
        for _attempt in range(GREEBLE_PLACEMENT_ATTEMPTS):
            size_x, size_y = stream.uniform(*GREEBLE_SIZE_RANGE), stream.uniform(*GREEBLE_SIZE_RANGE)
            height = stream.uniform(*GREEBLE_HEIGHT_RANGE)
            x = stream.uniform(min(xs) + size_x / 2 + GREEBLE_CLEARANCE, max(xs) - size_x / 2 - GREEBLE_CLEARANCE)
            y = stream.uniform(min(ys) + size_y / 2 + GREEBLE_CLEARANCE, max(ys) - size_y / 2 - GREEBLE_CLEARANCE)
            footprint = (x - size_x / 2, y - size_y / 2, x + size_x / 2, y + size_y / 2)
            if not any(_rectangles_near(footprint, other, GREEBLE_CLEARANCE) for other in placed):
                break
        else:
            continue
        placed.append(footprint)
        matrix = Matrix.Translation((x, y, roof_height + height / 2.0 - GREEBLE_EMBED_DEPTH)) @ \
            Matrix.Diagonal((size_x, size_y, height, 1.0))
        result = bmesh.ops.create_cube(edit_mesh, size=1.0, matrix=matrix)
        unit_faces = {face for vertex in result["verts"] for face in vertex.link_faces}
        hidden_bottom = min(unit_faces, key=lambda face: face.calc_center_median().z)
        bmesh.ops.delete(edit_mesh, geom=[hidden_bottom], context="FACES_ONLY")
        for face in unit_faces - {hidden_bottom}:
            face.material_index = 2


def _rectangles_near(first, second, clearance: float) -> bool:
    """True when two (min x, min y, max x, max y) rectangles overlap or come closer than `clearance`."""
    return not (first[2] + clearance <= second[0] or second[2] + clearance <= first[0] or
                first[3] + clearance <= second[1] or second[3] + clearance <= first[1])


# --- branching structures -------------------------------------------------------------------------------------

def space_colonization(seed: int, crown_center=(0.0, 0.0, 4.5), crown_radii=(2.2, 2.2, 1.8),
                       attraction_points: int = 600, segment_length: float = 0.25, influence_radius=None,
                       kill_distance=None, max_iterations: int = 400, tip_radius: float = 0.012) -> dict:
    """
    A tree skeleton grown by space colonisation (Runions, Lane and Prusinkiewicz, 2007): attraction points
    fill the crown; each pulls the nearest skeleton node within the influence radius; every pulled node grows
    one segment along the normalised sum of its pulls; points closer than the kill distance to a node are
    used up. Branches therefore compete for space instead of following a recursive rule. The trunk grows
    straight up from the origin until the crown starts pulling it.

    :param seed: Variation seed (places the attraction points).
    :param crown_center: Crown ellipsoid centre in metres.
    :param crown_radii: Crown ellipsoid radii in metres.
    :param attraction_points: How many points fill the crown (more = denser, finer branching).
    :param segment_length: D, the node spacing in metres.
    :param influence_radius: d_i (default 8 D: smooth, open branching; small values give gnarled, wandering tips).
    :param kill_distance: d_k (default 2 D, as in the paper's figures).
    :param max_iterations: Growth step limit.
    :param tip_radius: Branch tip radius in metres; parents follow the pipe model.
    :returns: {"positions": [Vector], "parents": [int, -1 for the root], "radii": [float]}.
    """
    stream = SeededRandom(seed).child("attractors")
    influence = influence_radius or 8.0 * segment_length
    kill = kill_distance or 2.0 * segment_length
    attractors = [stream.point_in_ellipsoid(crown_center, crown_radii) for _ in range(attraction_points)]
    positions, parents = [Vector((0.0, 0.0, 0.0))], [-1]
    _grow_trunk(positions, parents, attractors, influence, segment_length, crown_center)
    for _ in range(max_iterations):
        if not attractors:
            break
        grown = _colonize_step(positions, parents, attractors, influence, segment_length)
        attractors = _remove_reached(attractors, positions, kill)
        if not grown:
            break
    return {"positions": positions, "parents": parents,
            "radii": _pipe_radii(parents, tip_radius, PIPE_MODEL_EXPONENT)}


def _grow_trunk(positions, parents, attractors, influence: float, segment_length: float, crown_center) -> None:
    """Grows the root straight up until some attraction point is within reach."""
    limit = Vector(crown_center).z
    while positions[-1].z < limit and all((point - positions[-1]).length > influence for point in attractors):
        positions.append(positions[-1] + Vector((0.0, 0.0, segment_length)))
        parents.append(len(positions) - 2)


def _node_tree(positions) -> KDTree:
    """A balanced KD-tree over the skeleton nodes."""
    tree = KDTree(len(positions))
    for index, position in enumerate(positions):
        tree.insert(position, index)
    tree.balance()
    return tree


def _colonize_step(positions, parents, attractors, influence: float, segment_length: float) -> int:
    """One iteration: every attraction point pulls its nearest node within reach; returns the nodes added."""
    tree = _node_tree(positions)
    pulls = {}
    for point in attractors:
        _, nearest, distance = tree.find(point)
        if distance <= influence:
            pull = (point - positions[nearest]).normalized()
            pulls[nearest] = pulls[nearest] + pull if nearest in pulls else pull
    added = 0
    for node in sorted(pulls):
        direction = pulls[node]
        if direction.length < GROWTH_TIE_EPSILON:
            continue
        candidate = positions[node] + direction.normalized() * segment_length
        if tree.find(candidate)[2] < segment_length * 0.5:     # would land on an existing node: a stall
            continue
        positions.append(candidate)
        parents.append(node)
        added += 1
    return added


def _remove_reached(attractors, positions, kill: float) -> list:
    """Drops every attraction point within the kill distance of a node."""
    tree = _node_tree(positions)
    return [point for point in attractors if tree.find(point)[2] > kill]


def _pipe_radii(parents, tip_radius: float, exponent: float) -> list:
    """Branch radii by the pipe model, from the tips down: r^n of a node = sum of r^n of its children."""
    children = [[] for _ in parents]
    for index, parent in enumerate(parents):
        if parent >= 0:
            children[parent].append(index)
    radii = [0.0] * len(parents)
    for index in reversed(range(len(parents))):        # children always come after their parent
        if not children[index]:
            radii[index] = tip_radius
        else:
            radii[index] = sum(radii[child] ** exponent for child in children[index]) ** (1.0 / exponent)
    return radii


def lsystem_expand(axiom: str, rules: dict, iterations: int, seed: int = 0) -> str:
    """
    Rewrites an L-system string in parallel `iterations` times.

    :param axiom: Start string, e.g. "X".
    :param rules: {symbol: replacement} for a deterministic system, or {symbol: [(weight, replacement), ...]}
        for a stochastic one (a weighted choice per symbol occurrence, from the seed).
    :param iterations: Rewrite count.
    :param seed: Seed for stochastic rules.
    :returns: The expanded string.
    """
    stream = SeededRandom(seed).child("lsystem")
    current = axiom
    for _ in range(iterations):
        pieces = []
        for symbol in current:
            rule = rules.get(symbol, symbol)
            pieces.append(rule if isinstance(rule, str) else _weighted_choice(rule, stream))
        current = "".join(pieces)
    return current


def _weighted_choice(options, stream: SeededRandom) -> str:
    """Picks one replacement from [(weight, replacement)]."""
    total = sum(weight for weight, _ in options)
    target = stream.uniform(0.0, total)
    for weight, replacement in options:
        target -= weight
        if target < 0.0:
            return replacement
    return options[-1][1]


def lsystem_skeleton(commands: str, step: float = 0.4, angle_degrees: float = 25.0, step_decay: float = 0.9,
                     tip_radius: float = 0.01) -> dict:
    """
    Interprets a bracketed L-system string with a 3D turtle (Prusinkiewicz and Lindenmayer, The Algorithmic
    Beauty of Plants): F moves forward drawing a segment, f moves without drawing, + and - turn about the up
    axis, & and ^ pitch, \\ and / roll, | turns around, [ pushes the state (and shortens later steps by
    step_decay), ] pops it. Any other symbol is ignored. The turtle starts at the origin heading +Z.

    :returns: {"positions", "parents", "radii"} like space_colonization (pipe-model radii).
    """
    angle = math.radians(angle_degrees)
    position, orientation, length = Vector(), Matrix.Identity(3), step
    positions, parents = [Vector()], [-1]
    current, stack = 0, []
    # The turtle heads along its local Z: + and - yaw about local Y, & and ^ pitch about local X, \ and / roll
    # about the heading itself, | turns back about local Y.
    turns = {"+": ("Y", angle), "-": ("Y", -angle), "&": ("X", angle), "^": ("X", -angle),
             "\\": ("Z", angle), "/": ("Z", -angle), "|": ("Y", math.pi)}
    for symbol in commands:
        if symbol in ("F", "f"):
            position = position + orientation @ Vector((0.0, 0.0, length))
            if symbol == "F":
                positions.append(position.copy())
                parents.append(current)
                current = len(positions) - 1
        elif symbol in turns:
            axis, turn = turns[symbol]
            orientation = orientation @ Matrix.Rotation(turn, 3, axis)
        elif symbol == "[":
            stack.append((position.copy(), orientation.copy(), length, current))
            length *= step_decay
        elif symbol == "]" and stack:
            position, orientation, length, current = stack.pop()
    return {"positions": positions, "parents": parents, "radii": _pipe_radii(parents, tip_radius, PIPE_MODEL_EXPONENT)}


def skin_skeleton(name: str, skeleton: dict, sides: int = 6, material: str = "Bark") -> bpy.types.Object:
    """
    Turns a skeleton into one mesh: each limb becomes a tapered tube (construction_kit.curve_tube). A limb
    runs on through every fork along its thickest child, so a trunk or main branch is one unbroken tube;
    side branches start on the parent's axis at the fork, narrowed to BRANCH_BASE_SCALE of their own radius,
    so they leave the parent through its wall at an angle instead of running along it (tube walls lying on
    top of each other z-fight). Fine for real-time trees and LODs; voxel-remesh
    the result when one watertight shell is needed (a bake source).

    :param name: Object name.
    :param skeleton: {"positions", "parents", "radii"} from space_colonization or lsystem_skeleton.
    :param sides: Tube sides (6 near, 4 or 3 for far LODs).
    :param material: Material slot name.
    :returns: The joined mesh object.
    """
    positions, parents, radii = skeleton["positions"], skeleton["parents"], skeleton["radii"]
    combined = bmesh.new()
    for limb in _limbs(parents, radii):
        limb_radii = [radii[node] for node in limb]
        if parents[limb[0]] >= 0:
            limb_radii[0] = limb_radii[1] * BRANCH_BASE_SCALE
        tube = kit.curve_tube(f"_{name}_limb", [tuple(positions[node]) for node in limb], limb_radii,
                              resolution=sides, path_subdivisions=1)
        mesh = tube.data
        if parents[limb[0]] >= 0:
            _remove_cap_at(mesh, positions[limb[0]])
        combined.from_mesh(mesh)
        bpy.data.objects.remove(tube)
        bpy.data.meshes.remove(mesh)
    obj = _mesh_object(name, combined)
    assign_slots(obj, [material])
    kit.shade_smooth(obj)
    kit.smart_unwrap(obj, island_margin=0.005)
    return obj


def _remove_cap_at(mesh: bpy.types.Mesh, point: Vector) -> None:
    """
    Deletes a tube's end cap whose fan centre is at `point`: a side branch's base cap is buried in its parent,
    never seen, and its centre vertex would coincide with a sibling's at the same fork.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(mesh)
    centre = [vertex for vertex in edit_mesh.verts if (vertex.co - point).length < SEAM_WELD_DISTANCE]
    bmesh.ops.delete(edit_mesh, geom=centre, context="VERTS")
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()


def _limbs(parents, radii) -> list:
    """
    Node chains for skinning: each starts at the root or at the fork it branches from and follows the
    thickest child through every fork until a tip. Chains of a single segment are kept (twigs).
    """
    children = [[] for _ in parents]
    for index, parent in enumerate(parents):
        if parent >= 0:
            children[parent].append(index)
    limbs = []
    starts = [0]
    while starts:
        node = starts.pop()
        limb = [node] if parents[node] < 0 else [parents[node], node]
        while children[node]:
            thickest = max(children[node], key=lambda child: (radii[child], -child))
            starts.extend(child for child in children[node] if child != thickest)
            node = thickest
            limb.append(node)
        if len(limb) >= 2:
            limbs.append(limb)
    return limbs


# --- roads and tracks ---------------------------------------------------------------------------------------

def closed_track_centerline(seed: int, radius: float = 60.0, control_points: int = 10,
                            irregularity: float = 0.35, samples_per_span: int = 12, elevation: float = 0.0) -> list:
    """
    A closed racing line: control points on a circle, pushed in and out by the seed, joined by a closed
    centripetal Catmull-Rom spline (no cusps or self-loops on uneven spacing).

    :param seed: Layout seed.
    :param radius: Mean radius in metres.
    :param control_points: Control points around the loop (more = twistier).
    :param irregularity: Radial variation as a share of the radius (0 = a circle; keep below 0.5).
    :param samples_per_span: Samples between two control points.
    :param elevation: Height variation in metres (hills).
    :returns: [(x, y, z)] sampled points, the loop not repeated at the end.
    """
    stream = SeededRandom(seed).child("track")
    controls = []
    for index in range(control_points):
        angle = 2.0 * math.pi * index / control_points
        reach = radius * (1.0 + stream.uniform(-irregularity, irregularity))
        controls.append(np.array((reach * math.cos(angle), reach * math.sin(angle), stream.uniform(0.0, elevation))))
    return [tuple(point) for point in _closed_catmull_rom(controls, samples_per_span)]


def _closed_catmull_rom(controls: list, samples_per_span: int) -> list:
    """Samples a closed centripetal Catmull-Rom spline through every control point."""
    count = len(controls)
    samples = []
    for index in range(count):
        points = [controls[(index + offset) % count] for offset in (-1, 0, 1, 2)]
        knots = [0.0]
        for first, second in zip(points, points[1:]):
            knots.append(knots[-1] + max(float(np.linalg.norm(second - first)) ** CENTRIPETAL_EXPONENT, 1e-9))
        for step in range(samples_per_span):
            parameter = knots[1] + (knots[2] - knots[1]) * step / samples_per_span
            samples.append(_barry_goldman(points, knots, parameter))
    return samples


def _barry_goldman(points, knots, parameter: float) -> np.ndarray:
    """Evaluates one Catmull-Rom span by the Barry-Goldman pyramid of linear blends."""
    def blend(first, second, start, end):
        return ((end - parameter) * first + (parameter - start) * second) / (end - start)
    level_one = [blend(points[i], points[i + 1], knots[i], knots[i + 1]) for i in range(3)]
    level_two = [blend(level_one[i], level_one[i + 1], knots[i], knots[i + 2]) for i in range(2)]
    return blend(level_two[0], level_two[1], knots[1], knots[2])


def road_ribbon(name: str, centerline: list, width: float, closed: bool = True, lanes: int = 4,
                bank_degrees=0.0, texture_metres: float = None, material: str = "Road") -> bpy.types.Object:
    """
    A road surface strip along a centre line: rings across the road at every centre-line point, sideways
    taken against world up (the road stays level unless banked), UVs in metres (U across 0..1 over the
    width, V along = distance / texture_metres). A closed road duplicates its first ring at the end, so V runs
    on to the full length, then welds the two rings: the positions join, the UV seam stays.

    :param name: Object name.
    :param centerline: [(x, y, z)] points (closed loops: do not repeat the first point).
    :param width: Road width in metres.
    :param closed: Whether the road is a loop.
    :param lanes: Quads across the road (vertex columns - 1).
    :param bank_degrees: Bank angle, one value or one per point (positive tilts the left edge up).
    :param texture_metres: Metres of road per V tile (default the width, so the texture is not stretched).
    :param material: Material slot name.
    :returns: The road object.
    """
    points = [Vector(point) for point in centerline]
    banks = [bank_degrees] * len(points) if np.isscalar(bank_degrees) else list(bank_degrees)
    tile = texture_metres or width
    if closed:
        points.append(points[0].copy())
        banks.append(banks[0])
    edit_mesh = bmesh.new()
    uv_layer = edit_mesh.loops.layers.uv.new("UVMap")
    rings, distances = [], [0.0]
    for index, point in enumerate(points):
        if index:
            distances.append(distances[-1] + (point - points[index - 1]).length)
        side = _road_side(points, index, closed, banks[index])
        rings.append([edit_mesh.verts.new(point + side * (width * (column / lanes - 0.5)))
                      for column in range(lanes + 1)])
    for index in range(len(rings) - 1):
        for column in range(lanes):
            face = edit_mesh.faces.new((rings[index][column], rings[index][column + 1],
                                        rings[index + 1][column + 1], rings[index + 1][column]))
            corner_uvs = ((column / lanes, distances[index] / tile), ((column + 1) / lanes, distances[index] / tile),
                          ((column + 1) / lanes, distances[index + 1] / tile), (column / lanes, distances[index + 1] / tile))
            for loop, uv in zip(face.loops, corner_uvs):
                loop[uv_layer].uv = uv
            face.smooth = True
    if closed:
        bmesh.ops.remove_doubles(edit_mesh, verts=rings[0] + rings[-1], dist=SEAM_WELD_DISTANCE)
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    if edit_mesh.faces and edit_mesh.faces[0].normal.z < 0.0:
        bmesh.ops.reverse_faces(edit_mesh, faces=edit_mesh.faces[:])
    obj = _mesh_object(name, edit_mesh)
    assign_slots(obj, [material])
    obj["bt_road_length_m"] = distances[-1]
    return obj


def _road_side(points, index: int, closed: bool, bank_degrees: float) -> Vector:
    """Unit vector across the road (to the right of travel) at a centre-line point, banked about the tangent."""
    last = len(points) - 1
    if closed and index in (0, last):
        tangent = points[1] - points[last - 1]
    else:
        tangent = points[min(index + 1, last)] - points[max(index - 1, 0)]
    tangent.normalize()
    side = tangent.cross(WORLD_UP).normalized()
    return Matrix.Rotation(math.radians(bank_degrees), 3, tangent) @ side


# --- determinism ----------------------------------------------------------------------------------------------

def geometry_fingerprint(obj: bpy.types.Object) -> str:
    """
    SHA-256 of the evaluated mesh: vertex positions (rounded to FINGERPRINT_DECIMALS), face vertex indices
    and material indices. Two builds with the same seed must give the same string.
    """
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        coordinates = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", coordinates)
        corner_vertices = np.empty(len(mesh.loops), dtype=np.int64)
        mesh.loops.foreach_get("vertex_index", corner_vertices)
        materials = np.empty(len(mesh.polygons), dtype=np.int64)
        mesh.polygons.foreach_get("material_index", materials)
        digest = hashlib.sha256()
        digest.update(np.round(coordinates, FINGERPRINT_DECIMALS).tobytes())
        digest.update(corner_vertices.tobytes())
        digest.update(materials.tobytes())
        return digest.hexdigest()
    finally:
        evaluated.to_mesh_clear()


def variation_manifest(objects: list, parameters: dict) -> dict:
    """
    The record that makes a variation set reproducible: for each variant its seed, size, face count and
    fingerprint, plus the generator parameters and the Blender and Python versions it was built with.

    :param objects: Variants carrying a `bt_seed` custom property.
    :param parameters: The generator name and the arguments shared by the set.
    :returns: A JSON-ready dict; write it beside the exported files.
    """
    variants = []
    for obj in objects:
        points = kit.world_vertices(obj)
        variants.append({"name": obj.name, "seed": int(obj.get("bt_seed", -1)),
                         "size_m": [round(float(value), 4) for value in np.ptp(points, axis=0)],
                         "faces": len(obj.data.polygons), "fingerprint": geometry_fingerprint(obj)})
    return {"parameters": parameters, "blender": bpy.app.version_string,
            "python": sys.version.split()[0], "variants": variants}
