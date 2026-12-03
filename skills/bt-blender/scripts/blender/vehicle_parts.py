"""
bt-blender vehicle parts: wheels, the pivot hierarchy game engines animate, body stations from traced
outlines, the stance numbers and LOD copies, headless.

    import construction_kit as kit
    import vehicle_parts as vehicle

    stations = vehicle.stations_from_outlines(positions, plan, top, bottom, shoulder, lower)
    body = kit.loft("Body", stations)
    wheel = vehicle.wheel("Wheel_FL", radius=0.30, width=0.22, rim_radius=0.19, steps=48, tread_blocks=24)
    vehicle.mount_wheel(wheel, body, hub=(0.78, -1.30, 0.30), steer=True)
    print(vehicle.stance_report([body], vehicle.wheels_of(body)))

Conventions (glTF / BabylonJS and Unity agree once exported): the vehicle faces -Y in Blender (+Z after
export), Z up, ground at z = 0. Every wheel is its own object with its origin at the hub centre and spins
about its local X (the axle). A steered wheel hangs under a steering node (an empty at the hub) that turns
about its local Z (up), so steering and spin never fight in one rotation. Names end in the corner:
FL, FR, RL, RR.
"""
import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

import construction_kit as kit

# Wheel corners: name suffix, side sign (+1 = +X = the vehicle's left when it faces -Y), axle (front / rear).
CORNERS = {"FL": (1.0, "front"), "FR": (-1.0, "front"), "RL": (1.0, "rear"), "RR": (-1.0, "rear")}

# A hub is "centred" when the origin is within this distance of the wheel's geometric centre, metres.
HUB_TOLERANCE = 0.001

# A wheel is round when its height and length (across the axle) agree within this share.
ROUND_TOLERANCE = 0.01

# Rim proportions of the lathed wheel: hub radius and rim-face radius as shares of the rim radius.
HUB_RADIUS_SHARE = 0.35
RIM_FACE_SHARE = 0.85

# Tread lug height above the tread, as a share of the tyre radius.
TREAD_LUG_HEIGHT_SHARE = 0.03

# A crown (tread) face's normal is radial: its axial (X) component stays under this.
CROWN_AXIAL_LIMIT = 0.05

# Crown faces lie within this share of the radius from the tyre's outer radius.
CROWN_RADIUS_SHARE = 0.02

# Faces whose centre lies inside this share of the rim radius get the Rim material.
RIM_BOUNDARY_SHARE = 0.999

# Display size of the steering empties in the viewport, metres.
STEER_DISPLAY_SIZE = 0.1


# --- wheels ----------------------------------------------------------------------------------------------------

def wheel_profile(radius: float, width: float, rim_radius: float, shoulder_radius: float, dish_depth: float,
                  shoulder_segments: int = 4) -> list:
    """
    The (radius, axial position) lathe profile of a whole wheel as one closed solid: from the hub on one
    side, across the dished rim face, up the sidewall, round the tyre shoulder, along the tread, and back
    down the other side to the hub. Spin it about X with construction_kit.profile_spin.

    :param radius: Tyre outer radius, metres.
    :param width: Tyre width (tread width plus shoulders), metres.
    :param rim_radius: Radius where the rim meets the tyre sidewall, metres.
    :param shoulder_radius: Roll of the tyre shoulder, metres (big and soft for karts and cartoon cars,
        small for road tyres).
    :param dish_depth: How far the rim face sits inside the tyre side, metres.
    :param shoulder_segments: Arc segments per shoulder.
    :returns: [(radius, x)] from the x = -width / 2 side to the +width / 2 side, both ends on the axis.
    :raises ValueError: when the proportions do not fit.
    """
    half = width / 2.0
    if not 0 < rim_radius < radius - shoulder_radius or shoulder_radius <= 0 or not 0 <= dish_depth < half:
        raise ValueError("wheel_profile needs 0 < rim_radius < radius - shoulder_radius and 0 <= dish_depth < width / 2")
    near_side = [(0.0, -half + dish_depth), (rim_radius * HUB_RADIUS_SHARE, -half + dish_depth),
                 (rim_radius * RIM_FACE_SHARE, -half + dish_depth), (rim_radius, -half)]
    far_side = [(profile_radius, -x) for profile_radius, x in reversed(near_side)]
    return near_side + _shoulder_points(radius, half, shoulder_radius, shoulder_segments) + far_side


def _shoulder_points(radius: float, half: float, shoulder_radius: float, segments: int) -> list:
    """Both tyre shoulders with the tread between them, as (radius, x) from the -X side to the +X side."""
    near = [(radius - shoulder_radius + shoulder_radius * math.sin(math.radians(90.0 * step / segments)),
             -half + shoulder_radius - shoulder_radius * math.cos(math.radians(90.0 * step / segments)))
            for step in range(segments + 1)]
    far = [(profile_radius, -x) for profile_radius, x in reversed(near)]
    return near + far


# Copies of a part round an axis; shared with construction_kit (one copy). It reads a fresh matrix_world.
radial_array = kit.radial_array


def _crown_faces(edit_mesh: bmesh.types.BMesh, radius: float) -> list:
    """The tread row of a lathed wheel (radial normals on the outer radius), ordered round the axle."""
    crown = [face for face in edit_mesh.faces
             if abs(face.normal.x) < CROWN_AXIAL_LIMIT
             and math.hypot(face.calc_center_median().y, face.calc_center_median().z) > radius * (1.0 - CROWN_RADIUS_SHARE)]
    return sorted(crown, key=lambda face: math.atan2(face.calc_center_median().z, face.calc_center_median().y))


def tread_lugs(obj: bpy.types.Object, radius: float, lugs: int, height: float) -> int:
    """
    Raises tread lugs out of the tyre's own crown faces (every n-th face round the axle, extruded along its
    normal), so the tread stays one closed, connected solid: no floating blocks, no hidden faces under them.
    The lathe's `steps` must be a multiple of `lugs`, at least two faces per lug (a lug and a groove).

    :param obj: A lathed wheel (axle along local X) built with wheel_profile.
    :param radius: The tyre radius the profile was built with.
    :param lugs: Lugs round the tyre.
    :param height: Lug height, metres.
    :returns: Lugs made.
    :raises ValueError: when the crown row does not divide into `lugs` lugs with grooves between them.
    """
    edit_mesh = bmesh.new()
    edit_mesh.from_mesh(obj.data)
    crown = _crown_faces(edit_mesh, radius)
    if not crown or len(crown) % lugs or len(crown) // lugs < 2:
        edit_mesh.free()
        raise ValueError(f"{len(crown)} crown faces cannot carry {lugs} lugs: use steps = 2, 3 .. x lugs")
    chosen = crown[::len(crown) // lugs]
    extruded = bmesh.ops.extrude_discrete_faces(edit_mesh, faces=chosen)["faces"]
    for face in extruded:
        bmesh.ops.translate(edit_mesh, verts=list(face.verts), vec=face.normal * height)
    bmesh.ops.recalc_face_normals(edit_mesh, faces=edit_mesh.faces[:])
    edit_mesh.to_mesh(obj.data)
    edit_mesh.free()
    obj.data.update()
    return len(chosen)


def wheel(name: str, radius: float, width: float, rim_radius: float, shoulder_radius=None, dish_depth=None,
          steps: int = 32, tread_blocks: int = 0) -> bpy.types.Object:
    """
    A complete game wheel at the origin, axle along X, origin at the hub centre: one lathed closed solid
    (rim face, sidewalls, rounded shoulders, tread), with optional tread lugs raised out of its crown
    (tread_lugs), so it stays one connected solid. Rim faces get material slot 1 ("Rim"), the tyre slot 0
    ("Tyre").

    Pick `steps` from the wheel's size on screen: the silhouette error of a polygon of n sides on radius r
    is r (1 - cos(180 / n)); keep it under a pixel at the closest view (24-32 for most game wheels, 48+ for
    a hero close-up, 12-16 for a background LOD).

    :param name: Object name (end it in the corner: Wheel_FL).
    :param radius: Tyre radius, metres.
    :param width: Tyre width, metres.
    :param rim_radius: Visible rim radius, metres.
    :param shoulder_radius: Tyre shoulder roll, metres (default 25 % of the width).
    :param dish_depth: Rim face inset, metres (default 15 % of the width).
    :param steps: Sides around the axle (a multiple of tread_blocks, at least twice it, when there is tread).
    :param tread_blocks: Number of tread lugs (0 for a slick or a normal-mapped tread).
    :returns: The wheel object.
    """
    shoulder = shoulder_radius if shoulder_radius is not None else 0.25 * width
    dish = dish_depth if dish_depth is not None else 0.15 * width
    obj = kit.profile_spin(name, wheel_profile(radius, width, rim_radius, shoulder, dish), steps=steps, axis="X")
    if tread_blocks:
        tread_lugs(obj, radius, tread_blocks, radius * TREAD_LUG_HEIGHT_SHARE)
    _assign_wheel_materials(obj, rim_radius)
    return obj


def _assign_wheel_materials(obj: bpy.types.Object, rim_radius: float) -> None:
    """Slot 0 Tyre, slot 1 Rim: faces whose centre lies inside the rim radius belong to the rim."""
    for slot_name in ("Tyre", "Rim"):
        obj.data.materials.append(bpy.data.materials.get(slot_name) or bpy.data.materials.new(slot_name))
    for polygon in obj.data.polygons:
        inside_rim = math.hypot(polygon.center.y, polygon.center.z) < rim_radius * RIM_BOUNDARY_SHARE
        polygon.material_index = 1 if inside_rim else 0


def rolling_radius(wheel_object: bpy.types.Object) -> float:
    """
    The wheel's real outer radius about its axle (local X), tread blocks included: the hub height that puts
    the tyre on the ground at z = 0.

    :param wheel_object: A wheel built about its local X axis.
    :returns: Metres.
    """
    coordinates = np.empty(len(wheel_object.data.vertices) * 3)
    wheel_object.data.vertices.foreach_get("co", coordinates)
    local = coordinates.reshape(-1, 3)
    return float(np.max(np.hypot(local[:, 1], local[:, 2])))


# --- pivots and hierarchy ----------------------------------------------------------------------------------

def set_origin(obj: bpy.types.Object, world_point) -> None:
    """
    Moves an object's origin to a world point without moving its geometry (a hinge line, a hub, a
    steering axis). Rotation and scale must already be applied. The view layer is updated first:
    matrix_world is stale after a script sets .location, and an origin computed from it moved the
    geometry by the whole location (3 m in the test) on Blender 5.3.0.

    :param obj: Mesh object.
    :param world_point: The new origin, world space.
    """
    bpy.context.view_layer.update()
    local = obj.matrix_world.inverted() @ Vector(world_point)
    obj.data.transform(Matrix.Translation(-local))
    obj.matrix_world = obj.matrix_world @ Matrix.Translation(local)


def _parent_keep_local(child: bpy.types.Object, parent: bpy.types.Object, local_location) -> None:
    """Parents child under parent with an identity parent inverse and the given local location."""
    child.parent = parent
    child.matrix_parent_inverse = Matrix.Identity(4)
    child.location = local_location


def mount_wheel(wheel_object: bpy.types.Object, body: bpy.types.Object, hub, steer: bool = False) -> bpy.types.Object:
    """
    Places a wheel (built at the origin) at its hub under the body. A steered wheel goes under a
    `Steer_<corner>` empty at the hub that turns about Z; the wheel itself only ever spins about X. Every
    node keeps an identity parent inverse, so the transforms exported are the ones an engine animates.

    :param wheel_object: Wheel built at the origin (wheel()), named Wheel_<corner>.
    :param body: The body object (root of the vehicle, origin on the ground under its centre).
    :param hub: Hub centre, world space (the body is assumed unrotated at the origin).
    :param steer: Add the steering node.
    :returns: The node the wheel hangs from (the steering empty, or the body).
    """
    corner = wheel_object.name.rsplit("_", 1)[-1]
    if not steer:
        _parent_keep_local(wheel_object, body, Vector(hub) - body.location)
        return body
    knuckle = bpy.data.objects.new(f"Steer_{corner}", None)
    knuckle.empty_display_type, knuckle.empty_display_size = "ARROWS", STEER_DISPLAY_SIZE
    bpy.context.scene.collection.objects.link(knuckle)
    _parent_keep_local(knuckle, body, Vector(hub) - body.location)
    _parent_keep_local(wheel_object, knuckle, (0.0, 0.0, 0.0))
    return knuckle


def wheels_of(body: bpy.types.Object) -> list:
    """Every wheel object (name starting Wheel_) under the body, at any depth."""
    return sorted((child for child in body.children_recursive if child.name.startswith("Wheel_")), key=lambda obj: obj.name)


def pivot_report(wheels: list) -> dict:
    """
    Proves the pivots an engine will animate: each wheel's origin at its geometric hub centre, the wheel
    round about its local X, its X axis horizontal and across the vehicle, and steered wheels under a
    steering node whose origin is the same hub.

    :param wheels: Wheel objects.
    :returns: {"pass", "wheels": {name: {"hub_offset_m", "round", "axle_world", "steered", "errors"}}}.
    """
    report = {}
    for obj in wheels:
        local = kit.world_vertices(obj) @ np.array(obj.matrix_world.inverted())[:3, :3].T + np.array(obj.matrix_world.inverted())[:3, 3]
        low, high = local.min(axis=0), local.max(axis=0)
        centre = (low + high) / 2.0
        hub_offset = float(np.linalg.norm(centre))
        across = high - low
        is_round = abs(across[1] - across[2]) <= ROUND_TOLERANCE * max(across[1], across[2])
        axle = obj.matrix_world.to_3x3() @ Vector((1.0, 0.0, 0.0))
        steered = obj.parent is not None and obj.parent.name.startswith("Steer_")
        errors = []
        if hub_offset > HUB_TOLERANCE:
            errors.append(f"origin is {hub_offset:.4f} m from the hub centre")
        if not is_round:
            errors.append("not round about local X: the axle is not the local X axis")
        if abs(axle.z) > ROUND_TOLERANCE or abs(axle.y) > ROUND_TOLERANCE:
            errors.append(f"local X points {tuple(round(value, 3) for value in axle)}, not across the vehicle")
        if steered and (obj.parent.matrix_world.translation - obj.matrix_world.translation).length > HUB_TOLERANCE:
            errors.append("steering node is not at the hub")
        report[obj.name] = {"hub_offset_m": round(hub_offset, 6), "round": bool(is_round),
                            "axle_world": [round(value, 4) for value in axle], "steered": steered, "errors": errors}
    return {"pass": not any(entry["errors"] for entry in report.values()), "wheels": report}


# --- body and proportions ----------------------------------------------------------------------------------

def outline_kinks(*outlines) -> list:
    """
    Every Y position at which any traced outline has a point: the stations a loft needs, because a form
    can only change where some view's outline bends.

    :param outlines: [(y, value)] polylines.
    :returns: Sorted unique Y positions.
    """
    return sorted({round(float(point[0]), 6) for outline in outlines for point in outline})


def stations_from_outlines(positions: list, plan_half_width: list, side_top: list, side_bottom: list,
                           corner_radius_top: list, corner_radius_bottom: list, segments: int = 5) -> list:
    """
    Loft stations read from traced outlines, never from a free table of widths: each outline is a
    polyline of (position along Y, value) points traced on its view, evaluated with LINEAR interpolation
    (a smooth curve overshoots a waist), and every section is built inside the plan envelope (its widest
    point is the plan half-width), so no station can be fatter than the top view.

    :param positions: Y positions of the sections (outline_kinks of all outlines, plus any extra).
    :param plan_half_width: [(y, half width)] from the top view.
    :param side_top: [(y, top z)] from the side view.
    :param side_bottom: [(y, bottom z)] from the side view.
    :param corner_radius_top: [(y, shoulder radius)] from the front view's corner measurements.
    :param corner_radius_bottom: [(y, lower corner radius)].
    :param segments: Arc segments per corner (keep the sagitta under a pixel; see the kit).
    :returns: [(y, section)] ready for construction_kit.loft.
    """
    def at(outline: list, y: float) -> float:
        """Linear interpolation of a traced outline at y."""
        points = sorted(outline)
        return float(np.interp(y, [point[0] for point in points], [point[1] for point in points]))

    built = []
    for y in sorted(positions):
        bottom, top = at(side_bottom, y), at(side_top, y)
        section = kit.rounded_section(2.0 * at(plan_half_width, y), top - bottom, at(corner_radius_top, y),
                                      at(corner_radius_bottom, y), segments=segments)
        built.append((y, kit.translate_section(section, z=bottom)))
    return built


def stance_report(body_objects: list, wheels: list) -> dict:
    """
    The proportion numbers that decide how a vehicle stands, from world-space vertices: wheelbase, track,
    front and rear overhang, wheel diameter, ride height, and the ratios a reference is compared on.
    Compare each with the same number measured on the reference (measure-stations grades the silhouette;
    this explains WHY a station is wrong).

    :param body_objects: The body parts (everything that is not a wheel).
    :param wheels: Wheel objects named Wheel_FL / FR / RL / RR.
    :returns: Metres and ratios, rounded to the millimetre / 0.001.
    """
    body = np.concatenate([kit.world_vertices(obj) for obj in body_objects])
    hubs = {obj.name.rsplit("_", 1)[-1]: np.array(obj.matrix_world.translation) for obj in wheels}
    diameters = [float(np.ptp(kit.world_vertices(obj)[:, 2])) for obj in wheels]
    front_y = (hubs["FL"][1] + hubs["FR"][1]) / 2.0
    rear_y = (hubs["RL"][1] + hubs["RR"][1]) / 2.0
    everything = np.concatenate([body] + [kit.world_vertices(obj) for obj in wheels])
    length = float(np.ptp(everything[:, 1]))
    height = float(np.ptp(everything[:, 2]))
    wheelbase = float(abs(rear_y - front_y))
    report = {
        "length_m": length, "width_m": float(np.ptp(everything[:, 0])), "height_m": height,
        "wheelbase_m": wheelbase,
        "track_front_m": float(abs(hubs["FL"][0] - hubs["FR"][0])), "track_rear_m": float(abs(hubs["RL"][0] - hubs["RR"][0])),
        "overhang_front_m": float(front_y - everything[:, 1].min()), "overhang_rear_m": float(everything[:, 1].max() - rear_y),
        "wheel_diameter_m": float(np.mean(diameters)), "ride_height_m": float(body[:, 2].min()),
    }
    report["wheelbase_to_length"] = wheelbase / length
    report["wheel_to_height"] = report["wheel_diameter_m"] / height
    return {key: round(value, 3) for key, value in report.items()}


def lod_chain(obj: bpy.types.Object, ratios: list) -> list:
    """
    LOD copies by collapse decimation, named <name>_LOD1, _LOD2, ... beside the source (name the source
    <name>_LOD0 yourself: Unity builds a LOD Group from sibling meshes named _LOD0.._LODn on import). Built by
    construction_kit.lod_chain, so every copy carries LOD0's custom normals instead of re-smoothing its
    coarser faces (decimation bends shading, and a level that re-shades pops when it switches).

    :param obj: The full-detail mesh object (modifiers applied).
    :param ratios: Triangle ratio per LOD against the source, e.g. [0.5, 0.25, 0.12].
    :returns: [{"name", "ratio", "triangles"}] for LOD1 onwards.
    """
    levels = kit.lod_chain(obj, ratios, parent=False, name_source=False)[1:]
    report = []
    for level, ratio in zip(levels, ratios):
        level.data.calc_loop_triangles()
        report.append({"name": level.name, "ratio": ratio, "triangles": len(level.data.loop_triangles)})
    return report
