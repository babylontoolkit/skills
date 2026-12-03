"""
overlay_sheet -- the whole-silhouette check: every view's reference and model outlines on ONE sheet.

For each view the reference subject and the model (or a capture of it) are separated from their own border
background colours, so a capture may sit on a different solid colour than the reference. Each tile shows
the dimmed reference with the reference outline (amber) and the model outline (cyan), reference-only
regions shaded red (missing from the model) and model-only regions shaded blue (extra), and boxes round the
largest of them. The numbers per view: IoU, reference-only % and model-only % (of the reference area), and
the largest missing and extra regions (bounding box, area %, centroid), so an unbuilt region (a whole flank,
a wing) shows as a big reference-only blob instead of hiding in a close-up crop. Judge the whole shape in
every view on this sheet before any detail work.

Two ways to give the views (both may be combined):
  - image pairs from any locked camera, perspective included, same size and framing required:
      overlay-sheet --pair front=refs/front.png,captures/front.png [--pair ...] [--crop front=x0,y0,x1,y1]
  - the registered straight views of a stations spec, the model rendered through each (a view with "frame"
    uses that capture):
      overlay-sheet --spec refs/spec.json --model asset.blend
Then: --out sheet.png [--min-iou 0.9] [--background-tolerance 0.08] [--tile 480]. Writes the sheet and
<sheet>.json; exits 1 while any view's IoU is below --min-iou.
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
import tool_common  # noqa: E402

TOOL_NAME = "overlay-sheet"

DEFAULT_MINIMUM_IOU = 0.90
DEFAULT_TILE_PIXELS = 480

# Missing / extra regions smaller than this share of the reference area (percent) are not listed.
DEFAULT_MINIMUM_REGION_PERCENT = 0.5
MAXIMUM_LISTED_REGIONS = 5

# Drawing.
REFERENCE_OUTLINE_COLOR = (1.0, 0.78, 0.1)
MODEL_OUTLINE_COLOR = (0.1, 0.85, 1.0)
REFERENCE_ONLY_COLOR = (0.95, 0.2, 0.2)
MODEL_ONLY_COLOR = (0.25, 0.45, 1.0)
SHADE_STRENGTH = 0.6
# The reference outline is drawn wider and first, so where the outlines coincide both stay visible.
REFERENCE_OUTLINE_PIXELS = 4
MODEL_OUTLINE_PIXELS = 2
LEGEND = "AMBER REFERENCE  CYAN MODEL  RED MISSING (REFERENCE ONLY)  BLUE EXTRA (MODEL ONLY)"


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--pair", action="append", default=[], metavar="NAME=REFERENCE,CAPTURE",
                        help="a reference image and a capture of the model from the same locked camera")
    parser.add_argument("--crop", action="append", default=[], metavar="NAME=X0,Y0,X1,Y1",
                        help="crop box (pixels) for a named view; overrides the spec's")
    parser.add_argument("--spec", help="stations spec JSON: render the model through every registered view")
    parser.add_argument("--model", help="model for --spec (.blend .glb .gltf .fbx .obj); default the spec's")
    parser.add_argument("--objects", nargs="*", help="objects to render (default the spec's, else every visible mesh)")
    parser.add_argument("--out", required=True, help="sheet image to write (PNG); the JSON goes beside it")
    parser.add_argument("--min-iou", type=float, default=DEFAULT_MINIMUM_IOU)
    parser.add_argument("--background-tolerance", type=float, default=image_measure.DEFAULT_BACKGROUND_TOLERANCE)
    parser.add_argument("--min-region-percent", type=float, default=DEFAULT_MINIMUM_REGION_PERCENT,
                        help="smallest missing / extra region listed, percent of the reference area")
    parser.add_argument("--tile", type=int, default=DEFAULT_TILE_PIXELS, help="longest side of each tile, pixels")
    parser.add_argument("--supersample", type=int, default=ortho_views.DEFAULT_SUPERSAMPLE)
    return parser


def parse_crops(entries: list) -> dict:
    """`name=x0,y0,x1,y1` entries as {name: [x0, y0, x1, y1]}."""
    crops = {}
    for entry in entries:
        name, separator, box = entry.partition("=")
        values = box.split(",")
        if not separator or len(values) != 4:
            raise tool_common.OptionsError(f"--crop '{entry}': use name=x0,y0,x1,y1")
        crops[name] = [float(value) for value in values]
    return crops


def subject(rgba: np.ndarray, tolerance: float, crop) -> np.ndarray:
    """The subject mask of an image: border-colour background removed, then cropped."""
    return image_measure.apply_crop(image_measure.subject_mask(rgba, tolerance), crop)


def _regions(mask: np.ndarray, reference_area: float, minimum_percent: float) -> list:
    """The largest regions of a difference mask, as percentages of the reference area."""
    minimum_pixels = max(1, int(np.ceil(minimum_percent / 100.0 * reference_area)))
    listed = []
    for region in image_measure.component_regions(mask, minimum_pixels)[:MAXIMUM_LISTED_REGIONS]:
        listed.append({"bbox": region["bbox"], "centroid": region["centroid"], "area_px": region["area_px"],
                       "area_percent": round(100.0 * region["area_px"] / reference_area, 2)})
    return listed


def compare(reference: np.ndarray, model: np.ndarray, minimum_region_percent: float) -> dict:
    """
    Compares two silhouettes of the same framing.

    :param reference: Reference subject mask.
    :param model: Model / capture subject mask.
    :param minimum_region_percent: Smallest region listed, percent of the reference area.
    :returns: {"iou", "reference_only_percent", "model_only_percent", "missing_regions", "extra_regions"}.
    """
    reference_area = float(reference.sum())
    if reference_area == 0:
        raise ValueError("the reference holds no subject")
    missing, extra = reference & ~model, model & ~reference
    return {"iou": round(float((reference & model).sum()) / float((reference | model).sum()), 4),
            "reference_only_percent": round(100.0 * float(missing.sum()) / reference_area, 2),
            "model_only_percent": round(100.0 * float(extra.sum()) / reference_area, 2),
            "missing_regions": _regions(missing, reference_area, minimum_region_percent),
            "extra_regions": _regions(extra, reference_area, minimum_region_percent)}


def draw_tile(reference_rgba: np.ndarray, reference: np.ndarray, model: np.ndarray, numbers: dict,
              tile_pixels: int) -> np.ndarray:
    """The view's evidence picture at tile size: shading, both outlines and boxes round the listed regions."""
    height, width = reference.shape
    scale = evidence_sheet.fit_scale(height, width, tile_pixels)
    tile_height, tile_width = max(1, round(height * scale)), max(1, round(width * scale))
    picture = evidence_sheet.dimmed(evidence_sheet.resize(reference_rgba, tile_height, tile_width))
    small_reference = evidence_sheet.resize_mask(reference, tile_height, tile_width)
    small_model = evidence_sheet.resize_mask(model, tile_height, tile_width)
    evidence_sheet.tint(picture, small_reference & ~small_model, REFERENCE_ONLY_COLOR, SHADE_STRENGTH)
    evidence_sheet.tint(picture, small_model & ~small_reference, MODEL_ONLY_COLOR, SHADE_STRENGTH)
    evidence_sheet.draw_mask_outline(picture, small_reference, REFERENCE_OUTLINE_COLOR, REFERENCE_OUTLINE_PIXELS)
    evidence_sheet.draw_mask_outline(picture, small_model, MODEL_OUTLINE_COLOR, MODEL_OUTLINE_PIXELS)
    for key, color in (("missing_regions", REFERENCE_ONLY_COLOR), ("extra_regions", MODEL_ONLY_COLOR)):
        for region in numbers[key]:
            evidence_sheet.draw_box(picture, [value * scale for value in region["bbox"]], color, 1)
    return picture


def tile_label(name: str, numbers: dict, passed: bool) -> list:
    """The tile's label lines: name, numbers, verdict and the largest missing region."""
    lines = [name, f"IOU {numbers['iou']:.3f}  REF-ONLY {numbers['reference_only_percent']:.1f}%  "
                   f"MODEL-ONLY {numbers['model_only_percent']:.1f}%", evidence_sheet.verdict(passed)]
    if numbers["missing_regions"]:
        largest = numbers["missing_regions"][0]
        lines.append((f"LARGEST MISSING {largest['area_percent']:.1f}% AT {largest['bbox']}", REFERENCE_ONLY_COLOR))
    return lines


def _pair_views(options, crops: dict) -> list:
    """Views from --pair: (name, reference RGBA, reference mask, model mask, source paths)."""
    views = []
    for entry in options.pair:
        name, separator, paths = entry.partition("=")
        files = paths.split(",")
        if not separator or len(files) != 2:
            raise tool_common.OptionsError(f"--pair '{entry}': use name=reference.png,capture.png")
        reference_rgba, capture_rgba = (tool_common.load_image(path) for path in files)
        if reference_rgba.shape[:2] != capture_rgba.shape[:2]:
            raise ValueError(f"pair '{name}': the capture is {capture_rgba.shape[1]}x{capture_rgba.shape[0]}, the "
                             f"reference {reference_rgba.shape[1]}x{reference_rgba.shape[0]}; capture with the same "
                             "camera, size and framing")
        crop = crops.get(name)
        views.append((name, reference_rgba, subject(reference_rgba, options.background_tolerance, crop),
                      subject(capture_rgba, options.background_tolerance, crop),
                      {"reference": os.path.abspath(files[0]), "capture": os.path.abspath(files[1])}))
    return views


def _spec_views(options, crops: dict, render_directory: str) -> list:
    """Views from --spec: each registered view's reference and the model rendered through it (or its frame)."""
    spec_path = os.path.abspath(options.spec)
    spec_directory = os.path.dirname(spec_path)
    spec = tool_common.load_json(spec_path)
    view_specs = spec.get("views") or []
    if not view_specs:
        raise ValueError("the spec has no views")
    needs_model = any(not view.get("frame") for view in view_specs)
    objects = []
    if needs_model:
        model = options.model or (spec.get("model") and os.path.join(spec_directory, spec["model"]))
        if not model:
            raise tool_common.OptionsError("--spec needs --model (or a spec 'model')")
        tool_common.load_model(model)
        objects = tool_common.resolve_objects(options.objects or spec.get("objects"))
    views = []
    for view in view_specs:
        name = view["name"]
        image = os.path.normpath(os.path.join(spec_directory, view["image"]))
        reference_rgba = tool_common.load_image(image)
        tolerance = float(view.get("background_tolerance", options.background_tolerance))
        crop = crops.get(name, view.get("crop"))
        if view.get("frame"):
            capture = os.path.normpath(os.path.join(spec_directory, view["frame"]))
            model_mask = subject(tool_common.load_image(capture), tolerance, crop)
        else:
            frame = ortho_views.frame_from_spec(view, reference_rgba.shape[1], reference_rgba.shape[0])
            capture = os.path.join(render_directory, f"{name}_silhouette.png")
            model_mask = image_measure.apply_crop(ortho_views.silhouette_mask(
                objects, view["view"], frame, capture, options.supersample), crop)
        views.append((f"{name} ({view['view']})", reference_rgba, subject(reference_rgba, tolerance, crop), model_mask,
                      {"reference": image, "capture": capture}))
    return views


def run(options) -> dict:
    """
    Compares every view and writes the sheet and its JSON.

    :param options: Parsed options.
    :returns: The tool result.
    """
    if not options.pair and not options.spec:
        raise tool_common.OptionsError("give --pair name=reference,capture (repeatable) and / or --spec with --model")
    crops = parse_crops(options.crop)
    out_path = os.path.abspath(options.out)
    render_directory = os.path.join(os.path.dirname(out_path), "overlay_renders")
    views = _pair_views(options, crops) + (_spec_views(options, crops, render_directory) if options.spec else [])
    results, tiles = [], []
    for name, reference_rgba, reference, model, sources in views:
        numbers = compare(reference, model, options.min_region_percent)
        passed = numbers["iou"] >= options.min_iou
        results.append({"name": name, **sources, **numbers, "pass": passed})
        tiles.append((tile_label(name, numbers, passed), draw_tile(reference_rgba, reference, model, numbers, options.tile)))
    sheet = evidence_sheet.compose_sheet(tiles, title_lines=[LEGEND])
    report = {"pass": all(result["pass"] for result in results), "min_iou": options.min_iou,
              "worst_iou": min(result["iou"] for result in results), "views": results,
              "sheet": tool_common.save_image(out_path, sheet)}
    report["report_json"] = tool_common.write_json(os.path.splitext(out_path)[0] + ".json", report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
