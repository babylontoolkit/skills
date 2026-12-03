'use strict';

// bt-blender pipeline domains: Geometry Nodes scatter and instancing exports, seeded procedural generators,
// UV layout with texel density and lightmap UVs, PBR bakes with their encodings, and LOD chains that keep
// their custom normals through export. Each test builds its asset headless with the skill's helper modules,
// then checks measured numbers. The tests run only when the launcher finds Blender and are skipped otherwise.
// Set BT_GLTF_VALIDATOR_DIR (a folder holding node_modules/gltf-validator) to also run the Khronos validator.

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const SKILL_DIRECTORY = path.join(__dirname, '..', 'skills', 'bt-blender');
const LAUNCHER = path.join(SKILL_DIRECTORY, 'scripts', 'bt-blender.mjs');
const VALIDATOR = path.join(SKILL_DIRECTORY, 'scripts', 'validate_gltf.mjs');

/** Longest any one Blender run may take. */
const RUN_TIMEOUT_MS = 600000;

/** Statistical bound for a random point count: the expected count plus or minus this many standard deviations. */
const COUNT_SIGMAS = 4;

/** Texel density tolerance against the target (the brief's +/- 10 %). */
const DENSITY_TOLERANCE = 0.1;

/** One 8-bit step of slack on a baked byte. */
const BYTE_TOLERANCE = 1;

/** Exported normals must match the source within these angles (degrees). */
const EXPORT_NORMAL_MEAN_DEGREES = 0.5;
const EXPORT_NORMAL_P95_DEGREES = 2.0;

/** The Blender the launcher would use, or undefined. */
const BLENDER = (() => {
  const probe = spawnSync(process.execPath, [LAUNCHER, '--which-blender'], { encoding: 'utf8' });
  return probe.status === 0 ? probe.stdout.trim() : undefined;
})();
const NEEDS_BLENDER = { skip: !BLENDER && 'Blender not found' };

function scratch(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'bt-blender-domains-'));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  return folder;
}

/** Runs the launcher; returns the exit code, the parsed JSON result line (if any) and the raw output. */
function launch(args) {
  const blenderArgs = BLENDER ? ['--blender', BLENDER] : [];
  const run = spawnSync(process.execPath, [LAUNCHER, ...blenderArgs, ...args], {
    encoding: 'utf8', timeout: RUN_TIMEOUT_MS,
  });
  const jsonLine = run.stdout.split(/\r?\n/).reverse().find((line) => line.startsWith('{'));
  return { code: run.status, result: jsonLine ? JSON.parse(jsonLine) : undefined, stdout: run.stdout, stderr: run.stderr };
}

/** Writes a Python fixture and runs it in Blender with the helpers importable; returns its FIXTURE JSON. */
function buildFixture(folder, name, source, ...args) {
  const script = path.join(folder, `${name}.py`);
  fs.writeFileSync(script, source);
  const run = launch(['run', script, folder, ...args]);
  assert.equal(run.code, 0, `${name} failed:\n${run.stdout}\n${run.stderr}`);
  const line = run.stdout.split(/\r?\n/).find((text) => text.startsWith('FIXTURE '));
  assert.ok(line, `${name} printed no FIXTURE line:\n${run.stdout}`);
  return JSON.parse(line.slice('FIXTURE '.length));
}

/** The JSON chunk of a GLB. */
function readGlbJson(file) {
  const data = fs.readFileSync(file);
  const jsonLength = data.readUInt32LE(12);
  return JSON.parse(data.subarray(20, 20 + jsonLength).toString('utf8'));
}

/** Triangles drawn by a glTF document (each mesh counted once per node that uses it). */
function drawnTriangles(gltf) {
  const meshTriangles = gltf.meshes.map((mesh) => mesh.primitives.reduce((sum, primitive) => {
    const accessor = gltf.accessors[primitive.indices ?? primitive.attributes.POSITION];
    return sum + accessor.count / 3;
  }, 0));
  return gltf.nodes.filter((node) => node.mesh !== undefined).reduce((sum, node) => {
    const instancing = node.extensions && node.extensions.EXT_mesh_gpu_instancing;
    const copies = instancing ? gltf.accessors[instancing.attributes.TRANSLATION].count : 1;
    return sum + meshTriangles[node.mesh] * copies;
  }, 0);
}

/** Runs the Khronos validator on a file; skips the calling subtest with the reason when it is not installed. */
function assertValid(t, file) {
  const run = spawnSync(process.execPath, [VALIDATOR, file], { encoding: 'utf8', timeout: RUN_TIMEOUT_MS });
  const result = JSON.parse(run.stdout);
  if (result.skipped) {
    t.skip(`Khronos validator not installed: ${result.reason}`);
    return;
  }
  assert.equal(result.errors, 0, `${path.basename(file)}: ${JSON.stringify(result.issues)}`);
}

// --- 1. Geometry Nodes scatter ---------------------------------------------------------------------------------

// A 10 m ground whose left half carries a density mask, two rock variants, a seeded scatter; then the same
// scatter shipped realised (one mesh) and kept as instances (linked duplicates -> EXT_mesh_gpu_instancing).
const SCATTER_FIXTURE = `
import hashlib, json, os, sys
import bpy
import numpy as np
import construction_kit as kit
import geometry_nodes_builders as gn

folder, seed = sys.argv[sys.argv.index("--") + 1], int(sys.argv[-1])
MASK_EDGE_X = -0.25
DENSITY = 3.0
kit.clear_default_scene()
bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=10.0)
ground = bpy.context.active_object
ground.name = "Ground"
mask = ground.vertex_groups.new(name="scatter_mask")
for vertex in ground.data.vertices:
    mask.add([vertex.index], 1.0 if vertex.co.x < MASK_EDGE_X else 0.0, "REPLACE")
variants = bpy.data.collections.new("Variants")
bpy.context.scene.collection.children.link(variants)
for name, subdivisions in (("RockA", 1), ("RockB", 2)):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdivisions, radius=0.2)
    rock = bpy.context.active_object
    rock.name = name
    rock.data.name = name
    for collection in list(rock.users_collection):
        collection.objects.unlink(rock)
    variants.objects.link(rock)
bpy.context.view_layer.layer_collection.children["Variants"].exclude = True
modifier = gn.add_modifier(ground, gn.scatter_group())
gn.set_input(modifier, "Instances", variants)
gn.set_input(modifier, "Density", DENSITY)
gn.set_input(modifier, "Seed", seed)
gn.set_input_attribute(modifier, "Density Mask", "scatter_mask")
gn.set_input(modifier, "Keep Surface", True)
gn.set_input(modifier, "Realize", False)
bpy.context.view_layer.update()

transforms = gn.instance_transforms(ground)
digest = hashlib.sha256(json.dumps([(name, [round(value, 6) for row in matrix for value in row])
                                    for name, matrix in transforms]).encode()).hexdigest()
triangles = {name: len(bpy.data.objects[name].data.polygons) for name in ("RockA", "RockB")}
masked_area = 0.0
for polygon in ground.data.polygons:
    weights = [mask.weight(index) for index in polygon.vertices]
    masked_area += polygon.area * sum(weights) / len(weights)

def export(path, objects, **options):
    bpy.context.view_layer.update()            # objects made since the last update are not in the view layer yet
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in objects)
    outcome = bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_apply=True,
                                        export_yup=True, **options)
    assert "FINISHED" in outcome, outcome

realised = ground.copy()
realised.data = ground.data.copy()
realised.name = "GroundRealised"
bpy.context.scene.collection.objects.link(realised)
bpy.context.view_layer.update()
gn.realize_to_mesh(realised)
export(os.path.join(folder, "realised.glb"), [realised])
bpy.data.objects.remove(realised)
shipped = gn.instances_to_objects(ground, modifier.name, parent_name="Scatter")
root = bpy.data.objects["Scatter"]
export(os.path.join(folder, "instanced.glb"), [ground, root] + list(root.children), export_gpu_instances=True)
print("FIXTURE " + json.dumps({
    "count": len(transforms), "digest": digest, "max_x": max(matrix[0][3] for _, matrix in transforms),
    "expected": DENSITY * masked_area, "instance_triangles": sum(triangles[name] for name, _ in transforms),
    "ground_triangles": 2 * len(ground.data.polygons), "shipped": shipped}))
`;

test('geometry nodes: a seeded, masked scatter is deterministic, and ships realised or as GPU instances', NEEDS_BLENDER, async (t) => {
  const folder = scratch(t);
  const first = buildFixture(folder, 'scatter', SCATTER_FIXTURE, '11');
  const tolerance = COUNT_SIGMAS * Math.sqrt(first.expected);
  assert.ok(Math.abs(first.count - first.expected) <= tolerance,
    `${first.count} instances, expected ${first.expected.toFixed(1)} +/- ${tolerance.toFixed(1)}`);
  assert.ok(first.max_x < 0.25, `an instance landed outside the mask (x ${first.max_x})`);

  const realisedFile = path.join(folder, 'realised.glb');
  const instancedFile = path.join(folder, 'instanced.glb');
  const realised = readGlbJson(realisedFile);
  const instanced = readGlbJson(instancedFile);
  assert.equal(realised.meshes.length, 1);
  assert.equal(drawnTriangles(realised), first.ground_triangles + first.instance_triangles);
  assert.ok(instanced.extensionsUsed.includes('EXT_mesh_gpu_instancing'));
  assert.equal(drawnTriangles(instanced), first.ground_triangles + first.instance_triangles);
  assert.ok(instanced.meshes.length <= 3, `${instanced.meshes.length} meshes: variants were not shared`);
  assert.ok(fs.statSync(instancedFile).size < fs.statSync(realisedFile).size / 4,
    'the instanced file should be a fraction of the realised one');

  const again = buildFixture(folder, 'scatter', SCATTER_FIXTURE, '11');
  assert.equal(again.count, first.count);
  assert.equal(again.digest, first.digest, 'same seed, different instances');
  const reseeded = buildFixture(folder, 'scatter', SCATTER_FIXTURE, '12');
  assert.notEqual(reseeded.digest, first.digest);

  await t.test('Khronos validator: both exports have 0 errors', (sub) => {
    assertValid(sub, realisedFile);
    assertValid(sub, instancedFile);
  });
});

// --- 2. Procedural generators -----------------------------------------------------------------------------------

const PROCEDURAL_FIXTURE = `
import json, os, sys
import bpy
import construction_kit as kit
import procedural_generators as procedural

folder = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
objects = []
for seed in (1, 2, 3):
    objects.append(procedural.rock(f"Rock_{seed:03d}", seed))
    objects.append(procedural.building(f"Building_{seed:03d}", seed))
for index, obj in enumerate(objects):
    obj.location.x = index * 30.0
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "procedural.blend"))
manifest = procedural.variation_manifest(objects, {"generators": ["rock", "building"]})
print("FIXTURE " + json.dumps({variant["name"]: variant for variant in manifest["variants"]}))
`;

test('procedural: three seeds give three distinct, reproducible rocks and buildings that pass qa-check', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const first = buildFixture(folder, 'procedural', PROCEDURAL_FIXTURE);
  for (const kind of ['Rock', 'Building']) {
    const fingerprints = [1, 2, 3].map((seed) => first[`${kind}_00${seed}`].fingerprint);
    assert.equal(new Set(fingerprints).size, 3, `${kind}: seeds gave identical geometry`);
  }
  const second = buildFixture(folder, 'procedural', PROCEDURAL_FIXTURE);
  for (const name of Object.keys(first)) {
    assert.equal(second[name].fingerprint, first[name].fingerprint, `${name} changed between two processes`);
    assert.equal(second[name].seed, first[name].seed);
  }
  for (const name of Object.keys(first)) {
    const qa = launch(['qa-check', '--model', path.join(folder, 'procedural.blend'), '--profile', 'game', '--objects', name]);
    assert.equal(qa.code, 0, qa.stdout + qa.stderr);
    assert.equal(qa.result.pass, true, `${name}: ${JSON.stringify(qa.result.errors)}`);
    assert.deepEqual(qa.result.errors, []);
  }
});

// --- 3. UV layout and PBR bake ------------------------------------------------------------------------------------

// A chamfered crate: seams from hard edges, unwrap, density set to 128 px/m at 512, a lightmap UV; a procedural
// paint material plus a metal lid of known linear values, baked to base colour / ORM / normal and re-wired.
const PBR_FIXTURE = `
import json, os, sys
import bpy
import numpy as np
import construction_kit as kit
import materials_pbr as pbr
import uv_layout

folder = sys.argv[sys.argv.index("--") + 1]
SIZE, MARGIN, TARGET_DENSITY = 512, 4, 128.0
LIGHTMAP_SIZE, LIGHTMAP_MARGIN = 256, 2
kit.clear_default_scene()
bpy.ops.mesh.primitive_cube_add(size=1.0)
crate = bpy.context.active_object
crate.name = "Crate"
bevel = crate.modifiers.new("Bevel", "BEVEL")
bevel.width = 0.03
bevel.segments = 1
kit.apply_modifiers(crate)
uv_layout.mark_seams_from_sharp(crate, 40)
uv_layout.unwrap(crate, SIZE, MARGIN)
before = uv_layout.texel_density(crate, SIZE)
uv_layout.set_texel_density(crate, TARGET_DENSITY, SIZE)
uv_layout.pack(crate, SIZE, MARGIN, scale=False, shape="AABB")
density = uv_layout.texel_density(crate, SIZE)

paint = bpy.data.materials.new("Paint")
tree = paint.node_tree
shader = pbr._principled(paint)
noise = tree.nodes.new("ShaderNodeTexNoise")
noise.inputs["Scale"].default_value = 8.0
ramp = tree.nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].color = (*pbr.srgb_to_linear((0.55, 0.35, 0.2)), 1.0)
ramp.color_ramp.elements[1].color = (*pbr.srgb_to_linear((0.75, 0.55, 0.35)), 1.0)
tree.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
tree.links.new(ramp.outputs["Color"], shader.inputs["Base Color"])
roughness = tree.nodes.new("ShaderNodeMapRange")
roughness.inputs["To Min"].default_value = 0.45
roughness.inputs["To Max"].default_value = 0.85
tree.links.new(noise.outputs["Fac"], roughness.inputs["Value"])
tree.links.new(roughness.outputs["Result"], shader.inputs["Roughness"])
bump = tree.nodes.new("ShaderNodeBump")
bump.inputs["Strength"].default_value = 1.0
bump.inputs["Distance"].default_value = 0.01         # metres; 5.3 defaults to 0.001, too faint to bake
tree.links.new(noise.outputs["Fac"], bump.inputs["Height"])
tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
metal = pbr.principled_material("Metal", metallic=1.0, roughness=0.25)
pbr._principled(metal).inputs["Base Color"].default_value = (0.2, 0.4, 0.6, 1.0)
crate.data.materials.append(paint)
crate.data.materials.append(metal)
lid = max(crate.data.polygons, key=lambda polygon: polygon.center.z)
lid.material_index = 1

maps = pbr.bake_maps(crate, os.path.join(folder, "textures"), "Crate", size=SIZE, margin_pixels=MARGIN)
uvs = uv_layout._uv_array(crate)
lid_uv = uvs[list(lid.loop_indices)].mean(axis=0)
row, column = int(lid_uv[1] * SIZE), int(lid_uv[0] * SIZE)
base = pbr.load_pixels(maps["base_color"])
orm = pbr.load_pixels(maps["orm"])
normal = pbr.load_pixels(maps["normal"])
covered = orm[..., 1] > 0.0
material = pbr.textured_material("CrateBaked", maps["base_color"], maps["orm"], maps["normal"])
pbr.replace_materials(crate, material)
uv_layout.add_lightmap_uv(crate, lightmap_size=LIGHTMAP_SIZE, margin_pixels=LIGHTMAP_MARGIN, shape="AABB")
spaces = {node.image.name: node.image.colorspace_settings.name for node in material.node_tree.nodes if node.type == "TEX_IMAGE"}
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "crate.blend"))
print("FIXTURE " + json.dumps({
    "target": TARGET_DENSITY, "before_spread": before["spread"], "islands": density["islands"],
    "uv0_overlap": uv_layout.overlap(crate, "UVMap", SIZE), "uv0_gap": uv_layout.island_gap_pixels(crate, "UVMap", SIZE),
    "uv2_overlap": uv_layout.overlap(crate, "UVLightmap", 1024),
    "uv2_gap": uv_layout.island_gap_pixels(crate, "UVLightmap", LIGHTMAP_SIZE),
    "lightmap_margin": LIGHTMAP_MARGIN, "margin": MARGIN,
    "uv_layers": [layer.name for layer in crate.data.uv_layers], "active_uv": crate.data.uv_layers.active.name,
    "lid_base": [round(float(value) * 255) for value in base[row, column, :3]],
    "lid_orm": [round(float(value) * 255) for value in orm[row, column, :3]],
    "normal_mean": [float(value) * 255 for value in normal[covered][:, :3].mean(axis=0)],
    "normal_std": float(normal[covered][:, 0].std()), "roughness_std": float(orm[covered][:, 1].std()),
    "spaces": spaces}))
`;

test('uv and pbr: even texel density, a clean lightmap UV, exact bake encodings, a valid GLB with tangents', NEEDS_BLENDER, async (t) => {
  const folder = scratch(t);
  const fixture = buildFixture(folder, 'crate', PBR_FIXTURE);
  assert.ok(fixture.before_spread > 1.2, 'the unwrap alone should leave uneven islands (the test would prove nothing)');
  for (const islandDensity of fixture.islands) {
    assert.ok(Math.abs(islandDensity / fixture.target - 1) <= DENSITY_TOLERANCE,
      `island at ${islandDensity} px/m, target ${fixture.target}`);
  }
  assert.equal(fixture.uv0_overlap.overlap_texels, 0);
  assert.equal(fixture.uv0_overlap.outside_unit_square, false);
  assert.ok(fixture.uv0_gap >= 2 * fixture.margin - 1, `UV0 islands ${fixture.uv0_gap} px apart`);
  assert.deepEqual(fixture.uv_layers, ['UVMap', 'UVLightmap']);
  assert.equal(fixture.active_uv, 'UVMap');
  assert.equal(fixture.uv2_overlap.overlap_texels, 0);
  assert.equal(fixture.uv2_overlap.outside_unit_square, false);
  assert.ok(fixture.uv2_gap >= 2 * fixture.lightmap_margin - 1, `UV2 islands ${fixture.uv2_gap} px apart`);

  // Linear (0.2, 0.4, 0.6) is sRGB bytes (124, 170, 203); ORM bytes are linear: no AO, roughness 0.25, metal 1.
  [124, 170, 203].forEach((expected, channel) => assert.ok(Math.abs(fixture.lid_base[channel] - expected) <= BYTE_TOLERANCE,
    `base colour ${fixture.lid_base}`));
  [255, 64, 255].forEach((expected, channel) => assert.ok(Math.abs(fixture.lid_orm[channel] - expected) <= BYTE_TOLERANCE,
    `ORM ${fixture.lid_orm}`));
  assert.ok(Math.abs(fixture.normal_mean[0] - 128) < 3 && Math.abs(fixture.normal_mean[1] - 128) < 3
    && fixture.normal_mean[2] > 245, `normal mean ${fixture.normal_mean}`);
  assert.ok(fixture.normal_std > 0.005, 'the bump did not reach the normal map');
  assert.ok(fixture.roughness_std > 0.02, 'roughness came out uniform');
  assert.deepEqual(Object.values(fixture.spaces).sort(), ['Non-Color', 'Non-Color', 'sRGB']);
  assert.equal(fixture.spaces['Crate_BaseColor.png'], 'sRGB');

  const file = path.join(folder, 'crate.glb');
  const exported = launch(['export', '--model', path.join(folder, 'crate.blend'), '--out', file, '--tangents', 'on']);
  assert.equal(exported.code, 0, exported.stdout + exported.stderr);
  for (const attribute of ['NORMAL', 'TANGENT', 'TEXCOORD_0', 'TEXCOORD_1']) {
    assert.ok(exported.result.summary.attributes.includes(attribute), `missing ${attribute}`);
  }
  const gltf = readGlbJson(file);
  const [material] = gltf.materials;
  assert.equal(material.occlusionTexture.index, material.pbrMetallicRoughness.metallicRoughnessTexture.index,
    'occlusion and metal-roughness should share the ORM texture');
  assert.ok(material.normalTexture && material.pbrMetallicRoughness.baseColorTexture);
  assert.equal(material.doubleSided, undefined, 'a closed crate should be single-sided');
  assert.equal(gltf.images.length, 3);

  await t.test('Khronos validator: 0 errors', (sub) => assertValid(sub, file));
});

// --- 4. LODs with custom normals ------------------------------------------------------------------------------------

// A bevelled canister with weighted normals (custom normals on LOD0), an LOD chain with LOD0's normals
// transferred, and a plain chain for comparison.
const LOD_FIXTURE = `
import json, os, sys
import bpy
import construction_kit as kit
import procedural_game_ready as game_ready

folder = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=0.5, depth=0.6)
canister = bpy.context.active_object
canister.name = "Canister"
bevel = canister.modifiers.new("Bevel", "BEVEL")
bevel.width = 0.04
bevel.segments = 3
bevel.limit_method = "ANGLE"
weighted = canister.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
weighted.keep_sharp = True
kit.apply_modifiers(canister)
plain_source = kit.copy_object(canister, "Plain")
plain = game_ready.lod_chain(plain_source, ratios=(0.5, 0.25), transfer_normals=False, parent=False)
plain_deviation = [game_ready.normal_deviation(level, plain[0]) for level in plain[1:]]
for level in plain:
    bpy.data.objects.remove(level)
levels = game_ready.lod_chain(canister, ratios=(0.5, 0.25))
deviation = [game_ready.normal_deviation(level, levels[0]) for level in levels[1:]]
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(folder, "lods.blend"))
print("FIXTURE " + json.dumps({
    "names": [level.name for level in levels], "parent": levels[0].parent.name,
    "triangles": [game_ready.triangle_count(level) for level in levels],
    "custom_normals": [level.data.has_custom_normals for level in levels],
    "deviation": deviation, "plain_deviation": plain_deviation}))
`;

// Opens the LOD scene, imports an exported file next to it and measures each imported LOD against its source.
const REIMPORT_FIXTURE = `
import json, os, sys
import bpy
import procedural_game_ready as game_ready

folder, exported = sys.argv[sys.argv.index("--") + 1], sys.argv[-1]
bpy.ops.wm.open_mainfile(filepath=os.path.join(folder, "lods.blend"))
before = set(bpy.data.objects)
if exported.endswith(".fbx"):
    bpy.ops.import_scene.fbx(filepath=exported)
else:
    bpy.ops.import_scene.gltf(filepath=exported)
imported = [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]
result = {}
for obj in imported:
    source_name = obj.name.rsplit(".", 1)[0]
    result[source_name] = game_ready.normal_deviation(obj, bpy.data.objects[source_name])
print("FIXTURE " + json.dumps(result))
`;

test('lods: LOD0-2 named for Unity, LOD0 normals transferred, and kept through GLB and FBX export', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const fixture = buildFixture(folder, 'lods', LOD_FIXTURE);
  assert.deepEqual(fixture.names, ['Canister_LOD0', 'Canister_LOD1', 'Canister_LOD2']);
  assert.equal(fixture.parent, 'Canister');
  const [lod0, lod1, lod2] = fixture.triangles;
  assert.ok(Math.abs(lod1 / lod0 - 0.5) < 0.05 && Math.abs(lod2 / lod0 - 0.25) < 0.05, `triangles ${fixture.triangles}`);
  assert.deepEqual(fixture.custom_normals, [true, true, true]);
  fixture.deviation.forEach((measured, index) => {
    assert.ok(measured.mean < fixture.plain_deviation[index].mean,
      `LOD${index + 1}: transfer ${measured.mean} deg vs plain ${fixture.plain_deviation[index].mean} deg`);
  });
  assert.ok(fixture.deviation[1].mean < fixture.plain_deviation[1].mean / 2, 'LOD2 transfer should halve the deviation');

  for (const extension of ['glb', 'fbx']) {
    const file = path.join(folder, `lods.${extension}`);
    const exported = launch(['export', '--model', path.join(folder, 'lods.blend'), '--out', file, '--no-validate']);
    assert.equal(exported.code, 0, exported.stdout + exported.stderr);
    const reimported = buildFixture(folder, 'reimport', REIMPORT_FIXTURE, file);
    assert.deepEqual(Object.keys(reimported).sort(), fixture.names);
    for (const [name, measured] of Object.entries(reimported)) {
      assert.ok(measured.mean < EXPORT_NORMAL_MEAN_DEGREES && measured.p95 < EXPORT_NORMAL_P95_DEGREES,
        `${extension} ${name}: normals moved ${JSON.stringify(measured)}`);
    }
  }
});

// A box-mapped (tiling) L-shaped wall: copying its UV0 into a lightmap folds charts over each other.
const LIGHTMAP_FALLBACK_FIXTURE = `
import json
import bpy
import construction_kit as kit, environment_kit as env, uv_layout
LIGHTMAP_SIZE, METRES_PER_TILE = 512, 1.0
kit.clear_default_scene()
overlap, methods = {}, {}
for method in ("copy", "auto"):
    piece = env.prism_piece(f"Corner_{method}", [((0, 0), (2, 0), (2, 0.2), (0.2, 0.2), (0.2, 2), (0, 2))], height=3.0)
    env.box_uv(piece, METRES_PER_TILE)
    name = uv_layout.add_lightmap_uv(piece, lightmap_size=LIGHTMAP_SIZE, shape="AABB", method=method)
    overlap[method] = uv_layout.self_overlap(piece, name, LIGHTMAP_SIZE)
    methods[method] = {"layers": [layer.name for layer in piece.data.uv_layers], "active": piece.data.uv_layers.active.name}
bare = kit.loft("Bare", [(y, kit.rounded_section(0.4, 0.3, 0.05, 0.05, segments=2)) for y in (-0.5, 0.5)])
refused = False
try:
    uv_layout.add_lightmap_uv(bare, method="copy")
except ValueError:
    refused = True
uv_layout.add_lightmap_uv(bare, shape="AABB")
print("FIXTURE " + json.dumps({"overlap": overlap, "methods": methods, "copy_without_uv0_refused": refused,
                               "bare_layers": [layer.name for layer in bare.data.uv_layers],
                               "bare_overlap": uv_layout.self_overlap(bare, "UVLightmap", LIGHTMAP_SIZE),
                               "bare_covered": uv_layout.overlap(bare, "UVLightmap", LIGHTMAP_SIZE)["covered_texels"]}))
`;

test('uv: the lightmap copies UV0 and re-projects when the copy folds over itself', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const fixture = buildFixture(folder, 'lightmap_fallback', LIGHTMAP_FALLBACK_FIXTURE);
  assert.ok(fixture.overlap.copy > 0, 'a copied box-mapped UV0 overlaps (the test would prove nothing otherwise)');
  assert.equal(fixture.overlap.auto, 0, 'auto falls back to Smart UV Project');
  for (const method of ['copy', 'auto']) {
    assert.deepEqual(fixture.methods[method].layers, ['UVMap', 'UVLightmap']);
    assert.equal(fixture.methods[method].active, 'UVMap', 'UV0 stays the active map');
  }
  assert.equal(fixture.copy_without_uv0_refused, true);
  assert.deepEqual(fixture.bare_layers, ['UVMap', 'UVLightmap']);
  assert.equal(fixture.bare_overlap, 0);
  assert.ok(fixture.bare_covered > 0, 'a mesh without UV0 gets a real lightmap layout');
});
