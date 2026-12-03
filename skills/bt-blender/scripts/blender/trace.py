"""
trace -- trace every reference view's subject outline, and named design curves, into world coordinates.

For each view of a stations spec the subject is separated from the border background colour (the view's
crop and background_tolerance apply) and the largest region is kept (stray specks, labels and shadows fall
away). Enclosed holes (transparent or background-coloured regions inside the subject) are filled for the
outer outline and traced on their own. The outline is followed along pixel edges, so its extent is exactly
the subject's, then simplified (--simplify-px). Every outline is written in image pixels AND in world metres
on the view's plane (its two image axes, e.g. y and z for a side view), with the subject's world extent per
axis.

--curves adds hand-picked design curves (a top line, a shoulder line, a plan edge):
    {"curves": [{"name": "side_top_line", "view": "left", "points_px": [[x, y], ...],
                 "depth": 0.0,                         optional: coordinate on the view's depth axis
                 "pair_view": "top",                   optional: read the depth axis from another view
                 "pair_curve": "top_edge",             optional: ... from this curve picked in the pair view
                 "pair_side": "max"}]}                 optional: ... else from the pair view's outline, max / min
Pairing convention: a curve picked in one view fixes the two axes that view shows; the axis it cannot see
(its depth axis) is read from the pair view, which must show that axis. The pair view shares one axis with
the curve's view: at every curve point the shared coordinate is kept, and the depth coordinate is read from
the pair curve (interpolated along the shared axis) or from the pair view's outline boundary at that shared
coordinate. Example: a side-view top line (y, z) paired with the top view's outline max side gets x = the
plan half-width at each y. Points beyond the pair source's range are clamped to its ends and counted.

Writes traces.json (read in a build script with construction_kit.load_traces; that build stamps the parts it
built on it with construction_kit.stamp_traces(parts, path, curves_used=traces.accessed_curves)) and trace_<view>.png previews: outline (green), holes (orange), design
curves (magenta) and the crop box (blue) on the dimmed reference.

    node bt-blender.mjs trace --spec refs/spec.json --out refs/traces.json [--curves refs/curves.json]
        [--simplify-px 1.5] [--preview-dir dir]
"""
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import numpy as np  # noqa: E402

import evidence_sheet  # noqa: E402
import image_measure  # noqa: E402
import ortho_views  # noqa: E402
import reference_traces  # noqa: E402
import tool_common  # noqa: E402

TOOL_NAME = "trace"

DEFAULT_SIMPLIFY_PIXELS = 1.5

# Holes smaller than this share of the subject's area are not traced (anti-aliasing specks).
MINIMUM_HOLE_SHARE = 0.001

# Preview colours and sizes.
OUTLINE_COLOR = (0.2, 0.95, 0.4)
HOLE_COLOR = (1.0, 0.6, 0.1)
CURVE_COLOR = (1.0, 0.25, 0.85)
CROP_COLOR = (0.3, 0.6, 1.0)
LINE_PIXELS = 2
CURVE_POINT_RADIUS = 3

# Decimal places kept for pixel and metre coordinates in traces.json.
PIXEL_DECIMALS = 2
METRE_DECIMALS = 5


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--spec", required=True, help="stations spec JSON: registered straight views")
    parser.add_argument("--out", required=True, help="traces JSON to write")
    parser.add_argument("--curves", help="named design curves picked in image pixels (JSON)")
    parser.add_argument("--simplify-px", type=float, default=DEFAULT_SIMPLIFY_PIXELS,
                        help="largest deviation of the simplified outline from the pixel outline, pixels")
    parser.add_argument("--preview-dir", help="folder for trace_<view>.png (default: the --out folder)")
    return parser


def image_axes(view: str) -> dict:
    """The view's image axes as world axis names and signs: {"right": (axis, sign), "up": (axis, sign)}."""
    basis = ortho_views.view_basis(view)
    return {"right": ortho_views.axis_of(basis.right), "up": ortho_views.axis_of(basis.up),
            "depth": ortho_views.axis_of(basis.forward)}


def pixels_to_plane(points_px: np.ndarray, frame: ortho_views.PixelFrame, axes: dict) -> np.ndarray:
    """
    Converts (column, row) pixels into world coordinates on the view plane.

    :param points_px: (N, 2) continuous pixel coordinates.
    :param frame: The view's pixel frame.
    :param axes: image_axes() of the view.
    :returns: (N, 2) metres along (right axis, up axis).
    """
    right = ortho_views.pixel_to_coordinate(points_px[:, 0], "right", frame, axes["right"][1])
    up = ortho_views.pixel_to_coordinate(points_px[:, 1], "up", frame, axes["up"][1])
    return np.column_stack((right, up))


def subject_regions(view_spec: dict, rgba: np.ndarray) -> tuple:
    """
    The view's subject: the largest region of the cropped background-separated mask, and its holes: regions
    enclosed by the subject that are transparent or background-coloured (openings, or light details the same
    colour as the background; the outline stays filled either way).

    :returns: (subject mask with holes filled, hole mask, number of smaller regions left out).
    :raises ValueError: when the view holds no subject.
    """
    tolerance = float(view_spec.get("background_tolerance", image_measure.DEFAULT_BACKGROUND_TOLERANCE))
    mask = image_measure.apply_crop(image_measure.subject_mask(rgba, tolerance, remove_specks=False), view_spec.get("crop"))
    if not mask.any():
        raise ValueError(f"view '{view_spec['name']}': no subject found in {view_spec['image']}")
    subject = image_measure.largest_component(mask)
    dropped = len(image_measure.component_regions(mask & ~subject))
    filled = subject | image_measure.hole_mask(subject)
    holes = filled & image_measure.background_like(rgba, tolerance)
    return filled, holes, dropped


def trace_view(view_spec: dict, spec_directory: str, simplify_pixels: float) -> dict:
    """
    Traces one view.

    :returns: The view's traces record, plus "_reference" (the image) and "_frame" for the caller's use.
    """
    image_path = os.path.normpath(os.path.join(spec_directory, view_spec["image"]))
    rgba = tool_common.load_image(image_path)
    height, width = rgba.shape[:2]
    frame = ortho_views.frame_from_spec(view_spec, width, height)
    axes = image_axes(view_spec["view"])
    filled, holes, dropped = subject_regions({**view_spec, "image": image_path}, rgba)
    outer = image_measure.outline_loops(filled)[0]
    outline_px = image_measure.simplify_polyline(outer, simplify_pixels)
    minimum_hole_area = MINIMUM_HOLE_SHARE * float(filled.sum())
    hole_records = []
    for loop in image_measure.outline_loops(holes):
        area = image_measure.signed_area(loop)
        if area < minimum_hole_area:
            continue  # a speck, or an island inside a hole (traced counter-clockwise, negative area)
        simplified = image_measure.simplify_polyline(loop, simplify_pixels)
        hole_records.append({"area_px": round(area, 1), "outline_px": np.round(simplified, PIXEL_DECIMALS).tolist(),
                             "outline_world": np.round(pixels_to_plane(simplified, frame, axes), METRE_DECIMALS).tolist()})
    left, top = outer.min(axis=0)
    right, bottom = outer.max(axis=0)
    corners = pixels_to_plane(np.array([[left, top], [right, bottom]]), frame, axes)
    extent = {axes["right"][0]: sorted(np.round(corners[:, 0], METRE_DECIMALS).tolist()),
              axes["up"][0]: sorted(np.round(corners[:, 1], METRE_DECIMALS).tolist())}
    return {"view": view_spec["view"], "image": image_path, "image_size_px": [width, height],
            "pixels_per_metre": frame.pixels_per_metre, "origin_pixel": [frame.origin_column, frame.origin_row],
            "crop": view_spec.get("crop"),
            "image_axes": {key: {"axis": axis, "sign": sign} for key, (axis, sign) in axes.items()},
            "plane_axes": [axes["right"][0], axes["up"][0]], "depth_axis": axes["depth"][0],
            "bounds_px": [float(left), float(top), float(right), float(bottom)], "extent_m": extent,
            "area_px": int(filled.sum()), "regions_left_out": dropped,
            "outline_px": np.round(outline_px, PIXEL_DECIMALS).tolist(),
            "outline_world": np.round(pixels_to_plane(outline_px, frame, axes), METRE_DECIMALS).tolist(),
            "holes": hole_records, "_reference": rgba, "_frame": frame, "_axes": axes}


def _pair_depths(curve: dict, shared_axis: str, shared_values: np.ndarray, depth_axis: str, records: dict,
                 curve_specs: dict, trace_set: reference_traces.TraceSet) -> tuple:
    """The depth coordinate of every curve point read from the pair view: (depths, clamped point count)."""
    pair = records[curve["pair_view"]]
    pair_axes = pair["plane_axes"]
    if curve.get("pair_curve"):
        source = curve_specs.get(curve["pair_curve"])
        if source is None or source["view"] != curve["pair_view"]:
            raise ValueError(f"curve '{curve['name']}': pair_curve '{curve['pair_curve']}' must be a curve picked in "
                             f"view '{curve['pair_view']}'")
        plane = pixels_to_plane(np.array(source["points_px"], dtype=np.float64), pair["_frame"], pair["_axes"])
        along, across = plane[:, pair_axes.index(shared_axis)], plane[:, pair_axes.index(depth_axis)]
        order = np.argsort(along)
        clamped = int(((shared_values < along.min()) | (shared_values > along.max())).sum())
        return np.interp(shared_values, along[order], across[order]), clamped
    side = curve.get("pair_side", "max")
    low, high = trace_set.extent(curve["pair_view"])[shared_axis]
    inside = np.clip(shared_values, low, high)
    depths = [trace_set.outline_boundary(curve["pair_view"], shared_axis, value, side) for value in inside]
    return np.array(depths, dtype=np.float64), int((inside != shared_values).sum())


def trace_curve(curve: dict, records: dict, curve_specs: dict, trace_set: reference_traces.TraceSet) -> dict:
    """
    Converts one picked design curve into world points.

    :param curve: {"name", "view", "points_px", optional "depth", "pair_view", "pair_curve", "pair_side"}.
    :param records: Traced views by name.
    :param curve_specs: Every curve spec by name (pair curves are read from here).
    :param trace_set: The traced views, for outline lookups.
    :returns: The curve's traces record.
    """
    name = curve["name"]
    if curve.get("view") not in records:
        raise ValueError(f"curve '{name}': unknown view '{curve.get('view')}'")
    points_px = np.array(curve.get("points_px") or [], dtype=np.float64).reshape(-1, 2)
    if len(points_px) < 2:
        raise ValueError(f"curve '{name}' needs at least two points_px")
    record = records[curve["view"]]
    plane_axes, depth_axis = record["plane_axes"], record["depth_axis"]
    plane = pixels_to_plane(points_px, record["_frame"], record["_axes"])
    world = np.zeros((len(plane), 3))
    for column, axis in enumerate(plane_axes):
        world[:, ortho_views.AXIS_NAMES.index(axis)] = plane[:, column]
    clamped = 0
    result = {"view": curve["view"], "points_px": points_px.round(PIXEL_DECIMALS).tolist()}
    if curve.get("pair_view"):
        if curve["pair_view"] not in records:
            raise ValueError(f"curve '{name}': unknown pair_view '{curve['pair_view']}'")
        pair_axes = records[curve["pair_view"]]["plane_axes"]
        if depth_axis not in pair_axes:
            raise ValueError(f"curve '{name}': pair_view '{curve['pair_view']}' shows {pair_axes}, not the "
                             f"{depth_axis} axis view '{curve['view']}' cannot see")
        shared_axis = next(axis for axis in pair_axes if axis != depth_axis)
        shared_values = plane[:, plane_axes.index(shared_axis)]
        depths, clamped = _pair_depths({**curve, "name": name}, shared_axis, shared_values, depth_axis, records,
                                       curve_specs, trace_set)
        result.update({"pair_view": curve["pair_view"], "shared_axis": shared_axis,
                       "pair_source": f"curve {curve['pair_curve']}" if curve.get("pair_curve")
                       else f"outline {curve.get('pair_side', 'max')}"})
    else:
        depths = np.full(len(plane), float(curve.get("depth", 0.0)))
    world[:, ortho_views.AXIS_NAMES.index(depth_axis)] = depths
    result.update({"depth_axis": depth_axis, "points_world": world.round(METRE_DECIMALS).tolist(),
                   "clamped_points": clamped})
    return result


def write_preview(name: str, record: dict, curves: dict, directory: str) -> str:
    """Draws the traced outline, holes, curves and crop box on the dimmed reference; returns the file."""
    picture = evidence_sheet.dimmed(record["_reference"])
    if record["crop"]:
        evidence_sheet.draw_box(picture, record["crop"], CROP_COLOR, 1)
    image_measure.draw_polyline(picture, np.array(record["outline_px"]), OUTLINE_COLOR, LINE_PIXELS)
    for hole in record["holes"]:
        image_measure.draw_polyline(picture, np.array(hole["outline_px"]), HOLE_COLOR, LINE_PIXELS)
    for curve_name, curve in curves.items():
        if curve["view"] != name:
            continue
        points = np.array(curve["points_px"])
        image_measure.draw_polyline(picture, points, CURVE_COLOR, LINE_PIXELS, closed=False)
        for point in points:
            image_measure.draw_circle(picture, point, CURVE_POINT_RADIUS, CURVE_COLOR)
        evidence_sheet.draw_text(picture, curve_name, int(points[0][0]) + 4, int(points[0][1]) + 4, CURVE_COLOR)
    evidence_sheet.draw_text(picture, f"{name} ({record['view']})", 6, 6, OUTLINE_COLOR)
    return tool_common.save_image(os.path.join(directory, f"trace_{name}.png"), picture)


def run(options) -> dict:
    """
    Traces every view and curve and writes traces.json and the previews.

    :param options: Parsed options.
    :returns: The tool result.
    """
    spec_path = os.path.abspath(options.spec)
    spec_directory = os.path.dirname(spec_path)
    spec = tool_common.load_json(spec_path)
    views = spec.get("views") or []
    if not views:
        raise ValueError("the spec has no views")
    records = {view["name"]: trace_view(view, spec_directory, options.simplify_px) for view in views}
    public = {name: {key: value for key, value in record.items() if not key.startswith("_")}
              for name, record in records.items()}
    trace_set = reference_traces.TraceSet({"views": public})
    curve_list = tool_common.load_json(options.curves).get("curves", []) if options.curves else []
    curve_specs = {curve["name"]: curve for curve in curve_list}
    curves = {curve["name"]: trace_curve(curve, records, curve_specs, trace_set) for curve in curve_list}
    out_path = os.path.abspath(options.out)
    preview_directory = os.path.abspath(options.preview_dir or os.path.dirname(out_path))
    previews = {name: write_preview(name, record, curves, preview_directory) for name, record in records.items()}
    traces = {"spec": spec_path, "simplify_px": options.simplify_px, "views": public, "curves": curves}
    tool_common.write_json(out_path, traces)
    return {"pass": True, "traces": out_path, "sha256": reference_traces.file_sha256(out_path),
            "views": {name: {"extent_m": record["extent_m"], "outline_points": len(record["outline_px"]),
                             "holes": len(record["holes"]), "regions_left_out": record["regions_left_out"],
                             "preview": previews[name]} for name, record in public.items()},
            "curves": {name: {"points": len(curve["points_world"]), "clamped_points": curve["clamped_points"]}
                       for name, curve in curves.items()}}


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
