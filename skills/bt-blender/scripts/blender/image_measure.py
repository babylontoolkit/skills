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


def subject_mask(rgba: np.ndarray, background_tolerance: float = DEFAULT_BACKGROUND_TOLERANCE) -> np.ndarray:
    """
    Separates the subject from its background. A transparent image uses its alpha. Otherwise the background
    colour is the median of the image border, and only background-coloured pixels connected to the border
    count as background, so light details enclosed by the subject (logos, highlights) stay subject.

    :param rgba: float array (height, width, 4), values 0..1.
    :param background_tolerance: Largest per-channel difference (0..1) from the background colour that
        still counts as background.
    :returns: Boolean (height, width), True on the subject.
    """
    alpha = rgba[:, :, 3]
    if alpha.min() < 0.5:
        return alpha > 0.5
    height, width = alpha.shape
    border = max(2, int(min(width, height) * BORDER_SAMPLE_FRACTION))
    strips = np.concatenate((rgba[:border, :, :3].reshape(-1, 3), rgba[-border:, :, :3].reshape(-1, 3),
                             rgba[:, :border, :3].reshape(-1, 3), rgba[:, -border:, :3].reshape(-1, 3)))
    background = np.median(strips, axis=0)
    background_like = np.abs(rgba[:, :, :3] - background).max(axis=2) <= background_tolerance
    mask = ~connected_to_border(background_like)
    # An opening removes single-pixel specks of noise without moving the outline.
    return dilate(erode(mask))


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
