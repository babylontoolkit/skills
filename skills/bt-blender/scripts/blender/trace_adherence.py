"""
trace-adherence -- does the geometry follow the traces it is stamped with? A trace stamp is an attestation;
this measures it.

Outlines: for every view in the traces file, the measured objects' silhouette is rendered through the view's
own registration (its pixels-per-metre, origin pixel and image size, so nothing is re-centred) and its outer
boundary is compared with the traced outline both ways: every traced outline point to the nearest model
boundary (where the model misses or overshoots the reference) and every model boundary point back to the traced
outline (where the model has a shape the reference does not). Distances are reported as mean / p95 / max in
pixels and metres, with every stretch farther than --tolerance-px as image column / row ranges and world ranges
on the view's plane. A view fails on any stretch at least --min-stretch-px long; shorter ones (a corner pixel,
an anti-aliasing nick) are listed without failing.

Curves: every named design curve that the spec's "trace_adherence" lists ({"Shell": ["side_top", "plan_edge"]})
is sampled along its length and each point's distance to the nearest surface of the objects that list it
(a BVH of their evaluated meshes) is measured: mean, max, the share of points within --curve-tolerance-m and the
stretches beyond it. A curve passes when at least --curve-min-share of its points are within tolerance. List a
curve under every part it runs over: it is measured against the union of those parts. Objects not listed are
checked against the outlines only.

The stamps are checked too (current SHA-256, recorded curves: see reference_traces.check_stamps); the tool
passes only when the stamps are current AND the geometry adheres. `world-gate` and `measure-stations` run the
same gate for a spec with "require_traces". Evidence per view: the traced outline coloured by distance (green
within tolerance, yellow at it, red at twice it), the model boundary in blue, on the dimmed reference.

    node bt-blender.mjs trace-adherence --spec refs/spec.json [--model model.blend] [--objects Shell Nose]
        [--traces refs/traces.json] [--tolerance-px 3] [--curve-tolerance-m 0.005] [--curve-min-share 0.95]
        [--min-stretch-px 5] [--out evidence/]

The traces file is --traces, else the spec's "require_traces". Spec keys "trace_tolerance_px" and
"trace_curve_tolerance_m" set the tolerances the gates use; the options override them here.
"""
import os
import sys
from dataclasses import asdict, dataclass

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

import evidence_sheet  # noqa: E402
import image_measure  # noqa: E402
import ortho_views  # noqa: E402
import reference_traces  # noqa: E402
import tool_common  # noqa: E402

TOOL_NAME = "trace-adherence"

DEFAULT_TOLERANCE_PIXELS = 3.0
DEFAULT_CURVE_TOLERANCE_METRES = 0.005
DEFAULT_CURVE_MINIMUM_SHARE = 0.95
DEFAULT_MINIMUM_STRETCH_PIXELS = 5.0

# Spec keys that set the gate's tolerances (the tool's options override them).
TOLERANCE_PIXELS_KEY = "trace_tolerance_px"
CURVE_TOLERANCE_KEY = "trace_curve_tolerance_m"

# Outlines are sampled this far apart, pixels; curves at this fraction of the curve tolerance.
OUTLINE_SAMPLE_PIXELS = 1.0
CURVE_SAMPLE_SHARE_OF_TOLERANCE = 0.5

# The high percentile reported beside mean and max.
HIGH_PERCENTILE = 95.0

# Evidence colours: within tolerance, at tolerance, at FAR_TOLERANCE_MULTIPLE x tolerance and beyond; model boundary.
NEAR_COLOR = np.array((0.2, 0.9, 0.35))
TOLERANCE_COLOR = np.array((1.0, 0.85, 0.1))
FAR_COLOR = np.array((0.95, 0.15, 0.15))
MODEL_BOUNDARY_COLOR = (0.3, 0.55, 1.0)
FAR_TOLERANCE_MULTIPLE = 2.0
COLOR_LEVELS = 16
TRACE_LINE_PIXELS = 3
MODEL_LINE_PIXELS = 1
LABEL_COLOR = (0.95, 0.95, 0.95)
LABEL_MARGIN_PIXELS = 6
LABEL_LINE_PIXELS = 18
# Background of the evidence image when the traced reference image is no longer on disk.
MISSING_REFERENCE_GRAY = 0.12

PIXEL_DECIMALS = 2
METRE_DECIMALS = 5
SHARE_DECIMALS = 4

# Which way each boundary is measured: traced outline to model, model boundary to traced outline.
TRACE_SIDE = "trace"
MODEL_SIDE = "model"


@dataclass
class AdherenceSettings:
    """The tolerances of one adherence measurement."""

    tolerance_px: float = DEFAULT_TOLERANCE_PIXELS
    curve_tolerance_m: float = DEFAULT_CURVE_TOLERANCE_METRES
    curve_min_share: float = DEFAULT_CURVE_MINIMUM_SHARE
    min_stretch_px: float = DEFAULT_MINIMUM_STRETCH_PIXELS


def settings_from(spec: dict, options=None) -> AdherenceSettings:
    """
    The tolerances to use: an option given on the command line, else the spec's key, else the default.

    :param spec: The parsed stations spec.
    :param options: Parsed tool options, or None inside another tool's gate.
    :returns: The settings.
    """
    def pick(option_name: str, spec_key, default: float) -> float:
        value = getattr(options, option_name, None) if options is not None else None
        if value is None and spec_key:
            value = spec.get(spec_key)
        return float(default if value is None else value)

    return AdherenceSettings(
        tolerance_px=pick("tolerance_px", TOLERANCE_PIXELS_KEY, DEFAULT_TOLERANCE_PIXELS),
        curve_tolerance_m=pick("curve_tolerance_m", CURVE_TOLERANCE_KEY, DEFAULT_CURVE_TOLERANCE_METRES),
        curve_min_share=pick("curve_min_share", None, DEFAULT_CURVE_MINIMUM_SHARE),
        min_stretch_px=pick("min_stretch_px", None, DEFAULT_MINIMUM_STRETCH_PIXELS))


# --- outlines ----------------------------------------------------------------------------------------------

def view_frame(record: dict) -> ortho_views.PixelFrame:
    """The pixel frame a traced view was registered with, from its traces record."""
    width, height = record["image_size_px"]
    return ortho_views.PixelFrame(width=int(width), height=int(height),
                                  pixels_per_metre=float(record["pixels_per_metre"]),
                                  origin_column=float(record["origin_pixel"][0]), origin_row=float(record["origin_pixel"][1]))


def model_boundary_loops(objects: list, name: str, record: dict, out_directory: str, supersample: int,
                         simplify_pixels: float) -> list:
    """
    The outer boundaries of the objects' silhouette in a traced view, holes filled and simplified exactly as the
    trace tool treats the reference, so both boundaries carry the same pixel staircase error.

    :returns: [(N, 2) (column, row) loops]; empty when the model is not in view.
    """
    render_path = os.path.join(out_directory, "renders", f"adherence_{name}_silhouette.png")
    mask = ortho_views.silhouette_mask(objects, record["view"], view_frame(record), render_path, supersample)
    mask = image_measure.apply_crop(mask, record.get("crop"))
    if not mask.any():
        return []
    loops = image_measure.outline_loops(mask | image_measure.hole_mask(mask))
    return [image_measure.simplify_polyline(loop, simplify_pixels) for loop in loops]


def distance_statistics(distances_px: np.ndarray, pixels_per_metre: float) -> dict:
    """Mean, high-percentile and largest distance, in pixels and metres."""
    values = {"mean": float(distances_px.mean()), "p95": float(np.percentile(distances_px, HIGH_PERCENTILE)),
              "max": float(distances_px.max())}
    statistics = {f"{key}_px": round(value, PIXEL_DECIMALS) for key, value in values.items()}
    statistics.update({f"{key}_m": round(value / pixels_per_metre, METRE_DECIMALS) for key, value in values.items()})
    return statistics


def flagged_runs(flags: np.ndarray, closed: bool, bridge: int = 0) -> list:
    """
    The contiguous runs of True in a flag array, joined across the ends of a closed loop.

    :param flags: Boolean (N,) array along a polyline.
    :param closed: True when the polyline is a closed loop.
    :param bridge: Gaps of at most this many unflagged samples between two runs are joined into one run.
    :returns: [index arrays], each in order along the polyline.
    """
    flags = bridged(flags, closed, bridge)
    if not flags.any():
        return []
    if flags.all():
        return [np.arange(len(flags))]
    rolled = 0
    if closed and flags[0] and flags[-1]:
        rolled = int(np.argmin(flags))  # start the scan at the first unflagged sample
        flags = np.roll(flags, -rolled)
    edges = np.diff(np.concatenate(([0], flags.astype(np.int8), [0])))
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    return [(np.arange(start, end) + rolled) % len(flags) for start, end in zip(starts, ends)]


def bridged(flags: np.ndarray, closed: bool, bridge: int) -> np.ndarray:
    """The flags with every unflagged gap of at most `bridge` samples between two flagged runs filled in."""
    if bridge <= 0 or flags.all() or not flags.any():
        return flags
    filled = flags.copy()
    gaps = flagged_runs(~flags, closed)
    count = len(flags)
    for gap in gaps:
        touches_ends = not closed and (gap[0] == 0 or gap[-1] == count - 1)
        if len(gap) <= bridge and not touches_ends:
            filled[gap] = True
    return filled


def plane_range(points_px: np.ndarray, record: dict) -> dict:
    """The world interval a set of pixel points spans on each of the view's plane axes, metres."""
    frame = view_frame(record)
    ranges = {}
    for image_axis, column in (("right", 0), ("up", 1)):
        axis_record = record["image_axes"][image_axis]
        values = [ortho_views.pixel_to_coordinate(pixel, image_axis, frame, axis_record["sign"])
                  for pixel in (points_px[:, column].min(), points_px[:, column].max())]
        ranges[axis_record["axis"]] = sorted(round(float(value), METRE_DECIMALS) for value in values)
    return ranges


def stretches_over_tolerance(samples: np.ndarray, distances: np.ndarray, side: str, record: dict,
                             settings: AdherenceSettings) -> list:
    """
    Every stretch of a closed sampled boundary farther than the tolerance from the other boundary.

    :param samples: (N, 2) pixel samples of one closed boundary, OUTLINE_SAMPLE_PIXELS apart or closer.
    :param distances: (N,) their distances to the other boundary, pixels.
    :param side: TRACE_SIDE or MODEL_SIDE: which boundary the samples lie on.
    :param record: The view's traces record.
    :param settings: The tolerances.
    :returns: [{"side", "length_px", "max_distance_px", "max_distance_m", "columns_px", "rows_px", "range_m",
        "fails"}], in order along the boundary.
    """
    spacing = float(np.linalg.norm(samples - np.roll(samples, -1, axis=0), axis=1).mean()) if len(samples) > 1 else 0.0
    pixels_per_metre = float(record["pixels_per_metre"])
    stretches = []
    bridge = int(settings.min_stretch_px / max(spacing, image_measure.NUMERIC_FLOOR))
    for run in flagged_runs(distances > settings.tolerance_px, closed=True, bridge=bridge):
        points = samples[run]
        length = round(len(run) * spacing, PIXEL_DECIMALS)
        worst = float(distances[run].max())
        stretches.append({"side": side, "length_px": length, "max_distance_px": round(worst, PIXEL_DECIMALS),
                          "max_distance_m": round(worst / pixels_per_metre, METRE_DECIMALS),
                          "columns_px": [round(float(points[:, 0].min()), PIXEL_DECIMALS), round(float(points[:, 0].max()), PIXEL_DECIMALS)],
                          "rows_px": [round(float(points[:, 1].min()), PIXEL_DECIMALS), round(float(points[:, 1].max()), PIXEL_DECIMALS)],
                          "range_m": plane_range(points, record), "fails": length >= settings.min_stretch_px})
    return stretches


def closed_segments(loops: list) -> tuple:
    """Start and end points of every edge of a set of closed loops: ((S, 2), (S, 2))."""
    starts = np.concatenate(loops)
    ends = np.concatenate([np.roll(loop, -1, axis=0) for loop in loops])
    return starts, ends


def distance_color(distances_px: np.ndarray, tolerance_px: float) -> np.ndarray:
    """Green below the tolerance, through yellow at it, to red at FAR_TOLERANCE_MULTIPLE x it: (N, 3)."""
    share = np.clip(distances_px / max(tolerance_px, image_measure.NUMERIC_FLOOR), 0.0, FAR_TOLERANCE_MULTIPLE)
    near_share = np.clip(share, 0.0, 1.0)[:, None]
    far_share = np.clip(share - 1.0, 0.0, FAR_TOLERANCE_MULTIPLE - 1.0)[:, None] / (FAR_TOLERANCE_MULTIPLE - 1.0)
    return np.where(share[:, None] <= 1.0, NEAR_COLOR + (TOLERANCE_COLOR - NEAR_COLOR) * near_share,
                    TOLERANCE_COLOR + (FAR_COLOR - TOLERANCE_COLOR) * far_share)


def write_view_evidence(path: str, name: str, record: dict, samples: np.ndarray, distances: np.ndarray,
                        model_loops: list, result: dict, settings: AdherenceSettings) -> str:
    """Draws the traced outline coloured by its distance to the model, and the model boundary, on the reference."""
    width, height = record["image_size_px"]
    if record.get("image") and os.path.isfile(record["image"]):
        picture = evidence_sheet.dimmed(tool_common.load_image(record["image"]))
    else:
        picture = np.full((int(height), int(width), 3), MISSING_REFERENCE_GRAY, dtype=np.float32)
    for loop in model_loops:
        image_measure.draw_polyline(picture, loop, MODEL_BOUNDARY_COLOR, MODEL_LINE_PIXELS)
    levels = np.minimum((np.clip(distances / (settings.tolerance_px * FAR_TOLERANCE_MULTIPLE), 0.0, 1.0)
                         * COLOR_LEVELS).astype(int), COLOR_LEVELS - 1)
    for level in np.unique(levels):
        chosen = levels == level
        color = distance_color(distances[chosen][:1], settings.tolerance_px)[0]
        image_measure.draw_points(picture, samples[chosen], tuple(color), TRACE_LINE_PIXELS)
    verdict, verdict_color = evidence_sheet.verdict(result["pass"])
    forward = result["trace_to_model"]
    lines = [(f"{name} ({record['view']}) {verdict}", verdict_color),
             (f"trace to model mean {forward['mean_px']} p95 {forward['p95_px']} max {forward['max_px']} px", LABEL_COLOR),
             (f"tolerance {settings.tolerance_px} px, failing stretches {result['failing_stretches']}", LABEL_COLOR)]
    for index, (text, color) in enumerate(lines):
        evidence_sheet.draw_text(picture, text, LABEL_MARGIN_PIXELS, LABEL_MARGIN_PIXELS + index * LABEL_LINE_PIXELS, color)
    return tool_common.save_image(path, picture)


def measure_view_outline(name: str, record: dict, objects: list, out_directory: str, settings: AdherenceSettings,
                         supersample: int, simplify_pixels: float) -> dict:
    """
    Compares the objects' silhouette with one view's traced outline, both ways.

    :param simplify_pixels: The trace's own --simplify-px, applied to the model boundary too.

    :returns: {"view", "pass", "model_visible", "trace_to_model", "model_to_trace", "stretches",
        "failing_stretches", "evidence"}.
    """
    traced = np.array(record["outline_px"], dtype=np.float64).reshape(-1, 2)
    samples = image_measure.resample_polyline(traced, OUTLINE_SAMPLE_PIXELS)
    model_loops = model_boundary_loops(objects, name, record, out_directory, supersample, simplify_pixels)
    if not model_loops:
        return {"view": record["view"], "pass": False, "model_visible": False, "failing_stretches": 0,
                "message": f"no measured object is visible in view '{name}'"}
    pixels_per_metre = float(record["pixels_per_metre"])
    forward = image_measure.distances_to_segments(samples, *closed_segments(model_loops))
    traced_starts, traced_ends = closed_segments([traced])
    stretches = stretches_over_tolerance(samples, forward, TRACE_SIDE, record, settings)
    backward_parts = []
    for loop in model_loops:
        loop_samples = image_measure.resample_polyline(loop, OUTLINE_SAMPLE_PIXELS)
        loop_distances = image_measure.distances_to_segments(loop_samples, traced_starts, traced_ends)
        backward_parts.append(loop_distances)
        stretches += stretches_over_tolerance(loop_samples, loop_distances, MODEL_SIDE, record, settings)
    stretches.sort(key=lambda stretch: -stretch["length_px"])
    failing = sum(1 for stretch in stretches if stretch["fails"])
    result = {"view": record["view"], "pass": failing == 0, "model_visible": True,
              "trace_to_model": distance_statistics(forward, pixels_per_metre),
              "model_to_trace": distance_statistics(np.concatenate(backward_parts), pixels_per_metre),
              "stretches": stretches, "failing_stretches": failing}
    result["evidence"] = write_view_evidence(os.path.join(out_directory, f"adherence_{name}.png"), name, record,
                                             samples, forward, model_loops, result, settings)
    return result


# --- design curves -----------------------------------------------------------------------------------------

def world_surface_tree(objects: list) -> BVHTree:
    """A BVH of the objects' evaluated meshes in world space (modifiers applied)."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    vertices, polygons = [], []
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        if mesh is None:
            evaluated.to_mesh_clear()
            continue
        try:
            matrix = evaluated.matrix_world.copy()
            offset = len(vertices)
            vertices.extend(matrix @ vertex.co for vertex in mesh.vertices)
            polygons.extend([offset + index for index in polygon.vertices] for polygon in mesh.polygons)
        finally:
            evaluated.to_mesh_clear()
    return BVHTree.FromPolygons(vertices, polygons, epsilon=0.0)


def measure_curve(name: str, points: np.ndarray, owners: list, settings: AdherenceSettings) -> dict:
    """
    Distances from a design curve to the nearest surface of the objects that must follow it.

    :param name: The curve's name.
    :param points: (N, 3) world points of the curve.
    :param owners: The objects listing the curve in the spec's trace_adherence.
    :param settings: The tolerances.
    :returns: {"objects", "pass", "points", "mean_m", "max_m", "share_within", "stretches", "message"}.
    """
    samples = image_measure.resample_polyline(points, settings.curve_tolerance_m * CURVE_SAMPLE_SHARE_OF_TOLERANCE,
                                              closed=False)
    tree = world_surface_tree(owners)
    distances = []
    for sample in samples:
        nearest = tree.find_nearest(Vector(sample))
        distances.append(float("inf") if nearest[0] is None else nearest[3])
    distances = np.array(distances)
    within = distances <= settings.curve_tolerance_m
    share = float(within.mean())
    stretches = [{"from_point_m": np.round(samples[run[0]], METRE_DECIMALS).tolist(),
                  "to_point_m": np.round(samples[run[-1]], METRE_DECIMALS).tolist(),
                  "share_of_curve": round(len(run) / len(samples), SHARE_DECIMALS),
                  "max_distance_m": round(float(distances[run].max()), METRE_DECIMALS)}
                 for run in flagged_runs(~within, closed=False)]
    passed = share >= settings.curve_min_share
    largest = round(float(distances.max()), METRE_DECIMALS)
    names = [obj.name for obj in owners]
    message = (f"curve '{name}' {'follows' if passed else 'does not follow'} the surface of {', '.join(names)}: "
               f"{100 * share:.1f} % of points within {settings.curve_tolerance_m} m (max {largest} m)")
    return {"objects": names, "pass": passed, "points": len(samples),
            "mean_m": round(float(distances.mean()), METRE_DECIMALS), "max_m": largest,
            "share_within": round(share, SHARE_DECIMALS), "stretches": stretches, "message": message}


def curve_owners(required_curves: dict, objects: list) -> dict:
    """{curve name: [objects listing it]} from the spec's trace_adherence, for the objects being measured."""
    by_name = {obj.name: obj for obj in objects}
    owners = {}
    for object_name, curves in required_curves.items():
        if object_name not in by_name:
            continue
        for curve in curves:
            owners.setdefault(curve, []).append(by_name[object_name])
    return owners


# --- the gate ----------------------------------------------------------------------------------------------

def measure_adherence(objects: list, traces: reference_traces.TraceSet, required_curves: dict, out_directory: str,
                      settings: AdherenceSettings, supersample: int = ortho_views.DEFAULT_SUPERSAMPLE) -> dict:
    """
    Measures the objects against every traced outline and the curves the spec makes them follow.

    :param objects: The measured objects.
    :param traces: The loaded traces.
    :param required_curves: {object name: [curve names]} (the spec's trace_adherence).
    :param out_directory: Evidence folder.
    :param settings: The tolerances.
    :param supersample: Silhouette render supersampling.
    :returns: {"pass", "settings", "views", "curves", "objects", "evidence"}.
    """
    simplify_pixels = float(traces.data.get("simplify_px") or 0.0)
    views = {name: measure_view_outline(name, record, objects, out_directory, settings, supersample, simplify_pixels)
             for name, record in traces.views.items()}
    curves = {name: measure_curve(name, traces.curves[name], owners, settings)
              for name, owners in curve_owners(required_curves, objects).items() if name in traces.curves}
    per_object = {name: {"curves": list(curve_list),
                         "pass": all(curves[curve]["pass"] for curve in curve_list if curve in curves)}
                  for name, curve_list in required_curves.items()}
    passed = all(view["pass"] for view in views.values()) and all(curve["pass"] for curve in curves.values())
    return {"pass": passed, "settings": asdict(settings), "views": views, "curves": curves, "objects": per_object,
            "evidence": [view["evidence"] for view in views.values() if view.get("evidence")]}


def adherence_problems(adherence: dict) -> list:
    """One line per failing view or curve, naming where the geometry leaves the traces."""
    problems = []
    for name, view in adherence["views"].items():
        if view["pass"]:
            continue
        if not view["model_visible"]:
            problems.append(view["message"])
            continue
        worst = next(stretch for stretch in view["stretches"] if stretch["fails"])
        problems.append(f"view '{name}': {view['failing_stretches']} stretch(es) off the traced outline, the longest "
                        f"{worst['length_px']} px up to {worst['max_distance_m']} m at columns {worst['columns_px']} "
                        f"rows {worst['rows_px']} ({worst['range_m']}, {worst['side']} side)")
    problems += [curve["message"] for curve in adherence["curves"].values() if not curve["pass"]]
    return problems


def trace_gate(objects: list, traces_path: str, spec: dict, out_directory: str, settings: AdherenceSettings,
               supersample: int = ortho_views.DEFAULT_SUPERSAMPLE, measure_unstamped: bool = False) -> dict:
    """
    The full trace gate: current stamps with their provenance, then geometry that follows the traces.

    :param objects: The measured objects.
    :param traces_path: The traces file.
    :param spec: The parsed spec (its trace_adherence is read).
    :param out_directory: Evidence folder.
    :param settings: The tolerances.
    :param supersample: Silhouette render supersampling.
    :param measure_unstamped: Measure adherence even when the stamps fail (the standalone tool does).
    :returns: reference_traces.check_stamps' fields plus "stamps_pass", "adherence" and the overall
        "pass" and "message".
    """
    required_curves = spec.get(reference_traces.TRACE_ADHERENCE_KEY) or {}
    stamps = reference_traces.check_stamps(objects, traces_path, required_curves,
                                           require_provenance=reference_traces.TRACE_ADHERENCE_KEY in spec)
    report = {**stamps, "stamps_pass": stamps["pass"], "adherence": None}
    traces_exist = stamps["sha256"] is not None
    if not objects or not traces_exist or not (stamps["pass"] or measure_unstamped):
        return report
    adherence = measure_adherence(objects, reference_traces.load_traces(traces_path), required_curves,
                                  out_directory, settings, supersample)
    report["adherence"] = adherence
    report["pass"] = stamps["pass"] and adherence["pass"]
    problems = adherence_problems(adherence)
    if problems:
        prefix = stamps["message"] if not stamps["pass"] else "trace gate failed: the stamped geometry does not follow the traces"
        report["message"] = (prefix + "; " + "; ".join(problems) + ". Rebuild these regions from the traced curves "
                             "(construction_kit.load_traces) and re-stamp from that build; never answer a refusal by "
                             "stamping.")
    elif stamps["pass"]:
        report["message"] = "every measured part is stamped with the current traces and follows them"
    return report


def required_trace_gate(spec: dict, spec_directory: str, objects: list, out_directory: str,
                        supersample: int = ortho_views.DEFAULT_SUPERSAMPLE):
    """
    The trace gate a spec asks for with "require_traces", as `world-gate` and `measure-stations` run it.

    :param spec: The parsed stations spec.
    :param spec_directory: Folder relative spec paths start from.
    :param objects: The measured objects.
    :param out_directory: Evidence folder of the calling tool.
    :param supersample: Silhouette render supersampling.
    :returns: trace_gate's report, or None when the spec has no "require_traces".
    """
    required = spec.get(reference_traces.REQUIRE_TRACES_KEY)
    if not required:
        return None
    traces_path = os.path.normpath(os.path.join(spec_directory, required))
    return trace_gate(objects, traces_path, spec, out_directory, settings_from(spec), supersample)


# --- the tool ----------------------------------------------------------------------------------------------

def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--spec", required=True, help="stations spec JSON (require_traces, trace_adherence)")
    parser.add_argument("--model", help="model (.blend .glb .gltf .fbx .obj); default the spec's")
    parser.add_argument("--objects", nargs="*", help="objects to measure; default the spec's, else every visible mesh")
    parser.add_argument("--traces", help="traces JSON; default the spec's require_traces")
    parser.add_argument("--tolerance-px", type=float, help=f"outline tolerance, pixels (default {DEFAULT_TOLERANCE_PIXELS})")
    parser.add_argument("--curve-tolerance-m", type=float,
                        help=f"curve-to-surface tolerance, metres (default {DEFAULT_CURVE_TOLERANCE_METRES})")
    parser.add_argument("--curve-min-share", type=float,
                        help=f"share of curve points within tolerance to pass (default {DEFAULT_CURVE_MINIMUM_SHARE})")
    parser.add_argument("--min-stretch-px", type=float,
                        help=f"shortest off-outline stretch that fails a view, pixels (default {DEFAULT_MINIMUM_STRETCH_PIXELS})")
    parser.add_argument("--supersample", type=int, default=ortho_views.DEFAULT_SUPERSAMPLE)
    parser.add_argument("--out", help="evidence folder (default: <spec folder>/trace_adherence)")
    return parser


def run(options) -> dict:
    """
    Checks the stamps and measures adherence, whatever the stamps say.

    :param options: Parsed options.
    :returns: The gate report (also written to <out>/trace_adherence.json).
    """
    spec_path = os.path.abspath(options.spec)
    spec_directory = os.path.dirname(spec_path)
    spec = tool_common.load_json(spec_path)
    traces_option = options.traces or spec.get(reference_traces.REQUIRE_TRACES_KEY)
    if not traces_option:
        raise tool_common.OptionsError("give --traces, or a spec with require_traces")
    traces_path = (os.path.abspath(options.traces) if options.traces
                   else os.path.normpath(os.path.join(spec_directory, traces_option)))
    model = options.model or (os.path.join(spec_directory, spec["model"]) if spec.get("model") else None)
    tool_common.load_model(model)
    objects = tool_common.resolve_objects(options.objects or spec.get("objects"))
    out_directory = os.path.abspath(options.out or os.path.join(spec_directory, "trace_adherence"))
    report = trace_gate(objects, traces_path, spec, out_directory, settings_from(spec, options), options.supersample,
                        measure_unstamped=True)
    report["report_json"] = tool_common.write_json(os.path.join(out_directory, "trace_adherence.json"), report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
