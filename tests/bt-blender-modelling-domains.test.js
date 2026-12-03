'use strict';

// bt-blender modelling domains: every bpy recipe in the hard-surface, vehicle, environment and art-style
// references is extracted and run headless, and the test assets they build are gated with the skill's own
// tools (qa-check, assembly-check, export, review-render). The Blender tests run only when the launcher finds
// Blender (--blender / $BLENDER / PATH / install folders) and are skipped otherwise.

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const SKILL_DIRECTORY = path.join(__dirname, '..', 'skills', 'bt-blender');
const LAUNCHER = path.join(SKILL_DIRECTORY, 'scripts', 'bt-blender.mjs');
const REFERENCES = path.join(SKILL_DIRECTORY, 'references');
const DOMAIN_MODULES = ['hard_surface_panels', 'hard_surface_trims', 'vehicle_parts', 'environment_kit', 'style_palette'];

/** Longest any one Blender run may take. */
const RUN_TIMEOUT_MS = 600000;

/** The edge radius the hard-surface panel recipe asks for, metres, and the tolerance its proof allows. */
const PANEL_EDGE_RADIUS = 0.004;
const RADIUS_TOLERANCE = 0.15;

/** The rolled-panel recipe's shoulder radius, metres, and the kit's holding-loop radius per loop width. */
const ROLL_RADIUS = 0.008;
const HOLDING_RADIUS_PER_WIDTH = 0.57;

/** Hub positions agree with the recipe within this, metres. */
const POSITION_TOLERANCE = 1e-4;

/** The GLB header: magic, version and length (12 bytes), then the JSON chunk's length and type (8 bytes). */
const GLB_JSON_LENGTH_OFFSET = 12;
const GLB_JSON_OFFSET = 20;

/** The Blender the launcher would use, or undefined. */
const BLENDER = (() => {
  const probe = spawnSync(process.execPath, [LAUNCHER, '--which-blender'], { encoding: 'utf8' });
  return probe.status === 0 ? probe.stdout.trim() : undefined;
})();
const NEEDS_BLENDER = { skip: !BLENDER && 'Blender not found' };

/** A scratch folder removed when the test ends. */
function scratch(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'bt-blender-domains-'));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  return folder;
}

/** Runs the launcher; returns the exit code, the parsed JSON result line (if any) and the raw output. */
function launch(args) {
  const blenderArgs = BLENDER ? ['--blender', BLENDER] : [];
  const run = spawnSync(process.execPath, [LAUNCHER, ...blenderArgs, ...args], { encoding: 'utf8', timeout: RUN_TIMEOUT_MS });
  const jsonLine = run.stdout.split(/\r?\n/).reverse().find((line) => line.startsWith('{'));
  return { code: run.status, result: jsonLine ? JSON.parse(jsonLine) : undefined, stdout: run.stdout, stderr: run.stderr };
}

/** The ```python blocks of a reference file, in order. */
function pythonBlocks(referenceName) {
  const text = fs.readFileSync(path.join(REFERENCES, referenceName), 'utf8');
  return [...text.matchAll(/```python\n([\s\S]*?)```/g)].map((match) => match[1]);
}

/**
 * Runs every python recipe of a reference, each in its own folder, and asserts each exits 0 and prints JSON.
 * Returns [{ folder, result }] in recipe order.
 */
function runRecipes(t, referenceName, expectedCount) {
  const blocks = pythonBlocks(referenceName);
  assert.equal(blocks.length, expectedCount, `${referenceName}: recipe count`);
  return blocks.map((source, index) => {
    const folder = scratch(t);
    const script = path.join(folder, `recipe_${index}.py`);
    fs.writeFileSync(script, source);
    const run = launch(['run', script, folder]);
    assert.equal(run.code, 0, `${referenceName} recipe ${index} failed:\n${run.stdout}\n${run.stderr}`);
    assert.ok(run.result, `${referenceName} recipe ${index} printed no JSON result`);
    return { folder, result: run.result };
  });
}

/** Runs qa-check and asserts it passes; returns the report. */
function assertQaPasses(model, ...options) {
  const run = launch(['qa-check', '--model', model, ...options]);
  assert.equal(run.code, 0, `qa-check ${path.basename(model)} ${options.join(' ')} failed:\n${run.stdout}\n${run.stderr}`);
  assert.equal(run.result.pass, true, `qa-check ${path.basename(model)} ${options.join(' ')}: ${JSON.stringify(run.result.errors)}`);
  return run.result;
}

/** The node list of a GLB file. */
function glbNodes(file) {
  const data = fs.readFileSync(file);
  const length = data.readUInt32LE(GLB_JSON_LENGTH_OFFSET);
  return JSON.parse(data.subarray(GLB_JSON_OFFSET, GLB_JSON_OFFSET + length).toString('utf8')).nodes;
}

/** True when a value lies within a relative tolerance of a target. */
function within(value, target, tolerance) {
  return Math.abs(value - target) <= tolerance * target;
}

test('references: every recipe saves into the folder it is given and prints one JSON result', () => {
  for (const referenceName of ['hard-surface.md', 'vehicles.md', 'environments.md', 'art-style-and-genre.md']) {
    const blocks = pythonBlocks(referenceName);
    assert.ok(blocks.length > 0, `${referenceName} has recipes`);
    for (const source of blocks) {
      assert.match(source, /print\(json\.dumps\(/, `${referenceName}: a recipe prints a JSON result`);
      if (/save_as_mainfile/.test(source)) {
        assert.match(source, /sys\.argv\.index\("--"\)/, `${referenceName}: a recipe that saves files takes its folder after --`);
      }
    }
  }
});

test('hard surface: the panel recipe holds its 4 mm radius and passes qa-check; the rolled panel is clean in zebra; housing and trims are clean', NEEDS_BLENDER, (t) => {
  const [panel, rolled, housing, trims] = runRecipes(t, 'hard-surface.md', 4);

  assert.ok(within(panel.result.hatch_rim_radius_m, PANEL_EDGE_RADIUS, RADIUS_TOLERANCE), JSON.stringify(panel.result));
  assert.ok(within(panel.result.slab_edge_radius_m, PANEL_EDGE_RADIUS, RADIUS_TOLERANCE), JSON.stringify(panel.result));
  const panelQa = assertQaPasses(path.join(panel.folder, 'panel.blend'));
  assert.deepEqual(panelQa.errors, []);

  const surfaced = rolled.result;
  assert.equal(surfaced.poles, 0, JSON.stringify(surfaced));
  assert.ok(surfaced.max_edge_ratio < 1.5, `edge ratio ${surfaced.max_edge_ratio}`);
  assert.ok(surfaced.creased_edges > 0, 'the crisp lip is creased');
  assert.ok(within(surfaced.loop_width_m, ROLL_RADIUS / HOLDING_RADIUS_PER_WIDTH, 0.01), `loops ${surfaced.loop_width_m}`);
  assert.ok(surfaced.shrink_error_percent < 0.5, `stations ${surfaced.shrink_error_percent} %`);
  assert.ok(surfaced.sharp_edges > 0, 'the crisp lines are still sharp after applying');
  for (const direction of ['horizontal', 'vertical']) {
    assert.ok(fs.statSync(path.join(rolled.folder, `zebra_${direction}.png`)).size > 0, `zebra_${direction}.png`);
    assert.ok(surfaced.zebra_contrast[direction] > 0.1, `the ${direction} zebra shows stripes: ${surfaced.zebra_contrast[direction]}`);
  }

  const [volumeBefore, volumeAfter] = housing.result.housing_volume;
  assert.ok(volumeAfter < volumeBefore, 'the boolean removed material');
  assert.ok(housing.result.housing_rim_edges > 0 && housing.result.dome_rim_edges > 0);
  assert.equal(housing.result.dome_custom_normals, true);
  assertQaPasses(path.join(housing.folder, 'housing.blend'), '--objects', 'Housing');
  assertQaPasses(path.join(housing.folder, 'housing.blend'), '--objects', 'Dome');

  assert.ok(trims.result.decal_lift_m > 0, 'the decal floats above its surface');
  assertQaPasses(path.join(trims.folder, 'trims.blend'), '--objects', 'Rail');
  assertQaPasses(path.join(trims.folder, 'trims.blend'), '--objects', 'Housing', 'Decal_Label', '--allow-floating', 'Decal_Label');
});

test('vehicle: lofted body, four lathed wheels pivoted at their hubs, steering nodes, assembly-check and GLB tree', NEEDS_BLENDER, (t) => {
  const [aero, vehicle, door, lods] = runRecipes(t, 'vehicles.md', 4);
  const model = path.join(vehicle.folder, 'vehicle.blend');

  const wing = aero.result;
  assert.ok(within(wing.wing_thickness_m, 0.03, 0.02) && within(wing.wing_chord_m, 0.25, 0.01), JSON.stringify(wing));
  assert.ok(within(wing.trailing_edge_m, 0.0025, 0.05), `trailing edge ${wing.trailing_edge_m}`);
  assert.ok(within(wing.tip_thickness_m, 0.015, 0.05), `tips taper to half thickness: ${wing.tip_thickness_m}`);
  assert.equal(wing.wing_audit.non_quads, 0, 'the tips close with quad caps');
  assert.ok(within(wing.plate_thickness_m, 0.007, 0.001), `the endplate rounds inward: ${wing.plate_thickness_m}`);
  assert.ok(wing.plate_length_m <= 0.26 && within(wing.plate_length_m, 0.26, 0.02), `endplate length ${wing.plate_length_m}`);

  const { pivots, stance, hub_height_m: hubHeight } = vehicle.result;
  assert.equal(pivots.pass, true, JSON.stringify(pivots));
  for (const [name, wheel] of Object.entries(pivots.wheels)) {
    assert.equal(wheel.hub_offset_m, 0, `${name} pivot at its hub`);
    assert.equal(wheel.round, true, `${name} round about its axle`);
    assert.equal(wheel.steered, name.startsWith('Wheel_F'), `${name} steering`);
  }
  assert.ok(stance.wheelbase_m > 0 && stance.ride_height_m > 0, JSON.stringify(stance));

  const assembly = launch(['assembly-check', '--model', model, '--spec', path.join(vehicle.folder, 'vehicle_assembly.json')]);
  assert.equal(assembly.code, 0, assembly.stdout + assembly.stderr);
  assert.equal(assembly.result.pass, true, JSON.stringify(assembly.result.errors));
  assertQaPasses(model);

  const glb = path.join(vehicle.folder, 'vehicle.glb');
  const exported = launch(['export', '--model', model, '--out', glb]);
  assert.equal(exported.code, 0, exported.stdout + exported.stderr);
  const nodes = glbNodes(glb);
  const named = (name) => nodes.find((node) => node.name === name);
  const childNames = (name) => (named(name).children || []).map((index) => nodes[index].name);
  // Blender (x, y, z) is glTF (x, z, -y): the front axle at y = -0.72 lands at glTF z = +0.72.
  const steer = named('Steer_FL').translation;
  assert.ok(Math.abs(steer[1] - hubHeight) < POSITION_TOLERANCE && steer[2] > 0, JSON.stringify(steer));
  assert.deepEqual(childNames('Steer_FL'), ['Wheel_FL']);
  assert.equal(named('Wheel_FL').translation, undefined, 'the wheel sits at zero offset under its steering node');
  assert.deepEqual(childNames('Body').sort(), ['Axle_Front', 'Axle_Rear', 'Steer_FL', 'Steer_FR', 'Wheel_RL', 'Wheel_RR']);

  assert.ok(door.result.hinge_edge_max_move_m < 0.05 && door.result.far_edge_max_move_m > 0.5, JSON.stringify(door.result));
  for (const part of Object.values(lods.result)) {
    const counts = [part.triangles, ...part.lods.map((level) => level.triangles)];
    counts.slice(1).forEach((count, index) => assert.ok(count < counts[index], `LOD${index + 1} is lighter`));
    part.lods.forEach((level, index) => assert.match(level.name, new RegExp(`_LOD${index + 1}$`)));
  }
});

test('environment: a three-piece kit on the 1 m grid with corner pivots and clean lightmaps; terrain seams; collision', NEEDS_BLENDER, (t) => {
  const [kit, terrain, collision] = runRecipes(t, 'environments.md', 3);

  assert.equal(kit.result.kit.pass, true, JSON.stringify(kit.result.kit));
  assert.equal(kit.result.kit.pivot, 'corner');
  for (const [name, piece] of Object.entries(kit.result.kit.pieces)) {
    assert.deepEqual(piece.errors, [], name);
    piece.extents_m.slice(0, 2).forEach((extent) => assert.ok(extent < 1 || Number.isInteger(extent), `${name} on the grid`));
  }
  for (const [name, lightmap] of Object.entries(kit.result.lightmaps)) {
    assert.equal(lightmap.pass, true, `${name} lightmap: ${JSON.stringify(lightmap)}`);
    assert.equal(lightmap.overlap_texels, 0, `${name} lightmap charts do not overlap`);
  }
  for (const piece of Object.keys(kit.result.kit.pieces)) {
    assertQaPasses(path.join(kit.folder, 'modular_kit.blend'), '--objects', piece, '--profile', 'game');
  }

  assert.equal(terrain.result.field_normals.pass, true, JSON.stringify(terrain.result));
  assert.equal(terrain.result.face_normals.pass, false, 'per-tile normals crease the seam');
  assertQaPasses(path.join(terrain.folder, 'terrain.blend'), '--objects', 'Terrain_0_0');

  assert.equal(collision.result.hull.fits_unity_convex, true);
  assert.equal(collision.result.boxes_m3, collision.result.piece_m3, 'two boxes cover the L exactly');
  assert.ok(collision.result.hull_extra_share > 0.5, 'the hull fills the inside corner');
});

test('art style: a palette-atlas prop passes the value check, qa-check and renders at its play size', NEEDS_BLENDER, (t) => {
  const [prop] = runRecipes(t, 'art-style-and-genre.md', 1);
  const model = path.join(prop.folder, 'palette_prop.blend');

  assert.equal(prop.result.values.pass, true, JSON.stringify(prop.result.values));
  assert.ok(fs.existsSync(path.join(prop.folder, 'palette.png')), 'the palette atlas is saved');
  assertQaPasses(model, '--profile', 'game');
  const render = launch(['review-render', '--model', model, '--out', path.join(prop.folder, 'review'),
    '--pixel-height', String(prop.result.pixel_height)]);
  assert.equal(render.code, 0, render.stdout + render.stderr);
  assert.ok(fs.readdirSync(path.join(prop.folder, 'review')).some((name) => name.startsWith('gameplay_')));
});

// The helpers' guard rails: wrong input is refused, and the gates fail what they should.
const GUARD_FIXTURE = `
import json, sys
import bmesh, bpy
import construction_kit as kit, environment_kit as env, hard_surface_trims as trims, vehicle_parts as vehicle
kit.clear_default_scene()
def refused(action):
    try:
        action()
    except ValueError:
        return True
    return False
blade = env.prism_piece("Fan", [((-0.05, 0.1), (0.05, 0.1), (0.05, 0.4), (-0.05, 0.4))], height=0.02)
vehicle.radial_array(blade, 6, axis="Z")
corners = [tuple(round(value, 4) for value in vertex.co) for vertex in blade.data.vertices]
tyre = vehicle.wheel("Wheel_Test", 0.3, 0.2, 0.18, steps=32)
plate = env.prism_piece("Plate", [((0, 0), (1, 0), (1, 1), (0, 1)), ((1, 0), (2, 0), (2, 1), (1, 1)),
                                  ((0, 1), (1, 1), (1, 2), (0, 2)), ((1, 1), (2, 1), (2, 2), (1, 2))], height=0.1)
top_patch = [polygon.index for polygon in plate.data.polygons if polygon.normal.z > 0.99]
long_wall = env.prism_piece("Wall_2_5m", [((0, 0), (2.5, 0), (2.5, 0.2), (0, 0.2))], height=3.0)
centred = env.prism_piece("Floor_Centred", [((-1, -1), (1, -1), (1, 1), (-1, 1))], height=-0.1)
cornered = env.prism_piece("Floor_Corner", [((0, 0), (2, 0), (2, 2), (0, 2))], height=-0.1)
cornered.location = (3.0, 0.0, 0.0)
off_grid = env.prism_piece("Floor_Off", [((0, 0), (2, 0), (2, 2), (0, 2))], height=-0.1)
off_grid.location = (6.5, 0.0, 0.0)
bpy.context.view_layer.update()
print("FIXTURE " + json.dumps({
    "fan_vertices": len(blade.data.vertices),
    "fan_radius_spread": round(max(abs((x * x + y * y) ** 0.5) for x, y, _ in corners) - 0.4031, 4),
    "lugs_refused": refused(lambda: vehicle.tread_lugs(tyre, 0.3, 24, 0.01)),
    "wide_strip_refused": refused(lambda: trims.map_quad_strip(plate, top_patch, trims.trim_strips([64])[0], 512)),
    "bad_pivot_refused": refused(lambda: env.kit_report([centred], grid=1.0, pivot="middle")),
    "long_wall": env.kit_report([long_wall], grid=1.0)["pass"],
    "centred_as_centre": env.kit_report([centred], grid=1.0, pivot="centre")["pass"],
    "centred_as_corner": env.kit_report([centred], grid=1.0, pivot="corner")["pass"],
    "corner_as_corner": env.kit_report([cornered], grid=1.0, pivot="corner")["pass"],
    "off_grid": env.kit_report([off_grid], grid=1.0)["pass"]}))
`;

test('domain helpers: radial array, tread and strip guards, and the kit gate under both pivot conventions', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const script = path.join(folder, 'guards.py');
  fs.writeFileSync(script, GUARD_FIXTURE);
  const run = launch(['run', script, folder]);
  assert.equal(run.code, 0, run.stdout + run.stderr);
  const fixture = JSON.parse(run.stdout.split(/\r?\n/).find((line) => line.startsWith('FIXTURE ')).slice('FIXTURE '.length));
  assert.equal(fixture.fan_vertices, 6 * 8, 'six blades of eight corners');
  assert.ok(Math.abs(fixture.fan_radius_spread) < POSITION_TOLERANCE, 'every blade on the same circle');
  assert.equal(fixture.lugs_refused, true, '24 lugs cannot sit on 32 crown faces');
  assert.equal(fixture.wide_strip_refused, true, 'a 2 x 2 patch is not one quad strip');
  assert.equal(fixture.bad_pivot_refused, true);
  assert.equal(fixture.long_wall, false, 'a 2.5 m wall is off a 1 m grid');
  assert.equal(fixture.centred_as_centre, true);
  assert.equal(fixture.centred_as_corner, false);
  assert.equal(fixture.corner_as_corner, true);
  assert.equal(fixture.off_grid, false, 'a piece placed at x = 6.5 is off the grid');
});

// Helpers called right after `obj.location = ...` (matrix_world still stale), and the environment
// wrappers around the shared lightmap and collider helpers.
const STALE_AND_WRAPPERS_FIXTURE = `
import json
import bmesh, bpy, numpy as np
import construction_kit as kit, environment_kit as env, uv_layout, vehicle_parts as vehicle
kit.clear_default_scene()
LOCATION = (1.0, 2.0, 3.0)
def cube(name, size, shift_x=0.0):
    edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=size)
    for vertex in edit_mesh.verts:
        vertex.co.x += shift_x
    mesh = bpy.data.meshes.new(name); edit_mesh.to_mesh(mesh); edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh); bpy.context.scene.collection.objects.link(obj)
    return obj
door = cube("Door", 1.0)
local = kit.world_vertices(door, evaluated=False)
door.location = LOCATION
vehicle.set_origin(door, (LOCATION[0] + 0.5, LOCATION[1], LOCATION[2]))
bpy.context.view_layer.update()
moved = float(np.abs(kit.world_vertices(door, evaluated=False) - (local + np.array(LOCATION))).max())
blade = cube("Blade", 0.1, shift_x=0.5)
def radii(obj):
    offsets = kit.world_vertices(obj, evaluated=False) - np.array(obj.matrix_world.translation)
    return sorted({round(float(radius), 4) for radius in np.hypot(offsets[:, 0], offsets[:, 1])})
bpy.context.view_layer.update()
blade_radii = radii(blade)
blade.location = (4.0, 0.0, 0.0)
vehicle.radial_array(blade, 6, axis="Z")
bpy.context.view_layer.update()
corner = env.prism_piece("Corner", [((0, 0), (2, 0), (2, 0.2), (0.2, 0.2), (0.2, 2), (0, 2))], height=3.0)
env.box_uv(corner, 1.0)
lightmap = env.lightmap_uv(corner, env.lightmap_resolution(corner, 8.0))
hull = env.convex_proxy(corner)
print("FIXTURE " + json.dumps({
    "set_origin_moved_m": moved, "blade_radii": blade_radii, "array_radii": radii(blade), "array_vertices": len(blade.data.vertices),
    "lightmap": {"pass": lightmap["pass"], "self_overlap": uv_layout.self_overlap(corner, "Lightmap")},
    "hull": {"name": hull["object"], "fits_unity_convex": hull["fits_unity_convex"], "triangles": hull["triangles"],
             "display": bpy.data.objects[hull["object"]].display_type}}))
`;

test('domain helpers: set_origin and radial_array after a move without an update; environment lightmap and collider wrappers', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const script = path.join(folder, 'stale.py');
  fs.writeFileSync(script, STALE_AND_WRAPPERS_FIXTURE);
  const run = launch(['run', script, folder]);
  assert.equal(run.code, 0, run.stdout + run.stderr);
  const fixture = JSON.parse(run.stdout.split(/\r?\n/).find((line) => line.startsWith('FIXTURE ')).slice('FIXTURE '.length));
  assert.ok(fixture.set_origin_moved_m < POSITION_TOLERANCE, `set_origin moved the geometry ${fixture.set_origin_moved_m} m`);
  assert.equal(fixture.array_vertices, 6 * 8);
  assert.deepEqual(fixture.array_radii, fixture.blade_radii, 'every copy turns about the object origin');
  assert.equal(fixture.lightmap.pass, true);
  assert.equal(fixture.lightmap.self_overlap, 0, 'a box-mapped piece gets its own non-overlapping lightmap');
  assert.equal(fixture.hull.name, 'UCX_Corner_00');
  assert.equal(fixture.hull.fits_unity_convex, true);
  assert.ok(fixture.hull.triangles <= 255);
  assert.equal(fixture.hull.display, 'WIRE');
});

test('no __pycache__ is written into the skill by the domain modules', NEEDS_BLENDER, () => {
  for (const module of DOMAIN_MODULES) {
    assert.ok(fs.existsSync(path.join(SKILL_DIRECTORY, 'scripts', 'blender', `${module}.py`)), `${module}.py exists`);
  }
  assert.equal(fs.existsSync(path.join(SKILL_DIRECTORY, 'scripts', 'blender', '__pycache__')), false);
});
