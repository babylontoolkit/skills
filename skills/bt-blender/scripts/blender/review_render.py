"""
review_render -- see the asset the way the player will, and read its form at a glance.

1. A gameplay render: a perspective camera at the in-game distance and field of view, cropped to the
   asset, so the image is exactly as many pixels tall as the asset is on screen. Detail that does not
   survive at that size is wasted triangles; a silhouette that reads wrong at that size is wrong. A
   4x nearest-neighbour enlargement is written beside it for reading.
2. A contact sheet of fixed views (Workbench, transparent background) in three modes:
   clay (studio light: shading continuity, faceting, chines), parts (a random colour per object:
   detached or wrongly split parts stand out) and wire (the mesh edges over clay: topology flow, poles,
   density).

    blender --background --factory-startup --python-exit-code 1 --python review_render.py -- \
        --model model.blend --out review/ --distance 6 --fov 60 --screen-height 1080
        [--pixel-height 140] [--azimuth 35 --elevation 15] [--views front,right,top,front_right]
        [--modes clay,parts,wire] [--tile 512]

Azimuth is measured from the front (camera at -Y) towards +X: 0 front, 90 right, 180 back, 270 left.
Ideas credit: the gameplay-pixel-height render comes from majidmanzarpour/blender-game-skills
(review_render.py --gameplay-px); the random-colour parts sheet and the wireframe-over-solid overlay from
EL4CTEO/blender-skills (review_shots.py). Both re-expressed; no code copied.
"""
import math
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from bpy_extras.object_utils import world_to_camera_view  # noqa: E402
from mathutils import Vector  # noqa: E402

import construction_kit  # noqa: E402
import ortho_views  # noqa: E402
import tool_common  # noqa: E402

TOOL_NAME = "review-render"

# Named review views: (azimuth degrees from the front towards +X, elevation degrees, orthographic?).
REVIEW_VIEWS = {
    "front": (0.0, 0.0, True), "right": (90.0, 0.0, True), "back": (180.0, 0.0, True), "left": (270.0, 0.0, True),
    "top": (0.0, 90.0, True), "front_right": (45.0, 20.0, False), "front_left": (315.0, 20.0, False),
    "back_right": (135.0, 20.0, False), "back_left": (225.0, 20.0, False),
}
DEFAULT_VIEWS = "front,right,back,top,front_right,back_left"
MODES = ("clay", "parts", "wire")

# Lens of the perspective sheet tiles (mm on a 36 mm sensor) and the margin around the subject.
SHEET_LENS_MM = 50.0
FRAME_MARGIN = 1.12

# Clay and wire colours.
CLAY_COLOR = (0.62, 0.62, 0.62, 1.0)
WIRE_COLOR = (0.02, 0.02, 0.02, 1.0)

# Wire thickness in tile pixels.
WIRE_PIXELS = 0.9

# Gameplay crops keep this many pixels around the asset, and the enlargement uses this factor.
GAMEPLAY_PADDING_PIXELS = 4
GAMEPLAY_ENLARGEMENT = 4

# Gameplay defaults: vertical field of view (degrees) when only --pixel-height is given, the screen's
# width / height, and the proportional corrections used to hit a requested pixel height.
DEFAULT_GAMEPLAY_FOV = 60.0
SCREEN_ASPECT = 16.0 / 9.0
GAMEPLAY_FIT_STEPS = 4

# Background behind transparent tiles in the sheet.
SHEET_BACKGROUND = (1.0, 1.0, 1.0)

# Defaults: sheet tile size and game screen height, in pixels.
DEFAULT_TILE_PIXELS = 512
DEFAULT_SCREEN_HEIGHT = 1080

# A view direction this close to vertical (|forward.z|) uses world Y as its up vector.
VERTICAL_VIEW_DOT = 0.999

# Nearest clip distance of the review cameras, metres.
MINIMUM_CLIP_START = 0.001

# Sheet camera sensor width (Blender's default), millimetres.
SENSOR_WIDTH_MM = 36.0

# Gameplay camera clipping: near plane in metres, far plane at this many times the distance plus a margin.
GAMEPLAY_CLIP_START = 0.01
GAMEPLAY_CLIP_FACTOR = 4.0
GAMEPLAY_CLIP_MARGIN = 10.0


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--model", help="model (.blend .glb .gltf .fbx .obj)")
    parser.add_argument("--objects", nargs="*", help="objects to review (default every visible mesh)")
    parser.add_argument("--out", required=True, help="output folder")
    parser.add_argument("--views", default=DEFAULT_VIEWS, help=f"comma list from {', '.join(REVIEW_VIEWS)}")
    parser.add_argument("--modes", default=",".join(MODES), help="comma list from clay, parts, wire")
    parser.add_argument("--tile", type=int, default=DEFAULT_TILE_PIXELS, help="sheet tile size in pixels")
    parser.add_argument("--distance", type=float, help="in-game camera distance to the asset centre, metres")
    parser.add_argument("--fov", type=float, help="in-game vertical field of view, degrees")
    parser.add_argument("--screen-height", type=int, default=DEFAULT_SCREEN_HEIGHT, help="game screen height in pixels")
    parser.add_argument("--pixel-height", type=float,
                        help="instead of distance / fov: the asset's on-screen height in pixels")
    parser.add_argument("--azimuth", type=float, default=35.0, help="gameplay camera azimuth, degrees")
    parser.add_argument("--elevation", type=float, default=15.0, help="gameplay camera elevation, degrees")
    return parser


def view_direction(azimuth_degrees: float, elevation_degrees: float) -> np.ndarray:
    """
    Unit vector from the subject towards the camera.

    :param azimuth_degrees: 0 front (-Y), 90 right (+X).
    :param elevation_degrees: Above the horizon.
    :returns: (3,) direction.
    """
    azimuth, elevation = math.radians(azimuth_degrees), math.radians(elevation_degrees)
    return np.array([math.sin(azimuth) * math.cos(elevation), -math.cos(azimuth) * math.cos(elevation),
                     math.sin(elevation)])


def _camera_basis(toward_camera: np.ndarray) -> ortho_views.ViewBasis:
    """A camera basis looking against `toward_camera` with world Z as up (Y for straight-down views)."""
    forward = -toward_camera
    world_up = np.array([0.0, 1.0, 0.0]) if abs(forward[2]) > VERTICAL_VIEW_DOT else np.array([0.0, 0.0, 1.0])
    right = np.cross(forward, world_up)
    right /= np.linalg.norm(right)
    return ortho_views.ViewBasis(forward=forward, right=right, up=np.cross(right, forward))


def _bounding_sphere(objects: list) -> tuple:
    """Centre of the world bounding box and the radius of the sphere around it, from world vertices."""
    points = np.concatenate([construction_kit.world_vertices(obj) for obj in objects])
    center = (points.min(axis=0) + points.max(axis=0)) / 2.0
    return center, float(np.linalg.norm(points - center, axis=1).max())


def _configure_workbench(mode: str, width: int, height: int) -> None:
    """Workbench settings for a sheet mode."""
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "Standard"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.show_cavity = False
    shading.show_shadows = False
    shading.show_object_outline = False
    shading.color_type = {"clay": "SINGLE", "parts": "RANDOM", "wire": "OBJECT"}[mode]
    shading.single_color = CLAY_COLOR[:3]


def _render(path: str) -> np.ndarray:
    """Renders the scene camera to a file and reads it back (row 0 at the top)."""
    bpy.context.scene.render.filepath = os.path.abspath(path)
    outcome = bpy.ops.render.render(write_still=True)
    if "FINISHED" not in outcome:
        raise RuntimeError(f"render did not finish: {outcome}")
    return tool_common.load_image(path)


def _wire_overlays(objects: list, thickness: float) -> list:
    """Linked copies of each object carrying a black wireframe, laid over the clay originals."""
    overlays = []
    for obj in objects:
        obj.color = CLAY_COLOR
        overlay = obj.copy()
        overlay.name = f"_wire_{obj.name}"
        overlay.color = WIRE_COLOR
        bpy.context.scene.collection.objects.link(overlay)
        wire = overlay.modifiers.new("_ReviewWire", "WIREFRAME")
        wire.thickness = thickness
        wire.use_replace = True
        # Even offset divides by the cosine of the angle between a vertex normal and its faces. On a knife
        # edge or a short-edged rim that angle is near 90 degrees, and the wire shoots out as a spike up to
        # metres long. Plain offset keeps every wire within its thickness of the surface.
        wire.use_even_offset = False
        overlays.append(overlay)
    return overlays


def _sheet_tile(objects: list, view: str, mode: str, center: np.ndarray, radius: float, tile: int, path: str) -> np.ndarray:
    """Renders one sheet tile framing the bounding sphere."""
    azimuth, elevation, orthographic = REVIEW_VIEWS[view]
    basis = _camera_basis(view_direction(azimuth, elevation))
    camera = ortho_views.view_camera()
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.sensor_width = SENSOR_WIDTH_MM
    if orthographic:
        camera.data.type = "ORTHO"
        camera.data.ortho_scale = 2.0 * radius * FRAME_MARGIN
        distance = radius * 4.0 + 1.0
    else:
        camera.data.type = "PERSP"
        camera.data.lens = SHEET_LENS_MM
        half_angle = math.atan(SENSOR_WIDTH_MM / 2.0 / SHEET_LENS_MM)
        distance = radius * FRAME_MARGIN / math.sin(half_angle)
    camera.data.clip_start = max(MINIMUM_CLIP_START, distance - radius * 2.0)
    camera.data.clip_end = distance + radius * 2.0
    ortho_views.place_camera(camera, basis, center, distance)
    _configure_workbench(mode, tile, tile)
    shown = list(objects)
    overlays = []
    if mode == "wire":
        pixel_size = 2.0 * radius * FRAME_MARGIN / tile
        overlays = _wire_overlays(objects, pixel_size * WIRE_PIXELS)
        shown += overlays
    try:
        with ortho_views.render_only(shown):
            return _render(path)
    finally:
        for overlay in overlays:
            bpy.data.objects.remove(overlay, do_unlink=True)


def contact_sheet(objects: list, views: list, modes: list, tile: int, out_directory: str) -> dict:
    """
    Renders every view in every mode and lays them out as one sheet: one row per mode.

    :param objects: Objects to show.
    :param views: Review view names.
    :param modes: Sheet modes.
    :param tile: Tile size in pixels.
    :param out_directory: Output folder.
    :returns: {"sheet": path, "rows": modes, "columns": views}.
    """
    center, radius = _bounding_sphere(objects)
    rows = []
    for mode in modes:
        tiles = []
        for view in views:
            rgba = _sheet_tile(objects, view, mode, center, radius, tile,
                               os.path.join(out_directory, "tiles", f"{mode}_{view}.png"))
            tiles.append(rgba[:, :, :3] * rgba[:, :, 3:4] + np.array(SHEET_BACKGROUND) * (1.0 - rgba[:, :, 3:4]))
        rows.append(np.concatenate(tiles, axis=1))
    sheet = tool_common.save_image(os.path.join(out_directory, "review_sheet.png"), np.concatenate(rows, axis=0))
    return {"sheet": sheet, "rows": modes, "columns": views}


def _projected_bounds(camera: bpy.types.Object, points: np.ndarray) -> tuple:
    """Normalised (0..1) screen bounds of world points seen by a camera: (left, bottom, right, top)."""
    scene = bpy.context.scene
    projected = np.array([tuple(world_to_camera_view(scene, camera, Vector(point)))[:2] for point in points])
    return (*projected.min(axis=0), *projected.max(axis=0))


def _place_gameplay_camera(camera: bpy.types.Object, basis: ortho_views.ViewBasis, center: np.ndarray,
                           distance: float) -> None:
    """Moves the gameplay camera to a distance and refreshes the scene so projections see it."""
    camera.data.clip_end = distance * GAMEPLAY_CLIP_FACTOR + GAMEPLAY_CLIP_MARGIN
    ortho_views.place_camera(camera, basis, center, distance)
    bpy.context.view_layer.update()


def _fit_distance(camera: bpy.types.Object, basis: ortho_views.ViewBasis, center: np.ndarray, points: np.ndarray,
                  pixel_height: float, screen_height: int, start_distance: float) -> float:
    """
    Finds the camera distance at which the asset's projected height is `pixel_height`. On-screen size
    falls roughly as 1 / distance, so a few proportional corrections converge.
    """
    distance = start_distance
    for _ in range(GAMEPLAY_FIT_STEPS):
        _place_gameplay_camera(camera, basis, center, distance)
        _, bottom, _, top = _projected_bounds(camera, points)
        distance *= (top - bottom) * screen_height / pixel_height
    _place_gameplay_camera(camera, basis, center, distance)
    return distance


def gameplay_render(objects: list, options, out_directory: str) -> dict:
    """
    Renders the asset at its in-game size: a perspective camera at the game distance and vertical field
    of view, cropped to the asset, so the image is as many pixels tall as the asset is on screen. With
    --pixel-height the camera distance is solved to give exactly that on-screen height.

    :param objects: Objects to show.
    :param options: Parsed options (distance, fov, screen_height, pixel_height, azimuth, elevation).
    :param out_directory: Output folder.
    :returns: Paths, the camera distance, and the projected and rendered on-screen pixel heights.
    """
    points = np.concatenate([construction_kit.world_vertices(obj) for obj in objects])
    center = (points.min(axis=0) + points.max(axis=0)) / 2.0
    fov_degrees = options.fov or DEFAULT_GAMEPLAY_FOV
    basis = _camera_basis(view_direction(options.azimuth, options.elevation))
    camera = ortho_views.view_camera()
    camera.data.type = "PERSP"
    camera.data.sensor_fit = "VERTICAL"
    camera.data.angle = math.radians(fov_degrees)
    camera.data.clip_start = GAMEPLAY_CLIP_START
    screen_width = int(round(options.screen_height * SCREEN_ASPECT))
    _configure_workbench("clay", screen_width, options.screen_height)
    if options.pixel_height:
        extent = float(np.linalg.norm(points.max(axis=0) - points.min(axis=0)))
        start = extent * options.screen_height / (2.0 * math.tan(math.radians(fov_degrees) / 2.0) * options.pixel_height)
        distance = _fit_distance(camera, basis, center, points, options.pixel_height, options.screen_height, start)
    else:
        distance = options.distance
        _place_gameplay_camera(camera, basis, center, distance)
    left, bottom, right, top = _projected_bounds(camera, points)
    projected_pixels = (top - bottom) * options.screen_height
    padding_x = GAMEPLAY_PADDING_PIXELS / screen_width
    padding_y = GAMEPLAY_PADDING_PIXELS / options.screen_height
    render = bpy.context.scene.render
    render.use_border = True
    render.use_crop_to_border = True
    render.border_min_x, render.border_max_x = max(0.0, left - padding_x), min(1.0, right + padding_x)
    render.border_min_y, render.border_max_y = max(0.0, bottom - padding_y), min(1.0, top + padding_y)
    base = os.path.join(out_directory, f"gameplay_{int(round(projected_pixels))}px")
    try:
        with ortho_views.render_only(objects):
            rgba = _render(f"{base}.png")
    finally:
        render.use_border = False
    rows = np.flatnonzero((rgba[:, :, 3] > 0.5).any(axis=1))
    rendered_pixels = int(rows[-1] - rows[0] + 1) if rows.size else 0
    enlarged = np.repeat(np.repeat(rgba, GAMEPLAY_ENLARGEMENT, axis=0), GAMEPLAY_ENLARGEMENT, axis=1)
    flat = enlarged[:, :, :3] * enlarged[:, :, 3:4] + np.array(SHEET_BACKGROUND) * (1.0 - enlarged[:, :, 3:4])
    return {"image": f"{base}.png", "enlarged": tool_common.save_image(f"{base}_x{GAMEPLAY_ENLARGEMENT}.png", flat),
            "distance_m": round(distance, 3), "fov_degrees": fov_degrees, "screen_height": options.screen_height,
            "azimuth_degrees": options.azimuth, "elevation_degrees": options.elevation,
            "projected_pixel_height": round(projected_pixels, 1), "rendered_pixel_height": rendered_pixels}


def run(options) -> dict:
    """
    Renders the contact sheet and, when a distance or pixel height is given, the gameplay render.

    :param options: Parsed options.
    :returns: Paths and numbers of everything written.
    """
    views = [view for view in options.views.split(",") if view]
    modes = [mode for mode in options.modes.split(",") if mode]
    unknown = [view for view in views if view not in REVIEW_VIEWS] + [mode for mode in modes if mode not in MODES]
    if unknown:
        raise tool_common.OptionsError(f"unknown views or modes: {unknown}")
    wants_gameplay = options.pixel_height is not None or options.distance is not None
    if options.distance is not None and options.fov is None:
        raise tool_common.OptionsError("--distance needs --fov")
    tool_common.load_model(options.model)
    objects = tool_common.resolve_objects(options.objects)
    out_directory = os.path.abspath(options.out)
    result = {"contact_sheet": contact_sheet(objects, views, modes, options.tile, out_directory)}
    if wants_gameplay:
        result["gameplay"] = gameplay_render(objects, options, out_directory)
    return result


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
