"""
Evidence sheets for bt-blender: labelled tiles of several views on one image, region shading and outline
drawing, area-averaged resizing and a small built-in bitmap font, so a tool can label its pictures without
Pillow or a GPU.

Pure numpy: no bpy import. Image arrays are float RGB(A) in 0..1, row 0 at the top.
"""
import numpy as np

import image_measure

# A 5 x 7 bitmap font: '#' is ink. Lower-case text is drawn in capitals; unknown characters as a box.
GLYPH_WIDTH = 5
GLYPH_HEIGHT = 7
GLYPHS = {
    "A": ".###.|#...#|#...#|#####|#...#|#...#|#...#", "B": "####.|#...#|#...#|####.|#...#|#...#|####.",
    "C": ".###.|#...#|#....|#....|#....|#...#|.###.", "D": "####.|#...#|#...#|#...#|#...#|#...#|####.",
    "E": "#####|#....|#....|####.|#....|#....|#####", "F": "#####|#....|#....|####.|#....|#....|#....",
    "G": ".###.|#...#|#....|#.###|#...#|#...#|.####", "H": "#...#|#...#|#...#|#####|#...#|#...#|#...#",
    "I": ".###.|..#..|..#..|..#..|..#..|..#..|.###.", "J": "..###|...#.|...#.|...#.|...#.|#..#.|.##..",
    "K": "#...#|#..#.|#.#..|##...|#.#..|#..#.|#...#", "L": "#....|#....|#....|#....|#....|#....|#####",
    "M": "#...#|##.##|#.#.#|#.#.#|#...#|#...#|#...#", "N": "#...#|##..#|#.#.#|#..##|#...#|#...#|#...#",
    "O": ".###.|#...#|#...#|#...#|#...#|#...#|.###.", "P": "####.|#...#|#...#|####.|#....|#....|#....",
    "Q": ".###.|#...#|#...#|#...#|#.#.#|#..#.|.##.#", "R": "####.|#...#|#...#|####.|#.#..|#..#.|#...#",
    "S": ".####|#....|#....|.###.|....#|....#|####.", "T": "#####|..#..|..#..|..#..|..#..|..#..|..#..",
    "U": "#...#|#...#|#...#|#...#|#...#|#...#|.###.", "V": "#...#|#...#|#...#|#...#|#...#|.#.#.|..#..",
    "W": "#...#|#...#|#...#|#.#.#|#.#.#|#.#.#|.#.#.", "X": "#...#|#...#|.#.#.|..#..|.#.#.|#...#|#...#",
    "Y": "#...#|#...#|.#.#.|..#..|..#..|..#..|..#..", "Z": "#####|....#|...#.|..#..|.#...|#....|#####",
    "0": ".###.|#...#|#..##|#.#.#|##..#|#...#|.###.", "1": "..#..|.##..|..#..|..#..|..#..|..#..|.###.",
    "2": ".###.|#...#|....#|...#.|..#..|.#...|#####", "3": "####.|....#|....#|.###.|....#|....#|####.",
    "4": "...#.|..##.|.#.#.|#..#.|#####|...#.|...#.", "5": "#####|#....|####.|....#|....#|#...#|.###.",
    "6": "..##.|.#...|#....|####.|#...#|#...#|.###.", "7": "#####|....#|...#.|..#..|.#...|.#...|.#...",
    "8": ".###.|#...#|#...#|.###.|#...#|#...#|.###.", "9": ".###.|#...#|#...#|.####|....#|...#.|.##..",
    " ": ".....|.....|.....|.....|.....|.....|.....", ".": ".....|.....|.....|.....|.....|.##..|.##..",
    ",": ".....|.....|.....|.....|.##..|..#..|.#...", ":": ".....|.##..|.##..|.....|.##..|.##..|.....",
    "%": "##..#|##..#|...#.|..#..|.#...|#..##|#..##", "-": ".....|.....|.....|#####|.....|.....|.....",
    "_": ".....|.....|.....|.....|.....|.....|#####", "/": "....#|....#|...#.|..#..|.#...|#....|#....",
    "=": ".....|.....|#####|.....|#####|.....|.....", "(": "...#.|..#..|.#...|.#...|.#...|..#..|...#.",
    ")": ".#...|..#..|...#.|...#.|...#.|..#..|.#...", "+": ".....|..#..|..#..|#####|..#..|..#..|.....",
    "<": "...#.|..#..|.#...|#....|.#...|..#..|...#.", ">": ".#...|..#..|...#.|....#|...#.|..#..|.#...",
    "[": ".###.|.#...|.#...|.#...|.#...|.#...|.###.", "]": ".###.|...#.|...#.|...#.|...#.|...#.|.###.",
    "#": ".#.#.|.#.#.|#####|.#.#.|#####|.#.#.|.#.#.", "*": ".....|#.#.#|.###.|#####|.###.|#.#.#|.....",
    "?": ".###.|#...#|....#|...#.|..#..|.....|..#..", "'": "..#..|..#..|.#...|.....|.....|.....|.....",
}
UNKNOWN_GLYPH = "#####|#...#|#...#|#...#|#...#|#...#|#####"

# Ink pixels per font pixel, the gap between characters and between lines (font pixels).
DEFAULT_TEXT_SCALE = 2
CHARACTER_GAP = 1
LINE_GAP = 3

# Label strip padding (pixels) and colours.
LABEL_PADDING = 6
LABEL_BACKGROUND = (0.1, 0.1, 0.12)
LABEL_TEXT = (0.95, 0.95, 0.95)
SHEET_BACKGROUND = (0.06, 0.06, 0.07)
TILE_GAP = 8

# Pass / fail label colours.
PASS_COLOR = (0.35, 0.85, 0.45)
FAIL_COLOR = (0.95, 0.35, 0.3)

# Share of the reference image kept when it is dimmed under evidence drawing.
DIM_SHARE = 0.55


def _glyph(character: str) -> np.ndarray:
    """A character's ink as a boolean (7, 5) array."""
    rows = GLYPHS.get(character.upper(), UNKNOWN_GLYPH).split("|")
    return np.array([[cell == "#" for cell in row] for row in rows], dtype=bool)


def text_size(text: str, scale: int = DEFAULT_TEXT_SCALE) -> tuple:
    """
    The pixel size a single line of text takes.

    :param text: The text.
    :param scale: Ink pixels per font pixel.
    :returns: (width, height) in pixels.
    """
    return max(0, len(text) * (GLYPH_WIDTH + CHARACTER_GAP) - CHARACTER_GAP) * scale, GLYPH_HEIGHT * scale


def draw_text(image: np.ndarray, text: str, column: int, row: int, color, scale: int = DEFAULT_TEXT_SCALE) -> None:
    """
    Draws one line of text into an RGB(A) float image in place, clipped to the image.

    :param image: (height, width, 3 or 4) float array.
    :param text: The text.
    :param column: Left edge of the text, pixels.
    :param row: Top edge of the text, pixels.
    :param color: RGB tuple 0..1.
    :param scale: Ink pixels per font pixel.
    """
    height, width = image.shape[:2]
    for index, character in enumerate(text):
        ink = np.repeat(np.repeat(_glyph(character), scale, axis=0), scale, axis=1)
        left = column + index * (GLYPH_WIDTH + CHARACTER_GAP) * scale
        rows, columns = np.nonzero(ink)
        rows, columns = rows + row, columns + left
        keep = (rows >= 0) & (rows < height) & (columns >= 0) & (columns < width)
        image[rows[keep], columns[keep], :3] = color


def _area_weights(source_size: int, target_size: int) -> np.ndarray:
    """(target, source) matrix that averages the source cells covering each target cell."""
    edges = np.linspace(0.0, source_size, target_size + 1)
    cells = np.arange(source_size)
    overlap = np.clip(np.minimum(edges[1:, None], cells[None, :] + 1.0) - np.maximum(edges[:-1, None], cells[None, :]), 0.0, None)
    return overlap / overlap.sum(axis=1, keepdims=True)


def resize(image: np.ndarray, height: int, width: int) -> np.ndarray:
    """
    Resizes an image or mask by area averaging (no aliasing when shrinking).

    :param image: (height, width) or (height, width, channels) array.
    :param height: Target height.
    :param width: Target width.
    :returns: float32 array of the target size (same channel count).
    """
    rows = _area_weights(image.shape[0], height)
    columns = _area_weights(image.shape[1], width)
    values = image.astype(np.float32)
    if values.ndim == 2:
        return (rows @ values @ columns.T).astype(np.float32)
    return np.stack([rows @ values[:, :, channel] @ columns.T for channel in range(values.shape[2])], axis=2).astype(np.float32)


def resize_mask(mask: np.ndarray, height: int, width: int) -> np.ndarray:
    """A boolean mask resized by area: a target pixel is set when at least half of what it covers is."""
    return resize(mask, height, width) >= 0.5


def dimmed(rgba: np.ndarray, share: float = DIM_SHARE) -> np.ndarray:
    """The image as grey RGB, pulled towards black, so coloured evidence drawn over it stands out."""
    gray = image_measure.luminance(rgba)[:, :, None]
    return np.repeat(gray * share, 3, axis=2).astype(np.float32)


def tint(image: np.ndarray, mask: np.ndarray, color, strength: float) -> None:
    """
    Blends a colour over the masked pixels in place.

    :param image: (height, width, 3+) float array.
    :param mask: Boolean (height, width).
    :param color: RGB tuple 0..1.
    :param strength: 0 keeps the image, 1 paints the colour solid.
    """
    image[mask, :3] = image[mask, :3] * (1.0 - strength) + np.array(color, dtype=np.float32) * strength


def draw_mask_outline(image: np.ndarray, mask: np.ndarray, color, thickness: int = 1) -> None:
    """
    Paints the inner edge of a mask (pixels with a neighbour outside it) in place.

    :param image: (height, width, 3+) float array.
    :param mask: Boolean (height, width).
    :param color: RGB tuple 0..1.
    :param thickness: Edge width in pixels.
    """
    edge = mask & ~image_measure.erode(mask, thickness)
    image[edge, :3] = color


def draw_box(image: np.ndarray, box, color, thickness: int = 1) -> None:
    """
    Draws a rectangle outline in place.

    :param image: (height, width, 3+) float array.
    :param box: [left, top, right, bottom] in pixels (right / bottom exclusive).
    :param color: RGB tuple 0..1.
    :param thickness: Line thickness in pixels.
    """
    left, top, right, bottom = (float(value) for value in box)
    corners = np.array([[left, top], [right - 1, top], [right - 1, bottom - 1], [left, bottom - 1]])
    image_measure.draw_polyline(image, corners, color, thickness)


def fit_scale(height: int, width: int, tile_size: int) -> float:
    """The factor that makes an image's longer side `tile_size` pixels (never above 1)."""
    return min(1.0, tile_size / float(max(height, width)))


def _label_strip(lines: list, width: int, scale: int) -> np.ndarray:
    """A dark strip holding the label lines; each line is text, or (text, colour)."""
    line_height = (GLYPH_HEIGHT + LINE_GAP) * scale
    strip = np.empty((LABEL_PADDING * 2 + line_height * len(lines), width, 3), dtype=np.float32)
    strip[:] = LABEL_BACKGROUND
    for index, line in enumerate(lines):
        text, color = (line, LABEL_TEXT) if isinstance(line, str) else line
        draw_text(strip, text, LABEL_PADDING, LABEL_PADDING + index * line_height, color, scale)
    return strip


def compose_sheet(tiles: list, columns: int = 0, scale: int = DEFAULT_TEXT_SCALE, title_lines=None) -> np.ndarray:
    """
    Lays labelled tiles out on one sheet, row by row.

    :param tiles: [(label lines, RGB image)]; a label line is text or (text, RGB colour).
    :param columns: Tiles per row; 0 picks a near-square grid.
    :param scale: Label text scale.
    :param title_lines: Optional lines (a legend) in a strip across the top of the sheet.
    :returns: The sheet, float32 RGB.
    """
    if not tiles:
        raise ValueError("no tiles to lay out")
    columns = columns or int(np.ceil(np.sqrt(len(tiles))))
    labelled = []
    for lines, image in tiles:
        widest = max(text_size(line if isinstance(line, str) else line[0], scale)[0] for line in lines) if lines else 0
        width = max(image.shape[1], widest + 2 * LABEL_PADDING)
        body = np.empty((image.shape[0], width, 3), dtype=np.float32)
        body[:] = SHEET_BACKGROUND
        body[:, :image.shape[1]] = image[:, :, :3]
        labelled.append(np.vstack((_label_strip(lines, width, scale), body)))
    grid = [labelled[start:start + columns] for start in range(0, len(labelled), columns)]
    column_widths = [max(row[index].shape[1] for row in grid if index < len(row)) for index in range(columns)]
    row_heights = [max(tile.shape[0] for tile in row) for row in grid]
    sheet = np.empty((sum(row_heights) + TILE_GAP * (len(grid) + 1),
                      sum(column_widths) + TILE_GAP * (columns + 1), 3), dtype=np.float32)
    sheet[:] = SHEET_BACKGROUND
    top = TILE_GAP
    for row, row_height in zip(grid, row_heights):
        left = TILE_GAP
        for index, tile in enumerate(row):
            sheet[top:top + tile.shape[0], left:left + tile.shape[1]] = tile
            left += column_widths[index] + TILE_GAP
        top += row_height + TILE_GAP
    if not title_lines:
        return sheet
    widest = max(text_size(line if isinstance(line, str) else line[0], scale)[0] for line in title_lines)
    if widest + 2 * LABEL_PADDING > sheet.shape[1]:
        widened = np.empty((sheet.shape[0], widest + 2 * LABEL_PADDING, 3), dtype=np.float32)
        widened[:] = SHEET_BACKGROUND
        widened[:, :sheet.shape[1]] = sheet
        sheet = widened
    return np.vstack((_label_strip(title_lines, sheet.shape[1], scale), sheet))


def verdict(passed: bool) -> tuple:
    """A PASS / FAIL label line in its colour."""
    return ("PASS", PASS_COLOR) if passed else ("FAIL", FAIL_COLOR)
