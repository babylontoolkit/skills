"""
blueprint -- set the reference views up as a modelling blueprint at real scale, the way modellers start.

Every straight view of a stations spec becomes an image empty in its own view plane, sized and placed
exactly from its pixels_per_metre and origin_pixel: image right / up along the view's world axes, centred
where the registration puts the image centre, set just behind the subject along the view direction, drawn
behind geometry, visible only in its own axis-aligned orthographic view and at low opacity. Each view gets
an orthographic camera that frames its image, and a wire box marks the known dimensions (the traced subject
extent on any axis the brief leaves open). Everything lives in the "_Blueprint" collection and every name
starts with "_", so no tool measures or exports it. A build script starts from it with
`construction_kit.load_blueprint(path)` (or by opening the file).

With --model, the model is also rendered through every registered view and drawn over its reference image
(shaded at half strength, its outline in orange): blueprint_<view>.png shows the model sitting on the
reference at world scale. The registration used for every view is written to <out>.json.

    node bt-blender.mjs blueprint --spec refs/spec.json --out blueprint.blend [--opacity 0.35]
        [--model asset.blend] [--render-dir dir]
"""
import os
import sys

sys.dont_write_bytecode = True
SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIRECTORY not in sys.path:
    sys.path.insert(0, SCRIPT_DIRECTORY)

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

import construction_kit  # noqa: E402
import evidence_sheet  # noqa: E402
import image_measure  # noqa: E402
import ortho_views  # noqa: E402
import tool_common  # noqa: E402
import view_consistency  # noqa: E402

TOOL_NAME = "blueprint"

DEFAULT_OPACITY = 0.35

# Gap between the subject's far side and the image plane set behind it, metres.
PLANE_GAP_METRES = 0.05

# Extra room between a view camera and the subject, metres.
CAMERA_CLEARANCE_METRES = 1.0

REFERENCE_BOX_NAME = "_bp_reference_box"

# Overlay drawing: the model's shaded render is blended in at this strength, its outline in this colour.
MODEL_BLEND = 0.5
MODEL_OUTLINE_COLOR = (1.0, 0.45, 0.05)
MODEL_OUTLINE_PIXELS = 2


def build_parser() -> tool_common.ToolArgumentParser:
    """The tool's command-line options."""
    parser = tool_common.ToolArgumentParser(prog=TOOL_NAME, description=__doc__.strip().splitlines()[0])
    parser.add_argument("--spec", required=True, help="stations spec JSON: registered straight views")
    parser.add_argument("--out", required=True, help="blueprint .blend to write")
    parser.add_argument("--opacity", type=float, default=DEFAULT_OPACITY, help="reference image opacity 0..1")
    parser.add_argument("--model", help="also draw this model over every reference view (.blend .glb .gltf .fbx .obj)")
    parser.add_argument("--objects", nargs="*", help="model objects to draw (default the spec's, else every visible mesh)")
    parser.add_argument("--render-dir", help="folder for blueprint_<view>.png (default: the --out folder)")
    return parser


def _spec_views(spec: dict) -> list:
    """The spec's views, each checked to name a straight view."""
    views = spec.get("views") or []
    if not views:
        raise ValueError("the spec has no views")
    for view in views:
        for key in ("name", "view", "image"):
            if key not in view:
                raise ValueError(f"every view needs '{key}'")
        ortho_views.view_basis(view["view"])
    return views


def subject_extents(views: list, spec_directory: str) -> dict:
    """
    The subject's world interval on each axis, averaged over the views that show it.

    :param views: Spec views.
    :param spec_directory: Folder relative paths start from.
    :returns: {axis: [minimum, maximum]} in metres.
    """
    collected = {}
    for view in views:
        for axis, interval in view_consistency.view_extents(view, spec_directory).items():
            collected.setdefault(axis, []).append(interval)
    return {axis: np.mean(np.array(intervals), axis=0).tolist() for axis, intervals in collected.items()}


def _depth_offset(basis: ortho_views.ViewBasis, extents: dict) -> float:
    """How far along the view direction the image plane sits: just past the subject's far side."""
    axis, sign = ortho_views.axis_of(basis.forward)
    low, high = extents.get(axis, (0.0, 0.0))
    return max(sign * low, sign * high) + PLANE_GAP_METRES


def _view_rotation(basis: ortho_views.ViewBasis) -> Matrix:
    """Rotation whose local X is image right, local Y image up and local Z points back at the viewer."""
    return Matrix((tuple(basis.right), tuple(basis.up), tuple(-basis.forward))).transposed().to_4x4()


def _image_empty(name: str, image: bpy.types.Image, size: float, opacity: float) -> bpy.types.Object:
    """An image empty set up as a blueprint: behind geometry, only in its own axis-aligned ortho view."""
    empty = bpy.data.objects.new(name, None)
    empty.empty_display_type = "IMAGE"
    empty.data = image
    empty.empty_display_size = size
    empty.empty_image_offset = (-0.5, -0.5)
    empty.empty_image_depth = "BACK"
    empty.empty_image_side = "FRONT"
    empty.show_empty_image_only_axis_aligned = True
    empty.show_empty_image_orthographic = True
    empty.show_empty_image_perspective = False
    empty.use_empty_image_alpha = True
    empty.color[3] = opacity
    empty.hide_select = True
    return empty


def _view_camera(name: str, frame: ortho_views.PixelFrame, basis: ortho_views.ViewBasis, center: np.ndarray,
                 reach: float) -> bpy.types.Object:
    """An orthographic camera on the view axis that frames the whole reference image."""
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    camera.data.type = "ORTHO"
    camera.data.sensor_fit = "AUTO"
    camera.data.ortho_scale = max(frame.width, frame.height) / frame.pixels_per_metre
    distance = reach + CAMERA_CLEARANCE_METRES
    camera.data.clip_start = ortho_views.ORTHO_CLIP_START
    camera.data.clip_end = distance + reach + CAMERA_CLEARANCE_METRES
    camera.matrix_world = Matrix.Translation(Vector(center - basis.forward * distance)) @ _view_rotation(basis)
    camera["bt_resolution"] = [frame.width, frame.height]
    return camera


def place_view(view_spec: dict, spec_directory: str, extents: dict, opacity: float,
               collection: bpy.types.Collection) -> dict:
    """
    Puts one reference view into the blueprint: its image empty and its camera.

    :param view_spec: The spec view.
    :param spec_directory: Folder relative paths start from.
    :param extents: Subject extents per axis (for the image depth).
    :param opacity: Image opacity.
    :param collection: The blueprint collection.
    :returns: The registration used, per view.
    """
    image_path = os.path.normpath(os.path.join(spec_directory, view_spec["image"]))
    image = bpy.data.images.load(image_path, check_existing=True)
    width, height = image.size
    frame = ortho_views.frame_from_spec(view_spec, width, height)
    basis = ortho_views.view_basis(view_spec["view"])
    scale = frame.pixels_per_metre
    plane_center = (basis.right * (width / 2.0 - frame.origin_column) / scale
                    + basis.up * (frame.origin_row - height / 2.0) / scale)
    depth = _depth_offset(basis, extents)
    center = plane_center + basis.forward * depth
    name = view_spec["name"]
    empty = _image_empty(f"_bp_{name}_image", image, max(width, height) / scale, opacity)
    empty.matrix_world = Matrix.Translation(Vector(center)) @ _view_rotation(basis)
    camera = _view_camera(f"_bp_{name}_camera", frame, basis, plane_center, depth + PLANE_GAP_METRES)
    for obj in (empty, camera):
        obj["bt_view"] = view_spec["view"]
        collection.objects.link(obj)
    right_axis, right_sign = ortho_views.axis_of(basis.right)
    up_axis, up_sign = ortho_views.axis_of(basis.up)
    corners = {label: (center + basis.right * (column - width / 2.0) / scale
                       + basis.up * (height / 2.0 - row) / scale).round(5).tolist()
               for label, (column, row) in (("top_left", (0, 0)), ("bottom_right", (width, height)))}
    return {"name": name, "view": view_spec["view"], "image": image_path, "image_size_px": [width, height],
            "pixels_per_metre": scale, "origin_pixel": [frame.origin_column, frame.origin_row],
            "image_right": f"{'+' if right_sign > 0 else '-'}{right_axis}",
            "image_up": f"{'+' if up_sign > 0 else '-'}{up_axis}",
            "world_size_m": [round(width / scale, 5), round(height / scale, 5)],
            "image_center_world": center.round(5).tolist(), "image_corners_world": corners,
            "depth_offset_m": round(depth, 5), "image_object": empty.name, "camera": camera.name}


def reference_box(spec: dict, extents: dict, collection: bpy.types.Collection) -> dict:
    """
    A wire box at the known dimensions, centred on the traced subject (traced size on axes the brief leaves
    open).

    :param spec: The spec (its "known_dimensions").
    :param extents: Traced subject extents per axis.
    :param collection: The blueprint collection.
    :returns: {"object", "size_m", "center_m", "size_source"}.
    """
    known = spec.get("known_dimensions") or {}
    size, center, source = [], [], {}
    for axis in ortho_views.AXIS_NAMES:
        low, high = extents.get(axis, (0.0, 0.0))
        center.append((low + high) / 2.0)
        if axis in known:
            size.append(float(known[axis]))
            source[axis] = "known"
        else:
            size.append(high - low)
            source[axis] = "traced"
    mesh = bpy.data.meshes.new(REFERENCE_BOX_NAME)
    edit_mesh = bmesh.new()
    bmesh.ops.create_cube(edit_mesh, size=1.0)
    bmesh.ops.scale(edit_mesh, vec=Vector(size), verts=edit_mesh.verts)
    bmesh.ops.translate(edit_mesh, vec=Vector(center), verts=edit_mesh.verts)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    box = bpy.data.objects.new(REFERENCE_BOX_NAME, mesh)
    box.display_type = "WIRE"
    box.hide_render = True
    box.hide_select = True
    collection.objects.link(box)
    return {"object": box.name, "size_m": np.round(size, 5).tolist(), "center_m": np.round(center, 5).tolist(),
            "size_source": source}


def build_blueprint(spec: dict, spec_directory: str, out_path: str, opacity: float) -> dict:
    """
    Builds and saves the blueprint .blend.

    :returns: {"views": [...], "reference_box": {...}, "blend"}.
    """
    construction_kit.clear_default_scene()
    views = _spec_views(spec)
    extents = subject_extents(views, spec_directory)
    collection = bpy.data.collections.new(construction_kit.BLUEPRINT_COLLECTION)
    bpy.context.scene.collection.children.link(collection)
    placed = [place_view(view, spec_directory, extents, opacity, collection) for view in views]
    box = reference_box(spec, extents, collection)
    first = placed[0]
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = first["image_size_px"]
    scene.camera = bpy.data.objects[first["camera"]]
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out_path)
    return {"views": placed, "reference_box": box, "subject_extents_m": extents, "blend": out_path}


def draw_model_overlays(spec: dict, spec_directory: str, model: str, object_names, render_directory: str) -> list:
    """
    Renders the model through every registered view and draws it over the reference image.

    :returns: Per view {"name", "overlay", "model_visible"}.
    """
    tool_common.load_model(model)
    objects = tool_common.resolve_objects(object_names or spec.get("objects"))
    overlays = []
    for view in _spec_views(spec):
        reference = tool_common.load_image(os.path.normpath(os.path.join(spec_directory, view["image"])))
        height, width = reference.shape[:2]
        frame = ortho_views.frame_from_spec(view, width, height)
        render_path = os.path.join(render_directory, "blueprint_renders", f"{view['name']}_shaded.png")
        shaded = ortho_views.render_view(objects, view["view"], frame, render_path, "shaded")
        mask = shaded[:, :, 3] > 0.5
        picture = reference[:, :, :3].copy()
        picture[mask] = picture[mask] * (1.0 - MODEL_BLEND) + shaded[mask, :3] * MODEL_BLEND
        evidence_sheet.draw_mask_outline(picture, image_measure.dilate(mask, 1), MODEL_OUTLINE_COLOR, MODEL_OUTLINE_PIXELS)
        path = tool_common.save_image(os.path.join(render_directory, f"blueprint_{view['name']}.png"), picture)
        overlays.append({"name": view["name"], "overlay": path, "model_visible": bool(mask.any())})
    return overlays


def run(options) -> dict:
    """
    Builds the blueprint, and with --model the overlay renders.

    :param options: Parsed options.
    :returns: The tool result.
    """
    if not 0.0 <= options.opacity <= 1.0:
        raise tool_common.OptionsError("--opacity must be within 0..1")
    spec_path = os.path.abspath(options.spec)
    spec_directory = os.path.dirname(spec_path)
    spec = tool_common.load_json(spec_path)
    out_path = os.path.abspath(options.out)
    result = build_blueprint(spec, spec_directory, out_path, options.opacity)
    if options.model:
        render_directory = os.path.abspath(options.render_dir or os.path.dirname(out_path))
        result["overlays"] = draw_model_overlays(spec, spec_directory, os.path.abspath(options.model),
                                                 options.objects, render_directory)
    result["pass"] = True
    result["report_json"] = tool_common.write_json(os.path.splitext(out_path)[0] + ".json", result)
    return result


if __name__ == "__main__":
    tool_common.run_tool(TOOL_NAME, build_parser(), run)
