'use strict';

// bt-blender character domains: every bpy recipe in the character, sculpting / retopology and rigging /
// animation references is extracted and run headless, and what they build is gated with the skill's own tools
// (qa-check, assembly-check, review-render) and by re-importing the exports. The Blender tests run only when
// the launcher finds Blender (--blender / $BLENDER / PATH / install folders) and are skipped otherwise.

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const SKILL_DIRECTORY = path.join(__dirname, '..', 'skills', 'bt-blender');
const LAUNCHER = path.join(SKILL_DIRECTORY, 'scripts', 'bt-blender.mjs');
const REFERENCES = path.join(SKILL_DIRECTORY, 'references');

/** The references this file owns and how many recipes each holds, in order. */
const RECIPE_COUNTS = {
  'characters-and-creatures.md': 3,
  'sculpting-and-retopology.md': 3,
  'rigging-and-animation.md': 6,
};

/** Longest any one Blender run may take. */
const RUN_TIMEOUT_MS = 600000;

/** The character's triangle budget, and how far a re-imported vertex may drift (metres). */
const CHARACTER_TRIANGLE_BUDGET = 5000;
const ROUND_TRIP_TOLERANCE = 0.001;

/** Skin weights an engine accepts. */
const MAX_INFLUENCES = 4;

/** The test biped's bone count and the clips it is given. */
const CHARACTER_BONES = 22;
const CHARACTER_CLIPS = ['Idle', 'Walk'];

/** The mechanical-rig recipe's index in the rigging reference. */
const MECHANICAL_RECIPE = 5;

/** Seam normals of modular parts must agree within this many degrees. */
const SEAM_NORMAL_LIMIT_DEGREES = 1.0;

/** An IK-baked foot must stay this close to its target (metres). */
const IK_TOLERANCE = 1e-4;

/** The retarget recipe's rest-pose difference (45 versus 30 degree A-pose), in degrees, and its tolerance. */
const REST_POSE_DIFFERENCE_DEGREES = 15.0;
const ANGLE_TOLERANCE_DEGREES = 0.5;

/** The Blender the launcher would use, or undefined. */
const BLENDER = (() => {
  const probe = spawnSync(process.execPath, [LAUNCHER, '--which-blender'], { encoding: 'utf8' });
  return probe.status === 0 ? probe.stdout.trim() : undefined;
})();
const NEEDS_BLENDER = { skip: !BLENDER && 'Blender not found' };

/** A scratch folder removed when the test ends. */
function scratch(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'bt-blender-character-'));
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
 * Runs python recipes of a reference (all, or the indices given), each in its own folder, and asserts each
 * exits 0 and prints JSON. Returns [{ folder, result }] in the order asked.
 */
function runRecipes(t, referenceName, indices) {
  const blocks = pythonBlocks(referenceName);
  assert.equal(blocks.length, RECIPE_COUNTS[referenceName], `${referenceName}: recipe count`);
  return (indices || blocks.map((_, index) => index)).map((index) => {
    const source = blocks[index];
    const folder = scratch(t);
    const script = path.join(folder, `recipe_${index}.py`);
    fs.writeFileSync(script, source);
    const run = launch(['run', script, folder]);
    assert.equal(run.code, 0, `${referenceName} recipe ${index} failed:\n${run.stdout}\n${run.stderr}`);
    assert.ok(run.result, `${referenceName} recipe ${index} printed no JSON result`);
    return { folder, result: run.result };
  });
}

/** Runs a checking tool on a model and asserts it passes; returns its report. */
function assertToolPasses(tool, model, ...options) {
  const run = launch([tool, '--model', model, ...options]);
  assert.equal(run.code, 0, `${tool} ${path.basename(model)} failed:\n${run.stdout}\n${run.stderr}`);
  assert.equal(run.result.pass, true, `${tool} ${path.basename(model)}: ${JSON.stringify(run.result.errors)}`);
  return run.result;
}

test('references: recipe counts, one JSON result each, output into the given folder, generic wording', () => {
  for (const [referenceName, count] of Object.entries(RECIPE_COUNTS)) {
    const blocks = pythonBlocks(referenceName);
    assert.equal(blocks.length, count, `${referenceName}: recipe count`);
    for (const source of blocks) {
      assert.match(source, /print\(json\.dumps\(/, `${referenceName}: a recipe prints a JSON result`);
      assert.match(source, /out_folder = sys\.argv\[sys\.argv\.index\("--"\) \+ 1\]/, `${referenceName}: a recipe takes its folder`);
      assert.doesNotMatch(source, /\/Users\/|\/private\/|C:\\\\/, `${referenceName}: no machine paths`);
    }
    const text = fs.readFileSync(path.join(REFERENCES, referenceName), 'utf8');
    assert.match(text, /## Sources/, `${referenceName}: cites its sources`);
    assert.match(text, /Verification checklist/, `${referenceName}: has a verification checklist`);
  }
});

test('characters: a humanoid blockout remeshed and retopologised to <= 5k tris is qa-clean and manifold', NEEDS_BLENDER, (t) => {
  const [humanoid, creature, modular] = runRecipes(t, 'characters-and-creatures.md');

  const final = humanoid.result.stages.final;
  assert.ok(final.triangles <= CHARACTER_TRIANGLE_BUDGET, `triangles ${final.triangles}`);
  assert.equal(final.manifold, true, JSON.stringify(final));
  assert.equal(final.non_manifold_edges, 0);
  assert.equal(final.ngons, 0);
  assert.equal(final.poles_at_joints, 0, 'no pole sits on a limb joint');
  assert.ok(humanoid.result.symmetry_error_m < 0.001, `symmetry ${humanoid.result.symmetry_error_m}`);
  const height = humanoid.result.extent_m[5] - humanoid.result.extent_m[2];
  assert.ok(Math.abs(height - 1.75) < 0.001, `height ${height}`);
  const characterFile = path.join(humanoid.folder, 'character.blend');
  const qa = assertToolPasses('qa-check', characterFile, '--profile', 'web');
  assert.deepEqual(qa.errors, []);
  assert.equal(qa.objects.Body.nonmanifold_edges, 0);
  assert.equal(qa.objects.Body.boundary_edges, 0);
  assertToolPasses('assembly-check', characterFile);
  const review = launch(['review-render', '--model', characterFile, '--out', path.join(humanoid.folder, 'review'),
    '--pixel-height', '180']);
  assert.equal(review.code, 0, review.stderr);
  assert.ok(fs.existsSync(path.join(humanoid.folder, 'review', 'review_sheet.png')));

  assert.equal(creature.result.bones, 25);
  assert.equal(creature.result.topology.manifold, true, JSON.stringify(creature.result.topology));
  assert.ok(creature.result.quadriflow.triangles <= 3000);

  assert.ok(modular.result.seam_vertices > 0);
  assert.ok(modular.result.seam_error_before_degrees > SEAM_NORMAL_LIMIT_DEGREES, 'cut parts disagree before the fix');
  assert.ok(modular.result.seam_error_after_degrees < SEAM_NORMAL_LIMIT_DEGREES, JSON.stringify(modular.result));
  const lods = modular.result.lods;
  assert.ok(lods.Body_LOD1.triangles <= lods.LOD0 * 0.5 + 2 && lods.Body_LOD2.triangles <= lods.LOD0 * 0.25 + 2);
  assert.ok(lods.Body_LOD2.deviation.p95_m < 0.005, JSON.stringify(lods));
});

test('sculpting and retopology: headless detail, three retopology routes, and a bake that proves its seams', NEEDS_BLENDER, (t) => {
  const [detail, routes, bake] = runRecipes(t, 'sculpting-and-retopology.md');

  assert.equal(detail.result.levels, 3);
  assert.ok(detail.result.top_level_vertices > 100000, JSON.stringify(detail.result));
  assert.ok(detail.result.largest_offset_m > 0.001, 'the displacement reached the multires top level');

  for (const route of ['quadriflow', 'skin_cage_1', 'skin_cage_2', 'decimate']) {
    assert.equal(routes.result[route].manifold, true, `${route}: ${JSON.stringify(routes.result[route])}`);
  }
  assert.ok(routes.result.quadriflow.triangles <= CHARACTER_TRIANGLE_BUDGET);
  assert.ok(routes.result.decimate.poles > 10 * routes.result.quadriflow.poles, 'decimation has no edge flow');
  assert.ok(routes.result.skin_cage_2.high_to_low_p95_mm < routes.result.skin_cage_1.high_to_low_p95_mm);

  assert.equal(bake.result.good.pass, true, JSON.stringify(bake.result.good));
  assert.ok(bake.result.good.seams.error_p95_degrees <= 3.0);
  assert.equal(bake.result.zero_extrusion.pass, false, 'a zero-extrusion bake must fail');
  assert.equal(bake.result.zero_extrusion.stats.pass, false);
  assert.equal(bake.result.flipped_green.stats.pass, true, 'statistics cannot see a flipped green channel');
  assert.equal(bake.result.flipped_green.pass, false, 'the seam check must catch a flipped green channel');
  assert.ok(fs.existsSync(path.join(bake.folder, 'low_normal.png')));
});

test('rigging: Humanoid-named deform rig, engine-legal weights, two clips, GLB and FBX round trips within 1 mm', NEEDS_BLENDER, (t) => {
  const [rigify, weights, character, constraints, shapes] = runRecipes(t, 'rigging-and-animation.md', [0, 1, 2, 3, 4]);

  // The required character rig: names, weights, clips, export and re-import.
  const rig = character.result;
  assert.equal(rig.humanoid.pass, true, JSON.stringify(rig.humanoid));
  assert.deepEqual(rig.humanoid.missing_required, []);
  assert.deepEqual(rig.mirror.position_errors, []);
  assert.equal(rig.bind.unweighted, 0, 'every vertex is weighted');
  assert.ok(rig.bind.max_influences <= MAX_INFLUENCES);
  assert.equal(rig.bind.not_normalised, 0);
  for (const clip of CHARACTER_CLIPS) {
    assert.ok(Math.abs(rig.loops[clip].max_seam_jump) < 1e-9, `${clip} loops seamlessly`);
  }
  assert.deepEqual(rig.gltf.animations.map((animation) => animation.name).sort(), CHARACTER_CLIPS);
  assert.deepEqual(rig.gltf.skins.map((skin) => skin.joints), [CHARACTER_BONES]);
  assert.ok(rig.gltf.attributes.includes('JOINTS_0') && !rig.gltf.attributes.includes('JOINTS_1'), '4 influences: JOINTS_0 only');
  for (const format of ['round_trip_glb', 'round_trip_fbx']) {
    assert.equal(rig[format].bones, CHARACTER_BONES, `${format}: bones`);
    assert.deepEqual(rig[format].clips, CHARACTER_CLIPS, `${format}: clips`);
    assert.ok(rig[format].worst_error_m <= ROUND_TRIP_TOLERANCE, `${format}: ${rig[format].worst_error_m} m`);
  }
  const riggedFile = path.join(character.folder, 'character_rig.blend');
  const qa = assertToolPasses('qa-check', riggedFile, '--profile', 'web');
  assert.equal(qa.objects.Body.unweighted_vertices, 0);
  assert.equal(qa.objects.Body.vertices_over_4_influences, 0);

  // Rigify headless and the clean game skeleton.
  assert.ok(rigify.result.rigify.deform_under_helpers > 0, 'Rigify parents deform bones under helpers');
  assert.equal(rigify.result.game.roots.length, 1);
  assert.equal(rigify.result.game.bones, rigify.result.rigify.deform);
  assert.ok(rigify.result.game.bake_error_m < 1e-5);
  assert.deepEqual(rigify.result.glb.animations.map((animation) => animation.name), ['Wave']);

  // Bone heat failure modes and their fixes.
  const tiny = weights.result.tiny_scale;
  assert.equal(tiny.heat.unweighted, tiny.heat.vertices, 'plain bone heat fails at 1.75 cm');
  assert.equal(tiny.bind_auto.unweighted, 0);
  assert.ok(weights.result.floating_parts.heat.unweighted > 0);
  assert.equal(weights.result.floating_parts.bind_auto.unweighted, 0);
  for (const situation of Object.values(weights.result)) {
    assert.ok(situation.bind_auto.max_influences <= MAX_INFLUENCES);
    assert.equal(situation.bind_auto.not_normalised, 0);
  }

  // IK baked to keys, split clips, retargeting.
  assert.equal(constraints.result.ik.constraints_left, 0);
  for (const error of Object.values(constraints.result.ik.foot_error_m)) {
    assert.ok(error < IK_TOLERANCE, `IK foot error ${error}`);
  }
  assert.equal(constraints.result.split.nod_value_error, 0);
  assert.ok(constraints.result.retarget.same_rest.worst_direction_error_degrees < ANGLE_TOLERANCE_DEGREES);
  assert.ok(Math.abs(constraints.result.retarget.other_rest.worst_direction_error_degrees - REST_POSE_DIFFERENCE_DEGREES)
    < ANGLE_TOLERANCE_DEGREES);

  // Shape keys on the skinned character.
  assert.deepEqual(shapes.result.gltf.morph_targets, [['CheekPuff', 'ChestBreath']]);
  assert.deepEqual(shapes.result.gltf.animations[0].paths, ['weights']);
  assert.deepEqual(shapes.result.glb_keys, ['Basis', 'CheekPuff', 'ChestBreath']);
  assert.deepEqual(shapes.result.fbx_keys, ['Basis', 'CheekPuff', 'ChestBreath']);
});

test('mechanical rig: wheel spin, steering and a hinge survive GLB and FBX export and re-import', NEEDS_BLENDER, (t) => {
  const [mechanical] = runRecipes(t, 'rigging-and-animation.md', [MECHANICAL_RECIPE]);
  const animations = Object.fromEntries(mechanical.result.gltf.animations.map((animation) => [animation.name, animation]));
  assert.equal(animations.Drive.channels, 6, 'four wheels and two steering pivots in one animation');
  assert.equal(animations.DoorOpen.channels, 1);
  for (const [key, error] of Object.entries(mechanical.result.glb_errors_m)) {
    assert.ok(error <= ROUND_TRIP_TOLERANCE, `GLB ${key}: ${error} m`);
  }
  assert.equal(Object.keys(mechanical.result.glb_errors_m).length, 4, 'both clips checked in GLB');
  for (const [key, error] of Object.entries(mechanical.result.fbx_errors_m)) {
    assert.ok(error <= ROUND_TRIP_TOLERANCE, `FBX ${key}: ${error} m`);
  }
  assert.equal(Object.keys(mechanical.result.fbx_errors_m).length, 4, 'both clips checked in FBX');
  assert.equal(mechanical.result.pass, true);
});

// A two-bone deform rig with a non-deform control bone, a rigid mesh on it and two stashed clips.
const RIG_EXPORT_FIXTURE = `
import os, sys
import bmesh, bpy
import construction_kit as kit, rigging_tools as rig
out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
armature = bpy.data.objects.new("Rig", bpy.data.armatures.new("Rig")); bpy.context.scene.collection.objects.link(armature)
bpy.context.view_layer.update(); bpy.context.view_layer.objects.active = armature
bpy.ops.object.mode_set(mode="EDIT")
hips = armature.data.edit_bones.new("Hips"); hips.head, hips.tail = (0, 0, 0.5), (0, 0, 1.0)
spine = armature.data.edit_bones.new("Spine"); spine.head, spine.tail, spine.parent, spine.use_connect = (0, 0, 1.0), (0, 0, 1.5), hips, True
control = armature.data.edit_bones.new("Control"); control.head, control.tail, control.use_deform = (0.5, 0, 0), (0.5, 0, 0.3), False
bpy.ops.object.mode_set(mode="OBJECT")
mesh = bpy.data.meshes.new("Torso"); edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=0.4)
bmesh.ops.translate(edit_mesh, verts=edit_mesh.verts, vec=(0, 0, 1.2)); edit_mesh.to_mesh(mesh); edit_mesh.free()
torso = bpy.data.objects.new("Torso", mesh); bpy.context.scene.collection.objects.link(torso)
rig.rigid_bind(torso, armature, "Spine")
for name, angle in (("Bend", 30.0), ("Twist", 45.0)):
    action = rig.new_action(armature, name)
    rig.key_pose(armature, action, 1, rotations={"Spine": (0, 0, 0)})
    rig.key_pose(armature, action, 20, rotations={"Spine": (angle, 0, 0) if name == "Bend" else (0, 0, angle)})
    rig.stash_action(armature, action)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "rig.blend"))
`;

// Lists the armature bones and the animations of an FBX loaded back.
const RIG_REIMPORT_FIXTURE = `
import json, sys
import bpy
import tool_common
tool_common.load_model(sys.argv[sys.argv.index("--") + 2])
armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
print("FIXTURE " + json.dumps({"bones": sorted(bone.name for bone in armature.data.bones), "actions": len(bpy.data.actions)}))
`;

test('export tool: a rig gets the rig presets (no baked space transform, deform bones only, every clip)', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const fixtureScript = path.join(folder, 'rig_fixture.py');
  fs.writeFileSync(fixtureScript, RIG_EXPORT_FIXTURE);
  const built = launch(['run', fixtureScript, folder]);
  assert.equal(built.code, 0, built.stdout + built.stderr);
  const model = path.join(folder, 'rig.blend');

  const glb = launch(['export', '--model', model, '--out', path.join(folder, 'rig.glb')]);
  assert.equal(glb.code, 0, glb.stdout);
  assert.equal(glb.result.rig, true);
  assert.equal(glb.result.settings.export_animation_mode, 'NLA_TRACKS');
  assert.equal(glb.result.settings.export_influence_nb, MAX_INFLUENCES);
  assert.equal(glb.result.summary.skins, 1);
  assert.equal(glb.result.summary.animations, 2, 'one animation per stashed clip');
  assert.equal(glb.result.roundtrip.ok, true);

  const fbxFile = path.join(folder, 'rig.fbx');
  const fbx = launch(['export', '--model', model, '--out', fbxFile]);
  assert.equal(fbx.code, 0, fbx.stdout);
  for (const [setting, value] of Object.entries({ bake_space_transform: false, use_armature_deform_only: true, add_leaf_bones: false, bake_anim: true })) {
    assert.equal(fbx.result.settings[setting], value, setting);
  }
  assert.equal(fbx.result.roundtrip.ok, true);
  const reimportScript = path.join(folder, 'rig_reimport.py');
  fs.writeFileSync(reimportScript, RIG_REIMPORT_FIXTURE);
  const reimported = launch(['run', reimportScript, folder, fbxFile]);
  assert.equal(reimported.code, 0, reimported.stdout + reimported.stderr);
  const bones = JSON.parse(reimported.stdout.split(/\r?\n/).find((line) => line.startsWith('FIXTURE ')).slice('FIXTURE '.length));
  assert.deepEqual(bones.bones, ['Hips', 'Spine'], 'the control bone stays out of the game skeleton');
  assert.ok(bones.actions >= 2, `${bones.actions} takes`);
});

test('no __pycache__ is written into the skill by the character modules', NEEDS_BLENDER, () => {
  const found = [];
  const walk = (folder) => {
    for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
      if (entry.isDirectory()) {
        if (entry.name === '__pycache__') found.push(path.join(folder, entry.name));
        else if (entry.name !== 'node_modules') walk(path.join(folder, entry.name));
      }
    }
  };
  walk(SKILL_DIRECTORY);
  assert.deepEqual(found, []);
});
