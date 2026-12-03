"""
measure_stations -- measure a model against reference images at stations, for size AND form.

For every reference view (an image, its pixels-per-metre, the pixel where the world origin projects and
the named straight view it shows), the model is rendered through an orthographic camera registered to
exactly that image (or a captured frame from the game's own locked camera is used instead). At each
station both silhouettes are measured the same way:
  - size: the silhouette extent across the station line, graded MATCH (<= 3 % or <= 1 cm),
    CLOSE (<= 6 %) or WRONG (> 6 %); the exact cross-section extent of the mesh is reported beside it;
  - form: corner radii (graded within 15 %) and luminance ramps across rolls (how wide the shading
    transition is, and whether it changes in one step like a crease). The reference radius, and the model's
    when it comes from a captured frame, is a circle fit on the outline. A rendered model's radius is the
    exact equal-depth radius of its geometry, r = d / (1 / sin(a / 2) - 1), from the distance d of its
    projected edges to the corner where the fitted flats meet: a subdivided edge is not a circle, and its
    circle fit read 0.038-0.086 m for one 0.05 m corner depending on which points counted as the arc;
  - shading continuity of the mesh itself: the largest dihedral across smooth edges.

Writes <out>/stations.json and one evidence image per view (reference | model | overlay, station lines
coloured by grade, corner circles drawn). Exits 1 while any station or corner is WRONG.

    blender --background --factory-startup --python-exit-code 1 --python measure_stations.py -- \
        --spec stations_spec.json [--model model.blend] [--objects Body Nose] [--out evidence/]

Spec (paths relative to the spec file):
{
  "model": "model.blend",                 optional; --model wins
  "objects": ["Body"],                    optional; default every visible mesh
  "views": [{
     "name": "top", "view": "top",        view: front back right left top bottom
     "image": "refs/top.png",
     "pixels_per_metre": 500, "origin_pixel": [512, 300],
     "crop": [left, top, right, bottom],  optional, pixels
     "background_tolerance": 0.08,        optional
     "frame": "captures/top.png",         optional: a captured model image instead of a render
     "stations": {"axis": "y", "count": 10, "positions": [0.12, -0.4]},
     "corners": [{"name": "shoulder", "quadrant": "top_right", "region": [left, top, right, bottom]}],
     "ramps": [{"name": "roll", "axis": "z", "position": 0.25}]
  }]
}
The station axis must be one of the view's two image axes; each station measures the silhouette extent
along the other one. A spec with "require_traces": "traces.json" (relative to the spec) first runs the trace
gate: every measured object must carry the `bt_traces` stamp of that file's current contents
(construction_kit.stamp_traces) and follow the traced outlines (and the curves "trace_adherence" lists, see
trace_adherence), or the tool fails without measuring.
"""
import math
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

import construction_kit  # noqa: E402
import image_measure  # noqa: E402
import ortho_views  # noqa: E402
import tool_common  # noqa: E402
import trace_adherence  # noqa: E402

TOOL_NAME = "measure-stations"

# Evidence colours (RGB 0..1) by grade, plus the corner-circle colour.
GRADE_COLORS = {"MATCH": (0.1, 0.7, 0.25), "CLOSE": (0.95, 0.65, 0.1), "WRONG": (0.9, 0.15, 0.15),
                "MISSING": (0.9, 0.15, 0.15), "NO_REFERENCE": (0.5, 0.5, 0.5)}
CORNER_COLOR = (0.1, 0.75, 0.95)

# Overlay colours: both silhouettes, reference only, model only, neither.
OVERLAY_BOTH = (0.6, 0.6, 0.6)
OVERLAY_REFERENCE_ONLY = (0.9, 0.25, 0.25)
OVERLAY_MODEL_ONLY = (0.25, 0.45, 0.95)
OVERLAY_EMPTY = (1.0, 1.0, 1.0)

# Dimming applied to the reference image outside its crop box.
OUTSIDE_CROP_DIMMING = 0.35

# Smooth edges sharper than this (degrees) break a rounded form's shading continuity.
DEFAULT_MAXIMUM_DIHEDRAL = 20.0

# How a corner's model radius was measured.
EQUAL_DEPTH_METHOD = "equal_depth"
CIRCLE_FIT_METHOD = "circle_fit"

# Keeps the point-to-segment projection finite for zero-length edges.
SEGMENT_LENGTH_GUARD = 1e-30


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--spec", required=True, help="stations spec JSON")
    parser.add_argument("--model", help="model to measure (.blend .glb .gltf .fbx .obj); overrides the spec")
    parser.add_argument("--objects", nargs="*", help="objects to measure; overrides the spec")
    parser.add_argument("--out", help="evidence folder (default: <spec folder>/stations_evidence)")
    parser.add_argument("--supersample", type=int, default=ortho_views.DEFAULT_SUPERSAMPLE)
    parser.add_argument("--max-dihedral", type=float, default=DEFAULT_MAXIMUM_DIHEDRAL,
                        help="degrees; smooth edges sharper than this are listed as shading breaks")
    return parser


def _resolve(spec_directory: str, path):
    """A spec path made absolute against the spec's folder."""
    return None if path is None else os.path.normpath(os.path.join(spec_directory, path))


def _image_axes(view: str) -> dict:
    """Maps the view's two image axes to world axis names and signs."""
    basis = ortho_views.view_basis(view)
    right_axis, right_sign = ortho_views.axis_of(basis.right)
    up_axis, up_sign = ortho_views.axis_of(basis.up)
    return {"right": (right_axis, right_sign), "up": (up_axis, up_sign)}


def _station_layout(view_spec: dict, axes: dict) -> tuple:
    """Which image axis the stations run along, which one is measured, and the world axis names."""
    stations = view_spec.get("stations") or {}
    station_axis = str(stations.get("axis", "")).lower()
    if station_axis == axes["up"][0]:
        return "up", "right", station_axis, axes["right"][0]
    if station_axis == axes["right"][0]:
        return "right", "up", station_axis, axes["up"][0]
    raise ValueError(f"view '{view_spec['name']}': station axis '{station_axis}' is not one of its image axes "
                     f"({axes['right'][0]}, {axes['up'][0]})")


def _measure_extent(mask: np.ndarray, station_image_axis: str, pixel: float):
    """Silhouette extent (pixels) across one station line: along a row for "up" stations, else a column."""
    if station_image_axis == "up":
        return image_measure.extent_along_row(mask, pixel)
    return image_measure.extent_along_column(mask, pixel)


def _station_positions(view_spec: dict, reference_mask: np.ndarray, frame, layout: tuple, axes: dict) -> list:
    """Station world positions: the listed ones plus `count` evenly spaced over the reference subject."""
    stations = view_spec.get("stations") or {}
    station_image_axis = layout[0]
    sign = axes[station_image_axis][1]
    positions = [float(value) for value in stations.get("positions", [])]
    count = int(stations.get("count", 0))
    bounds = image_measure.subject_bounds(reference_mask)
    if count and bounds is None:
        raise ValueError(f"view '{view_spec['name']}': no subject found in the reference image")
    if count:
        low_pixel, high_pixel = (bounds[0], bounds[2]) if station_image_axis == "right" else (bounds[1], bounds[3])
        ends = sorted(ortho_views.pixel_to_coordinate(pixel, station_image_axis, frame, sign)
                      for pixel in (low_pixel, high_pixel))
        positions += [ends[0] + (ends[1] - ends[0]) * (index + 0.5) / count for index in range(count)]
    if not positions:
        raise ValueError(f"view '{view_spec['name']}': give stations.count or stations.positions")
    return sorted(set(round(position, 6) for position in positions))


def _interval_metres(extent, image_axis: str, frame, sign: float) -> list:
    """A pixel extent as a sorted world interval in metres."""
    return sorted(round(ortho_views.pixel_to_coordinate(pixel, image_axis, frame, sign), 5) for pixel in extent)


def _measure_station(position: float, context: dict) -> dict:
    """Measures one station on the reference and the model, and grades it."""
    frame, axes = context["frame"], context["axes"]
    station_image_axis, measured_image_axis, station_axis, measured_axis = context["layout"]
    pixel = ortho_views.coordinate_to_pixel(position, station_image_axis, frame, axes[station_image_axis][1])
    reference_extent = _measure_extent(context["reference_mask"], station_image_axis, pixel)
    model_extent = _measure_extent(context["model_mask"], station_image_axis, pixel)
    record = {"position_m": position, "axis": station_axis, "measures": measured_axis, "pixel": round(pixel, 2)}
    measured_sign = axes[measured_image_axis][1]
    if reference_extent is not None:
        record["reference_px"] = round(reference_extent[1] - reference_extent[0], 2)
        record["reference_m"] = round(record["reference_px"] / frame.pixels_per_metre, 5)
        record["reference_interval_m"] = _interval_metres(reference_extent, measured_image_axis, frame, measured_sign)
    if model_extent is not None:
        record["model_px"] = round(model_extent[1] - model_extent[0], 2)
        record["model_m"] = round(record["model_px"] / frame.pixels_per_metre, 5)
        record["model_interval_m"] = _interval_metres(model_extent, measured_image_axis, frame, measured_sign)
    if context["objects"]:
        section = construction_kit.section_extent(context["objects"], position, station_axis.upper(),
                                                  measured_axis.upper())
        record["model_section_m"] = None if section is None else round(section[1] - section[0], 5)
    if reference_extent is None:
        record["grade"] = "NO_REFERENCE"
    elif model_extent is None:
        record["grade"] = "MISSING"
    else:
        record["delta_px"] = round(record["model_px"] - record["reference_px"], 2)
        record.update(image_measure.grade_delta(record["reference_m"], record["model_m"]))
    record["image_extents"] = {"reference": reference_extent, "model": model_extent}
    return record


def _projected_edges(objects: list, view: str) -> np.ndarray:
    """Every evaluated mesh edge of the objects projected onto the view's image plane: (E, 2, 2) metres along
    the view's right and up axes."""
    basis = ortho_views.view_basis(view)
    projection = np.column_stack((basis.right, basis.up))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    segments = []
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        if mesh is None:
            evaluated.to_mesh_clear()
            continue
        try:
            coordinates = np.empty(len(mesh.vertices) * 3)
            mesh.vertices.foreach_get("co", coordinates)
            edges = np.empty(len(mesh.edges) * 2, dtype=np.int64)
            mesh.edges.foreach_get("vertices", edges)
            matrix = np.array(evaluated.matrix_world)
        finally:
            evaluated.to_mesh_clear()
        world = coordinates.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
        segments.append((world @ projection)[edges.reshape(-1, 2)])
    return np.concatenate(segments) if segments else np.zeros((0, 2, 2))


def equal_depth_radius(segments: np.ndarray, corner, interior_angle_degrees: float) -> float:
    """
    The radius of the circular fillet that cuts a corner exactly as deep as the geometry does: d is the
    distance from the sharp corner to the nearest projected edge, and r = d / (1 / sin(a / 2) - 1) for an
    interior angle a (d = 0.414 r at 90 degrees). Exact for a true fillet, and the honest size of a
    subdivided roll, whose limit curve is not a circle.

    :param segments: (E, 2, 2) projected edges, metres.
    :param corner: (u, v) of the sharp corner, metres, in the same plane.
    :param interior_angle_degrees: Angle between the two flats inside the shape.
    :returns: The radius in metres.
    """
    point = np.asarray(corner, dtype=np.float64)
    starts, directions = segments[:, 0], segments[:, 1] - segments[:, 0]
    lengths = np.maximum(np.einsum("ij,ij->i", directions, directions), SEGMENT_LENGTH_GUARD)
    along = np.clip(np.einsum("ij,ij->i", point - starts, directions) / lengths, 0.0, 1.0)
    nearest = starts + directions * along[:, None]
    depth = float(np.min(np.linalg.norm(nearest - point, axis=1)))
    half_angle = np.radians(interior_angle_degrees) / 2.0
    return depth / (1.0 / np.sin(half_angle) - 1.0)


def _geometric_model_radius(fit, context: dict):
    """The model's equal-depth corner radius from its own geometry, or None without a usable corner."""
    if not context["objects"] or fit is None or fit.get("corner") is None:
        return None
    frame = context["frame"]
    column, row = fit["corner"]
    corner = ((column - frame.origin_column) / frame.pixels_per_metre, (frame.origin_row - row) / frame.pixels_per_metre)
    segments = _projected_edges(context["objects"], context["view"])
    if len(segments) == 0:
        return None
    return equal_depth_radius(segments, corner, fit["interior_angle_degrees"])


def _measure_corner(corner_spec: dict, context: dict) -> dict:
    """
    Fits the same corner on the reference and the model silhouettes and grades the radius. A rendered
    model is graded by its equal-depth radius (model_circle_fit_radius_m keeps the circle fit beside it);
    a captured frame by the circle fit.
    """
    frame = context["frame"]
    quadrant = corner_spec.get("quadrant", "top_right")
    region = corner_spec.get("region")
    record = {"name": corner_spec.get("name", quadrant), "quadrant": quadrant}
    for source in ("reference", "model"):
        fit = image_measure.corner_radius(context[f"{source}_mask"], quadrant, region)
        record[f"{source}_fit"] = fit
        record[f"{source}_radius_m"] = None if fit is None else round(fit["radius_px"] / frame.pixels_per_metre, 5)
    record["model_circle_fit_radius_m"] = record["model_radius_m"]
    record["model_radius_method"] = CIRCLE_FIT_METHOD
    geometric = _geometric_model_radius(record["model_fit"], context)
    if geometric is not None:
        record["model_radius_m"] = round(geometric, 5)
        record["model_radius_method"] = EQUAL_DEPTH_METHOD
    if record["reference_radius_m"] and record["model_radius_m"] is not None:
        record.update(image_measure.grade_radius(record["reference_radius_m"], record["model_radius_m"]))
    else:
        record["grade"] = "NO_REFERENCE" if not record["reference_radius_m"] else "MISSING"
    return record


def _ramp_profile(gray: np.ndarray, mask: np.ndarray, image_axis: str, pixel: float):
    """Luminance and mask along one station line (a row for "up" stations, a column for "right")."""
    index = int(math.floor(pixel))
    if image_axis == "up":
        return (gray[index], mask[index]) if 0 <= index < gray.shape[0] else (None, None)
    return (gray[:, index], mask[:, index]) if 0 <= index < gray.shape[1] else (None, None)


def _measure_ramp(ramp_spec: dict, context: dict) -> dict:
    """Compares the shading ramp across a roll on the reference and on the model's studio render."""
    frame, axes = context["frame"], context["axes"]
    axis = str(ramp_spec.get("axis", "")).lower()
    image_axis = "up" if axis == axes["up"][0] else "right" if axis == axes["right"][0] else None
    if image_axis is None:
        raise ValueError(f"ramp '{ramp_spec.get('name')}': axis '{axis}' is not one of the view's image axes")
    pixel = ortho_views.coordinate_to_pixel(float(ramp_spec["position"]), image_axis, frame, axes[image_axis][1])
    record = {"name": ramp_spec.get("name", f"{axis}={ramp_spec['position']}"), "axis": axis,
              "position_m": float(ramp_spec["position"])}
    for source in ("reference", "model"):
        gray, mask = _ramp_profile(context[f"{source}_gray"], context[f"{source}_mask"], image_axis, pixel)
        ramp = None if gray is None else image_measure.luminance_ramp(gray, mask)
        if ramp is not None:
            for side in ("left", "right"):
                ramp[f"{side}_ramp_m"] = round(ramp[f"{side}_ramp_px"] / frame.pixels_per_metre, 5)
        record[source] = ramp
    return record


def _dihedral_report(objects: list, maximum_degrees: float) -> dict:
    """Largest dihedral angle across smooth (unmarked) edges between smooth faces of the evaluated mesh."""
    report = {}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in objects:
        edit_mesh = bmesh.new()
        edit_mesh.from_object(obj, depsgraph)
        angles = [math.degrees(edge.calc_face_angle(0.0)) for edge in edit_mesh.edges
                  if edge.smooth and len(edge.link_faces) == 2 and all(face.smooth for face in edge.link_faces)]
        edit_mesh.free()
        over = sum(1 for angle in angles if angle > maximum_degrees)
        report[obj.name] = {"smooth_edges": len(angles), "max_dihedral_degrees": round(max(angles, default=0.0), 2),
                            "edges_over_limit": over}
    return report


def _reference_panel(rgba: np.ndarray, crop) -> np.ndarray:
    """The reference composited over white, dimmed outside its crop box."""
    panel = rgba[:, :, :3] * rgba[:, :, 3:4] + (1.0 - rgba[:, :, 3:4])
    if crop is not None:
        inside = image_measure.apply_crop(np.ones(panel.shape[:2], dtype=bool), crop)
        panel[~inside] = panel[~inside] * OUTSIDE_CROP_DIMMING + (1.0 - OUTSIDE_CROP_DIMMING)
    return panel.copy()


def _model_panel(model_rgba: np.ndarray) -> np.ndarray:
    """The model render (or captured frame) composited over white."""
    return model_rgba[:, :, :3] * model_rgba[:, :, 3:4] + (1.0 - model_rgba[:, :, 3:4])


def _overlay_panel(reference_mask: np.ndarray, model_mask: np.ndarray) -> np.ndarray:
    """Grey where both silhouettes cover, red reference only, blue model only."""
    panel = np.empty(reference_mask.shape + (3,), dtype=np.float32)
    panel[:] = OVERLAY_EMPTY
    panel[reference_mask & model_mask] = OVERLAY_BOTH
    panel[reference_mask & ~model_mask] = OVERLAY_REFERENCE_ONLY
    panel[~reference_mask & model_mask] = OVERLAY_MODEL_ONLY
    return panel


def _draw_station(panel: np.ndarray, record: dict, station_image_axis: str, extent) -> None:
    """A thin station line across the panel plus a thick tick over the measured extent."""
    color = GRADE_COLORS.get(record["grade"], GRADE_COLORS["NO_REFERENCE"])
    height, width = panel.shape[:2]
    pixel = record["pixel"]
    if station_image_axis == "up":
        image_measure.draw_segment(panel, (0, pixel), (width - 1, pixel), color, 1)
        if extent is not None:
            image_measure.draw_segment(panel, (extent[0], pixel), (extent[1], pixel), color, 3)
        return
    image_measure.draw_segment(panel, (pixel, 0), (pixel, height - 1), color, 1)
    if extent is not None:
        image_measure.draw_segment(panel, (pixel, extent[0]), (pixel, extent[1]), color, 3)


def _write_evidence(path: str, context: dict, stations: list, corners: list) -> str:
    """Writes the reference | model | overlay evidence image for one view."""
    panels = {"reference": _reference_panel(context["reference_rgba"], context["crop"]),
              "model": _model_panel(context["model_rgba"]),
              "overlay": _overlay_panel(context["reference_mask"], context["model_mask"])}
    station_image_axis = context["layout"][0]
    for name, panel in panels.items():
        for record in stations:
            source = "model" if name == "model" else "reference"
            _draw_station(panel, record, station_image_axis, record["image_extents"][source])
        for corner in corners:
            for source in ("reference", "model"):
                fit = corner.get(f"{source}_fit")
                if fit and fit.get("center") and (name == source or name == "overlay"):
                    image_measure.draw_circle(panel, fit["center"], fit["radius_px"], CORNER_COLOR, 2)
    gap = np.ones((panels["reference"].shape[0], 8, 3), dtype=np.float32)
    sheet = np.concatenate((panels["reference"], gap, panels["model"], gap, panels["overlay"]), axis=1)
    return tool_common.save_image(path, sheet)


def _model_images(view_spec: dict, context: dict, out_directory: str, spec_directory: str, supersample: int) -> None:
    """Fills the context with the model's image, mask and luminance: a captured frame or a render."""
    frame = context["frame"]
    captured = _resolve(spec_directory, view_spec.get("frame"))
    if captured:
        rgba = tool_common.load_image(captured)
        if rgba.shape[:2] != (frame.height, frame.width):
            raise ValueError(f"view '{view_spec['name']}': the captured frame must match the reference size")
        context["model_rgba"] = rgba
        context["model_mask"] = image_measure.apply_crop(
            image_measure.subject_mask(rgba, float(view_spec.get("background_tolerance", image_measure.DEFAULT_BACKGROUND_TOLERANCE))), context["crop"])
        context["model_gray"] = image_measure.luminance(rgba)
        return
    name = view_spec["name"]
    silhouette = os.path.join(out_directory, "renders", f"{name}_silhouette.png")
    context["model_mask"] = ortho_views.silhouette_mask(context["objects"], view_spec["view"], frame, silhouette, supersample)
    shaded = ortho_views.render_view(context["objects"], view_spec["view"], frame,
                                     os.path.join(out_directory, "renders", f"{name}_shaded.png"), "shaded", supersample)
    context["model_rgba"] = shaded
    context["model_gray"] = image_measure.luminance(shaded)


def measure_view(view_spec: dict, objects: list, out_directory: str, spec_directory: str, supersample: int) -> dict:
    """
    Measures one reference view: stations, corners and ramps, plus its evidence image.

    :param view_spec: One entry of the spec's "views".
    :param objects: Model objects (empty when the view uses a captured frame only).
    :param out_directory: Evidence folder.
    :param spec_directory: Folder that relative spec paths start from.
    :param supersample: Render supersampling.
    :returns: The view's report.
    """
    for key in ("name", "view", "image"):
        if key not in view_spec:
            raise ValueError(f"every view needs '{key}'")
    reference_rgba = tool_common.load_image(_resolve(spec_directory, view_spec["image"]))
    height, width = reference_rgba.shape[:2]
    crop = view_spec.get("crop")
    context = {"frame": ortho_views.frame_from_spec(view_spec, width, height), "crop": crop,
               "objects": [] if view_spec.get("frame") else objects, "reference_rgba": reference_rgba,
               "axes": _image_axes(view_spec["view"]), "view": view_spec["view"]}
    context["reference_mask"] = image_measure.apply_crop(
        image_measure.subject_mask(reference_rgba, float(view_spec.get("background_tolerance", image_measure.DEFAULT_BACKGROUND_TOLERANCE))), crop)
    context["reference_gray"] = image_measure.luminance(reference_rgba)
    context["layout"] = _station_layout(view_spec, context["axes"])
    _model_images(view_spec, context, out_directory, spec_directory, supersample)
    positions = _station_positions(view_spec, context["reference_mask"], context["frame"], context["layout"], context["axes"])
    stations = [_measure_station(position, context) for position in positions]
    corners = [_measure_corner(corner, context) for corner in view_spec.get("corners", [])]
    ramps = [_measure_ramp(ramp, context) for ramp in view_spec.get("ramps", [])]
    evidence = _write_evidence(os.path.join(out_directory, f"stations_{view_spec['name']}.png"), context, stations, corners)
    for record in stations:
        record.pop("image_extents")
    return {"name": view_spec["name"], "view": view_spec["view"], "pixels_per_metre": context["frame"].pixels_per_metre,
            "stations": stations, "corners": corners, "ramps": ramps, "evidence": evidence}


def _summary(views: list) -> dict:
    """Grade counts and the worst station across every view."""
    counts = {grade: 0 for grade in GRADE_COLORS}
    worst = None
    for view in views:
        for record in view["stations"]:
            counts[record["grade"]] += 1
            if "delta_percent" in record and (worst is None or abs(record["delta_percent"]) > abs(worst["delta_percent"])):
                worst = {"view": view["name"], "position_m": record["position_m"], "delta_percent": record["delta_percent"],
                         "delta_m": record["delta_m"]}
    corner_counts = {"MATCH": 0, "WRONG": 0, "MISSING": 0, "NO_REFERENCE": 0}
    for view in views:
        for corner in view["corners"]:
            corner_counts[corner["grade"]] += 1
    return {"stations": counts, "corners": corner_counts, "worst_station": worst}


def run(options) -> dict:
    """
    Runs the measurement described by the spec.

    :param options: Parsed command-line options.
    :returns: The tool result (also written to <out>/stations.json).
    """
    spec_path = os.path.abspath(options.spec)
    spec_directory = os.path.dirname(spec_path)
    spec = tool_common.load_json(spec_path)
    views_spec = spec.get("views") or []
    if not views_spec:
        raise ValueError("the spec has no views")
    model_path = options.model or _resolve(spec_directory, spec.get("model"))
    tool_common.load_model(model_path)
    needs_model = any(not view.get("frame") for view in views_spec)
    objects = tool_common.resolve_objects(options.objects or spec.get("objects")) if needs_model else []
    out_directory = os.path.abspath(options.out or os.path.join(spec_directory, "stations_evidence"))
    trace_gate = trace_adherence.required_trace_gate(spec, spec_directory, objects, out_directory, options.supersample)
    if trace_gate and not trace_gate["pass"]:
        report = {"pass": False, "message": trace_gate["message"], "trace_gate": trace_gate, "views": []}
        report["stations_json"] = tool_common.write_json(os.path.join(out_directory, "stations.json"), report)
        return report
    views = [measure_view(view, objects, out_directory, spec_directory, options.supersample) for view in views_spec]
    summary = _summary(views)
    failing = (summary["stations"]["WRONG"] + summary["stations"]["MISSING"]
               + summary["corners"]["WRONG"] + summary["corners"]["MISSING"])
    report = {"pass": failing == 0, "summary": summary, "views": views,
              "shading_continuity": _dihedral_report(objects, options.max_dihedral) if objects else {},
              "max_dihedral_degrees": options.max_dihedral}
    if trace_gate:
        report["trace_gate"] = trace_gate
    report["stations_json"] = tool_common.write_json(os.path.join(out_directory, "stations.json"), report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
