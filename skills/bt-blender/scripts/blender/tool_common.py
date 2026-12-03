"""
Shared plumbing for the bt-blender tools: the command-line contract, scene loading, object selection and
image input / output.

Every tool follows one contract:
  - it runs inside Blender: blender --background --factory-startup --python-exit-code 1 --python <tool>.py -- <options>
  - it prints exactly one result line, RESULT_PREFIX followed by compact JSON;
  - it exits 0 when it ran and its gate passed, 1 when its gate failed or it raised, 2 for bad options.
"""
import argparse
import json
import os
import sys
import traceback

import bpy
import numpy as np

# Marks the single JSON result line on stdout; the launcher looks for it.
RESULT_PREFIX = "BT_BLENDER_RESULT "

# Exit codes shared by every tool.
EXIT_PASSED = 0
EXIT_FAILED = 1
EXIT_BAD_OPTIONS = 2

# Set this environment variable to print the Python traceback behind an error to stderr.
TRACEBACK_ENVIRONMENT_VARIABLE = "BT_BLENDER_TRACEBACK"

# Model formats a tool can load, by extension, with the import operator and its keyword arguments.
# FBX is imported with its leaf bones: ignore_leaf_bones drops the last bone of EVERY chain, real end bones
# (toes, hand slots) included, so it is used only when the file really carries "_end" leaf markers.
# glTF is imported without bone shapes: by default the importer adds a 2 m "Icosphere" display object (in a
# "glTF_not_exported" collection) to any file with a skin, which a tool would count as part of the asset
# (it made a 0.4 m rigged part re-import as 1.9 x 2.0 x 2.4 m on Blender 5.3.0).
GLTF_IMPORT_SETTINGS = {"disable_bone_shape": True}
IMPORTERS = {
    ".glb": ("gltf", GLTF_IMPORT_SETTINGS),
    ".gltf": ("gltf", GLTF_IMPORT_SETTINGS),
    ".fbx": ("fbx", {}),
    ".obj": ("obj", {}),
}

# Name suffix of the leaf bones an FBX exporter appends to every chain (Blender's add_leaf_bones).
LEAF_BONE_SUFFIX = "_end"

# Object types that render as geometry.
GEOMETRY_TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META"}

# Blender file formats by output image extension.
IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}


class OptionsError(Exception):
    """Raised for invalid command-line options, so the tool can report them as JSON instead of exiting."""


class ToolArgumentParser(argparse.ArgumentParser):
    """An ArgumentParser that raises OptionsError instead of printing usage and exiting."""

    def error(self, message):
        """
        Turns an argparse error into an exception the tool contract reports as JSON.

        :param message: argparse's description of the problem.
        :raises OptionsError: always.
        """
        raise OptionsError(message)


def script_arguments() -> list:
    """
    The arguments meant for the tool: everything after Blender's `--` separator.

    :returns: The argument list (empty when there is no separator).
    """
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def _json_default(value):
    """Makes numpy scalars, arrays and tuples JSON-serialisable."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    return str(value)


def emit_result(result: dict) -> None:
    """
    Prints the single result line.

    :param result: The tool's result; it must be JSON-serialisable (numpy values are converted).
    """
    print(RESULT_PREFIX + json.dumps(result, separators=(",", ":"), default=_json_default), flush=True)


def write_json(path: str, data: dict) -> str:
    """
    Writes a JSON evidence file, creating its folder.

    :param path: Output path.
    :param data: The data.
    :returns: The absolute path written.
    """
    absolute = os.path.abspath(path)
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    with open(absolute, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, default=_json_default)
    return absolute


def run_tool(tool_name: str, parser: argparse.ArgumentParser, run_function) -> None:
    """
    Parses the options, runs the tool, prints its result and exits with the contract's code.
    A result whose "pass" is False exits 1; an exception is reported as {"ok": false, "error": ...}.

    :param tool_name: Name reported in the result.
    :param parser: The tool's ToolArgumentParser.
    :param run_function: Callable taking the parsed options and returning the result dict.
    """
    try:
        options = parser.parse_args(script_arguments())
    except OptionsError as error:
        emit_result({"ok": False, "tool": tool_name, "error": f"bad options: {error}", "usage": parser.format_usage().strip()})
        sys.exit(EXIT_BAD_OPTIONS)
    try:
        result = run_function(options)
    except OptionsError as error:
        emit_result({"ok": False, "tool": tool_name, "error": f"bad options: {error}", "usage": parser.format_usage().strip()})
        sys.exit(EXIT_BAD_OPTIONS)
    except Exception as error:  # the contract reports every failure as JSON
        if os.environ.get(TRACEBACK_ENVIRONMENT_VARIABLE):
            traceback.print_exc()
        emit_result({"ok": False, "tool": tool_name, "error": f"{type(error).__name__}: {error}"})
        sys.exit(EXIT_FAILED)
    result = {"ok": True, "tool": tool_name, **result}
    emit_result(result)
    sys.exit(EXIT_PASSED if result.get("pass", True) else EXIT_FAILED)


def clear_scene() -> None:
    """
    Empties the scene. `--factory-startup` loads Blender's default Cube, Camera and Light, and a tool that
    measured "every mesh" would measure that Cube too.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)


def load_model(path) -> None:
    """
    Opens a .blend, or imports a model into an empty scene. With no path the current scene is kept, which
    is how a tool runs on a file opened on Blender's command line. An FBX keeps every bone; only when it
    carries "_end" leaf markers is it re-imported with ignore_leaf_bones (guide 8.2a).

    :param path: .blend, .glb, .gltf, .fbx or .obj path, or None.
    :raises FileNotFoundError: when the file does not exist.
    :raises ValueError: for an unsupported extension.
    :raises RuntimeError: when the import operator does not finish.
    """
    if not path:
        return
    absolute = os.path.abspath(path)
    if not os.path.isfile(absolute):
        raise FileNotFoundError(f"model not found: {absolute}")
    extension = os.path.splitext(absolute)[1].lower()
    if extension == ".blend":
        bpy.ops.wm.open_mainfile(filepath=absolute)
        return
    if extension not in IMPORTERS:
        raise ValueError(f"unsupported model format '{extension}'; use .blend, {', '.join(IMPORTERS)}")
    importer_name, keyword_arguments = IMPORTERS[extension]
    _import(absolute, importer_name, keyword_arguments)
    if importer_name == "fbx" and _has_leaf_markers():
        _import(absolute, importer_name, dict(keyword_arguments, ignore_leaf_bones=True))


def _import(path: str, importer_name: str, keyword_arguments: dict) -> None:
    """Imports one file into an emptied scene, raising when the operator does not finish."""
    clear_scene()
    if importer_name == "obj":
        outcome = bpy.ops.wm.obj_import(filepath=path, **keyword_arguments)
    else:
        outcome = getattr(bpy.ops.import_scene, importer_name)(filepath=path, **keyword_arguments)
    if "FINISHED" not in outcome:
        raise RuntimeError(f"import of {path} did not finish: {outcome}")


def _has_leaf_markers() -> bool:
    """True when an imported armature carries exporter-made leaf bones (names ending LEAF_BONE_SUFFIX)."""
    return any(bone.name.endswith(LEAF_BONE_SUFFIX) for armature in bpy.data.armatures for bone in armature.bones)


def resolve_objects(names=None, types=("MESH",)) -> list:
    """
    The objects a tool works on: the named ones, or else every visible, renderable object of the given
    types. Objects whose names start with "_" (cutters, helpers, cameras made by a tool) are skipped.

    :param names: Object names, or None / empty for "all".
    :param types: Accepted object types.
    :returns: The objects.
    :raises KeyError: when a named object is missing.
    :raises ValueError: when nothing is left to work on.
    """
    if names:
        missing = [name for name in names if name not in bpy.data.objects]
        if missing:
            raise KeyError(f"objects not found: {missing}")
        objects = [bpy.data.objects[name] for name in names]
    else:
        objects = [candidate for candidate in bpy.context.scene.objects
                   if candidate.type in types and not candidate.name.startswith("_")
                   and candidate.visible_get() and not candidate.hide_render]
    objects = [candidate for candidate in objects if candidate.type in types]
    if not objects:
        raise ValueError(f"no {'/'.join(types)} objects to work on")
    return objects


def load_image(path: str) -> np.ndarray:
    """
    Loads an image as raw stored values (no colour management), row 0 at the top.

    :param path: Any image format Blender reads.
    :returns: float32 array (height, width, 4).
    :raises FileNotFoundError: when the file does not exist.
    :raises RuntimeError: when it is not a readable image.
    """
    absolute = os.path.abspath(path)
    if not os.path.isfile(absolute):
        raise FileNotFoundError(f"image not found: {absolute}")
    try:
        image = bpy.data.images.load(absolute, check_existing=False)
    except RuntimeError as error:
        raise RuntimeError(f"cannot read image '{absolute}': {error}") from error
    image.colorspace_settings.name = "Non-Color"
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    if width == 0 or height == 0:
        raise RuntimeError(f"image '{absolute}' is empty")
    return pixels.reshape(height, width, 4)[::-1].copy()


def save_image(path: str, pixels: np.ndarray) -> str:
    """
    Saves an RGB or RGBA float array (row 0 at the top, values 0..1) as an 8-bit image; values are written
    as they are.

    :param path: Output path; the extension picks the format (png, jpg, webp).
    :param pixels: float array (height, width, 3 or 4).
    :returns: The absolute path written.
    :raises ValueError: for an unsupported extension.
    """
    absolute = os.path.abspath(path)
    extension = os.path.splitext(absolute)[1].lower()
    if extension not in IMAGE_FORMATS:
        raise ValueError(f"unsupported image extension '{extension}'")
    height, width = pixels.shape[:2]
    rgba = np.ones((height, width, 4), dtype=np.float32)
    channels = min(4, pixels.shape[2])
    rgba[:, :, :channels] = np.clip(pixels[:, :, :channels], 0.0, 1.0)
    image = bpy.data.images.new(os.path.basename(absolute), width, height, alpha=True)
    image.colorspace_settings.name = "Non-Color"
    image.pixels.foreach_set(rgba[::-1].ravel())
    os.makedirs(os.path.dirname(absolute), exist_ok=True)
    image.filepath_raw = absolute
    image.file_format = IMAGE_FORMATS[extension]
    image.save()
    bpy.data.images.remove(image)
    return absolute


def load_json(path: str) -> dict:
    """
    Reads a JSON spec file.

    :param path: Path to the file.
    :returns: The parsed object.
    :raises FileNotFoundError: when the file does not exist.
    """
    absolute = os.path.abspath(path)
    if not os.path.isfile(absolute):
        raise FileNotFoundError(f"spec not found: {absolute}")
    with open(absolute, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)
