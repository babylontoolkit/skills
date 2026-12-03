"""
world_gate -- silhouette IoU at true world scale. The model is rendered through an orthographic camera
whose window is exactly the reference image's world window (from its pixels-per-metre and origin pixel),
so render and reference compare pixel for pixel: a model that is 3 cm too short or sits 2 cm off its axis
loses IoU instead of being re-centred away. Also reports the size ratio and centre offset of the two
silhouettes in metres, band widths top to bottom, and a diff image (grey both, red reference only,
blue model only).

IoU is a registration gate, not a shape gate: a part can be 10 % too fat and still score 0.9. Grade
shape with measure_stations.

    blender --background --factory-startup --python-exit-code 1 --python world_gate.py -- \
        --model model.blend --image refs/right.png --view right --pixels-per-metre 480 \
        --origin-pixel 512 700 [--crop l t r b] [--min-iou 0.9] [--out evidence/]
    ... --python world_gate.py -- --spec stations_spec.json      (every view of a stations spec)

A spec with "require_traces": "traces.json" first runs the trace gate: every gated object must carry the
`bt_traces` stamp of that file's current contents (construction_kit.stamp_traces), or the gate fails
without rendering; stamped objects must then follow the traced outlines (and the curves the spec's
"trace_adherence" lists), measured by trace_adherence, or the gate fails before the IoU is measured.

Portions adapted from majidmanzarpour/blender-game-skills (mirrored as Godsified/blender-game-skills-for-claude,
skills/blender-image-to-3d/scripts/world_gate.py) -- Copyright (c) 2026 Majid Manzarpour, MIT License:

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

Changes from the original: any named straight view (top and bottom included, not only horizontal
azimuths); the reference mask uses border-connected background separation instead of a corner-colour
threshold that also removed light details inside the subject; an empty reference and a one-row subject
no longer crash the band measurement; a crop box; size ratio and centre offset in metres; the gate's
pass / fail is the exit code instead of always exiting 0.
"""
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import numpy as np  # noqa: E402

import image_measure  # noqa: E402
import ortho_views  # noqa: E402
import tool_common  # noqa: E402
import trace_adherence  # noqa: E402

TOOL_NAME = "world-gate"

DEFAULT_MINIMUM_IOU = 0.90
DEFAULT_BANDS = 10

# Diff image colours: neither, both, reference only, model only.
DIFF_BACKGROUND = (0.16, 0.16, 0.16)
DIFF_BOTH = (0.59, 0.59, 0.59)
DIFF_REFERENCE_ONLY = (0.90, 0.24, 0.24)
DIFF_MODEL_ONLY = (0.24, 0.43, 0.94)


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--spec", help="stations spec JSON: gate every view in it")
    parser.add_argument("--model", help="model (.blend .glb .gltf .fbx .obj)")
    parser.add_argument("--objects", nargs="*", help="objects to render (default every visible mesh)")
    parser.add_argument("--image", help="reference image of one straight view")
    parser.add_argument("--view", choices=sorted(ortho_views.VIEW_AXES), help="the view the image shows")
    parser.add_argument("--name", help="evidence name (default: the view)")
    parser.add_argument("--pixels-per-metre", type=float)
    parser.add_argument("--origin-pixel", type=float, nargs=2, metavar=("COLUMN", "ROW"),
                        help="pixel where the world origin projects (axis column, ground row)")
    parser.add_argument("--crop", type=float, nargs=4, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    parser.add_argument("--background-tolerance", type=float, default=image_measure.DEFAULT_BACKGROUND_TOLERANCE)
    parser.add_argument("--min-iou", type=float, default=DEFAULT_MINIMUM_IOU)
    parser.add_argument("--bands", type=int, default=DEFAULT_BANDS)
    parser.add_argument("--supersample", type=int, default=ortho_views.DEFAULT_SUPERSAMPLE)
    parser.add_argument("--out", help="evidence folder (default: <image or spec folder>/world_gate)")
    return parser


def band_width_differences(reference: np.ndarray, model: np.ndarray, bands: int) -> list:
    """
    Width difference (model minus reference, as a fraction of the reference subject's height) at the
    middle row of each of `bands` horizontal bands, top to bottom.

    :param reference: Reference mask.
    :param model: Model mask.
    :param bands: Number of bands.
    :returns: List of fractions; None for a band row the reference does not cover.
    """
    rows = np.flatnonzero(reference.any(axis=1))
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    subject_height = max(1, bottom - top)
    differences = []
    for band in range(bands):
        row = top + (band + 0.5) * subject_height / bands
        reference_extent = image_measure.extent_along_row(reference, row)
        model_extent = image_measure.extent_along_row(model, row)
        if reference_extent is None:
            differences.append(None)
            continue
        model_width = 0.0 if model_extent is None else model_extent[1] - model_extent[0]
        differences.append(round((model_width - (reference_extent[1] - reference_extent[0])) / subject_height, 4))
    return differences


def _registration(reference: np.ndarray, model: np.ndarray, pixels_per_metre: float) -> dict:
    """Size ratio (model / reference) and centre offset in metres of the two silhouettes' bounding boxes."""
    reference_bounds = image_measure.subject_bounds(reference)
    model_bounds = image_measure.subject_bounds(model)
    if model_bounds is None:
        return {"model_visible": False}
    reference_size = np.array([reference_bounds[2] - reference_bounds[0], reference_bounds[3] - reference_bounds[1]])
    model_size = np.array([model_bounds[2] - model_bounds[0], model_bounds[3] - model_bounds[1]])
    reference_center = np.array([reference_bounds[0] + reference_bounds[2], reference_bounds[1] + reference_bounds[3]]) / 2
    model_center = np.array([model_bounds[0] + model_bounds[2], model_bounds[1] + model_bounds[3]]) / 2
    offset = (model_center - reference_center) / pixels_per_metre
    return {"model_visible": True,
            "width_ratio": round(float(model_size[0] / reference_size[0]), 4),
            "height_ratio": round(float(model_size[1] / reference_size[1]), 4),
            "center_offset_right_m": round(float(offset[0]), 4),
            "center_offset_up_m": round(float(-offset[1]), 4)}


def gate_view(view_spec: dict, objects: list, out_directory: str, options) -> dict:
    """
    Renders and gates one view.

    :param view_spec: {"name", "view", "image", "pixels_per_metre", "origin_pixel", optional "crop",
        "background_tolerance"} with an absolute image path.
    :param objects: Model objects.
    :param out_directory: Evidence folder.
    :param options: Parsed options (min_iou, bands, supersample).
    :returns: The view's result.
    """
    reference_rgba = tool_common.load_image(view_spec["image"])
    height, width = reference_rgba.shape[:2]
    frame = ortho_views.frame_from_spec(view_spec, width, height)
    crop = view_spec.get("crop")
    reference = image_measure.apply_crop(
        image_measure.subject_mask(reference_rgba, float(view_spec.get("background_tolerance", image_measure.DEFAULT_BACKGROUND_TOLERANCE))), crop)
    if not reference.any():
        raise ValueError(f"view '{view_spec['name']}': no subject found in {view_spec['image']}")
    name = view_spec["name"]
    model = image_measure.apply_crop(ortho_views.silhouette_mask(
        objects, view_spec["view"], frame, os.path.join(out_directory, f"silhouette_{name}.png"), options.supersample), crop)
    intersection, union = float((reference & model).sum()), float((reference | model).sum())
    reference_area = float(reference.sum())
    diff = np.empty((height, width, 3), dtype=np.float32)
    diff[:] = DIFF_BACKGROUND
    diff[reference & model] = DIFF_BOTH
    diff[reference & ~model] = DIFF_REFERENCE_ONLY
    diff[~reference & model] = DIFF_MODEL_ONLY
    iou = round(intersection / max(1.0, union), 4)
    return {"name": name, "view": view_spec["view"], "image": view_spec["image"], "iou": iou,
            "pass": iou >= options.min_iou,
            "reference_only_percent": round(100.0 * float((reference & ~model).sum()) / reference_area, 2),
            "model_only_percent": round(100.0 * float((~reference & model).sum()) / reference_area, 2),
            "band_width_differences": band_width_differences(reference, model, options.bands),
            "registration": _registration(reference, model, frame.pixels_per_metre),
            "diff_image": tool_common.save_image(os.path.join(out_directory, f"diff_{name}.png"), diff)}


def _views_from_options(options) -> tuple:
    """The views to gate, the folder relative paths start from, the spec's model and the spec ({} without one)."""
    if options.spec:
        spec_path = os.path.abspath(options.spec)
        spec_directory = os.path.dirname(spec_path)
        spec = tool_common.load_json(spec_path)
        views = []
        for view in spec.get("views") or []:
            if view.get("frame"):
                continue
            views.append({**view, "image": os.path.normpath(os.path.join(spec_directory, view["image"]))})
        model = spec.get("model")
        return views, spec_directory, None if model is None else os.path.join(spec_directory, model), spec
    missing = [flag for flag, value in (("--image", options.image), ("--view", options.view),
                                        ("--pixels-per-metre", options.pixels_per_metre),
                                        ("--origin-pixel", options.origin_pixel)) if value is None]
    if missing:
        raise tool_common.OptionsError(f"give --spec, or all of {', '.join(missing)}")
    image = os.path.abspath(options.image)
    view = {"name": options.name or options.view, "view": options.view, "image": image,
            "pixels_per_metre": options.pixels_per_metre, "origin_pixel": options.origin_pixel,
            "crop": options.crop, "background_tolerance": options.background_tolerance}
    return [view], os.path.dirname(image), None, {}


def run(options) -> dict:
    """
    Gates every requested view.

    :param options: Parsed options.
    :returns: {"pass", "views": [...]}.
    """
    views, base_directory, spec_model, spec = _views_from_options(options)
    if not views:
        raise ValueError("no views to gate")
    tool_common.load_model(options.model or spec_model)
    objects = tool_common.resolve_objects(options.objects or spec.get("objects"))
    out_directory = os.path.abspath(options.out or os.path.join(base_directory, "world_gate"))
    trace_gate = trace_adherence.required_trace_gate(spec, base_directory, objects, out_directory, options.supersample)
    if trace_gate and not trace_gate["pass"]:
        report = {"pass": False, "message": trace_gate["message"], "trace_gate": trace_gate, "views": []}
        report["report_json"] = tool_common.write_json(os.path.join(out_directory, "world_gate.json"), report)
        return report
    results = [gate_view(view, objects, out_directory, options) for view in views]
    report = {"pass": all(result["pass"] for result in results), "min_iou": options.min_iou, "views": results}
    if trace_gate:
        report["trace_gate"] = trace_gate
    report["report_json"] = tool_common.write_json(os.path.join(out_directory, "world_gate.json"), report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
