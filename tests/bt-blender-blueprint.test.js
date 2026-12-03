'use strict';

// bt-blender blueprint workflow: blueprint, trace (with the kit's trace loader), the trace gate on world-gate
// and measure-stations, overlay-sheet and coverage-check, run against a synthetic asset whose reference views
// are rendered with a known registration. The Blender tests run only when the launcher finds Blender
// (--blender / $BLENDER / PATH / install folders) and are skipped otherwise.

const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const SKILL_DIRECTORY = path.join(__dirname, '..', 'skills', 'bt-blender');
const LAUNCHER = path.join(SKILL_DIRECTORY, 'scripts', 'bt-blender.mjs');

/** Longest any one Blender run may take. */
const RUN_TIMEOUT_MS = 600000;

/** The references' scale: 500 px per metre, so one pixel is 2 mm. */
const PIXELS_PER_METRE = 500;
const PIXEL_METRES = 1 / PIXELS_PER_METRE;

/** Registered views: image size and the pixel where the world origin projects. */
const VIEWS = {
  front: { width: 500, height: 300, origin: [250, 250] },
  left: { width: 800, height: 300, origin: [400, 250] },
  top: { width: 500, height: 800, origin: [250, 400] },
};

/** Coordinates agree within this, metres. */
const METRE_TOLERANCE = 1e-4;

/** The Blender the launcher would use, or undefined. */
const BLENDER = (() => {
  const probe = spawnSync(process.execPath, [LAUNCHER, '--which-blender'], { encoding: 'utf8' });
  return probe.status === 0 ? probe.stdout.trim() : undefined;
})();
const NEEDS_BLENDER = { skip: !BLENDER && 'Blender not found' };

/** Runs the launcher; returns the exit code, the parsed JSON result line (if any) and the raw output. */
function launch(args) {
  const blenderArgs = BLENDER ? ['--blender', BLENDER] : [];
  const run = spawnSync(process.execPath, [LAUNCHER, ...blenderArgs, ...args], { encoding: 'utf8', timeout: RUN_TIMEOUT_MS });
  const jsonLine = run.stdout.split(/\r?\n/).reverse().find((line) => line.startsWith('{'));
  return { code: run.status, result: jsonLine ? JSON.parse(jsonLine) : undefined, stdout: run.stdout, stderr: run.stderr };
}

/** Writes a Python fixture and runs it in Blender with the kit importable; returns its FIXTURE JSON. */
function buildFixture(folder, name, source) {
  const script = path.join(folder, `${name}.py`);
  fs.writeFileSync(script, source);
  const run = launch(['run', script, folder]);
  assert.equal(run.code, 0, `${name} failed:\n${run.stdout}\n${run.stderr}`);
  const line = run.stdout.split(/\r?\n/).find((text) => text.startsWith('FIXTURE '));
  return line ? JSON.parse(line.slice('FIXTURE '.length)) : undefined;
}

// A 0.6 x 1.2 x 0.4 m asset: a body, a wedge nose whose top falls from 0.4 m to 0.15 m over its 0.4 m length,
// and two side flanks (pods) that only the front and top views show. Each straight view is rendered through
// a camera registered to its image, made crisp, and saved on a light background (the reference) and on a
// dark one (a capture from the same camera). A second model lacks the +X flank.
const ASSET_FIXTURE = `
import json, os, sys
import numpy as np, bpy, bmesh
import construction_kit as kit, ortho_views, tool_common
out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
def block(name, x, y, z, front_top=None):
    """A box over the x, y, z intervals; front_top lowers its top edge at the front (y = y[0]) to a wedge."""
    edit_mesh = bmesh.new()
    verts = [edit_mesh.verts.new((xi, yi, zi)) for xi in x for yi in y for zi in z]
    if front_top is not None:
        for vert in verts:
            if abs(vert.co.y - y[0]) < 1e-6 and abs(vert.co.z - z[1]) < 1e-6:
                vert.co.z = front_top
    bmesh.ops.convex_hull(edit_mesh, input=verts)
    mesh = bpy.data.meshes.new(name)
    edit_mesh.to_mesh(mesh)
    edit_mesh.free()
    bpy.context.collection.objects.link(bpy.data.objects.new(name, mesh))
block("Body", (-0.2, 0.2), (-0.2, 0.6), (0.0, 0.4))
block("Nose", (-0.2, 0.2), (-0.6, -0.2), (0.0, 0.4), front_top=0.15)
block("PodLeft", (0.2, 0.3), (-0.2, 0.4), (0.0, 0.25))
block("PodRight", (-0.3, -0.2), (-0.2, 0.4), (0.0, 0.25))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "model.blend"))
VIEWS = ${JSON.stringify(VIEWS)}
BACKGROUND, INK = np.array([0.92, 0.94, 0.97]), np.array([0.25, 0.3, 0.35])
CAPTURE_BACKGROUND, CAPTURE_INK = np.array([0.15, 0.15, 0.15]), np.array([0.85, 0.6, 0.3])
objects = tool_common.resolve_objects()
views = []
for name, view in VIEWS.items():
    frame = ortho_views.PixelFrame(view["width"], view["height"], ${PIXELS_PER_METRE}.0, *view["origin"])
    render = ortho_views.render_view(objects, name, frame, os.path.join(out, "renders", name + ".png"), "silhouette")
    alpha = render[:, :, 3:4] > 0.5
    tool_common.save_image(os.path.join(out, name + ".png"), BACKGROUND * (1 - alpha) + INK * alpha)
    tool_common.save_image(os.path.join(out, "capture_" + name + ".png"), CAPTURE_BACKGROUND * (1 - alpha) + CAPTURE_INK * alpha)
    views.append({"name": name, "view": name, "image": name + ".png", "pixels_per_metre": ${PIXELS_PER_METRE},
                  "origin_pixel": view["origin"], "stations": {"axis": "y" if name == "top" else "z", "count": 5}})
spec = {"views": views, "known_dimensions": {"x": 0.6, "y": 1.2, "z": 0.4}}
json.dump(spec, open(os.path.join(out, "spec.json"), "w"))
json.dump(dict(spec, require_traces="traces.json"), open(os.path.join(out, "spec_gated.json"), "w"))
bpy.data.objects.remove(bpy.data.objects["PodLeft"])
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "missing_flank.blend"))
# A plate with a window (a hole) and a stray speck, for the tracer.
plate = np.ones((200, 200, 4), np.float32)
plate[:, :, :3] = BACKGROUND
plate[40:160, 40:160, :3] = INK
plate[80:120, 70:130, :3] = BACKGROUND
plate[10:13, 10:13, :3] = INK
tool_common.save_image(os.path.join(out, "plate.png"), plate)
json.dump({"views": [{"name": "plate", "view": "front", "image": "plate.png", "pixels_per_metre": 100, "origin_pixel": [100, 160]}]},
          open(os.path.join(out, "plate_spec.json"), "w"))
`;

// Measures the blueprint .blend: each image empty's world corners from Blender's own image-empty layout
// (display size is the image's long side, offset -0.5 centres it), the reference box, and load_blueprint.
const BLUEPRINT_PROBE = `
import json, os, sys
import numpy as np, bpy
from mathutils import Vector
import construction_kit as kit
out = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.open_mainfile(filepath=os.path.join(out, "blueprint", "blueprint.blend"))
images = {}
for obj in bpy.data.objects:
    if obj.type != "EMPTY" or obj.empty_display_type != "IMAGE":
        continue
    width, height = obj.data.size
    long_side = float(max(width, height))
    half = Vector((width / long_side, height / long_side, 0.0)) * obj.empty_display_size / 2.0
    offset = Vector((obj.empty_image_offset[0] * 2 + 1, obj.empty_image_offset[1] * 2 + 1, 0.0))
    corners = [obj.matrix_world @ Vector(((sx + offset.x) * half.x, (sy + offset.y) * half.y, 0.0)) for sx in (-1, 1) for sy in (-1, 1)]
    images[obj["bt_view"]] = {"min": [min(c[i] for c in corners) for i in range(3)], "max": [max(c[i] for c in corners) for i in range(3)],
                             "depth": obj.empty_image_depth, "axis_aligned": obj.show_empty_image_only_axis_aligned,
                             "opacity": obj.color[3], "faces_camera": list(obj.matrix_world.to_3x3() @ Vector((0, 0, 1)))}
box_object = bpy.data.objects["_bp_reference_box"]
box = np.array([box_object.matrix_world @ vertex.co for vertex in box_object.data.vertices])
cameras = {obj["bt_view"]: obj.data.ortho_scale for obj in bpy.data.objects if obj.type == "CAMERA"}
kit.clear_default_scene()
collection = kit.load_blueprint(os.path.join(out, "blueprint", "blueprint.blend"))
print("FIXTURE " + json.dumps({"images": images, "box_size": np.ptp(box, axis=0).tolist(), "cameras": cameras,
                               "appended": sorted(obj.name for obj in collection.objects)}))
`;

// Reads the traces through the construction kit, then stamps a copy of the model with them.
const TRACES_PROBE = `
import json, os, sys
import bpy
import construction_kit as kit, tool_common
out = sys.argv[sys.argv.index("--") + 1]
traces = kit.load_traces(os.path.join(out, "traces.json"))
bpy.ops.wm.open_mainfile(filepath=os.path.join(out, "model.blend"))
digest = kit.stamp_traces(tool_common.resolve_objects(), os.path.join(out, "traces.json"))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "stamped.blend"))
print("FIXTURE " + json.dumps({
    "sha256": traces.sha256, "digest": digest, "stamps": [obj.get("bt_traces") for obj in tool_common.resolve_objects()],
    "nose_top": traces.outline_boundary("left", "y", -0.4, "max"),
    "nose_bottom": traces.outline_boundary("left", "y", -0.4, "lower"),
    "flank_half_width": traces.outline_boundary("top", "y", 0.1, "max"),
    "nose_half_width": traces.outline_boundary("top", "y", -0.4, "max"),
    "front_extent": traces.outline_extent("front", "x", 0.25),
    "missed_station": traces.outline_boundary("left", "y", 2.0),
    "top_line": traces.curve("top_line").tolist(), "pod_top": traces.curve("pod_top").tolist(),
    "outline_points": list(traces.outline_points("left", 0.1).shape), "plane_axes": list(traces.plane_axes("left"))}))
`;

let folder;
before(() => {
  if (!BLENDER) return;
  folder = fs.mkdtempSync(path.join(os.tmpdir(), 'bt-blender-blueprint-'));
  buildFixture(folder, 'asset', ASSET_FIXTURE);
});
after(() => {
  if (folder) fs.rmSync(folder, { recursive: true, force: true });
});

/** A fixture file path. */
const fixture = (...parts) => path.join(folder, ...parts);

/** Asserts two numbers agree within a tolerance. */
function near(actual, expected, tolerance, label) {
  assert.ok(Math.abs(actual - expected) <= tolerance, `${label}: ${actual} vs ${expected} (tolerance ${tolerance})`);
}

test('launcher lists the blueprint tools and each prints its --help', NEEDS_BLENDER, () => {
  const names = launch(['--list']).result.tools.map((tool) => tool.name);
  for (const name of ['blueprint', 'trace', 'trace-adherence', 'overlay-sheet', 'coverage-check']) {
    assert.ok(names.includes(name), `${name} is registered`);
    const help = launch([name, '--help']);
    assert.equal(help.code, 0, `${name} --help exits 0`);
    assert.match(help.stdout, /usage:/, `${name} --help prints its usage`);
  }
});

test('blueprint: every reference image sits in its view plane at world scale, with cameras, the reference box and model overlays', NEEDS_BLENDER, () => {
  const run = launch(['blueprint', '--spec', fixture('spec.json'), '--out', fixture('blueprint', 'blueprint.blend'),
    '--opacity', '0.3', '--model', fixture('model.blend')]);
  assert.equal(run.code, 0, run.stdout + run.stderr);
  assert.equal(run.result.ok, true);
  assert.equal(run.result.pass, true);
  assert.deepEqual(run.result.views.map((view) => view.name), ['front', 'left', 'top']);
  for (const overlay of run.result.overlays) {
    assert.ok(fs.existsSync(overlay.overlay), `${overlay.overlay} written`);
    assert.equal(overlay.model_visible, true);
  }
  assert.ok(fs.existsSync(fixture('blueprint', 'blueprint.json')), 'the registration evidence is written');
  const probe = buildFixture(folder, 'blueprint_probe', BLUEPRINT_PROBE);
  // Expected image rectangles from the registration alone: column c maps to (c - origin column) / ppm along
  // image right, row r to (origin row - r) / ppm along image up. front: right +X, up +Z; left: right -Y,
  // up +Z; top: right +X, up +Y.
  const span = (view, axis) => {
    const { width, height, origin } = VIEWS[view];
    const horizontal = [(0 - origin[0]) / PIXELS_PER_METRE, (width - origin[0]) / PIXELS_PER_METRE];
    const vertical = [(origin[1] - height) / PIXELS_PER_METRE, origin[1] / PIXELS_PER_METRE];
    return axis === 'horizontal' ? horizontal : vertical;
  };
  const expected = {
    front: { x: span('front', 'horizontal'), z: span('front', 'vertical') },
    left: { y: span('left', 'horizontal').map((value) => -value).sort((a, b) => a - b), z: span('left', 'vertical') },
    top: { x: span('top', 'horizontal'), y: span('top', 'vertical') },
  };
  const AXES = ['x', 'y', 'z'];
  for (const [view, ranges] of Object.entries(expected)) {
    const image = probe.images[view];
    for (const [axis, [low, high]] of Object.entries(ranges)) {
      const index = AXES.indexOf(axis);
      near(image.min[index], low, METRE_TOLERANCE, `${view} image ${axis} min`);
      near(image.max[index], high, METRE_TOLERANCE, `${view} image ${axis} max`);
    }
    const flatAxis = AXES.find((axis) => !(axis in ranges));
    const flatIndex = AXES.indexOf(flatAxis);
    near(image.min[flatIndex], image.max[flatIndex], METRE_TOLERANCE, `${view} image is flat in its view plane`);
    assert.equal(image.depth, 'BACK');
    assert.equal(image.axis_aligned, true);
    near(image.opacity, 0.3, 1e-6, `${view} opacity`);
    near(probe.cameras[view], Math.max(VIEWS[view].width, VIEWS[view].height) / PIXELS_PER_METRE, METRE_TOLERANCE, `${view} camera frames its image`);
  }
  // Each image lies behind the subject as its view looks: front (+Y) beyond the tail, left (+X) beyond the
  // +X flank, top (-Z) below the ground, and faces back at its camera.
  assert.ok(probe.images.front.min[1] > 0.6, 'the front image is behind the asset');
  assert.ok(probe.images.left.min[0] > 0.3, 'the left image is behind the asset');
  assert.ok(probe.images.top.max[2] < 0, 'the top image is under the asset');
  near(probe.images.front.faces_camera[1], -1, 1e-6, 'the front image faces the front camera');
  probe.box_size.forEach((size, index) => near(size, [0.6, 1.2, 0.4][index], METRE_TOLERANCE, `reference box ${AXES[index]}`));
  assert.deepEqual(probe.appended, ['_bp_front_camera', '_bp_front_image', '_bp_left_camera', '_bp_left_image',
    '_bp_reference_box', '_bp_top_camera', '_bp_top_image'], 'load_blueprint appends the whole blueprint');
});

test('trace: outline extents within 1 px / 2 mm, holes and curves in world coordinates, kit lookups', NEEDS_BLENDER, () => {
  fs.writeFileSync(fixture('curves.json'), JSON.stringify({ curves: [
    // The side view's top line (y, z), paired with the top view's outline (max side) for x.
    { name: 'top_line', view: 'left', points_px: [[700, 175], [600, 112.5], [500, 50], [300, 50], [100, 50]], pair_view: 'top', pair_side: 'max' },
    // A plan edge picked in the top view, and a side-view line paired with it.
    { name: 'plan_edge', view: 'top', points_px: [[400, 500], [400, 200]], depth: 0.25 },
    { name: 'pod_top', view: 'left', points_px: [[500, 125], [350, 125], [200, 125]], pair_view: 'top', pair_curve: 'plan_edge' },
  ] }));
  const run = launch(['trace', '--spec', fixture('spec.json'), '--out', fixture('traces.json'), '--curves', fixture('curves.json')]);
  assert.equal(run.code, 0, run.stdout + run.stderr);
  const expectedExtents = { front: { x: [-0.3, 0.3], z: [0, 0.4] }, left: { y: [-0.6, 0.6], z: [0, 0.4] }, top: { x: [-0.3, 0.3], y: [-0.6, 0.6] } };
  for (const [view, extents] of Object.entries(expectedExtents)) {
    for (const [axis, [low, high]] of Object.entries(extents)) {
      near(run.result.views[view].extent_m[axis][0], low, PIXEL_METRES, `${view} ${axis} min`);
      near(run.result.views[view].extent_m[axis][1], high, PIXEL_METRES, `${view} ${axis} max`);
    }
    assert.ok(fs.existsSync(run.result.views[view].preview), `${view} preview written`);
  }
  const traces = JSON.parse(fs.readFileSync(fixture('traces.json'), 'utf8'));
  assert.deepEqual(traces.views.left.plane_axes, ['y', 'z']);
  assert.equal(traces.views.left.depth_axis, 'x');
  assert.ok(traces.views.left.outline_px.length <= 8, `the side outline simplifies to its corners: ${traces.views.left.outline_px.length}`);
  const plate = launch(['trace', '--spec', fixture('plate_spec.json'), '--out', fixture('plate_traces.json')]);
  assert.equal(plate.code, 0, plate.stdout + plate.stderr);
  assert.deepEqual(plate.result.views.plate.extent_m, { x: [-0.6, 0.6], z: [0, 1.2] }, 'the speck is not part of the outline');
  assert.equal(plate.result.views.plate.regions_left_out, 1, 'the stray speck is reported as left out');
  const window = JSON.parse(fs.readFileSync(fixture('plate_traces.json'), 'utf8')).views.plate.holes;
  assert.equal(window.length, 1, 'the window is traced as a hole');
  const columns = window[0].outline_px.map((point) => point[0]);
  const rows = window[0].outline_px.map((point) => point[1]);
  assert.deepEqual([Math.min(...columns), Math.min(...rows), Math.max(...columns), Math.max(...rows)], [70, 80, 130, 120]);
  const windowWorld = window[0].outline_world.map((point) => point[1]);
  near(Math.min(...windowWorld), 0.4, 1e-6, 'window bottom in metres');
  near(Math.max(...windowWorld), 0.8, 1e-6, 'window top in metres');
  const probe = buildFixture(folder, 'traces_probe', TRACES_PROBE);
  assert.equal(probe.sha256, run.result.sha256);
  assert.ok(probe.stamps.every((stamp) => stamp === probe.sha256), 'every part carries the stamp');
  near(probe.nose_top, 0.275, PIXEL_METRES, 'the wedge top at y = -0.4');
  near(probe.nose_bottom, 0, PIXEL_METRES, 'the wedge bottom');
  near(probe.flank_half_width, 0.3, PIXEL_METRES, 'plan half-width across the flanks');
  near(probe.nose_half_width, 0.2, PIXEL_METRES, 'plan half-width across the nose');
  near(probe.front_extent[0], 0, PIXEL_METRES, 'front view: flank bottom');
  near(probe.front_extent[1], 0.25, PIXEL_METRES, 'front view: flank top');
  assert.equal(probe.missed_station, null, 'a station off the outline gives None');
  assert.deepEqual(probe.plane_axes, ['y', 'z']);
  assert.deepEqual(probe.outline_points[1], 3);
  const expectedTopLine = [[0.2, -0.6, 0.15], [0.2, -0.4, 0.275], [0.3, 0.2, 0.4], [0.2, 0.6, 0.4]];
  const topLine = probe.top_line.filter((_, index) => index !== 2);
  topLine.forEach((point, index) => point.forEach((value, axis) => near(value, expectedTopLine[index][axis], PIXEL_METRES, `top_line ${index} ${'xyz'[axis]}`)));
  probe.pod_top.forEach((point) => near(point[0], 0.3, PIXEL_METRES, 'pod_top x from the paired plan edge'));
  near(probe.pod_top[1][1], 0.1, PIXEL_METRES, 'pod_top keeps its own y');
  near(probe.pod_top[1][2], 0.25, PIXEL_METRES, 'pod_top keeps its own z');
});

test('trace gate: world-gate and measure-stations fail an unstamped or stale model and pass a stamped one', NEEDS_BLENDER, () => {
  const unstamped = launch(['world-gate', '--spec', fixture('spec_gated.json'), '--model', fixture('model.blend')]);
  assert.equal(unstamped.code, 1);
  assert.equal(unstamped.result.pass, false);
  assert.deepEqual(unstamped.result.trace_gate.unstamped.sort(), ['Body', 'Nose', 'PodLeft', 'PodRight']);
  assert.match(unstamped.result.message, /stamp_traces/);
  const unstampedStations = launch(['measure-stations', '--spec', fixture('spec_gated.json'), '--model', fixture('model.blend')]);
  assert.equal(unstampedStations.code, 1);
  assert.equal(unstampedStations.result.trace_gate.pass, false);
  const stamped = launch(['world-gate', '--spec', fixture('spec_gated.json'), '--model', fixture('stamped.blend')]);
  assert.equal(stamped.code, 0, stamped.stdout);
  assert.equal(stamped.result.trace_gate.pass, true);
  assert.ok(stamped.result.views.every((view) => view.iou > 0.99));
  const stampedStations = launch(['measure-stations', '--spec', fixture('spec_gated.json'), '--model', fixture('stamped.blend')]);
  assert.equal(stampedStations.code, 0, stampedStations.stdout);
  assert.equal(stampedStations.result.trace_gate.pass, true);
  // Re-tracing with other settings changes the file, so the old stamps go stale.
  const retrace = launch(['trace', '--spec', fixture('spec.json'), '--out', fixture('traces.json'), '--simplify-px', '0.5']);
  assert.equal(retrace.code, 0);
  const stale = launch(['world-gate', '--spec', fixture('spec_gated.json'), '--model', fixture('stamped.blend')]);
  assert.equal(stale.code, 1);
  assert.equal(stale.result.trace_gate.stale.length, 4);
});

test('overlay-sheet: IoU about 1 on the matching model, a missing flank is a large reference-only region', NEEDS_BLENDER, () => {
  const good = launch(['overlay-sheet', '--spec', fixture('spec.json'), '--model', fixture('model.blend'), '--out', fixture('sheets', 'good.png')]);
  assert.equal(good.code, 0, good.stdout);
  assert.ok(good.result.views.every((view) => view.iou >= 0.995), JSON.stringify(good.result.views.map((view) => view.iou)));
  assert.ok(fs.existsSync(good.result.sheet) && fs.existsSync(good.result.report_json));
  const missing = launch(['overlay-sheet', '--spec', fixture('spec.json'), '--model', fixture('missing_flank.blend'),
    '--out', fixture('sheets', 'missing.png'), '--min-iou', '0.95']);
  assert.equal(missing.code, 1, 'the missing flank fails --min-iou');
  const byName = Object.fromEntries(missing.result.views.map((view) => [view.name.split(' ')[0], view]));
  assert.equal(byName.left.pass, true, 'the side view cannot see the flank');
  for (const [view, box] of [['front', [350, 125, 400, 250]], ['top', [350, 200, 400, 500]]]) {
    const largest = byName[view].missing_regions[0];
    assert.ok(largest.area_percent > 9, `${view}: the flank is a large missing region (${largest.area_percent} %)`);
    largest.bbox.forEach((value, index) => near(value, box[index], 1, `${view} missing region bbox`));
    assert.equal(byName[view].pass, false);
  }
  // Captures from the same cameras on a different solid background compare as image pairs.
  const pairs = launch(['overlay-sheet', '--pair', `front=${fixture('front.png')},${fixture('capture_front.png')}`,
    '--pair', `top=${fixture('top.png')},${fixture('capture_top.png')}`, '--out', fixture('sheets', 'pairs.png')]);
  assert.equal(pairs.code, 0, pairs.stdout);
  assert.ok(pairs.result.views.every((view) => view.iou >= 0.999), 'a capture on another background still matches');
  const mismatched = launch(['overlay-sheet', '--pair', `front=${fixture('front.png')},${fixture('capture_top.png')}`, '--out', fixture('sheets', 'bad.png')]);
  assert.equal(mismatched.result.ok, false, 'a capture of another size is refused');
});

test('coverage-check: full coverage passes; a part removed leaves an unclaimed region; overlaps are listed', NEEDS_BLENDER, () => {
  const coverage = { views: {
    left: { parts: { Body: [100, 50, 500, 250], Nose: [[500, 50], [700, 175], [700, 250], [500, 250]] } },
    'front.png': { parts: { Body: [150, 50, 350, 250], PodLeft: [350, 125, 400, 250], PodRight: [[100, 125], [150, 125], [150, 250], [100, 250]] } },
  } };
  fs.writeFileSync(fixture('coverage.json'), JSON.stringify(coverage));
  const full = launch(['coverage-check', '--reference', fixture('left.png'), '--reference', fixture('front.png'),
    '--parts', fixture('coverage.json'), '--out', fixture('coverage', 'full.png')]);
  assert.equal(full.code, 0, full.stdout);
  assert.ok(full.result.views.every((view) => view.coverage_percent >= 99.9 && view.unclaimed_regions.length === 0));
  delete coverage.views['front.png'].parts.PodLeft;
  coverage.views.left.parts.Body = [100, 50, 520, 250];
  fs.writeFileSync(fixture('coverage_missing.json'), JSON.stringify(coverage));
  const missing = launch(['coverage-check', '--reference', fixture('left.png'), '--reference', fixture('front.png'),
    '--parts', fixture('coverage_missing.json'), '--out', fixture('coverage', 'missing.png')]);
  assert.equal(missing.code, 1);
  const [left, front] = missing.result.views;
  assert.equal(front.pass, false);
  near(front.unclaimed_regions[0].area_percent, 11.9, 0.5, 'the unclaimed flank area');
  front.unclaimed_regions[0].bbox.forEach((value, index) => near(value, [350, 125, 400, 250][index], 1, 'unclaimed flank bbox'));
  assert.equal(left.pass, true);
  assert.deepEqual(left.overlaps[0].parts, ['Body', 'Nose'], 'the widened body overlaps the nose');
  assert.ok(fs.existsSync(missing.result.picture));
});

// Trace adherence: a stamp is an attestation, so the gate also measures the stamped geometry against the traces.
// Built from adherence_traces.json: the nose's front top edge read from the traced side top line, the curves the
// build read stamped from the TraceSet. The same build claiming a crown line the model does not follow; an
// attestation-only stamp (no curves recorded); and a hand-typed nose whose front top edge is 2 cm too high,
// stamped as if it had been built on the curves.
const ADHERENCE_CURVES = { curves: [
  // The side view's top line on the centre plane: the nose's sloped top, then the body's flat top.
  { name: 'side_top', view: 'left', points_px: [[700, 175], [500, 50], [100, 50]], depth: 0 },
  // The nose's +X side in the top view, 0.1 m up.
  { name: 'plan_edge', view: 'top', points_px: [[350, 700], [350, 500]], depth: 0.1 },
  // A crown line 2 cm above the body's top: no surface follows it.
  { name: 'crown', view: 'left', points_px: [[500, 40], [100, 40]], depth: 0 },
] };

const ADHERENCE_BUILDS = `
import json, os, sys
import bpy
import construction_kit as kit, tool_common
out = sys.argv[sys.argv.index("--") + 1]
traces_path = os.path.join(out, "adherence_traces.json")
def set_nose_front_top(height):
    """Moves the nose's front top edge (y = -0.6) to a height."""
    for vertex in bpy.data.objects["Nose"].data.vertices:
        if abs(vertex.co.y + 0.6) < 1e-6 and vertex.co.z > 0.1:
            vertex.co.z = height
def save(name):
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, name))
bpy.ops.wm.open_mainfile(filepath=os.path.join(out, "model.blend"))
traces = kit.load_traces(traces_path)
set_nose_front_top(float(traces.curve("side_top")[0][2]))
nose_half_width = traces.outline_boundary("top", "y", -0.4, "max")
plan_edge_x = float(traces.curves["plan_edge"][0][0])
kit.stamp_traces(tool_common.resolve_objects(), traces_path, curves_used=traces.accessed_curves)
save("built.blend")
built_provenance = json.loads(bpy.data.objects["Nose"]["bt_traces_provenance"])
kit.stamp_traces(tool_common.resolve_objects(), traces_path, curves_used=["side_top", "plan_edge", "crown"])
save("built_crown.blend")
kit.stamp_traces(tool_common.resolve_objects(), traces_path)
save("attested.blend")
try:
    kit.stamp_traces(tool_common.resolve_objects(), traces_path, curves_used=["no_such_curve"])
    unknown_curve_refused = False
except KeyError:
    unknown_curve_refused = True
bpy.ops.wm.open_mainfile(filepath=os.path.join(out, "model.blend"))
set_nose_front_top(0.17)
kit.stamp_traces(tool_common.resolve_objects(), traces_path, curves_used=["side_top", "plan_edge"])
save("hand_typed.blend")
print("FIXTURE " + json.dumps({"accessed_curves": traces.accessed_curves, "accessed_views": traces.accessed_views,
                               "built_provenance": built_provenance, "unknown_curve_refused": unknown_curve_refused,
                               "nose_half_width": nose_half_width, "plan_edge_x": plan_edge_x}))
`;

test('trace adherence: the gate measures stamped geometry against the traced outlines and the listed curves', NEEDS_BLENDER, () => {
  fs.writeFileSync(fixture('adherence_curves.json'), JSON.stringify(ADHERENCE_CURVES));
  const traced = launch(['trace', '--spec', fixture('spec.json'), '--out', fixture('adherence_traces.json'),
    '--curves', fixture('adherence_curves.json'), '--preview-dir', fixture('adherence_previews')]);
  assert.equal(traced.code, 0, traced.stdout + traced.stderr);
  const spec = JSON.parse(fs.readFileSync(fixture('spec.json'), 'utf8'));
  const writeSpec = (name, extra) => fs.writeFileSync(fixture(name), JSON.stringify({ ...spec, require_traces: 'adherence_traces.json', ...extra }));
  writeSpec('spec_adherence.json', { trace_adherence: { Nose: ['side_top', 'plan_edge'], Body: ['side_top'] } });
  writeSpec('spec_crown.json', { trace_adherence: { Nose: ['side_top', 'plan_edge'], Body: ['side_top', 'crown'] } });
  writeSpec('spec_attested.json', {});
  const builds = buildFixture(folder, 'adherence_builds', ADHERENCE_BUILDS);
  assert.deepEqual(builds.accessed_curves, ['side_top', 'plan_edge'], 'the TraceSet records the curves the build read');
  assert.ok(builds.accessed_views.includes('top'), 'and the outlines it read');
  assert.deepEqual(builds.built_provenance, { curves: ['side_top', 'plan_edge'], views: ['left', 'top'] });
  assert.equal(builds.unknown_curve_refused, true, 'stamping a curve the traces file lacks is refused');
  near(builds.nose_half_width, 0.2, PIXEL_METRES, 'outline lookup while recording');
  near(builds.plan_edge_x, 0.2, PIXEL_METRES, 'curve read through .curves');

  // Built on the traces: every view and every listed curve within tolerance; world-gate passes with the gate.
  const built = launch(['trace-adherence', '--spec', fixture('spec_adherence.json'), '--model', fixture('built.blend'),
    '--out', fixture('adherence', 'built')]);
  assert.equal(built.code, 0, built.stdout + built.stderr);
  assert.equal(built.result.stamps_pass, true);
  for (const [name, view] of Object.entries(built.result.adherence.views)) {
    assert.equal(view.pass, true, `${name}: ${JSON.stringify(view.stretches)}`);
    assert.ok(view.trace_to_model.p95_px <= 1.5, `${name} p95 ${view.trace_to_model.p95_px} px`);
    assert.ok(fs.existsSync(view.evidence), `${name} evidence written`);
  }
  for (const name of ['side_top', 'plan_edge']) {
    const curve = built.result.adherence.curves[name];
    assert.equal(curve.pass, true, curve.message);
    assert.ok(curve.max_m <= 0.001, `${name} max ${curve.max_m} m`);
  }
  assert.deepEqual(built.result.adherence.curves.side_top.objects.sort(), ['Body', 'Nose'], 'a shared curve is measured on every part listing it');
  const builtGate = launch(['world-gate', '--spec', fixture('spec_adherence.json'), '--model', fixture('built.blend'),
    '--out', fixture('adherence', 'built_gate')]);
  assert.equal(builtGate.code, 0, builtGate.stdout);
  assert.equal(builtGate.result.trace_gate.adherence.pass, true);

  // Hand-typed and stamped: the stamp is current, but the nose's top leaves the side outline over its front.
  const handTyped = launch(['trace-adherence', '--spec', fixture('spec_adherence.json'), '--model', fixture('hand_typed.blend'),
    '--out', fixture('adherence', 'hand_typed')]);
  assert.equal(handTyped.code, 1, handTyped.stdout);
  assert.equal(handTyped.result.stamps_pass, true, 'the stamp alone would have passed');
  const { left, front, top } = handTyped.result.adherence.views;
  assert.equal(front.pass, true, 'the front view cannot see the nose top');
  assert.equal(top.pass, true, 'the top view cannot see the nose top');
  assert.equal(left.pass, false);
  const region = left.stretches.find((stretch) => stretch.fails);
  assert.ok(region.max_distance_m > 0.012 && region.max_distance_m < 0.021, `the error is the 2 cm raise: ${region.max_distance_m} m`);
  assert.ok(region.range_m.y[0] >= -0.61 && region.range_m.y[1] <= -0.28 && region.range_m.y[1] - region.range_m.y[0] >= 0.15,
    `the region is the nose's front: y ${region.range_m.y}`);
  assert.ok(region.columns_px[0] >= 540 && region.columns_px[1] <= 702, `image columns ${region.columns_px}`);
  assert.ok(left.trace_to_model.max_px > 5, 'max distance reported in pixels');
  assert.equal(handTyped.result.adherence.curves.side_top.pass, false, 'the side top line misses the raised nose');
  assert.match(handTyped.result.message, /view 'left'/);
  const handTypedGate = launch(['world-gate', '--spec', fixture('spec_adherence.json'), '--model', fixture('hand_typed.blend'),
    '--out', fixture('adherence', 'hand_typed_gate')]);
  assert.equal(handTypedGate.code, 1, 'world-gate refuses the hand-typed part although it is stamped');
  assert.equal(handTypedGate.result.trace_gate.adherence.views.left.pass, false);
  assert.deepEqual(handTypedGate.result.views, [], 'no IoU is measured past a failed trace gate');

  // A listed curve the model does not follow fails its curve check, though every outline matches.
  const crown = launch(['measure-stations', '--spec', fixture('spec_crown.json'), '--model', fixture('built_crown.blend'),
    '--out', fixture('adherence', 'crown')]);
  assert.equal(crown.code, 1, crown.stdout);
  const crownCurves = crown.result.trace_gate.adherence.curves;
  assert.equal(crownCurves.crown.pass, false);
  assert.equal(crownCurves.crown.share_within, 0);
  near(crownCurves.crown.max_m, 0.02, 0.002, 'crown line distance');
  assert.equal(crownCurves.side_top.pass, true);
  assert.ok(Object.values(crown.result.trace_gate.adherence.views).every((view) => view.pass));
  assert.equal(crown.result.trace_gate.adherence.objects.Body.pass, false);
  assert.equal(crown.result.trace_gate.adherence.objects.Nose.pass, true);

  // Attestation only: a stamp without recorded curves fails when the spec lists trace_adherence, and is reported otherwise.
  const attested = launch(['world-gate', '--spec', fixture('spec_adherence.json'), '--model', fixture('attested.blend'),
    '--out', fixture('adherence', 'attested')]);
  assert.equal(attested.code, 1);
  assert.deepEqual(attested.result.trace_gate.attestation_only.sort(), ['Body', 'Nose', 'PodLeft', 'PodRight']);
  assert.match(attested.result.message, /attestation only/);
  const attestedLoose = launch(['world-gate', '--spec', fixture('spec_attested.json'), '--model', fixture('attested.blend'),
    '--out', fixture('adherence', 'attested_loose')]);
  assert.equal(attestedLoose.code, 0, attestedLoose.stdout);
  assert.equal(attestedLoose.result.trace_gate.attestation_only.length, 4, 'reported even when not required');
  assert.equal(attestedLoose.result.trace_gate.adherence.pass, true, 'outlines are still measured');
});
