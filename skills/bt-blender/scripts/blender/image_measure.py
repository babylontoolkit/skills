"""
Image measurement for bt-blender: subject masks, silhouette extents, line and circle fits, luminance ramps,
station grading and simple drawing for evidence images.

Pure numpy: no bpy import, so it is cheap to import from any tool. Every image array here is in image order:
row 0 is the TOP of the image and column 0 its left edge, the way image editors report pixel positions.
A continuous pixel coordinate (column, row) has pixel (i, j) covering [i, i + 1) x [j, j + 1), so pixel
centres sit at +0.5.
"""
import numpy as np

# Station grading bands (percent of the reference value) and the absolute allowance, in metres.
MATCH_PERCENT = 3.0
CLOSE_PERCENT = 6.0
MATCH_ABSOLUTE_METRES = 0.01

# Corner radii are graded against their own tolerance: a radius fit is noisier than a width.
RADIUS_TOLERANCE_PERCENT = 15.0

# The border flood fill runs on a grid whose long side is at most this many cells.
FLOOD_GRID_LONG_SIDE = 512

# Share of the image's short side sampled along each border to find the background colour.
BORDER_SAMPLE_FRACTION = 0.02

# Rec. 709 luminance weights.
LUMINANCE_WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)

# A corner fit needs at least this many arc points to mean anything.
MINIMUM_ARC_POINTS = 5

# Gauss-Newton refinement steps for the geometric circle fit.
CIRCLE_REFINE_STEPS = 25

# Profile points closer than this to a fitted flat (in pixels) belong to the flat, not to the corner arc.
FLAT_TOLERANCE_PIXELS = 1.0

# Share of a corner region, measured from its inner edges, used to fit the two flats beside the arc.
FLAT_SAMPLE_FRACTION = 0.3

# A luminance ramp ends where the deviation from the plateau falls below this share of its largest value.
RAMP_END_FRACTION = 0.1

# Rows whose largest luminance deviation is below this carry no usable shading.
MINIMUM_RAMP_CONTRAST = 0.04

# Central share of a span used as the luminance plateau.
PLATEAU_FRACTION = 0.3

# How far (0..1 per channel) a pixel may differ from the border colour and still count as background.
DEFAULT_BACKGROUND_TOLERANCE = 0.08

# A luminance ramp needs at least this many subject columns in its row.
MINIMUM_RAMP_COLUMNS = 8

# Drawn circles: at least this many segments, and this many per pixel of radius.
CIRCLE_MINIMUM_SEGMENTS = 16
CIRCLE_SEGMENTS_PER_PIXEL = 8

# Numeric guards: smallest length or size treated as non-zero, the circle refinement's convergence step,
# the smallest luminance change treated as a ramp, and a denominator offset for horizontal edges.
NUMERIC_FLOOR = 1e-12
CIRCLE_CONVERGENCE = 1e-9
MINIMUM_RAMP_TOTAL = 1e-6
DIVISION_GUARD = 1e-30


def linear_to_srgb(values: np.ndarray) -> np.ndarray:
    """
    Applies the sRGB transfer curve: linear light to display-encoded values.

    :param values: Linear values in 0..1 (any shape).
    :returns: sRGB-encoded values in 0..1, same shape, float32.
    """
    clipped = np.clip(values, 0.0, 1.0).astype(np.float32)
    return np.where(clipped <= 0.0031308, clipped * 12.92, 1.055 * np.power(clipped, 1.0 / 2.4) - 0.055)


def luminance(rgba: np.ndarray) -> np.ndarray:
    """
    Converts an RGB or RGBA image to luminance.

    :param rgba: float array (height, width, 3 or 4).
    :returns: float32 array (height, width).
    """
    return (rgba[:, :, :3] * LUMINANCE_WEIGHTS).sum(axis=2).astype(np.float32)


def erode(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    """
    Shrinks a boolean mask by one pixel per iteration (4-neighbourhood).

    :param mask: Boolean (height, width).
    :param iterations: How many pixels to remove from every edge.
    :returns: The eroded mask.
    """
    result = mask.copy()
    for _ in range(iterations):
        shrunk = result.copy()
        shrunk[1:, :] &= result[:-1, :]
        shrunk[:-1, :] &= result[1:, :]
        shrunk[:, 1:] &= result[:, :-1]
        shrunk[:, :-1] &= result[:, 1:]
        result = shrunk
    return result


def dilate(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    """
    Grows a boolean mask by one pixel per iteration (4-neighbourhood).

    :param mask: Boolean (height, width).
    :param iterations: How many pixels to add to every edge.
    :returns: The dilated mask.
    """
    result = mask.copy()
    for _ in range(iterations):
        grown = result.copy()
        grown[1:, :] |= result[:-1, :]
        grown[:-1, :] |= result[1:, :]
        grown[:, 1:] |= result[:, :-1]
        grown[:, :-1] |= result[:, 1:]
        result = grown
    return result


def _block_reduce(mask: np.ndarray, factor: int) -> np.ndarray:
    """Downsamples a boolean mask by an integer factor; a cell is set when most of its pixels are."""
    height, width = mask.shape
    padded_height = -(-height // factor) * factor
    padded_width = -(-width // factor) * factor
    padded = np.zeros((padded_height, padded_width), dtype=np.float32)
    padded[:height, :width] = mask
    blocks = padded.reshape(padded_height // factor, factor, padded_width // factor, factor)
    return blocks.mean(axis=(1, 3)) > 0.5


def connected_to_border(candidates: np.ndarray) -> np.ndarray:
    """
    Flood-fills from the image border through candidate pixels. Runs on a reduced grid for speed, then
    widens the result by one reduced cell so it reaches every full-resolution edge pixel.

    :param candidates: Boolean (height, width): pixels the fill may pass through.
    :returns: Boolean (height, width): the candidates reachable from the border.
    """
    height, width = candidates.shape
    factor = max(1, int(np.ceil(max(height, width) / FLOOD_GRID_LONG_SIDE)))
    passable = _block_reduce(candidates, factor)
    reached = np.zeros_like(passable)
    reached[0, :], reached[-1, :] = passable[0, :], passable[-1, :]
    reached[:, 0] |= passable[:, 0]
    reached[:, -1] |= passable[:, -1]
    while True:
        grown = dilate(reached) & passable
        if np.array_equal(grown, reached):
            break
        reached = grown
    reached = dilate(reached)
    full = np.repeat(np.repeat(reached, factor, axis=0), factor, axis=1)[:height, :width]
    return candidates & full


def subject_mask(rgba: np.ndarray, background_tolerance: float = DEFAULT_BACKGROUND_TOLERANCE,
                 remove_specks: bool = True) -> np.ndarray:
    """
    Separates the subject from its background. A transparent image uses its alpha. Otherwise the background
    colour is the median of the image border, and only background-coloured pixels connected to the border
    count as background, so light details enclosed by the subject (logos, highlights) stay subject.

    :param rgba: float array (height, width, 4), values 0..1.
    :param background_tolerance: Largest per-channel difference (0..1) from the background colour that
        still counts as background.
    :param remove_specks: Open the mask (erode, then dilate) to drop single-pixel noise. The opening also
        nicks every convex corner by one pixel, so a tracer that keeps only the largest region turns it off.
    :returns: Boolean (height, width), True on the subject.
    """
    alpha = rgba[:, :, 3]
    if alpha.min() < 0.5:
        return alpha > 0.5
    mask = ~connected_to_border(background_like(rgba, background_tolerance))
    # An opening removes single-pixel specks of noise without moving the outline.
    return dilate(erode(mask)) if remove_specks else mask


def background_like(rgba: np.ndarray, background_tolerance: float = DEFAULT_BACKGROUND_TOLERANCE) -> np.ndarray:
    """
    Pixels that look like the background, wherever they are: transparent pixels of an image with alpha, or
    else pixels within the tolerance of the border colour (the median of the image border). Inside a subject
    these are openings, or light details the same colour as the background.

    :param rgba: float array (height, width, 4), values 0..1.
    :param background_tolerance: Largest per-channel difference (0..1) from the border colour.
    :returns: Boolean (height, width).
    """
    alpha = rgba[:, :, 3]
    if alpha.min() < 0.5:
        return alpha <= 0.5
    height, width = alpha.shape
    border = max(2, int(min(width, height) * BORDER_SAMPLE_FRACTION))
    strips = np.concatenate((rgba[:border, :, :3].reshape(-1, 3), rgba[-border:, :, :3].reshape(-1, 3),
                             rgba[:, :border, :3].reshape(-1, 3), rgba[:, -border:, :3].reshape(-1, 3)))
    background = np.median(strips, axis=0)
    return np.abs(rgba[:, :, :3] - background).max(axis=2) <= background_tolerance


def apply_crop(mask: np.ndarray, crop) -> np.ndarray:
    """
    Clears everything outside a crop box, so labels, rulers and floor lines outside it are ignored.

    :param mask: Boolean (height, width).
    :param crop: [left, top, right, bottom] in pixels (right / bottom exclusive), or None for no crop.
    :returns: A cropped copy of the mask, same shape.
    """
    if crop is None:
        return mask.copy()
    left, top, right, bottom = (int(round(value)) for value in crop)
    cropped = np.zeros_like(mask)
    cropped[max(0, top):bottom, max(0, left):right] = mask[max(0, top):bottom, max(0, left):right]
    return cropped


def subject_bounds(mask: np.ndarray):
    """
    Bounding box of the subject in continuous pixel coordinates.

    :param mask: Boolean (height, width).
    :returns: (left, top, right, bottom) with right / bottom exclusive, or None for an empty mask.
    """
    columns = np.flatnonzero(mask.any(axis=0))
    rows = np.flatnonzero(mask.any(axis=1))
    if columns.size == 0:
        return None
    return float(columns[0]), float(rows[0]), float(columns[-1] + 1), float(rows[-1] + 1)


def extent_along_row(mask: np.ndarray, row: float):
    """
    The subject's horizontal extent on one image row.

    :param mask: Boolean (height, width).
    :param row: Continuous row coordinate; the pixel row containing it is read.
    :returns: (first column, end column) continuous (end exclusive), or None when the row is empty or
        outside the image.
    """
    index = int(np.floor(row))
    if index < 0 or index >= mask.shape[0]:
        return None
    columns = np.flatnonzero(mask[index])
    if columns.size == 0:
        return None
    return float(columns[0]), float(columns[-1] + 1)


def extent_along_column(mask: np.ndarray, column: float):
    """
    The subject's vertical extent on one image column.

    :param mask: Boolean (height, width).
    :param column: Continuous column coordinate; the pixel column containing it is read.
    :returns: (first row, end row) continuous (end exclusive), or None when the column is empty or outside.
    """
    return extent_along_row(mask.T, column)


def grade_delta(reference_metres: float, model_metres: float) -> dict:
    """
    Grades a model measurement against the reference: MATCH within 3 % or 1 cm, CLOSE within 6 %,
    WRONG beyond.

    :param reference_metres: The reference value, in metres.
    :param model_metres: The model value, in metres.
    :returns: {"delta_m", "delta_percent", "grade"}; the delta is model minus reference.
    """
    delta = model_metres - reference_metres
    percent = 100.0 * delta / reference_metres if abs(reference_metres) > NUMERIC_FLOOR else float("inf")
    if abs(percent) <= MATCH_PERCENT or abs(delta) <= MATCH_ABSOLUTE_METRES:
        grade = "MATCH"
    elif abs(percent) <= CLOSE_PERCENT:
        grade = "CLOSE"
    else:
        grade = "WRONG"
    return {"delta_m": round(delta, 5), "delta_percent": round(percent, 2), "grade": grade}


def grade_radius(reference_metres: float, model_metres: float) -> dict:
    """
    Grades a corner radius: MATCH within 15 % of the reference radius, WRONG beyond.

    :param reference_metres: Reference radius in metres.
    :param model_metres: Model radius in metres.
    :returns: {"delta_m", "delta_percent", "grade"}.
    """
    delta = model_metres - reference_metres
    percent = 100.0 * delta / reference_metres if reference_metres > NUMERIC_FLOOR else float("inf")
    grade = "MATCH" if abs(percent) <= RADIUS_TOLERANCE_PERCENT else "WRONG"
    return {"delta_m": round(delta, 5), "delta_percent": round(percent, 2), "grade": grade}


def fit_line(points: np.ndarray):
    """
    Total-least-squares line through 2D points.

    :param points: (N, 2) array, N >= 2.
    :returns: (point on the line, unit direction), both (2,) arrays.
    """
    centroid = points.mean(axis=0)
    _, _, axes = np.linalg.svd(points - centroid)
    return centroid, axes[0]


def distance_to_line(points: np.ndarray, line_point: np.ndarray, line_direction: np.ndarray) -> np.ndarray:
    """
    Perpendicular distance of 2D points from a line.

    :param points: (N, 2) array.
    :param line_point: A point on the line.
    :param line_direction: The line's unit direction.
    :returns: (N,) distances.
    """
    offsets = points - line_point
    return np.abs(offsets[:, 0] * line_direction[1] - offsets[:, 1] * line_direction[0])


def fit_circle(points: np.ndarray) -> dict:
    """
    Fits a circle to 2D points: an algebraic (Kasa) fit as the start, refined by Gauss-Newton on the
    geometric distance. The algebraic fit alone under-estimates the radius of a partial arc.

    :param points: (N, 2) array, N >= 3, not all on one line.
    :returns: {"center": (x, y), "radius", "rms"} in the points' units.
    :raises ValueError: when fewer than three points are given.
    """
    if len(points) < 3:
        raise ValueError("a circle fit needs at least three points")
    x, y = points[:, 0], points[:, 1]
    design = np.column_stack((x, y, np.ones_like(x)))
    solution, *_ = np.linalg.lstsq(design, -(x * x + y * y), rcond=None)
    center = np.array([-solution[0] / 2.0, -solution[1] / 2.0])
    radius = float(np.sqrt(max(center @ center - solution[2], NUMERIC_FLOOR)))
    for _ in range(CIRCLE_REFINE_STEPS):
        offsets = points - center
        distances = np.maximum(np.linalg.norm(offsets, axis=1), NUMERIC_FLOOR)
        residuals = distances - radius
        jacobian = np.column_stack((-offsets[:, 0] / distances, -offsets[:, 1] / distances, -np.ones_like(x)))
        step, *_ = np.linalg.lstsq(jacobian, -residuals, rcond=None)
        center = center + step[:2]
        radius = radius + float(step[2])
        if np.abs(step).max() < CIRCLE_CONVERGENCE:
            break
    rms = float(np.sqrt(np.mean((np.linalg.norm(points - center, axis=1) - radius) ** 2)))
    return {"center": (float(center[0]), float(center[1])), "radius": abs(radius), "rms": rms}


def _top_profile(mask: np.ndarray, columns: np.ndarray) -> np.ndarray:
    """(column centre, top edge row) for every given column that holds subject pixels."""
    points = []
    for column in columns:
        rows = np.flatnonzero(mask[:, column])
        if rows.size:
            points.append((column + 0.5, float(rows[0])))
    return np.array(points, dtype=np.float64).reshape(-1, 2)


def _right_profile(mask: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """(right edge column, row centre) for every given row that holds subject pixels."""
    points = []
    for row in rows:
        columns = np.flatnonzero(mask[row])
        if columns.size:
            points.append((float(columns[-1] + 1), row + 0.5))
    return np.array(points, dtype=np.float64).reshape(-1, 2)


def _top_right_corner(mask: np.ndarray, region) -> dict:
    """Corner fit for the top-right corner of a mask; see corner_radius for the contract."""
    left, top, right, bottom = (int(round(value)) for value in region)
    region_columns = np.arange(max(0, left), min(mask.shape[1], right))
    region_rows = np.arange(max(0, top), min(mask.shape[0], bottom))
    if region_columns.size < 4 or region_rows.size < 4:
        return None
    top_points = _top_profile(mask[:bottom], region_columns)
    side_points = _right_profile(mask[:, :right], region_rows)
    if len(top_points) < 3 or len(side_points) < 3:
        return None
    flat_columns = max(2, int(len(top_points) * FLAT_SAMPLE_FRACTION))
    flat_rows = max(2, int(len(side_points) * FLAT_SAMPLE_FRACTION))
    top_line = fit_line(top_points[:flat_columns])
    side_line = fit_line(side_points[-flat_rows:])
    flats = _flats_corner(top_line, side_line, top_points[:flat_columns], side_points[-flat_rows:])
    profile = np.unique(np.concatenate((top_points, side_points)), axis=0)
    away_from_flats = ((distance_to_line(profile, *top_line) > FLAT_TOLERANCE_PIXELS)
                       & (distance_to_line(profile, *side_line) > FLAT_TOLERANCE_PIXELS))
    arc = profile[away_from_flats]
    if len(arc) < MINIMUM_ARC_POINTS:
        return {"radius_px": 0.0, "center": None, "rms_px": 0.0, "arc_points": int(len(arc)), **flats}
    circle = fit_circle(arc)
    return {"radius_px": circle["radius"], "center": circle["center"], "rms_px": circle["rms"],
            "arc_points": int(len(arc)), **flats}


def _flats_corner(top_line: tuple, side_line: tuple, top_flat: np.ndarray, side_flat: np.ndarray) -> dict:
    """
    The sharp corner the two fitted flats meet at, and the angle between them inside the shape: what an
    equal-depth radius is measured from.

    :returns: {"corner": (column, row) or None when the flats are parallel, "interior_angle_degrees"}.
    """
    (top_point, top_direction), (side_point, side_direction) = top_line, side_line
    system = np.column_stack((top_direction, -side_direction))
    if abs(np.linalg.det(system)) < NUMERIC_FLOOR:
        return {"corner": None, "interior_angle_degrees": None}
    along_top = np.linalg.solve(system, side_point - top_point)[0]
    corner = top_point + along_top * top_direction
    toward_top, toward_side = top_flat.mean(axis=0) - corner, side_flat.mean(axis=0) - corner
    cosine = toward_top @ toward_side / max(np.linalg.norm(toward_top) * np.linalg.norm(toward_side), NUMERIC_FLOOR)
    return {"corner": (float(corner[0]), float(corner[1])),
            "interior_angle_degrees": float(np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0))))}


def corner_radius(mask: np.ndarray, quadrant: str, region=None) -> dict:
    """
    Measures the radius of one rounded corner of a silhouette: the outer profile beside the corner is
    split into the two flats (fitted as lines, so a leaning side still works) and the arc between them,
    and a circle is fitted to the arc.

    :param mask: Boolean (height, width) silhouette, row 0 at the top.
    :param quadrant: "top_right", "top_left", "bottom_right" or "bottom_left".
    :param region: Optional [left, top, right, bottom] box (pixels) to search in; default is the matching
        quarter of the subject's bounding box.
    :returns: {"radius_px", "center" (column, row) or None, "rms_px", "arc_points", "corner" (column, row)
        where the fitted flats meet, or None, "interior_angle_degrees" between the flats}. A radius of 0 means
        the corner is sharper than the image resolves. None when the region holds no usable outline.
    :raises ValueError: for an unknown quadrant.
    """
    flips = {"top_right": (False, False), "top_left": (False, True),
             "bottom_right": (True, False), "bottom_left": (True, True)}
    if quadrant not in flips:
        raise ValueError(f"unknown corner quadrant '{quadrant}'; use one of {sorted(flips)}")
    flip_rows, flip_columns = flips[quadrant]
    height, width = mask.shape
    bounds = subject_bounds(mask)
    if bounds is None:
        return None
    if region is None:
        left, top, right, bottom = bounds
        middle_column, middle_row = (left + right) / 2.0, (top + bottom) / 2.0
        region = [middle_column if not flip_columns else left, top if not flip_rows else middle_row,
                  right if not flip_columns else middle_column, middle_row if not flip_rows else bottom]
    left, top, right, bottom = region
    oriented = mask
    if flip_rows:
        oriented = oriented[::-1, :]
        top, bottom = height - bottom, height - top
    if flip_columns:
        oriented = oriented[:, ::-1]
        left, right = width - right, width - left
    result = _top_right_corner(oriented, (left, top, right, bottom))
    if result is None:
        return result
    for key in ("center", "corner"):
        if result.get(key) is not None:
            column, row = result[key]
            result[key] = (width - column if flip_columns else column, height - row if flip_rows else row)
    return result


def luminance_ramp(gray_row: np.ndarray, mask_row: np.ndarray) -> dict:
    """
    Reads how shading changes across a surface on one image row. A rounded roll shades as a gradual ramp
    roughly as wide as its radius; a faceted or sharp edge changes in one or two pixels.

    :param gray_row: Luminance values along the row.
    :param mask_row: Boolean subject mask along the row.
    :returns: {"left_ramp_px", "right_ramp_px", "left_step_fraction", "right_step_fraction"}. A step
        fraction near 1 means the whole change happens in one pixel step (a crease); a small one means a
        smooth ramp. None when the row has no subject or no usable shading contrast.
    """
    columns = np.flatnonzero(mask_row)
    if columns.size < MINIMUM_RAMP_COLUMNS:
        return None
    # Skip one pixel at each silhouette edge: it is blended with the background by anti-aliasing.
    span = gray_row[columns[0] + 1:columns[-1]]
    plateau_half = max(1, int(len(span) * PLATEAU_FRACTION / 2))
    middle = len(span) // 2
    plateau = float(np.median(span[middle - plateau_half:middle + plateau_half + 1]))
    deviation = np.abs(span - plateau)
    if deviation.max() < MINIMUM_RAMP_CONTRAST:
        return None
    result = {}
    for side, ordered in (("left", span[:middle]), ("right", span[middle:][::-1])):
        side_deviation = np.abs(ordered - plateau)
        largest = side_deviation.max()
        if largest < MINIMUM_RAMP_CONTRAST:
            result[f"{side}_ramp_px"], result[f"{side}_step_fraction"] = 0, None
            continue
        inside = np.flatnonzero(side_deviation < largest * RAMP_END_FRACTION)
        ramp_end = int(inside[0]) if inside.size else len(ordered)
        ramp = ordered[:ramp_end + 1]
        steps = np.abs(np.diff(ramp))
        total = abs(float(ramp[0]) - float(ramp[-1]))
        result[f"{side}_ramp_px"] = ramp_end
        result[f"{side}_step_fraction"] = round(float(steps.max()) / total, 3) if total > MINIMUM_RAMP_TOTAL else None
    return result


def gaussian_blur(values: np.ndarray, sigma_pixels: float) -> np.ndarray:
    """
    Separable Gaussian blur of a 2D array, edges extended.

    :param values: (height, width) float array.
    :param sigma_pixels: Standard deviation in pixels; 0 or less returns a copy.
    :returns: The blurred array.
    """
    if sigma_pixels <= 0:
        return values.astype(np.float32).copy()
    radius = int(np.ceil(3.0 * sigma_pixels))
    offsets = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (offsets / sigma_pixels) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(values.astype(np.float32), radius, mode="edge")
    rows_blurred = sum(weight * padded[:, index:index + values.shape[1]] for index, weight in enumerate(kernel))
    return sum(weight * rows_blurred[index:index + values.shape[0], :] for index, weight in enumerate(kernel))


def fill_polygon(height: int, width: int, polygon: np.ndarray) -> np.ndarray:
    """
    Rasterises a closed polygon (even-odd rule, sampled at pixel centres).

    :param height: Mask height in pixels.
    :param width: Mask width in pixels.
    :param polygon: (N, 2) array of (column, row) vertices in continuous pixel coordinates.
    :returns: Boolean (height, width) mask.
    """
    rows, columns = np.mgrid[0:height, 0:width]
    sample_columns, sample_rows = columns + 0.5, rows + 0.5
    inside = np.zeros((height, width), dtype=bool)
    previous = polygon[-1]
    for current in polygon:
        spans_row = (current[1] > sample_rows) != (previous[1] > sample_rows)
        crossing = (previous[0] - current[0]) * (sample_rows - current[1]) / (previous[1] - current[1] + DIVISION_GUARD) + current[0]
        inside ^= spans_row & (sample_columns < crossing)
        previous = current
    return inside


def draw_segment(image: np.ndarray, start, end, color, thickness: int = 1) -> None:
    """
    Draws a straight segment into an RGB(A) float image in place.

    :param image: (height, width, 3 or 4) float array.
    :param start: (column, row) start point.
    :param end: (column, row) end point.
    :param color: RGB tuple 0..1.
    :param thickness: Line thickness in pixels.
    """
    length = max(abs(end[0] - start[0]), abs(end[1] - start[1]), 1.0)
    steps = np.linspace(0.0, 1.0, int(length * 2) + 2)
    columns = start[0] + (end[0] - start[0]) * steps
    rows = start[1] + (end[1] - start[1]) * steps
    _stamp(image, columns, rows, color, thickness)


def draw_circle(image: np.ndarray, center, radius: float, color, thickness: int = 1) -> None:
    """
    Draws a circle outline into an RGB(A) float image in place.

    :param image: (height, width, 3 or 4) float array.
    :param center: (column, row) centre.
    :param radius: Radius in pixels.
    :param color: RGB tuple 0..1.
    :param thickness: Line thickness in pixels.
    """
    angles = np.linspace(0.0, 2.0 * np.pi, max(CIRCLE_MINIMUM_SEGMENTS, int(radius * CIRCLE_SEGMENTS_PER_PIXEL)))
    _stamp(image, center[0] + radius * np.cos(angles), center[1] + radius * np.sin(angles), color, thickness)


def draw_points(image: np.ndarray, points: np.ndarray, color, thickness: int = 1) -> None:
    """
    Paints square dots at continuous pixel positions in place (closely spaced points draw a line).

    :param image: (height, width, 3 or 4) float array.
    :param points: (N, 2) (column, row) points.
    :param color: RGB tuple 0..1.
    :param thickness: Dot size in pixels.
    """
    if len(points):
        _stamp(image, points[:, 0], points[:, 1], color, thickness)


def _stamp(image: np.ndarray, columns: np.ndarray, rows: np.ndarray, color, thickness: int) -> None:
    """Paints square dots of the given thickness at continuous pixel positions, clipped to the image."""
    height, width = image.shape[:2]
    half = thickness // 2
    for row_offset in range(-half, thickness - half):
        for column_offset in range(-half, thickness - half):
            pixel_rows = np.floor(rows).astype(int) + row_offset
            pixel_columns = np.floor(columns).astype(int) + column_offset
            keep = (pixel_rows >= 0) & (pixel_rows < height) & (pixel_columns >= 0) & (pixel_columns < width)
            image[pixel_rows[keep], pixel_columns[keep], :3] = color


# ---------------------------------------------------------------------------------------------------------
# Connected regions, outlines and polylines: shared by trace, overlay-sheet and coverage-check.
# ---------------------------------------------------------------------------------------------------------

# Corner-lattice steps of a traced outline, clockwise on screen (row 0 at the top): right, down, left, up.
OUTLINE_DIRECTIONS = ((1, 0), (0, 1), (-1, 0), (0, -1))

# Query points per block when measuring point-to-segment distances (bounds the points x segments work array).
DISTANCE_BLOCK_POINTS = 256


def mask_runs(mask: np.ndarray) -> np.ndarray:
    """
    Run-length encodes a boolean mask row by row.

    :param mask: Boolean (height, width).
    :returns: int64 (N, 3) array of (row, first column, end column) with the end exclusive, in row order.
    """
    height, width = mask.shape
    padded = np.zeros((height, width + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    changes = np.diff(padded, axis=1)
    start_rows, start_columns = np.nonzero(changes == 1)
    _, end_columns = np.nonzero(changes == -1)
    return np.column_stack((start_rows, start_columns, end_columns)).astype(np.int64)


def _find_root(parents: list, index: int) -> int:
    """Union-find root with path halving."""
    while parents[index] != index:
        parents[index] = parents[parents[index]]
        index = parents[index]
    return index


def _run_roots(runs: np.ndarray) -> np.ndarray:
    """Component root per run: runs on neighbouring rows that share a column are joined (4-connectivity)."""
    parents = list(range(len(runs)))
    row_starts = np.searchsorted(runs[:, 0], np.arange(int(runs[:, 0].max()) + 2)) if len(runs) else []
    for row in range(1, len(row_starts) - 1):
        previous = range(row_starts[row - 1], row_starts[row])
        current = range(row_starts[row], row_starts[row + 1])
        if not previous or not current:
            continue
        upper, lower = previous.start, current.start
        while upper < previous.stop and lower < current.stop:
            if runs[upper, 1] < runs[lower, 2] and runs[lower, 1] < runs[upper, 2]:
                upper_root, lower_root = _find_root(parents, upper), _find_root(parents, lower)
                if upper_root != lower_root:
                    parents[max(upper_root, lower_root)] = min(upper_root, lower_root)
            if runs[upper, 2] < runs[lower, 2]:
                upper += 1
            else:
                lower += 1
    return np.array([_find_root(parents, index) for index in range(len(runs))], dtype=np.int64)


def component_regions(mask: np.ndarray, minimum_area_px: int = 1) -> list:
    """
    The 4-connected regions of a mask, largest first.

    :param mask: Boolean (height, width).
    :param minimum_area_px: Regions smaller than this many pixels are left out.
    :returns: [{"area_px", "bbox": [left, top, right, bottom] (right / bottom exclusive), "centroid":
        [column, row], "touches_border"}] sorted by area, largest first.
    """
    runs = mask_runs(mask)
    if not len(runs):
        return []
    roots = _run_roots(runs)
    height, width = mask.shape
    lengths = runs[:, 2] - runs[:, 1]
    regions = []
    for root in np.unique(roots):
        own = runs[roots == root]
        own_lengths = lengths[roots == root]
        area = int(own_lengths.sum())
        if area < minimum_area_px:
            continue
        centre_columns = (own[:, 1] + own[:, 2]) / 2.0
        regions.append({
            "area_px": area,
            "bbox": [int(own[:, 1].min()), int(own[:, 0].min()), int(own[:, 2].max()), int(own[:, 0].max()) + 1],
            "centroid": [round(float((centre_columns * own_lengths).sum() / area), 2),
                         round(float(((own[:, 0] + 0.5) * own_lengths).sum() / area), 2)],
            "touches_border": bool(own[:, 0].min() == 0 or own[:, 0].max() == height - 1
                                   or own[:, 1].min() == 0 or own[:, 2].max() == width)})
    return sorted(regions, key=lambda region: -region["area_px"])


def largest_component(mask: np.ndarray) -> np.ndarray:
    """
    Keeps only the largest 4-connected region of a mask (stray specks, labels and shadows fall away).

    :param mask: Boolean (height, width).
    :returns: Boolean mask of the largest region (empty when the mask is empty).
    """
    runs = mask_runs(mask)
    result = np.zeros_like(mask, dtype=bool)
    if not len(runs):
        return result
    roots = _run_roots(runs)
    lengths = runs[:, 2] - runs[:, 1]
    areas = np.bincount(roots, weights=lengths)
    for row, first, end in runs[roots == int(np.argmax(areas))]:
        result[row, first:end] = True
    return result


def hole_mask(mask: np.ndarray) -> np.ndarray:
    """
    The holes of a mask: background regions (4-connected) that do not reach the image border.

    :param mask: Boolean (height, width).
    :returns: Boolean mask of every hole pixel.
    """
    background = ~mask
    runs = mask_runs(background)
    holes = np.zeros_like(mask, dtype=bool)
    if not len(runs):
        return holes
    roots = _run_roots(runs)
    height, width = mask.shape
    on_border = (runs[:, 0] == 0) | (runs[:, 0] == height - 1) | (runs[:, 1] == 0) | (runs[:, 2] == width)
    border_roots = set(np.unique(roots[on_border]).tolist())
    for (row, first, end), root in zip(runs, roots):
        if int(root) not in border_roots:
            holes[row, first:end] = True
    return holes


def _boundary_edges(mask: np.ndarray) -> dict:
    """Directed pixel-edge boundary of a mask, clockwise on screen: {start corner: [end corners]}."""
    padded = np.pad(mask, 1)
    inside = padded[1:-1, 1:-1]
    edges = {}
    sides = ((padded[:-2, 1:-1], (0, 0), (1, 0)), (padded[1:-1, 2:], (1, 0), (1, 1)),
             (padded[2:, 1:-1], (1, 1), (0, 1)), (padded[1:-1, :-2], (0, 1), (0, 0)))
    for neighbour, start_offset, end_offset in sides:
        rows, columns = np.nonzero(inside & ~neighbour)
        for row, column in zip(rows.tolist(), columns.tolist()):
            start = (column + start_offset[0], row + start_offset[1])
            edges.setdefault(start, []).append((column + end_offset[0], row + end_offset[1]))
    return edges


def _next_corner(edges: dict, corner: tuple, heading: tuple) -> tuple:
    """Takes the outgoing edge at a corner, turning right first where two loops touch, so loops never cross."""
    candidates = edges[corner]
    if len(candidates) > 1:
        def turn(end):
            step = (end[0] - corner[0], end[1] - corner[1])
            return -(heading[0] * step[1] - heading[1] * step[0])
        candidates.sort(key=turn)
    end = candidates.pop(0)
    if not candidates:
        del edges[corner]
    return end


def signed_area(points: np.ndarray) -> float:
    """Shoelace area of a closed polygon (positive for clockwise on screen)."""
    columns, rows = points[:, 0], points[:, 1]
    return 0.5 * float(np.dot(columns, np.roll(rows, -1)) - np.dot(rows, np.roll(columns, -1)))


def _drop_collinear(points: np.ndarray) -> np.ndarray:
    """Removes corners where a closed lattice polyline goes straight on."""
    before = points - np.roll(points, 1, axis=0)
    after = np.roll(points, -1, axis=0) - points
    turning = (before[:, 0] * after[:, 1] - before[:, 1] * after[:, 0]) != 0
    return points[turning]


def outline_loops(mask: np.ndarray) -> list:
    """
    Every closed boundary of a mask, traced along pixel edges, so a loop's extent is exactly the pixels'
    extent (continuous pixel coordinates, pixel (i, j) covers [i, i + 1) x [j, j + 1)).

    :param mask: Boolean (height, width).
    :returns: [(N, 2) float arrays of (column, row) corners], largest enclosed area first. Outer boundaries
        run clockwise on screen, hole boundaries counter-clockwise.
    """
    edges = _boundary_edges(mask)
    loops = []
    while edges:
        start = next(iter(edges))
        corner, heading, points = start, (1, 0), [start]
        while True:
            end = _next_corner(edges, corner, heading)
            heading = (end[0] - corner[0], end[1] - corner[1])
            corner = end
            if corner == start:
                break
            points.append(corner)
        loops.append(_drop_collinear(np.array(points, dtype=np.float64)))
    return sorted(loops, key=lambda loop: -abs(signed_area(loop)))


def _simplify_open(points: np.ndarray, tolerance: float) -> np.ndarray:
    """Ramer-Douglas-Peucker on an open polyline, iterative; keeps both ends."""
    keep = np.zeros(len(points), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        chord = points[last] - points[first]
        length = float(np.hypot(*chord))
        offsets = points[first + 1:last] - points[first]
        if length < NUMERIC_FLOOR:
            distances = np.hypot(offsets[:, 0], offsets[:, 1])
        else:
            distances = np.abs(offsets[:, 0] * chord[1] - offsets[:, 1] * chord[0]) / length
        farthest = int(np.argmax(distances))
        if distances[farthest] > tolerance:
            middle = first + 1 + farthest
            keep[middle] = True
            stack.extend(((first, middle), (middle, last)))
    return points[keep]


def simplify_polyline(points: np.ndarray, tolerance: float, closed: bool = True) -> np.ndarray:
    """
    Simplifies a polyline (Ramer-Douglas-Peucker): no removed point lies farther than `tolerance` from the
    result. A closed loop is split at its first point and the point farthest from it, so both halves keep
    their extremes.

    :param points: (N, 2) array.
    :param tolerance: Largest allowed deviation, in the points' units; 0 or less returns a copy.
    :param closed: True for a closed loop (the last point joins the first).
    :returns: The simplified (M, 2) array (a closed loop is returned without repeating its first point).
    """
    if tolerance <= 0 or len(points) < 4:
        return points.copy()
    if not closed:
        return _simplify_open(points, tolerance)
    farthest = int(np.argmax(np.hypot(*(points - points[0]).T)))
    first_half = _simplify_open(points[:farthest + 1], tolerance)
    second_half = _simplify_open(np.vstack((points[farthest:], points[:1])), tolerance)
    return np.vstack((first_half, second_half[1:-1]))


def polyline_boundary(points: np.ndarray, station_index: int, station: float, closed: bool = True):
    """
    Where a polyline crosses a station line, read along the other coordinate.

    :param points: (N, 2) array.
    :param station_index: 0 when the station is a value of the first coordinate, 1 for the second.
    :param station: The station value.
    :param closed: True when the last point joins the first.
    :returns: (smallest, largest) crossing of the other coordinate, or None when the line misses it.
    """
    starts = points if closed else points[:-1]
    ends = np.roll(points, -1, axis=0) if closed else points[1:]
    other_index = 1 - station_index
    start_values, end_values = starts[:, station_index], ends[:, station_index]
    spans = (np.minimum(start_values, end_values) <= station) & (station <= np.maximum(start_values, end_values))
    crossings = []
    for start, end in zip(starts[spans], ends[spans]):
        run = end[station_index] - start[station_index]
        if abs(run) < NUMERIC_FLOOR:
            crossings.extend((start[other_index], end[other_index]))
        else:
            share = (station - start[station_index]) / run
            crossings.append(start[other_index] + share * (end[other_index] - start[other_index]))
    if not crossings:
        return None
    return float(min(crossings)), float(max(crossings))


def resample_polyline(points: np.ndarray, step: float, closed: bool = True) -> np.ndarray:
    """
    Points evenly spaced along a polyline by arc length, at most `step` apart, so every stretch of it weighs the
    same in a measurement. Works in any dimension (pixel outlines, world curves).

    :param points: (N, D) array.
    :param step: Largest spacing between samples, in the points' units.
    :param closed: True for a closed loop (the result does not repeat its first point).
    :returns: (M, D) samples; the polyline's own end points are kept for an open polyline.
    """
    path = np.vstack((points, points[:1])) if closed else np.asarray(points, dtype=np.float64)
    lengths = np.linalg.norm(np.diff(path, axis=0), axis=1)
    keep = np.concatenate(([True], lengths > NUMERIC_FLOOR))
    path, lengths = path[keep], lengths[lengths > NUMERIC_FLOOR]
    along = np.concatenate(([0.0], np.cumsum(lengths)))
    total = float(along[-1])
    if total < NUMERIC_FLOOR:
        return path[:1].copy()
    intervals = max(1, int(np.ceil(total / step)))
    samples = np.linspace(0.0, total, intervals + (0 if closed else 1), endpoint=not closed)
    return np.column_stack([np.interp(samples, along, path[:, axis]) for axis in range(path.shape[1])])


def distances_to_segments(points: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> np.ndarray:
    """
    The distance from every point to the nearest of a set of segments, in any dimension.

    :param points: (N, D) query points.
    :param starts: (S, D) segment start points.
    :param ends: (S, D) segment end points.
    :returns: (N,) distances, in the points' units.
    """
    directions = ends - starts
    lengths = np.maximum(np.einsum("ij,ij->i", directions, directions), DIVISION_GUARD)
    distances = np.empty(len(points), dtype=np.float64)
    for first in range(0, len(points), DISTANCE_BLOCK_POINTS):
        block = points[first:first + DISTANCE_BLOCK_POINTS]
        offsets = block[:, None, :] - starts[None, :, :]
        along = np.clip(np.einsum("psd,sd->ps", offsets, directions) / lengths, 0.0, 1.0)
        gaps = offsets - along[:, :, None] * directions[None, :, :]
        distances[first:first + len(block)] = np.sqrt(np.einsum("psd,psd->ps", gaps, gaps).min(axis=1))
    return distances


def draw_polyline(image: np.ndarray, points: np.ndarray, color, thickness: int = 1, closed: bool = True) -> None:
    """
    Draws a polyline into an RGB(A) float image in place.

    :param image: (height, width, 3 or 4) float array.
    :param points: (N, 2) (column, row) points.
    :param color: RGB tuple 0..1.
    :param thickness: Line thickness in pixels.
    :param closed: Also draw the segment from the last point back to the first.
    """
    count = len(points)
    for index in range(count if closed else count - 1):
        draw_segment(image, points[index], points[(index + 1) % count], color, thickness)
