"""
World-registered orthographic views for bt-blender: the named straight views, the pixel frame that ties a
reference image to world coordinates, and Workbench renders of the model through a camera that covers
exactly the reference image's world window. A model that is too short or sits off its axis therefore
renders too short or off axis; nothing is re-centred or re-scaled away.

Portions adapted from majidmanzarpour/blender-game-skills (mirrored as Godsified/blender-game-skills-for-claude,
skills/blender-image-to-3d/scripts/world_gate.py: the orthographic camera placed over the reference
matte's world window) -- Copyright (c) 2026 Majid Manzarpour, MIT License:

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

View names follow Blender's numpad views, with the model facing -Y (the glTF / BabylonJS forward):
front looks along +Y, back along -Y, right along -X (camera on +X), left along +X, top straight down and
bottom straight up. Image right is forward x up; image up is the listed up axis.
"""
import contextlib
import os
from dataclasses import dataclass

import bpy
import numpy as np
from mathutils import Matrix, Vector

import construction_kit
import tool_common

# Camera forward and image-up direction (Blender world axes) for every named straight view.
VIEW_AXES = {
    "front": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "back": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "right": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "left": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
    "bottom": ((0.0, 0.0, 1.0), (0.0, -1.0, 0.0)),
}

AXIS_NAMES = ("x", "y", "z")

# Silhouette renders are made this many times larger than the reference, then averaged down.
DEFAULT_SUPERSAMPLE = 2

# Extra room between the camera and the model, in metres, beyond the model's own radius.
CAMERA_CLEARANCE_METRES = 1.0

# Name of the temporary camera; the leading underscore keeps it out of every tool's object list.
CAMERA_NAME = "_bt_view_camera"

# Flat grey used for shaded (studio-lit) renders.
SHADED_COLOR = (0.8, 0.8, 0.8)

# Near clip distance of the registered orthographic camera, metres.
ORTHO_CLIP_START = 0.001


@dataclass
class ViewBasis:
    """The three world directions of a straight view, as numpy unit vectors."""

    forward: np.ndarray
    right: np.ndarray
    up: np.ndarray


@dataclass
class PixelFrame:
    """
    Ties an image to world space: its size, its scale and the pixel where the world origin projects.
    origin_column / origin_row are continuous pixel coordinates (row 0 at the top).
    """

    width: int
    height: int
    pixels_per_metre: float
    origin_column: float
    origin_row: float


def view_basis(view: str) -> ViewBasis:
    """
    The camera directions of a named straight view.

    :param view: front, back, right, left, top or bottom.
    :returns: The view's basis.
    :raises ValueError: for an unknown view name.
    """
    if view not in VIEW_AXES:
        raise ValueError(f"unknown view '{view}'; use one of {sorted(VIEW_AXES)}")
    forward, up = (np.array(direction, dtype=np.float64) for direction in VIEW_AXES[view])
    return ViewBasis(forward=forward, right=np.cross(forward, up), up=up)


def axis_of(direction: np.ndarray) -> tuple:
    """
    Names the world axis a unit axis vector lies on.

    :param direction: A unit vector along +/-X, Y or Z.
    :returns: (axis name, sign), e.g. ("y", -1.0).
    """
    index = int(np.argmax(np.abs(direction)))
    return AXIS_NAMES[index], float(np.sign(direction[index]))


def world_to_pixel(points: np.ndarray, basis: ViewBasis, frame: PixelFrame) -> np.ndarray:
    """
    Projects world points into a view's image.

    :param points: (N, 3) world positions in metres.
    :param basis: The view's basis.
    :param frame: The image's pixel frame.
    :returns: (N, 2) continuous (column, row) pixel coordinates.
    """
    columns = frame.origin_column + (points @ basis.right) * frame.pixels_per_metre
    rows = frame.origin_row - (points @ basis.up) * frame.pixels_per_metre
    return np.column_stack((columns, rows))


def coordinate_to_pixel(coordinate: float, image_axis: str, frame: PixelFrame, sign: float) -> float:
    """
    Converts a world coordinate along one of the view's image axes into a pixel column or row.

    :param coordinate: World coordinate in metres.
    :param image_axis: "right" (gives a column) or "up" (gives a row).
    :param frame: The image's pixel frame.
    :param sign: +1 when the world axis points along the image axis, -1 when against it.
    :returns: The continuous pixel coordinate.
    """
    if image_axis == "right":
        return frame.origin_column + sign * coordinate * frame.pixels_per_metre
    return frame.origin_row - sign * coordinate * frame.pixels_per_metre


def pixel_to_coordinate(pixel: float, image_axis: str, frame: PixelFrame, sign: float) -> float:
    """
    Inverse of coordinate_to_pixel.

    :param pixel: Continuous pixel column ("right") or row ("up").
    :param image_axis: "right" or "up".
    :param frame: The image's pixel frame.
    :param sign: +1 when the world axis points along the image axis, -1 when against it.
    :returns: The world coordinate in metres.
    """
    if image_axis == "right":
        return sign * (pixel - frame.origin_column) / frame.pixels_per_metre
    return sign * (frame.origin_row - pixel) / frame.pixels_per_metre


@contextlib.contextmanager
def render_only(objects: list):
    """
    Hides every other renderable object (and every light) for the duration of a render, then restores them.

    :param objects: The objects to keep visible.
    """
    keep = {candidate.name for candidate in objects}
    saved = {}
    for candidate in bpy.context.scene.objects:
        if candidate.type in tool_common.GEOMETRY_TYPES or candidate.type == "LIGHT":
            saved[candidate.name] = candidate.hide_render
            candidate.hide_render = candidate.name not in keep
    try:
        yield
    finally:
        for name, hidden in saved.items():
            if name in bpy.data.objects:
                bpy.data.objects[name].hide_render = hidden


def view_camera() -> bpy.types.Object:
    """The tool's camera, created on first use and made the scene camera."""
    camera = bpy.data.objects.get(CAMERA_NAME)
    if camera is None:
        camera = bpy.data.objects.new(CAMERA_NAME, bpy.data.cameras.new(CAMERA_NAME))
        bpy.context.scene.collection.objects.link(camera)
    bpy.context.scene.camera = camera
    return camera


def place_camera(camera: bpy.types.Object, basis: ViewBasis, look_at: np.ndarray, distance: float) -> None:
    """
    Points a camera along a view's forward direction with the view's up as image up.

    :param camera: The camera object.
    :param basis: The view's basis.
    :param look_at: World point at the centre of the image.
    :param distance: Distance from that point back to the camera, in metres.
    """
    rotation = Matrix((tuple(basis.right), tuple(basis.up), tuple(-basis.forward))).transposed()
    camera.matrix_world = Matrix.Translation(Vector(look_at - basis.forward * distance)) @ rotation.to_4x4()


def _configure_workbench(mode: str, width: int, height: int) -> None:
    """Sets up a transparent Workbench render: flat black for silhouettes, studio grey for shaded."""
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "Standard"
    shading = scene.display.shading
    shading.color_type = "SINGLE"
    shading.show_cavity = False
    shading.show_object_outline = False
    if mode == "silhouette":
        shading.light = "FLAT"
        shading.single_color = (0.0, 0.0, 0.0)
        shading.show_shadows = False
    else:
        shading.light = "STUDIO"
        shading.single_color = SHADED_COLOR
        shading.show_shadows = False
        shading.show_specular_highlight = True


def render_view(objects: list, view: str, frame: PixelFrame, path: str, mode: str = "silhouette",
                supersample: int = DEFAULT_SUPERSAMPLE) -> np.ndarray:
    """
    Renders objects through an orthographic camera that covers exactly the frame's world window.

    :param objects: Objects to render (everything else is hidden).
    :param view: Named straight view.
    :param frame: The reference image's pixel frame; the render has the same size and registration.
    :param path: Where the full-size render is written (PNG).
    :param mode: "silhouette" (flat black, alpha is the mask) or "shaded" (studio-lit grey).
    :param supersample: Render this many times larger, then average down to the frame size.
    :returns: float32 RGBA (frame.height, frame.width, 4), row 0 at the top.
    :raises RuntimeError: when the render does not finish.
    """
    basis = view_basis(view)
    points = np.concatenate([construction_kit.world_vertices(candidate) for candidate in objects])
    center = points.mean(axis=0)
    radius = float(np.linalg.norm(points - center, axis=1).max())
    image_center_column = frame.width / 2.0
    image_center_row = frame.height / 2.0
    look_at = (basis.right * (image_center_column - frame.origin_column) / frame.pixels_per_metre
               + basis.up * (frame.origin_row - image_center_row) / frame.pixels_per_metre)
    # Slide the look-at point along the view axis to the model, so the clip range brackets it.
    look_at = look_at + basis.forward * float((center - look_at) @ basis.forward)
    distance = radius + CAMERA_CLEARANCE_METRES
    camera = view_camera()
    place_camera(camera, basis, look_at, distance)
    camera.data.type = "ORTHO"
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.ortho_scale = frame.width / frame.pixels_per_metre
    camera.data.clip_start = ORTHO_CLIP_START
    camera.data.clip_end = distance * 2.0 + radius
    _configure_workbench(mode, frame.width * supersample, frame.height * supersample)
    bpy.context.scene.render.filepath = os.path.abspath(path)
    with render_only(objects):
        outcome = bpy.ops.render.render(write_still=True)
    if "FINISHED" not in outcome:
        raise RuntimeError(f"render did not finish: {outcome}")
    pixels = tool_common.load_image(path)
    blocks = pixels.reshape(frame.height, supersample, frame.width, supersample, 4)
    return blocks.mean(axis=(1, 3))


def silhouette_mask(objects: list, view: str, frame: PixelFrame, path: str,
                    supersample: int = DEFAULT_SUPERSAMPLE) -> np.ndarray:
    """
    The model's silhouette in a reference frame.

    :param objects: Objects to render.
    :param view: Named straight view.
    :param frame: The reference image's pixel frame.
    :param path: Where the render is written.
    :param supersample: Supersampling factor.
    :returns: Boolean (frame.height, frame.width), True where the model covers the pixel.
    """
    return render_view(objects, view, frame, path, "silhouette", supersample)[:, :, 3] > 0.5


def frame_from_spec(view_spec: dict, width: int, height: int) -> PixelFrame:
    """
    Builds a pixel frame from a view entry of a spec file.

    :param view_spec: Needs "pixels_per_metre" and "origin_pixel": [column, row] (the pixel where the
        world origin projects: the vertical axis column and the ground row for side views).
    :param width: Image width in pixels.
    :param height: Image height in pixels.
    :returns: The frame.
    :raises ValueError: when a field is missing or invalid.
    """
    if "pixels_per_metre" not in view_spec or "origin_pixel" not in view_spec:
        raise ValueError(f"view '{view_spec.get('name', '?')}' needs pixels_per_metre and origin_pixel")
    pixels_per_metre = float(view_spec["pixels_per_metre"])
    if pixels_per_metre <= 0:
        raise ValueError("pixels_per_metre must be positive")
    origin_column, origin_row = (float(value) for value in view_spec["origin_pixel"])
    return PixelFrame(width=width, height=height, pixels_per_metre=pixels_per_metre,
                      origin_column=origin_column, origin_row=origin_row)
