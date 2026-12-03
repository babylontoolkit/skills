"""
coverage_check -- prove that every region of the reference silhouette belongs to a part before building.

When an asset is split into parts (a body, a nose, flanks, pods), each part's region is drawn on the whole-
asset reference images in coverage.json. The union of the part regions must cover the subject's silhouette
(--min-coverage, 99 % of its pixels by default). Every UNCLAIMED region (a connected piece of silhouette no
part owns, above --min-region-percent of the silhouette) is listed with its bounding box and area, and so
is every overlap between two parts, so a region that belongs to no part (an unassigned flank) is found
before anyone builds, not after.

coverage.json (pixel coordinates of each reference image, row 0 at the top):
    {"views": {"<reference name, file name or stem>": {"parts": {
        "<part name>": [x0, y0, x1, y1]                 a box (right / bottom exclusive)
                     | [[x, y], [x, y], [x, y], ...]   a polygon
                     | [<box or polygon>, ...]         several regions
    }}}}

    node bt-blender.mjs coverage-check --reference refs/left.png [--reference top=refs/top.png ...]
        --parts coverage.json --out coverage.png [--crop left=x0,y0,x1,y1] [--min-coverage 99]
        [--background-tolerance 0.08] [--min-region-percent 0.1] [--tile 480]

The picture shows each part's region in its own colour, overlaps in white and unclaimed silhouette in solid
red; <out>.json has the numbers. Exits 1 while any view's coverage is below --min-coverage.
"""
import itertools
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import numpy as np  # noqa: E402

import evidence_sheet  # noqa: E402
import image_measure  # noqa: E402
import overlay_sheet  # noqa: E402
import tool_common  # noqa: E402

TOOL_NAME = "coverage-check"

DEFAULT_MINIMUM_COVERAGE_PERCENT = 99.0
DEFAULT_MINIMUM_REGION_PERCENT = 0.1
DEFAULT_TILE_PIXELS = 480

# Values in a box region, and per polygon point.
BOX_VALUES = 4
POINT_VALUES = 2
MINIMUM_POLYGON_POINTS = 3

# Drawing: part colours in order (red is kept for unclaimed silhouette), and how strongly each is laid on.
PART_COLORS = ((0.3, 0.7, 1.0), (0.4, 0.9, 0.4), (1.0, 0.8, 0.2), (0.8, 0.5, 1.0), (0.2, 0.9, 0.85),
               (1.0, 0.55, 0.2), (0.6, 0.8, 0.3), (0.95, 0.5, 0.8), (0.5, 0.6, 1.0), (0.85, 0.85, 0.5))
UNCLAIMED_COLOR = (1.0, 0.1, 0.1)
OVERLAP_COLOR = (1.0, 1.0, 1.0)
PART_STRENGTH = 0.45
UNCLAIMED_STRENGTH = 0.9
OVERLAP_STRENGTH = 0.5
OUTLINE_PIXELS = 2


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--reference", action="append", required=True, metavar="[NAME=]IMAGE",
                        help="a whole-asset reference image (repeatable)")
    parser.add_argument("--parts", required=True, help="coverage.json: each part's region per reference")
    parser.add_argument("--out", required=True, help="picture to write (PNG); the JSON goes beside it")
    parser.add_argument("--crop", action="append", default=[], metavar="NAME=X0,Y0,X1,Y1",
                        help="crop box (pixels) for a named reference")
    parser.add_argument("--min-coverage", type=float, default=DEFAULT_MINIMUM_COVERAGE_PERCENT,
                        help="percent of the silhouette the parts must cover")
    parser.add_argument("--min-region-percent", type=float, default=DEFAULT_MINIMUM_REGION_PERCENT,
                        help="smallest unclaimed region listed, percent of the silhouette")
    parser.add_argument("--background-tolerance", type=float, default=image_measure.DEFAULT_BACKGROUND_TOLERANCE)
    parser.add_argument("--tile", type=int, default=DEFAULT_TILE_PIXELS, help="longest side of each tile, pixels")
    return parser


def region_polygons(region) -> list:
    """
    A part's region as polygons.

    :param region: A box [x0, y0, x1, y1], a polygon [[x, y], ...], or a list of those.
    :returns: [(N, 2) arrays].
    :raises ValueError: for anything else.
    """
    if isinstance(region, list) and len(region) == BOX_VALUES and all(isinstance(value, (int, float)) for value in region):
        left, top, right, bottom = (float(value) for value in region)
        return [np.array([[left, top], [right, top], [right, bottom], [left, bottom]])]
    if (isinstance(region, list) and len(region) >= MINIMUM_POLYGON_POINTS
            and all(isinstance(point, list) and len(point) == POINT_VALUES
                    and all(isinstance(value, (int, float)) for value in point) for point in region)):
        return [np.array(region, dtype=np.float64)]
    if isinstance(region, list) and region and all(isinstance(item, list) for item in region):
        return [polygon for item in region for polygon in region_polygons(item)]
    raise ValueError(f"a part region must be a box [x0, y0, x1, y1], a polygon [[x, y], ...] or a list of them: {region}")


def _references(entries: list) -> list:
    """--reference entries as (name, path, the keys a coverage.json view may use for it)."""
    references = []
    for entry in entries:
        name, separator, path = entry.partition("=")
        if not separator:
            name, path = os.path.splitext(os.path.basename(entry))[0], entry
        keys = {name, path, os.path.basename(path), os.path.splitext(os.path.basename(path))[0]}
        references.append((name, os.path.abspath(path), keys))
    return references


def check_view(name: str, rgba: np.ndarray, parts: dict, crop, options) -> tuple:
    """
    Checks one reference: coverage, unclaimed regions, overlaps, and its picture.

    :returns: (the view's result, its tile picture).
    """
    height, width = rgba.shape[:2]
    silhouette = overlay_sheet.subject(rgba, options.background_tolerance, crop)
    area = float(silhouette.sum())
    if area == 0:
        raise ValueError(f"reference '{name}' holds no subject")
    masks = {}
    for part, region in parts.items():
        mask = np.zeros((height, width), dtype=bool)
        for polygon in region_polygons(region):
            mask |= image_measure.fill_polygon(height, width, polygon)
        masks[part] = mask
    claimed = np.zeros((height, width), dtype=bool)
    for mask in masks.values():
        claimed |= mask
    unclaimed = silhouette & ~claimed
    minimum_pixels = max(1, int(np.ceil(options.min_region_percent / 100.0 * area)))
    unclaimed_regions = [{"bbox": region["bbox"], "centroid": region["centroid"], "area_px": region["area_px"],
                          "area_percent": round(100.0 * region["area_px"] / area, 2)}
                         for region in image_measure.component_regions(unclaimed, minimum_pixels)]
    overlaps = []
    for first, second in itertools.combinations(masks, 2):
        shared = int((masks[first] & masks[second] & silhouette).sum())
        if shared:
            overlaps.append({"parts": [first, second], "area_px": shared, "area_percent": round(100.0 * shared / area, 2)})
    part_reports = {part: {"silhouette_percent": round(100.0 * float((mask & silhouette).sum()) / area, 2),
                           "outside_silhouette_percent": round(100.0 * float((mask & ~silhouette).sum()) / max(1.0, float(mask.sum())), 2)}
                    for part, mask in masks.items()}
    coverage = round(100.0 * float((silhouette & claimed).sum()) / area, 2)
    passed = coverage >= options.min_coverage
    result = {"name": name, "coverage_percent": coverage, "unclaimed_percent": round(100.0 - coverage, 2),
              "pass": passed, "unclaimed_regions": unclaimed_regions, "overlaps": overlaps, "parts": part_reports}
    return result, draw_tile(rgba, silhouette, masks, unclaimed, parts, options.tile)


def draw_tile(rgba: np.ndarray, silhouette: np.ndarray, masks: dict, unclaimed: np.ndarray, parts: dict,
              tile_pixels: int) -> np.ndarray:
    """Each part's region in its colour, overlaps in white, unclaimed silhouette in red, part names on top."""
    height, width = silhouette.shape
    scale = evidence_sheet.fit_scale(height, width, tile_pixels)
    tile_height, tile_width = max(1, round(height * scale)), max(1, round(width * scale))
    picture = evidence_sheet.dimmed(evidence_sheet.resize(rgba, tile_height, tile_width))
    small_silhouette = evidence_sheet.resize_mask(silhouette, tile_height, tile_width)
    coverage_count = np.zeros((tile_height, tile_width), dtype=np.int32)
    for index, (part, mask) in enumerate(masks.items()):
        small = evidence_sheet.resize_mask(mask, tile_height, tile_width)
        coverage_count += small
        color = PART_COLORS[index % len(PART_COLORS)]
        evidence_sheet.tint(picture, small & small_silhouette, color, PART_STRENGTH)
        for polygon in region_polygons(parts[part]):
            image_measure.draw_polyline(picture, polygon * scale, color, OUTLINE_PIXELS)
    evidence_sheet.tint(picture, (coverage_count > 1) & small_silhouette, OVERLAP_COLOR, OVERLAP_STRENGTH)
    evidence_sheet.tint(picture, evidence_sheet.resize_mask(unclaimed, tile_height, tile_width), UNCLAIMED_COLOR,
                        UNCLAIMED_STRENGTH)
    for index, part in enumerate(masks):
        polygons = region_polygons(parts[part])
        center = np.concatenate(polygons).mean(axis=0) * scale
        text_width, text_height = evidence_sheet.text_size(part)
        evidence_sheet.draw_text(picture, part, int(center[0] - text_width / 2), int(center[1] - text_height / 2),
                                 PART_COLORS[index % len(PART_COLORS)])
    return picture


def run(options) -> dict:
    """
    Checks every reference against its parts and writes the picture and the JSON.

    :param options: Parsed options.
    :returns: The tool result.
    """
    crops = overlay_sheet.parse_crops(options.crop)
    views = (tool_common.load_json(options.parts).get("views") or {})
    if not views:
        raise ValueError(f"{options.parts} has no views")
    results, tiles, matched = [], [], set()
    for name, path, keys in _references(options.reference):
        key = next((candidate for candidate in views if candidate in keys), None)
        if key is None:
            raise ValueError(f"coverage.json has no parts for reference '{name}' (use one of {sorted(keys)} as its key)")
        matched.add(key)
        parts = views[key].get("parts") or {}
        if not parts:
            raise ValueError(f"coverage.json view '{key}' has no parts")
        result, tile = check_view(name, tool_common.load_image(path), parts, crops.get(name), options)
        result["reference"] = path
        results.append(result)
        unclaimed = result["unclaimed_regions"]
        lines = [name, f"COVERAGE {result['coverage_percent']:.1f}%  UNCLAIMED {result['unclaimed_percent']:.1f}%  "
                       f"OVERLAPS {len(result['overlaps'])}", evidence_sheet.verdict(result["pass"])]
        if unclaimed:
            lines.append((f"LARGEST UNCLAIMED {unclaimed[0]['area_percent']:.1f}% AT {unclaimed[0]['bbox']}", UNCLAIMED_COLOR))
        tiles.append((lines, tile))
    unused = sorted(set(views) - matched)
    out_path = os.path.abspath(options.out)
    report = {"pass": all(result["pass"] for result in results), "min_coverage_percent": options.min_coverage,
              "views": results, "unused_coverage_views": unused,
              "picture": tool_common.save_image(out_path, evidence_sheet.compose_sheet(
                  tiles, title_lines=["EACH PART IN ITS COLOUR  WHITE OVERLAP  RED UNCLAIMED"]))}
    report["report_json"] = tool_common.write_json(os.path.splitext(out_path)[0] + ".json", report)
    return report


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
