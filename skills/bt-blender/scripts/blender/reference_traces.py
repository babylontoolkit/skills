"""
Traced reference outlines and design curves for bt-blender build scripts, and the stamp that proves a part
was built on them.

The `trace` tool writes traces.json: per reference view the subject's outline in image pixels and in world
metres on the view's plane, plus named design curves as world points. A build script reads it with
`construction_kit.load_traces(path)` (a TraceSet, which records every curve and view the build reads), lays its
blockout, sections, cage lines and loft rails on those curves, and stamps every part it built with
`construction_kit.stamp_traces(objects, path, curves_used=traces.accessed_curves)`. The stamp holds the traces
file's SHA-256 and the curves and views the build read (its provenance). A spec with "require_traces" makes
`world-gate` and `measure-stations` run the trace gate: the stamp must be current, and the geometry must follow
the traces (the `trace_adherence` module), so "built on the traced curves" is measured, not attested.

Pure Python and numpy: no bpy import (objects are only read and written through their custom properties).
"""
import hashlib
import json
import os
from collections.abc import Mapping

import numpy as np

import image_measure

# Custom property holding the SHA-256 of the traces file a part was built on.
TRACES_PROPERTY = "bt_traces"

# Custom property holding the stamp's provenance: JSON {"curves": [...], "views": [...]} the build read.
PROVENANCE_PROPERTY = "bt_traces_provenance"

# Spec key naming the traces file (relative to the spec) every measured part must be stamped with.
REQUIRE_TRACES_KEY = "require_traces"

# Spec key listing, per object, the named design curves its surface must follow: {"Shell": ["side_top"]}.
TRACE_ADHERENCE_KEY = "trace_adherence"

# Side names accepted by the boundary lookups: the largest or smallest crossing.
SIDE_ALIASES = {"max": "max", "upper": "max", "min": "min", "lower": "min"}

AXIS_ORDER = ("x", "y", "z")

# Bytes read per step while hashing a file.
HASH_CHUNK_BYTES = 1 << 20


def file_sha256(path: str) -> str:
    """
    The SHA-256 of a file's bytes.

    :param path: File path.
    :returns: Lower-case hex digest.
    :raises FileNotFoundError: when the file does not exist.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


class AccessRecordingCurves(Mapping):
    """
    The named design curves of a TraceSet as a read-only mapping that records every curve read through it, so
    `TraceSet.accessed_curves` lists what a build really used however it reached the curves.
    """

    def __init__(self, curves: dict, accessed: list):
        """
        :param curves: {name: (N, 3) world points}.
        :param accessed: The list the names read are appended to (shared with the TraceSet).
        """
        self._curves = curves
        self._accessed = accessed

    def __getitem__(self, name: str) -> np.ndarray:
        """One curve's world points (a copy); records the read."""
        if name not in self._curves:
            raise KeyError(f"no traced curve '{name}'; curves: {sorted(self._curves)}")
        if name not in self._accessed:
            self._accessed.append(name)
        return self._curves[name].copy()

    def __contains__(self, name) -> bool:
        """Whether the traces file has the curve; asking reads no curve."""
        return name in self._curves

    def __iter__(self):
        """Curve names, in file order; iterating alone reads no curve."""
        return iter(self._curves)

    def __len__(self) -> int:
        """Number of curves."""
        return len(self._curves)


class TraceSet:
    """
    A loaded traces.json: per-view outlines on the view plane and named world curves.

    Plane coordinates are in the order of the view's `plane_axes` (image right axis first, then image up),
    e.g. ("y", "z") for a side view. World points are (x, y, z) in metres. Every curve and view the build
    reads is recorded (`accessed_curves`, `accessed_views`) for the stamp's provenance.
    """

    def __init__(self, data: dict, path: str = None, sha256: str = None):
        """
        :param data: The parsed traces.json.
        :param path: The file it came from, if any.
        :param sha256: That file's SHA-256, if any.
        """
        self.data = data
        self.path = path
        self.sha256 = sha256
        self.views = data.get("views") or {}
        self._accessed_curves = []
        self._accessed_views = []
        self.curves = AccessRecordingCurves(
            {name: np.array(curve["points_world"], dtype=np.float64).reshape(-1, 3)
             for name, curve in (data.get("curves") or {}).items()}, self._accessed_curves)

    @property
    def accessed_curves(self) -> list:
        """Names of the design curves read so far, in first-read order: pass to `stamp_traces(curves_used=...)`."""
        return list(self._accessed_curves)

    @property
    def accessed_views(self) -> list:
        """Names of the traced views whose outlines were read so far, in first-read order."""
        return list(self._accessed_views)

    def _view(self, view: str) -> dict:
        """The record of one traced view, by its spec name; records the read."""
        if view not in self.views:
            raise KeyError(f"no traced view '{view}'; traced views: {sorted(self.views)}")
        if view not in self._accessed_views:
            self._accessed_views.append(view)
        return self.views[view]

    def curve(self, name: str) -> np.ndarray:
        """
        A named design curve.

        :param name: Curve name from curves.json.
        :returns: (N, 3) world points in metres.
        :raises KeyError: for an unknown curve.
        """
        return self.curves[name]

    def plane_axes(self, view: str) -> tuple:
        """The view's two plane axes, image right first: e.g. ("y", "z")."""
        return tuple(self._view(view)["plane_axes"])

    def depth_axis(self, view: str) -> str:
        """The world axis the view looks along (the one it cannot measure)."""
        return self._view(view)["depth_axis"]

    def outline(self, view: str) -> np.ndarray:
        """
        The subject's traced outer outline on the view plane.

        :param view: Spec view name.
        :returns: (N, 2) plane coordinates in metres, a closed loop (last point joins the first).
        """
        return np.array(self._view(view)["outline_world"], dtype=np.float64).reshape(-1, 2)

    def outline_points(self, view: str, depth: float = 0.0) -> np.ndarray:
        """
        The traced outline as world points, lying in the plane depth_axis = depth.

        :param view: Spec view name.
        :param depth: Coordinate along the view's depth axis, metres.
        :returns: (N, 3) world points.
        """
        plane = self.outline(view)
        points = np.full((len(plane), 3), float(depth))
        for column, axis in enumerate(self.plane_axes(view)):
            points[:, AXIS_ORDER.index(axis)] = plane[:, column]
        return points

    def extent(self, view: str) -> dict:
        """The outline's world interval on each plane axis: {axis: [minimum, maximum]} in metres."""
        return dict(self._view(view)["extent_m"])

    def outline_extent(self, view: str, axis: str, value: float):
        """
        The outline's extent across one station line.

        :param view: Spec view name.
        :param axis: The station axis, one of the view's plane axes (e.g. "y" in a side view).
        :param value: The station's world coordinate on that axis, metres.
        :returns: (minimum, maximum) of the other plane axis where the outline crosses the station, or None
            when the station misses the outline.
        :raises ValueError: when the axis is not on the view's plane.
        """
        axes = self.plane_axes(view)
        if axis not in axes:
            raise ValueError(f"view '{view}' shows {axes}, not '{axis}'")
        return image_measure.polyline_boundary(self.outline(view), axes.index(axis), float(value))

    def outline_boundary(self, view: str, axis: str, value: float, side: str = "max"):
        """
        One side of the outline at a station: e.g. the top line of a side view at a length station
        (`outline_boundary("left", "y", 0.4, "max")` gives z), or the half-width of a top view
        (`outline_boundary("top", "y", 0.4, "max")` gives x).

        :param view: Spec view name.
        :param axis: The station axis, one of the view's plane axes.
        :param value: The station's world coordinate, metres.
        :param side: "max" / "upper" or "min" / "lower" along the other plane axis.
        :returns: The boundary coordinate in metres, or None when the station misses the outline.
        """
        if side not in SIDE_ALIASES:
            raise ValueError(f"side must be one of {sorted(SIDE_ALIASES)}")
        crossing = self.outline_extent(view, axis, value)
        if crossing is None:
            return None
        return crossing[1] if SIDE_ALIASES[side] == "max" else crossing[0]


def load_traces(path: str) -> TraceSet:
    """
    Reads a traces.json written by the `trace` tool.

    :param path: The file.
    :returns: The TraceSet, carrying the file's SHA-256.
    :raises FileNotFoundError: when the file does not exist.
    """
    absolute = os.path.abspath(path)
    if not os.path.isfile(absolute):
        raise FileNotFoundError(f"traces not found: {absolute} (run the trace tool first)")
    with open(absolute, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    return TraceSet(data, absolute, file_sha256(absolute))


def _views_of_curves(traces: TraceSet, curve_names: list) -> list:
    """The traced views a set of curves was picked in or paired with, in first-use order."""
    views = []
    for name in curve_names:
        record = traces.data["curves"][name]
        for view in (record.get("view"), record.get("pair_view")):
            if view and view not in views:
                views.append(view)
    return views


def _checked_names(names, known, kind: str) -> list:
    """The given names without repeats, in order, after checking each one exists."""
    unique = list(dict.fromkeys(names or []))
    unknown = [name for name in unique if name not in known]
    if unknown:
        raise KeyError(f"unknown traced {kind}(s) {unknown}; the traces file has {sorted(known)}")
    return unique


def stamp_objects(objects, path: str, curves_used=None, views_used=None) -> str:
    """
    Records on every object that it was built on this traces file, and from which curves and views.

    :param objects: Blender objects (anything with item assignment for custom properties).
    :param path: The traces file.
    :param curves_used: Names of the design curves the build read (e.g. `TraceSet.accessed_curves`). Without
        them the stamp is an attestation only, which the gate fails when the spec lists `trace_adherence`.
    :param views_used: Names of the traced views whose outlines the build read (e.g. `TraceSet.accessed_views`);
        default: the views the used curves were picked in or paired with.
    :returns: The SHA-256 written to each object's `bt_traces` property.
    :raises KeyError: for a curve or view name the traces file does not have.
    """
    traces = load_traces(path)
    curves = _checked_names(curves_used, traces.curves, "curve")
    views = _checked_names(views_used, traces.views, "view") if views_used else _views_of_curves(traces, curves)
    provenance = json.dumps({"curves": curves, "views": views})
    for obj in objects:
        obj[TRACES_PROPERTY] = traces.sha256
        obj[PROVENANCE_PROPERTY] = provenance
    return traces.sha256


def stamp_provenance(obj) -> dict:
    """
    The curves and views an object's stamp says its build read.

    :param obj: A Blender object.
    :returns: {"curves": [...], "views": [...]}; both empty for a stamp without provenance.
    """
    try:
        recorded = json.loads(obj.get(PROVENANCE_PROPERTY) or "{}")
    except (TypeError, ValueError):
        recorded = {}
    return {"curves": list(recorded.get("curves") or []), "views": list(recorded.get("views") or [])}


def check_stamps(objects, traces_path: str, required_curves: dict = None, require_provenance: bool = False) -> dict:
    """
    Checks the stamps of the measured objects: every one carries the current traces file's SHA-256, and (when
    asked) records the curves its build read, including every curve the spec says it must follow.

    :param objects: The measured Blender objects.
    :param traces_path: The required traces file.
    :param required_curves: {object name: [curve names]} from the spec's `trace_adherence`.
    :param require_provenance: Fail objects stamped without recorded curves ("attestation only").
    :returns: {"pass", "traces", "sha256", "unstamped", "stale", "attestation_only", "missing_objects",
        "unknown_curves", "unrecorded_curves", "provenance", "message"}.
    """
    absolute = os.path.abspath(traces_path)
    required_curves = required_curves or {}
    if not os.path.isfile(absolute):
        return {"pass": False, "traces": absolute, "sha256": None, "unstamped": [obj.name for obj in objects],
                "stale": [], "attestation_only": [], "missing_objects": [], "unknown_curves": {},
                "unrecorded_curves": {}, "provenance": {},
                "message": f"required traces file not found: {absolute}. Run the trace tool, build on its curves, "
                           "and stamp the parts from the build with construction_kit.stamp_traces."}
    traces = load_traces(absolute)
    names = [obj.name for obj in objects]
    unstamped = [obj.name for obj in objects if not obj.get(TRACES_PROPERTY)]
    stale = [obj.name for obj in objects if obj.get(TRACES_PROPERTY) and obj.get(TRACES_PROPERTY) != traces.sha256]
    provenance = {obj.name: stamp_provenance(obj) for obj in objects if obj.get(TRACES_PROPERTY) == traces.sha256}
    attestation_only = [name for name, record in provenance.items() if not record["curves"]]
    missing_objects = [name for name in required_curves if name not in names]
    unknown_curves = {name: [curve for curve in curves if curve not in traces.curves]
                      for name, curves in required_curves.items()}
    unknown_curves = {name: curves for name, curves in unknown_curves.items() if curves}
    unrecorded_curves = {name: [curve for curve in curves if curve not in provenance[name]["curves"]]
                         for name, curves in required_curves.items() if name in provenance}
    unrecorded_curves = {name: curves for name, curves in unrecorded_curves.items() if curves}
    problems = []
    if unstamped:
        problems.append(f"not built on the traces (no '{TRACES_PROPERTY}' stamp): {', '.join(unstamped)}")
    if stale:
        problems.append(f"stamped with an older traces file: {', '.join(stale)}")
    if attestation_only and require_provenance:
        problems.append(f"stamped without the curves the build read (attestation only): {', '.join(attestation_only)}")
    if missing_objects:
        problems.append(f"trace_adherence names objects that are not measured: {', '.join(missing_objects)}")
    if unknown_curves:
        problems.append(f"trace_adherence names curves the traces file lacks: {unknown_curves}")
    if unrecorded_curves:
        problems.append(f"the stamp does not record curves the part must follow: {unrecorded_curves}")
    passed = not problems
    message = ("every measured part is stamped with the current traces" if passed else
               "trace gate failed: " + "; ".join(problems) + f". Build these parts on the curves in {absolute} "
               "(construction_kit.load_traces) and stamp them from that build with the curves it read "
               "(construction_kit.stamp_traces(parts, path, curves_used=traces.accessed_curves)); re-stamp after "
               "re-tracing. Never answer a refusal by stamping: fix the build.")
    return {"pass": passed, "traces": absolute, "sha256": traces.sha256, "unstamped": unstamped, "stale": stale,
            "attestation_only": attestation_only, "missing_objects": missing_objects,
            "unknown_curves": unknown_curves, "unrecorded_curves": unrecorded_curves, "provenance": provenance,
            "message": message}
