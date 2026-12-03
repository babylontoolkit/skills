"""
view_consistency -- check that the reference views agree with each other before fitting anything to them.

Generated and hand-drawn view sheets rarely agree exactly: the side view's length differs from the top
view's, or the front view is a little taller than the side view. Fitting a model to views that disagree
makes every station argue with another one. This tool reads every view of a stations spec (the same
file measure_stations uses), converts each subject's extent into world metres with that view's own
pixels-per-metre and origin pixel, and compares every pair of views that shows the same world axis:
  - size along the shared axis, graded MATCH / CLOSE / WRONG like a station;
  - registration: where each view puts the subject's ends on that axis (a wrong origin pixel shows here);
  - optionally the brief's known dimensions ("known_dimensions": {"x": 1.2, "y": 2.4, "z": 0.8}).
Exits 1 while any size comparison is WRONG. Decide the split once, record why, and grade against it.

    blender --background --factory-startup --python-exit-code 1 --python view_consistency.py -- \
        --spec stations_spec.json [--out evidence/]

Idea credit: the view-inconsistency gate before fitting comes from RobLe3/cc-blender-skill (re-expressed,
no code copied).
"""
import itertools
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import image_measure  # noqa: E402
import ortho_views  # noqa: E402
import tool_common  # noqa: E402

TOOL_NAME = "view-consistency"

# Ends of the subject on a shared axis may differ by this much (metres) before registration is flagged.
DEFAULT_REGISTRATION_TOLERANCE = 0.01


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--spec", required=True, help="stations spec JSON (views with images and frames)")
    parser.add_argument("--registration-tolerance", type=float, default=DEFAULT_REGISTRATION_TOLERANCE,
                        help="metres the subject's ends may disagree between views")
    parser.add_argument("--out", help="where to write view_consistency.json (default: the spec's folder)")
    return parser


def view_extents(view_spec: dict, spec_directory: str) -> dict:
    """
    The subject's world interval along both of a view's image axes.

    :param view_spec: A view entry of the spec.
    :param spec_directory: Folder relative paths start from.
    :returns: {axis name: [minimum, maximum]} in metres.
    :raises ValueError: when the image holds no subject.
    """
    image_path = os.path.normpath(os.path.join(spec_directory, view_spec["image"]))
    rgba = tool_common.load_image(image_path)
    height, width = rgba.shape[:2]
    frame = ortho_views.frame_from_spec(view_spec, width, height)
    mask = image_measure.apply_crop(
        image_measure.subject_mask(rgba, float(view_spec.get("background_tolerance", image_measure.DEFAULT_BACKGROUND_TOLERANCE))), view_spec.get("crop"))
    bounds = image_measure.subject_bounds(mask)
    if bounds is None:
        raise ValueError(f"view '{view_spec['name']}': no subject found in {image_path}")
    basis = ortho_views.view_basis(view_spec["view"])
    extents = {}
    for image_axis, direction, pixels in (("right", basis.right, (bounds[0], bounds[2])),
                                          ("up", basis.up, (bounds[1], bounds[3]))):
        axis, sign = ortho_views.axis_of(direction)
        extents[axis] = sorted(round(ortho_views.pixel_to_coordinate(pixel, image_axis, frame, sign), 5)
                               for pixel in pixels)
    return extents


def compare_pair(first: tuple, second: tuple, axis: str, tolerance: float) -> dict:
    """
    Compares two views' extents on a shared axis.

    :param first: (view name, {axis: [min, max]}).
    :param second: (view name, {axis: [min, max]}).
    :param axis: The shared axis.
    :param tolerance: Registration tolerance in metres.
    :returns: Size grade plus the end offsets.
    """
    first_name, first_extents = first
    second_name, second_extents = second
    first_low, first_high = first_extents[axis]
    second_low, second_high = second_extents[axis]
    record = {"axis": axis, "views": [first_name, second_name],
              "sizes_m": [round(first_high - first_low, 5), round(second_high - second_low, 5)],
              "end_offsets_m": [round(second_low - first_low, 5), round(second_high - first_high, 5)]}
    record.update(image_measure.grade_delta(record["sizes_m"][0], record["sizes_m"][1]))
    record["registered"] = max(abs(offset) for offset in record["end_offsets_m"]) <= tolerance
    return record


def run(options) -> dict:
    """
    Compares every pair of views that shares a world axis, and each view against known dimensions.

    :param options: Parsed options.
    :returns: {"pass", "pairs", "known_dimensions", "views"}.
    """
    spec_path = os.path.abspath(options.spec)
    spec_directory = os.path.dirname(spec_path)
    spec = tool_common.load_json(spec_path)
    views = [(view["name"], view_extents(view, spec_directory)) for view in spec.get("views") or []]
    if len(views) < 2 and not spec.get("known_dimensions"):
        raise ValueError("need at least two views, or known_dimensions, to compare")
    pairs = []
    for first, second in itertools.combinations(views, 2):
        for axis in sorted(set(first[1]) & set(second[1])):
            pairs.append(compare_pair(first, second, axis, options.registration_tolerance))
    known = []
    for axis, size in (spec.get("known_dimensions") or {}).items():
        for name, extents in views:
            if axis in extents:
                measured = extents[axis][1] - extents[axis][0]
                known.append({"axis": axis, "view": name, "known_m": size, "measured_m": round(measured, 5),
                              **image_measure.grade_delta(float(size), measured)})
    wrong = [record for record in pairs + known if record["grade"] == "WRONG"]
    report = {"pass": not wrong, "pairs": pairs, "known_dimensions": known,
              "unregistered_pairs": [record for record in pairs if not record["registered"]],
              "views": {name: extents for name, extents in views}}
    out_directory = os.path.abspath(options.out or spec_directory)
    report["report_json"] = tool_common.write_json(os.path.join(out_directory, "view_consistency.json"), report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
