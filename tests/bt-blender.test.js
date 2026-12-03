'use strict';

// bt-blender: the launcher, the construction kit and every tool, run against fixtures with known answers.
// The Blender tests run only when the launcher finds Blender (--blender / $BLENDER / PATH / install
// folders) and are skipped otherwise. Set BT_GLTF_VALIDATOR_DIR to also run the Khronos validator.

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

/** The Blender the launcher would use, or undefined. */
const BLENDER = (() => {
  const probe = spawnSync(process.execPath, [LAUNCHER, '--which-blender'], { encoding: 'utf8' });
  return probe.status === 0 ? probe.stdout.trim() : undefined;
})();
const NEEDS_BLENDER = { skip: !BLENDER && 'Blender not found' };

function scratch(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'bt-blender-'));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  return folder;
}

/** Runs the launcher; returns the exit code, the parsed JSON result line (if any) and the raw output. */
function launch(args, extraEnv = {}) {
  const blenderArgs = BLENDER ? ['--blender', BLENDER] : [];
  const run = spawnSync(process.execPath, [LAUNCHER, ...blenderArgs, ...args], {
    encoding: 'utf8', timeout: RUN_TIMEOUT_MS, env: { ...process.env, ...extraEnv },
  });
  const jsonLine = run.stdout.split(/\r?\n/).reverse().find((line) => line.startsWith('{'));
  return { code: run.status, result: jsonLine ? JSON.parse(jsonLine) : undefined, stdout: run.stdout, stderr: run.stderr };
}

/** Writes a Python fixture and runs it in Blender with the kit importable; returns its FIXTURE JSON. */
function buildFixture(folder, name, source, ...args) {
  const script = path.join(folder, `${name}.py`);
  fs.writeFileSync(script, source);
  const run = launch(['run', script, folder, ...args]);
  assert.equal(run.code, 0, `${name} failed:\n${run.stdout}\n${run.stderr}`);
  const line = run.stdout.split(/\r?\n/).find((text) => text.startsWith('FIXTURE '));
  return line ? JSON.parse(line.slice('FIXTURE '.length)) : undefined;
}

// A lofted body with known plan widths and corner radii, plus reference images drawn from the same numbers.
const STATIONS_FIXTURE = `
import json, os, sys
import numpy as np, bpy
import construction_kit as kit, image_measure, tool_common
out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
HEIGHT, TOP_RADIUS, BOTTOM_RADIUS = 0.30, 0.08, 0.03
plan = [(-0.5, 0.30), (-0.2, 0.40), (0.2, 0.46), (0.5, 0.36)]
kit.loft("Body", [(y, kit.rounded_section(width, HEIGHT, TOP_RADIUS, BOTTOM_RADIUS, segments=6)) for y, width in plan])
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "model.blend"))
def save_mask(path, mask):
    rgba = np.ones(mask.shape + (4,), np.float32); rgba[mask, :3] = 0.2
    tool_common.save_image(path, rgba)
section = np.array(kit.rounded_section(0.46, HEIGHT, TOP_RADIUS, BOTTOM_RADIUS, segments=32))
save_mask(os.path.join(out, "front.png"), image_measure.fill_polygon(500, 800, np.column_stack((400 + section[:, 0] * 1000, 450 - section[:, 1] * 1000))))
outline = [(width / 2, y) for y, width in plan] + [(-width / 2, y) for y, width in reversed(plan)]
save_mask(os.path.join(out, "top.png"), image_measure.fill_polygon(700, 500, np.array([(250 + x * 500, 350 - y * 500) for x, y in outline])))
spec = {"views": [
  {"name": "front", "view": "front", "image": "front.png", "pixels_per_metre": 1000, "origin_pixel": [400, 450],
   "stations": {"axis": "z", "count": 6}, "corners": [{"name": "shoulder", "quadrant": "top_right"}, {"name": "lower", "quadrant": "bottom_left"}]},
  {"name": "top", "view": "top", "image": "top.png", "pixels_per_metre": 500, "origin_pixel": [250, 350],
   "stations": {"axis": "y", "count": 8, "positions": [-0.2, 0.2]}}],
  "known_dimensions": {"x": 0.46, "z": 0.30}}
json.dump(spec, open(os.path.join(out, "spec.json"), "w"))
`;

// A clean two-part asset, and the same asset with every planted defect.
const QA_FIXTURE = `
import os, sys
import bpy, bmesh
out = sys.argv[sys.argv.index("--") + 1]
def build(defects):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    material = bpy.data.materials.new("Paint")
    def cube(name, location, size=1.0):
        mesh = bpy.data.meshes.new(name)
        edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=size); edit_mesh.to_mesh(mesh); edit_mesh.free()
        obj = bpy.data.objects.new(name, mesh); obj.location = location
        bpy.context.collection.objects.link(obj); mesh.materials.append(material)
        for other in bpy.context.view_layer.objects: other.select_set(other == obj)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(island_margin=0.02); bpy.ops.object.mode_set(mode="OBJECT")
        return obj
    body = cube("Body", (0, 0, 0.5))
    cube("Lid", (0, 0, 1.25), 0.5)
    if defects:
        cube("Floater", (3, 0, 0.5), 0.4)
        part = cube("InsideOut", (0, 0.75, 0.25), 0.5)
        edit_mesh = bmesh.new(); edit_mesh.from_mesh(part.data)
        bmesh.ops.reverse_faces(edit_mesh, faces=list(edit_mesh.faces)); edit_mesh.to_mesh(part.data); edit_mesh.free()
        edit_mesh = bmesh.new(); edit_mesh.from_mesh(body.data); edit_mesh.faces.ensure_lookup_table()
        bmesh.ops.reverse_faces(edit_mesh, faces=[edit_mesh.faces[0]]); edit_mesh.to_mesh(body.data); edit_mesh.free()
        uv = body.data.uv_layers.active.data
        for loop in body.data.loops:
            uv[loop.index].uv = ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))[loop.index % 4]
        body.data.materials.append(None)
        body.data.polygons[2].material_index = 1
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "defects.blend" if defects else "clean.blend"))
build(False)
build(True)
`;

// Five parts: a body, a part hanging below it, a mirrored part, a half-sunk pin and a rotated floating fin.
const ASSEMBLY_FIXTURE = `
import json, os, sys
import bpy, bmesh
out = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
def cube(name, location, size, scale=(1, 1, 1), rotation=(0, 0, 0)):
    mesh = bpy.data.meshes.new(name)
    edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=size); edit_mesh.to_mesh(mesh); edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh); obj.location = location; obj.scale = scale; obj.rotation_euler = rotation
    bpy.context.collection.objects.link(obj)
cube("Body", (0, 0, 0.5), 1.0)
cube("Bolt", (0, 0, -0.05), 0.1)
cube("Mirror", (0.6, 0, 0.5), 0.2, scale=(-1, 1, 1))
cube("Pin", (0, 0, 1.0), 0.1)
cube("Fin", (0, 0.5, 1.2), 0.2, rotation=(0, 0, 0.7853981634))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "assembly.blend"))
json.dump({"units": "cm", "parts": {"Fin": {"dims": [28.28, 28.28, 20]}, "Mirror": {"attached_to": ["Body", "Door"]}},
           "expect_embedded": [["Pin", "Bod*"]]}, open(os.path.join(out, "assembly.json"), "w"))
`;

// Construction kit measurements: loft widths, a non-uniform cage, a holding-loop radius, weld, sdf_inflate.
const KIT_FIXTURE = `
import json, math
import bmesh, bpy, numpy as np
import construction_kit as kit, image_measure
result = {}
kit.clear_default_scene()
plan = [(-0.5, 0.30), (-0.2, 0.40), (0.2, 0.46), (0.5, 0.36)]
body = kit.loft("Body", [(y, kit.rounded_section(width, 0.30, 0.08, 0.03, segments=6)) for y, width in plan])
inset = 1e-6
result["loft"] = [{"target": width, "measured": float(np.subtract(*kit.section_extent(body, min(max(y, -0.5 + inset), 0.5 - inset))[::-1]))}
                  for y, width in plan]
cage_plan = [(-0.6, 0.30, 0.20), (-0.3, 0.55, 0.30), (0.0, 0.45, 0.40), (0.3, 0.60, 0.25), (0.6, 0.35, 0.20)]
cage = kit.loft("Cage", [(y, kit.translate_section(kit.rounded_section(width, height, 0.02, 0.02, segments=1), z=-height / 2))
                         for y, width, height in cage_plan])
result["cage"] = kit.subdivision_cage(cage, levels=2, shrink_targets=[{"position": y, "width": width, "height": height}
                                                                      for y, width, height in cage_plan[1:-1]])["shrink"]
mesh = bpy.data.meshes.new("Block"); edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0)
for vertex in edit_mesh.verts:
    vertex.co.z *= 2.0; vertex.co.x += 3.0
edit_mesh.to_mesh(mesh); edit_mesh.free()
block = bpy.data.objects.new("Block", mesh); bpy.context.collection.objects.link(block)
kit.subdivision_cage(block, levels=3, holding_corner_radius=0.05, holding_edges=list(range(len(mesh.edges))))
points = kit.section_points(block, 0.0, axis="Z") - np.array([3.0, 0.0])
quadrant = points[(points[:, 0] > 0) & (points[:, 1] > 0)]
arc = quadrant[(quadrant[:, 0] < 0.499) & (quadrant[:, 1] < 0.499)]
result["holding"] = {"target": 0.05, "radius": image_measure.fit_circle(arc)["radius"], "width": float(np.ptp(points[:, 0]))}
edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0); bmesh.ops.split_edges(edit_mesh, edges=edit_mesh.edges[:])
mesh = bpy.data.meshes.new("Split"); edit_mesh.to_mesh(mesh); edit_mesh.free()
split = bpy.data.objects.new("Split", mesh); bpy.context.collection.objects.link(split)
for polygon in mesh.polygons:
    polygon.use_smooth = True
weld = kit.weld(split, 1e-4)
result["weld"] = {"vertices": len(mesh.vertices), "max_deviation_degrees": max(
    math.degrees(mesh.corner_normals[loop].vector.angle(polygon.normal)) for polygon in mesh.polygons for loop in polygon.loop_indices)}
mask = np.zeros((120, 240), bool); mask[20:100, 20:220] = True
inflated = kit.sdf_inflate("Inflated", mask, 200.0, 0.3, 0.1, exponent=2.0)
vertices = kit.world_vertices(inflated)
edit_mesh = bmesh.new(); edit_mesh.from_mesh(inflated.data)
result["sdf"] = {"size": (vertices.max(axis=0) - vertices.min(axis=0)).tolist(), "open_edges": sum(1 for edge in edit_mesh.edges if len(edge.link_faces) != 2)}
edit_mesh.free()
print("FIXTURE " + json.dumps(result))
`;

// A rotated part with a packed linear float colour bake and a normal map.
const EXPORT_FIXTURE = `
import os, sys
import bpy, bmesh, numpy as np
out = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
mesh = bpy.data.meshes.new("Housing"); edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0)
for vertex in edit_mesh.verts:
    vertex.co.x *= 2.0
uv = edit_mesh.loops.layers.uv.new()
for face in edit_mesh.faces:
    for i, loop in enumerate(face.loops):
        loop[uv].uv = ((0, 0), (1, 0), (1, 1), (0, 1))[i]
edit_mesh.to_mesh(mesh); edit_mesh.free()
obj = bpy.data.objects.new("Housing", mesh); obj.rotation_euler = (0, 0, 0.5); obj.location = (0, 0, 1)
bpy.context.collection.objects.link(obj)
def float_image(name, value, colorspace=None):
    image = bpy.data.images.new(name, 8, 8, float_buffer=True)
    if colorspace:
        image.colorspace_settings.name = colorspace
    image.pixels.foreach_set(np.tile(value, 64).astype(np.float32)); image.pack()
    return image
material = bpy.data.materials.new("Shell"); tree = material.node_tree
shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
colour = tree.nodes.new("ShaderNodeTexImage"); colour.image = float_image("BakedColour", [0.2, 0.2, 0.2, 1.0])
tree.links.new(colour.outputs["Color"], shader.inputs["Base Color"])
normal = tree.nodes.new("ShaderNodeTexImage"); normal.image = float_image("BakedNormal", [0.5, 0.5, 1.0, 1.0], "Non-Color")
normal_map = tree.nodes.new("ShaderNodeNormalMap")
tree.links.new(normal.outputs["Color"], normal_map.inputs["Color"]); tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
mesh.materials.append(material)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "asset.blend"))
`;

// Reads the first pixel of every image embedded in a GLB, as 8-bit values.
const GLB_PIXELS = `
import json, struct, sys
import bpy, numpy as np
glb = sys.argv[sys.argv.index("--") + 2]
data = open(glb, "rb").read()
length = struct.unpack("<I", data[12:16])[0]; document = json.loads(data[20:20 + length]); binary = 20 + length + 8
values = {}
for index, image in enumerate(document["images"]):
    view = document["bufferViews"][image["bufferView"]]
    start = binary + view.get("byteOffset", 0)
    path = f"{glb}.{index}.png"; open(path, "wb").write(data[start:start + view["byteLength"]])
    loaded = bpy.data.images.load(path); loaded.colorspace_settings.name = "Non-Color"
    pixels = np.empty(len(loaded.pixels), np.float32); loaded.pixels.foreach_get(pixels)
    values[image["name"]] = [round(float(value) * 255) for value in pixels[:3]]
print("FIXTURE " + json.dumps(values))
`;

// A fin tapering to a 1 mm knife edge, bevelled, with n-gons and custom normals: the shape whose wireframe
// spiked metres out of the model when the review wire pass used the Wireframe modifier's even offset.
const WIRE_TRIGGER_FIXTURE = `
import os, sys
import bpy, bmesh
import construction_kit as kit
out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
edit_mesh = bmesh.new()
bmesh.ops.create_cube(edit_mesh, size=1.0)
for vertex in edit_mesh.verts:
    vertex.co.y *= 0.3
    vertex.co.z *= 0.02 if vertex.co.x < 0 else 0.001
mesh = bpy.data.meshes.new("Fin"); edit_mesh.to_mesh(mesh); edit_mesh.free()
fin = bpy.data.objects.new("Fin", mesh); bpy.context.collection.objects.link(fin)
kit.bevel_edges(fin, [edge.index for edge in mesh.edges], 0.004, 2)
kit.apply_modifiers(fin)
edit_mesh = bmesh.new(); edit_mesh.from_mesh(fin.data)
bmesh.ops.bisect_edges(edit_mesh, edges=[edge for edge in edit_mesh.edges if edge.calc_length() > 0.5], cuts=2)
edit_mesh.to_mesh(fin.data); edit_mesh.free()
kit.weld(fin, 1e-6)
assert sum(1 for polygon in fin.data.polygons if polygon.loop_total > 4) > 0 and fin.data.has_custom_normals
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "fin.blend"))
`;

// Counts, per view, the solid wire pixels further than a small margin from any clay coverage.
const WIRE_STRAY_CHECK = `
import glob, json, os, sys
import image_measure, tool_common
tiles = sys.argv[sys.argv.index("--") + 2]
CLAY_COVERAGE, WIRE_COVERAGE, MARGIN_PIXELS = 0.02, 0.5, 3
stray = {}
for wire_path in sorted(glob.glob(os.path.join(tiles, "wire_*.png"))):
    view = os.path.basename(wire_path)[len("wire_"):-len(".png")]
    clay = tool_common.load_image(os.path.join(tiles, f"clay_{view}.png"))[:, :, 3] > CLAY_COVERAGE
    wire = tool_common.load_image(wire_path)[:, :, 3] > WIRE_COVERAGE
    stray[view] = int((wire & ~image_measure.dilate(clay, MARGIN_PIXELS)).sum())
print("FIXTURE " + json.dumps(stray))
`;

// A trunk with two branches that pierce its side wall (no branch vertex near the trunk surface) and touch
// each other outside it, on a base plate: the branch-branch touch used to hide the trunk intersection.
const BRANCHES_FIXTURE = `
import os, sys
import bmesh, bpy
import construction_kit as kit
out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
def box(name, low, high):
    edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0)
    for vertex in edit_mesh.verts:
        vertex.co = [low[axis] + (vertex.co[axis] + 0.5) * (high[axis] - low[axis]) for axis in range(3)]
    mesh = bpy.data.meshes.new(name); edit_mesh.to_mesh(mesh); edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh); bpy.context.scene.collection.objects.link(obj)
box("Base", (-1.5, -1.5, -0.2), (1.5, 1.5, 0.0))
box("Trunk", (-1.0, -1.0, 0.0), (1.0, 1.0, 2.0))
box("BranchLow", (0.8, -0.05, 1.40), (2.0, 0.05, 1.50))
box("BranchHigh", (0.8, -0.05, 1.50), (2.0, 0.05, 1.60))
material = bpy.data.materials.new("Bark")
for obj in bpy.data.objects:
    obj.data.materials.append(material); kit.smart_unwrap(obj)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "branches.blend"))
`;

// A box with two UV maps: "Tiled" (active, every face on the whole square) and "Lightmap" (one clean cell per face).
const UV_MAPS_FIXTURE = `
import os, sys
import bmesh, bpy
out = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
CORNERS, COLUMNS, ROWS, MARGIN = ((0, 0), (1, 0), (1, 1), (0, 1)), 3, 2, 0.05
edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0)
tiled = edit_mesh.loops.layers.uv.new("Tiled"); lightmap = edit_mesh.loops.layers.uv.new("Lightmap")
for index, face in enumerate(edit_mesh.faces):
    column, row = index % COLUMNS, index // COLUMNS
    for corner, loop in zip(CORNERS, face.loops):
        loop[tiled].uv = corner
        loop[lightmap].uv = ((column + MARGIN + corner[0] * (1 - 2 * MARGIN)) / COLUMNS, (row + MARGIN + corner[1] * (1 - 2 * MARGIN)) / ROWS)
mesh = bpy.data.meshes.new("Box"); edit_mesh.to_mesh(mesh); edit_mesh.free()
mesh.uv_layers.active = mesh.uv_layers["Tiled"]; mesh.materials.append(bpy.data.materials.new("Paint"))
bpy.context.collection.objects.link(bpy.data.objects.new("Box", mesh))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "uv_maps.blend"))
`;

// A 0.40 x 0.30 m block whose holding loops round every edge to 0.05 m, and a front image drawn from the same numbers.
const CORNER_FIXTURE = `
import json, os, sys
import bmesh, bpy, numpy as np
import construction_kit as kit, image_measure, tool_common
out = sys.argv[sys.argv.index("--") + 1]
RADIUS, WIDTH, HEIGHT, DEPTH = 0.05, 0.40, 0.30, 0.40
PIXELS_PER_METRE, ORIGIN = 1000, (300, 350)
kit.clear_default_scene()
edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0)
for vertex in edit_mesh.verts:
    vertex.co.x *= WIDTH; vertex.co.y *= DEPTH; vertex.co.z = (vertex.co.z + 0.5) * HEIGHT
mesh = bpy.data.meshes.new("Block"); edit_mesh.to_mesh(mesh); edit_mesh.free()
block = bpy.data.objects.new("Block", mesh); bpy.context.scene.collection.objects.link(block)
kit.subdivision_cage(block, levels=2, holding_corner_radius=RADIUS, holding_edges=list(range(len(mesh.edges))))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "block.blend"))
section = np.array(kit.rounded_section(WIDTH, HEIGHT, RADIUS, RADIUS, segments=48))
mask = image_measure.fill_polygon(500, 600, np.column_stack((ORIGIN[0] + section[:, 0] * PIXELS_PER_METRE, ORIGIN[1] - section[:, 1] * PIXELS_PER_METRE)))
rgba = np.ones(mask.shape + (4,), np.float32); rgba[mask, :3] = 0.2
tool_common.save_image(os.path.join(out, "front.png"), rgba)
view = {"view": "front", "image": "front.png", "pixels_per_metre": PIXELS_PER_METRE, "origin_pixel": list(ORIGIN),
        "stations": {"axis": "z", "count": 4}, "corners": [{"name": "shoulder", "quadrant": "top_right"}, {"name": "heel", "quadrant": "bottom_left"}]}
json.dump({"views": [dict(view, name="model"), dict(view, name="captured", frame="front.png")]}, open(os.path.join(out, "spec.json"), "w"))
`;

// A ground with a Geometry Nodes scatter of rocks (kept as instances) and a curve with no splines.
const SCATTER_FIXTURE = `
import os, sys
import bpy
import construction_kit as kit, geometry_nodes_builders as gn
out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4, size=4.0)
ground = bpy.context.active_object; ground.name = "Ground"
variants = bpy.data.collections.new("Variants"); bpy.context.scene.collection.children.link(variants)
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.2)
rock = bpy.context.active_object; rock.name = rock.data.name = "Rock"
for collection in list(rock.users_collection):
    collection.objects.unlink(rock)
variants.objects.link(rock)
bpy.context.view_layer.layer_collection.children["Variants"].exclude = True
modifier = gn.add_modifier(ground, gn.scatter_group())
for name, value in (("Instances", variants), ("Density", 1.0), ("Seed", 3), ("Keep Surface", True), ("Realize", False)):
    gn.set_input(modifier, name, value)
empty_path = bpy.data.objects.new("EmptyPath", bpy.data.curves.new("EmptyPath", "CURVE"))
bpy.context.scene.collection.objects.link(empty_path)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "scatter.blend"))
`;

// A cube keyframed across 20 frames.
const ANIMATED_FIXTURE = `
import os, sys
import bmesh, bpy
out = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
mesh = bpy.data.meshes.new("Slider"); edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0); edit_mesh.to_mesh(mesh); edit_mesh.free()
slider = bpy.data.objects.new("Slider", mesh); bpy.context.collection.objects.link(slider)
slider.keyframe_insert("location", frame=1); slider.location.x = 2.0; slider.keyframe_insert("location", frame=20)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "animated.blend"))
`;

// A three-bone chain exported with and without leaf bones, then loaded back through tool_common.load_model.
const LEAF_BONES_FIXTURE = `
import json, os, sys
import bpy
import construction_kit as kit, tool_common
folder = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
armature = bpy.data.objects.new("Arm", bpy.data.armatures.new("Arm")); bpy.context.scene.collection.objects.link(armature)
bpy.context.view_layer.update(); bpy.context.view_layer.objects.active = armature
bpy.ops.object.mode_set(mode="EDIT")
parent = None
for index, name in enumerate(("Root", "Mid", "Tip")):
    bone = armature.data.edit_bones.new(name)
    bone.head, bone.tail, bone.parent, bone.use_connect = (0, 0, index * 0.5), (0, 0, index * 0.5 + 0.5), parent, parent is not None
    parent = bone
bpy.ops.object.mode_set(mode="OBJECT")
armature.select_set(True)
bones = {}
for name, leaf_bones in (("plain.fbx", False), ("leaves.fbx", True)):
    assert "FINISHED" in bpy.ops.export_scene.fbx(filepath=os.path.join(folder, name), use_selection=True, add_leaf_bones=leaf_bones)
for name in ("plain.fbx", "leaves.fbx"):
    tool_common.load_model(os.path.join(folder, name))
    bones[name] = sorted(bone.name for bone in next(obj for obj in bpy.data.objects if obj.type == "ARMATURE").data.bones)
print("FIXTURE " + json.dumps(bones))
`;

// Holding loops on a wide part and on a part with an 8 mm slab (Clamp Overlap shrinks every loop), the
// instance realisation in apply_modifiers, and the helpers the domain modules share with the kit.
const KIT_SHARED_FIXTURE = `
import json, warnings
import bmesh, bpy
import construction_kit as kit, geometry_nodes_builders as gn
import hard_surface_panels as panels, procedural_game_ready as game_ready, vehicle_parts as vehicle
RADIUS = 0.004
result = {"shared": {"boolean_cut": panels.boolean_cut is kit.boolean_cut, "evaluated_volume": panels.evaluated_volume is kit.evaluated_volume,
                     "edges_between": panels.edges_between is kit.edges_between, "lod_chain": game_ready.lod_chain is kit.lod_chain,
                     "radial_array": vehicle.radial_array is kit.radial_array}}
kit.clear_default_scene()
def part(name, boxes):
    edit_mesh = bmesh.new()
    for size, offset in boxes:
        created = bmesh.ops.create_cube(edit_mesh, size=1.0)["verts"]
        for vertex in created:
            vertex.co = [vertex.co[axis] * size[axis] + offset[axis] for axis in range(3)]
    mesh = bpy.data.meshes.new(name); edit_mesh.to_mesh(mesh); edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh); bpy.context.scene.collection.objects.link(obj)
    return obj
parts = {"Wide": (part("Wide", [((0.2, 0.2, 0.2), (0, 0, 0))]), 0.0),
         "Slab": (part("Slab", [((0.2, 0.2, 0.2), (1, 0, 0)), ((0.2, 0.2, 0.008), (1, 0.3, 0))]), 1.0)}
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    for name, (obj, offset) in parts.items():
        check = kit.subdivision_cage(obj, levels=2, holding_corner_radius=RADIUS, holding_edges=list(range(len(obj.data.edges))))["holding_check"]
        check["measured_radius"] = panels.corner_radius_in_section(obj, "Y", 0.0, (offset + 0.1, 0.1), window=0.05)
        result[name] = check
    result["warnings"] = [str(warning.message) for warning in caught]
bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4, size=4.0)
ground = bpy.context.active_object
pebbles = bpy.data.collections.new("Pebbles"); bpy.context.scene.collection.children.link(pebbles)
bpy.ops.mesh.primitive_cube_add(size=0.2); pebble = bpy.context.active_object
for collection in list(pebble.users_collection):
    collection.objects.unlink(pebble)
pebbles.objects.link(pebble); bpy.context.view_layer.layer_collection.children["Pebbles"].exclude = True
modifier = gn.add_modifier(ground, gn.scatter_group())
for name, value in (("Instances", pebbles), ("Density", 1.0), ("Keep Surface", True), ("Realize", False)):
    gn.set_input(modifier, name, value)
bpy.context.view_layer.update()
instances, grid_vertices = gn.instance_count(ground), len(ground.data.vertices)
kit.apply_modifiers(ground)
result["apply"] = {"instances": instances, "grid_vertices": grid_vertices, "vertices": len(ground.data.vertices),
                   "instances_after": gn.instance_count(ground), "modifiers": len(ground.modifiers)}
print("FIXTURE " + json.dumps(result))
`;

// Loft caps (quad grid against the old fan), creases written before subdivision_cage, and a design-line cage.
const KIT_CAGE_FIXTURE = `
import json
import bmesh, bpy
import numpy as np
import construction_kit as kit
kit.clear_default_scene()
result = {}
def triangles(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh(); count = sum(len(polygon.vertices) - 2 for polygon in mesh.polygons); evaluated.to_mesh_clear()
    return count
def x_size(obj):
    points = kit.world_vertices(obj); return float(points[:, 0].max() - points[:, 0].min())
# A pod cage lofted from low rounded sections (10 points per ring), capped both ways and subdivided twice.
stations = [(y, kit.rounded_section(width, height, 0.03, 0.012, segments=1, keystone=0.8))
            for y, width, height in ((-0.30, 0.10, 0.07), (-0.15, 0.22, 0.12), (0.0, 0.24, 0.12), (0.20, 0.16, 0.07))]
for style in ("quad", "fan"):
    pod = kit.loft(f"Pod_{style}", stations, cap_style=style)
    edit_mesh = bmesh.new(); edit_mesh.from_mesh(pod.data)
    front = min(vertex.co.y for vertex in edit_mesh.verts)
    cap = {face for face in edit_mesh.faces if all(abs(vertex.co.y - front) < 1e-6 for vertex in face.verts)}
    rim_sharp = all(not edge.smooth for edge in edit_mesh.edges if len(cap.intersection(edge.link_faces)) == 1)
    entry = {"cap_corners": sorted({len(face.verts) for face in cap}), "max_valence": max(len(vertex.link_edges) for vertex in edit_mesh.verts),
             "rim_sharp": rim_sharp}
    edit_mesh.free()
    entry["audit"] = kit.cage_audit(pod)
    kit.subdivision_cage(pod, levels=2)
    entry["triangles_level_2"] = triangles(pod)
    result[style] = entry
result["tube_even"] = kit.cage_audit(kit.curve_tube("TubeEven", [(0, 0, 0), (0, 1, 0)], 0.1, resolution=8, path_subdivisions=1))
result["tube_odd"] = kit.cage_audit(kit.curve_tube("TubeOdd", [(0, 0, 0), (0, 1, 0)], 0.1, resolution=7, path_subdivisions=1))
try:
    kit.loft("Bad", stations, cap_style="ngon"); result["bad_style"] = "accepted"
except ValueError:
    result["bad_style"] = "rejected"
# Creases written on the cage before the call are honoured without crease_edges.
def cube(name, x):
    edit_mesh = bmesh.new(); bmesh.ops.create_cube(edit_mesh, size=1.0)
    bmesh.ops.translate(edit_mesh, verts=edit_mesh.verts[:], vec=(x, 0.0, 0.0))
    mesh = bpy.data.meshes.new(name); edit_mesh.to_mesh(mesh); edit_mesh.free()
    obj = bpy.data.objects.new(name, mesh); bpy.context.scene.collection.objects.link(obj); return obj
creased, plain = cube("Creased", 0.0), cube("Plain", 3.0)
kit.set_edge_values(creased, "crease_edge", {index: 1.0 for index in range(len(creased.data.edges))})
creased_report = kit.subdivision_cage(creased, levels=2)
plain_report = kit.subdivision_cage(plain, levels=2)
result["creases"] = {"creased_edges": creased_report["creased_edges"], "use_creases": creased.modifiers["Subdivision"].use_creases,
                     "creased_width": x_size(creased), "plain_edges": plain_report["creased_edges"],
                     "plain_use_creases": plain.modifiers["Subdivision"].use_creases, "plain_width": x_size(plain)}
# A design-line cage: four lines across a gently domed panel, five stations; the crest is traced with a kink.
ys = np.linspace(-0.2, 0.2, 5)
def line(x, lift=0.0):
    return [(x, y, 0.1 - x * x - y * y + (lift if index == 2 else 0.0)) for index, y in enumerate(ys)]
lines = {"rim": line(0.0, 0.01), "crest": line(0.1, 0.02), "fold": line(0.2), "shoulder": line(0.3)}
panel, groups = kit.design_line_cage("Panel", lines, row_names=["front", "r1", "r2", "r3", "rear"],
                                     creases={"rim": 1.0, "fold": 0.7, "front": 1.0}, holding={"shoulder": 1.0}, fair_passes=2)
mesh = panel.data
crease = mesh.attributes["crease_edge"].data; weight = mesh.attributes["bevel_weight_edge"].data
sharp = mesh.attributes.get("sharp_edge")
result["design"] = {"faces": len(mesh.polygons), "line_edges": {name: len(edges) for name, edges in groups["lines"].items()},
                    "row_edges": {name: len(edges) for name, edges in groups["rows"].items()},
                    "rim_creases": [round(crease[index].value, 3) for index in groups["lines"]["rim"]],
                    "fold_creases": [round(crease[index].value, 3) for index in groups["lines"]["fold"]],
                    "front_creases": [round(crease[index].value, 3) for index in groups["rows"]["front"]],
                    "shoulder_weights": [round(weight[index].value, 3) for index in groups["lines"]["shoulder"]],
                    "sharp_edges": 0 if sharp is None else sum(1 for item in sharp.data if item.value),
                    "rim_mid_z": round(mesh.vertices[2].co.z, 6), "crest_mid_z": round(mesh.vertices[7].co.z, 6),
                    "normals_up": all(polygon.normal.z > 0 for polygon in mesh.polygons), "audit": groups["audit"]}
report = kit.subdivision_cage(panel, levels=2, holding_corner_radius=0.01)
result["design"].update({"creased_edges": report["creased_edges"], "use_creases": panel.modifiers["Subdivision"].use_creases,
                         "modifiers": report["modifiers"]})
errors = []
for bad in ({"lines": {"a": line(0.0)}}, {"lines": {"a": line(0.0), "b": line(0.1)[:3]}},
            {"lines": {"a": line(0.0), "b": line(0.1)}, "creases": {"missing": 1.0}},
            {"lines": {"a": line(0.0), "b": line(0.1)}, "row_names": ["a", "x", "y", "z", "w"]}):
    try:
        kit.design_line_cage("Bad", **bad); errors.append("accepted")
    except ValueError:
        errors.append("rejected")
result["design_errors"] = errors
print("FIXTURE " + json.dumps(result))
`;

test('launcher: --list names every tool; an unknown tool is a JSON error with exit 2', () => {
  const listed = launch(['--list']);
  assert.equal(listed.code, 0);
  const names = listed.result.tools.map((tool) => tool.name);
  for (const name of ['measure-stations', 'world-gate', 'view-consistency', 'review-render', 'qa-check', 'assembly-check', 'export', 'validate-gltf', 'run']) {
    assert.ok(names.includes(name), `missing tool ${name}`);
  }
  const unknown = launch(['no-such-tool']);
  assert.equal(unknown.code, 2);
  assert.equal(unknown.result.ok, false);
  assert.match(unknown.result.error, /unknown tool/);
});

test('validate-gltf: bad options exit 2; a minimal glTF is valid, or skipped when the validator is not installed', (t) => {
  const folder = scratch(t);
  const bad = spawnSync(process.execPath, [VALIDATOR], { encoding: 'utf8' });
  assert.equal(bad.status, 2);
  assert.equal(JSON.parse(bad.stdout).ok, false);
  const file = path.join(folder, 'empty.gltf');
  fs.writeFileSync(file, JSON.stringify({ asset: { version: '2.0' } }));
  const run = spawnSync(process.execPath, [VALIDATOR, file], { encoding: 'utf8' });
  assert.equal(run.status, 0, run.stdout + run.stderr);
  const result = JSON.parse(run.stdout);
  assert.equal(result.ok, true);
  if (!result.skipped) assert.equal(result.errors, 0);
  else assert.match(result.reason, /npm install/);
});

test('tools report bad options as JSON with exit 2', NEEDS_BLENDER, () => {
  const run = launch(['world-gate', '--no-such-option']);
  assert.equal(run.code, 2);
  assert.equal(run.result.ok, false);
  assert.match(run.result.error, /bad options/);
});

test('stations: loft stations within 1 %, corner radii by circle fit within 15 %, world gate, view consistency', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'stations_fixture', STATIONS_FIXTURE);
  const spec = path.join(folder, 'spec.json');
  const model = path.join(folder, 'model.blend');

  const stations = launch(['measure-stations', '--spec', spec, '--model', model]);
  assert.equal(stations.code, 0, stations.stdout);
  assert.equal(stations.result.pass, true);
  const top = stations.result.views.find((view) => view.name === 'top');
  for (const station of top.stations) {
    assert.equal(station.grade, 'MATCH');
    assert.ok(Math.abs(station.delta_percent) <= 1, `top station ${station.position_m}: ${station.delta_percent} %`);
  }
  const front = stations.result.views.find((view) => view.name === 'front');
  const expectedRadius = { shoulder: 0.08, lower: 0.03 };
  for (const corner of front.corners) {
    const truth = expectedRadius[corner.name];
    for (const measured of [corner.reference_radius_m, corner.model_radius_m]) {
      assert.ok(Math.abs(measured - truth) / truth <= 0.15, `${corner.name}: ${measured} vs ${truth}`);
    }
  }
  assert.ok(fs.existsSync(path.join(folder, 'stations_evidence', 'stations.json')));

  const gate = launch(['world-gate', '--spec', spec, '--model', model]);
  assert.equal(gate.code, 0, gate.stdout);
  for (const view of gate.result.views) assert.ok(view.iou > 0.98, `${view.name} IoU ${view.iou}`);

  const consistency = launch(['view-consistency', '--spec', spec]);
  assert.equal(consistency.code, 0, consistency.stdout);
  const shared = consistency.result.pairs.find((pair) => pair.axis === 'x');
  assert.equal(shared.grade, 'MATCH');
  assert.ok(consistency.result.known_dimensions.every((record) => record.grade === 'MATCH'));
});

test('world gate fails a model that does not fit the reference', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'stations_fixture', STATIONS_FIXTURE);
  const wrong = path.join(folder, 'wrong.py');
  fs.writeFileSync(wrong, `
import os, sys, bpy
import construction_kit as kit
out = sys.argv[sys.argv.index("--") + 1]
kit.clear_default_scene()
kit.loft("Body", [(y, kit.rounded_section(0.30, 0.20, 0.02, 0.02)) for y in (-0.5, 0.5)])
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "wrong.blend"))
`);
  assert.equal(launch(['run', wrong, folder]).code, 0);
  const gate = launch(['world-gate', '--spec', path.join(folder, 'spec.json'), '--model', path.join(folder, 'wrong.blend')]);
  assert.equal(gate.code, 1);
  assert.equal(gate.result.pass, false);
});

test('review render: contact sheet, and the gameplay render lands on the asked pixel height', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'stations_fixture', STATIONS_FIXTURE);
  const run = launch(['review-render', '--model', path.join(folder, 'model.blend'), '--out', path.join(folder, 'review'),
    '--tile', '128', '--pixel-height', '120']);
  assert.equal(run.code, 0, run.stdout);
  assert.ok(fs.existsSync(run.result.contact_sheet.sheet));
  assert.ok(Math.abs(run.result.gameplay.rendered_pixel_height - 120) <= 3, `rendered ${run.result.gameplay.rendered_pixel_height} px`);
  assert.ok(fs.existsSync(run.result.gameplay.enlarged));
});

test('review render: the wire row stays inside the model silhouette (knife edges, bevels, n-gons, custom normals)', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'wire_trigger', WIRE_TRIGGER_FIXTURE);
  const review = path.join(folder, 'review');
  const run = launch(['review-render', '--model', path.join(folder, 'fin.blend'), '--out', review, '--modes', 'clay,wire', '--tile', '256']);
  assert.equal(run.code, 0, run.stdout);
  const stray = buildFixture(folder, 'wire_stray_check', WIRE_STRAY_CHECK, path.join(review, 'tiles'));
  assert.equal(Object.keys(stray).length, 6, JSON.stringify(stray));
  for (const [view, pixels] of Object.entries(stray)) {
    assert.ok(pixels <= 2, `${view}: ${pixels} wire pixels outside the silhouette`);
  }
});

test('qa-check: a clean asset passes; planted floating part, flipped faces, inside-out part, overlapping UVs and an empty slot all fail', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'qa_fixture', QA_FIXTURE);
  const clean = launch(['qa-check', '--model', path.join(folder, 'clean.blend')]);
  assert.equal(clean.code, 0, clean.stdout);
  assert.deepEqual(clean.result.errors, []);

  const defects = launch(['qa-check', '--model', path.join(folder, 'defects.blend')]);
  assert.equal(defects.code, 1);
  const failed = new Set(defects.result.findings.filter((finding) => finding.severity === 'error').map((finding) => finding.check));
  for (const check of ['floating', 'inconsistent_normals', 'inside_out', 'uv_overlap', 'materials']) {
    assert.ok(failed.has(check), `${check} not reported: ${JSON.stringify(defects.result.errors)}`);
  }
  assert.equal(defects.result.floating[0].object, 'Floater');
  assert.equal(defects.result.objects.InsideOut.inside_out_islands, 1);
  assert.equal(defects.result.objects.Body.inconsistent_normals_edges, 4);
});

test('assembly-check: gap, embed depth, main body, mirrored parts, world sizes and unknown attachments', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'assembly_fixture', ASSEMBLY_FIXTURE);
  const model = path.join(folder, 'assembly.blend');
  const run = launch(['assembly-check', '--model', model, '--spec', path.join(folder, 'assembly.json')]);
  assert.equal(run.code, 1);
  const report = run.result;
  assert.equal(report.main_body, 'Body', 'the lowest part must not become the main body');
  assert.equal(report.floating.length, 1);
  assert.deepEqual(report.floating[0].parts, ['Fin']);
  assert.ok(Math.abs(report.floating[0].gap_m - 0.1) < 1e-3);
  const pin = report.contacts.find((contact) => contact.objects.includes('Pin'));
  assert.ok(Math.abs(pin.depth_m - 0.05) < 2e-3, `pin depth ${pin.depth_m}`);
  assert.equal(pin.expected, true);
  assert.ok(!report.errors.some((error) => /inverted/.test(error)), 'a mirrored part is not inverted');
  assert.ok(!report.errors.some((error) => /Fin size/.test(error)), 'rotated part size comes from world vertices');
  assert.ok(report.errors.some((error) => /'Door', which is not part of the asset/.test(error)));

  const badRoot = launch(['assembly-check', '--model', model, '--root', 'NoSuchPart']);
  assert.equal(badRoot.code, 2);
});

test('construction kit: loft widths within 1 %, cage shrink converges, holding radius within 15 %, weld, sdf_inflate', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const result = buildFixture(folder, 'kit_fixture', KIT_FIXTURE);
  for (const station of result.loft) {
    assert.ok(Math.abs(station.measured - station.target) / station.target <= 0.01, JSON.stringify(station));
  }
  const cage = result.cage;
  assert.ok(cage.initial_max_error_percent > 3, `cage starts at ${cage.initial_max_error_percent} %`);
  assert.equal(cage.converged, true);
  assert.ok(cage.final_max_error_percent < 0.5);
  assert.ok(cage.iterations >= 1 && cage.iterations <= 4);
  const holding = result.holding;
  assert.ok(Math.abs(holding.radius - holding.target) / holding.target <= 0.15, `holding radius ${holding.radius}`);
  assert.ok(Math.abs(holding.width - 1.0) < 1e-3, 'holding loops keep the outer size');
  assert.equal(result.weld.vertices, 8);
  assert.ok(result.weld.max_deviation_degrees < 0.5, 'weld keeps hard shading');
  assert.equal(result.sdf.open_edges, 0);
  result.sdf.size.forEach((size, axis) => assert.ok(Math.abs(size - [0.3, 1.0, 0.4][axis]) < 0.01, `sdf size ${result.sdf.size}`));
});

test('export: GLB with float bakes converted to sRGB bytes, tangents, round trip and validation', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'export_fixture', EXPORT_FIXTURE);
  const glb = path.join(folder, 'out', 'asset.glb');
  const run = launch(['export', '--model', path.join(folder, 'asset.blend'), '--out', glb]);
  assert.equal(run.code, 0, run.stdout);
  const report = run.result;
  assert.deepEqual(report.converted_images.map((image) => image.image).sort(), ['BakedColour', 'BakedNormal']);
  assert.ok(report.summary.attributes.includes('TANGENT'));
  assert.equal(report.roundtrip.ok, true);
  assert.ok(report.validation.skipped || report.validation.errors === 0, JSON.stringify(report.validation));
  assert.ok(fs.existsSync(path.join(folder, 'out', 'asset.export.json')));
  const pixels = buildFixture(folder, 'glb_pixels', GLB_PIXELS, glb);
  assert.deepEqual(pixels.BakedColour, [124, 124, 124], 'linear 0.2 must reach the glTF as sRGB 124, not 51');
  assert.deepEqual(pixels.BakedNormal, [128, 128, 255], 'data images keep their values');
});

test('export: FBX with the Unity preset keeps the world size', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'export_fixture', EXPORT_FIXTURE);
  const run = launch(['export', '--model', path.join(folder, 'asset.blend'), '--out', path.join(folder, 'asset.fbx')]);
  assert.equal(run.code, 0, run.stdout);
  assert.equal(run.result.settings.axis_forward, '-Z');
  assert.equal(run.result.settings.add_leaf_bones, false);
  assert.equal(run.result.settings.bake_anim, false);
  assert.equal(run.result.roundtrip.ok, true);
});

test('qa-check: parts that pierce a wall are attached even when they touch another part first', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'branches_fixture', BRANCHES_FIXTURE);
  const run = launch(['qa-check', '--model', path.join(folder, 'branches.blend')]);
  assert.equal(run.code, 0, run.stdout);
  assert.deepEqual(run.result.floating, [], 'both branches sit inside the trunk wall');
});

test('qa-check: --uv-map gates the named or numbered map; --allow-uv-overlap turns a tiling overlap into a warning', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'uv_maps_fixture', UV_MAPS_FIXTURE);
  const model = path.join(folder, 'uv_maps.blend');
  const overlapErrors = (run) => run.result.findings.filter((finding) => finding.check === 'uv_overlap' && finding.severity === 'error');

  const active = launch(['qa-check', '--model', model]);
  assert.equal(active.code, 1, 'the active tiling map overlaps');
  assert.equal(overlapErrors(active).length, 1);
  assert.equal(active.result.objects.Box.uv_map, 'Tiled');
  for (const uvMap of ['Lightmap', '1']) {
    const lightmap = launch(['qa-check', '--model', model, '--uv-map', uvMap]);
    assert.equal(lightmap.code, 0, lightmap.stdout);
    assert.equal(lightmap.result.objects.Box.uv_map, 'Lightmap');
  }
  const missing = launch(['qa-check', '--model', model, '--uv-map', 'UVLightmap']);
  assert.equal(missing.code, 1);
  assert.ok(missing.result.findings.some((finding) => finding.check === 'uv' && /no UV map 'UVLightmap'/.test(finding.message)));
  const allowed = launch(['qa-check', '--model', model, '--allow-uv-overlap', 'Box']);
  assert.equal(allowed.code, 0, allowed.stdout);
  assert.deepEqual(overlapErrors(allowed), []);
  assert.ok(allowed.result.findings.some((finding) => finding.check === 'uv_overlap'), 'the overlap is still reported');
});

test('stations: a subdivided model corner is measured by equal depth, a captured frame by circle fit', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'corner_fixture', CORNER_FIXTURE);
  const run = launch(['measure-stations', '--spec', path.join(folder, 'spec.json'), '--model', path.join(folder, 'block.blend')]);
  assert.equal(run.code, 0, run.stdout);
  const RADIUS = 0.05;
  const views = Object.fromEntries(run.result.views.map((view) => [view.name, view]));
  for (const corner of views.model.corners) {
    assert.equal(corner.model_radius_method, 'equal_depth');
    assert.ok(Math.abs(corner.model_radius_m - RADIUS) / RADIUS <= 0.02, `${corner.name}: equal depth ${corner.model_radius_m}`);
    assert.ok(corner.model_circle_fit_radius_m < corner.model_radius_m, 'the circle fit under-reads a subdivided corner');
    assert.equal(corner.grade, 'MATCH');
  }
  for (const corner of views.captured.corners) {
    assert.equal(corner.model_radius_method, 'circle_fit');
    assert.ok(Math.abs(corner.model_radius_m - RADIUS) / RADIUS <= 0.02, `${corner.name}: frame ${corner.model_radius_m}`);
  }
});

test('export: Geometry Nodes instances fail the gate unless realised or GPU-instanced; mesh-less curves are skipped', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'scatter_fixture', SCATTER_FIXTURE);
  const model = path.join(folder, 'scatter.blend');
  const ROCK_TRIANGLES = 80;
  const exportWith = (name, ...options) => launch(['export', '--model', model, '--out', path.join(folder, name), ...options]);

  const dropped = exportWith('dropped.glb');
  assert.equal(dropped.code, 1, 'instances an exporter drops must fail the export');
  const [ground] = dropped.result.instances;
  assert.equal(ground.object, 'Ground');
  assert.equal(ground.shipped, 'dropped');
  assert.ok(ground.instances > 0);
  assert.ok(dropped.result.errors.some((error) => /Geometry Nodes instances would be dropped/.test(error)));
  assert.deepEqual(dropped.result.skipped_objects.map((skipped) => skipped.object), ['EmptyPath']);

  const realized = exportWith('realized.glb', '--realize');
  assert.equal(realized.code, 0, realized.stdout);
  assert.equal(realized.result.summary.triangles, dropped.result.summary.triangles + ground.instances * ROCK_TRIANGLES);
  assert.equal(realized.result.roundtrip.ok, true);

  const instanced = exportWith('instanced.glb', '--gpu-instances');
  assert.equal(instanced.code, 0, instanced.stdout);
  assert.ok(instanced.result.summary.extensions_used.includes('EXT_mesh_gpu_instancing'));
  assert.equal(instanced.result.summary.triangles, dropped.result.summary.triangles + ROCK_TRIANGLES, 'one rock mesh, instanced');
  assert.ok(instanced.result.summary.bytes < realized.result.summary.bytes);

  assert.equal(exportWith('both.glb', '--realize', '--gpu-instances').code, 2);
});

test('export: tangents on by default; Draco, meshopt and WebP shrink the file and still round-trip', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'scatter_fixture', SCATTER_FIXTURE);
  buildFixture(folder, 'export_fixture', EXPORT_FIXTURE);
  const exportWith = (model, name, ...options) => launch(['export', '--model', path.join(folder, model), '--out', path.join(folder, name), ...options]);

  const plain = exportWith('scatter.blend', 'plain.glb', '--realize');
  assert.ok(plain.result.summary.attributes.includes('TANGENT'), 'tangents are on without a normal map');
  const untangented = exportWith('scatter.blend', 'untangented.glb', '--realize', '--tangents', 'off');
  assert.ok(!untangented.result.summary.attributes.includes('TANGENT'));
  assert.ok(untangented.result.summary.bytes < plain.result.summary.bytes);
  const compressed = { draco: 'KHR_draco_mesh_compression', meshopt: 'EXT_meshopt_compression' };
  for (const [option, extension] of Object.entries(compressed)) {
    const run = exportWith('scatter.blend', `${option}.glb`, '--realize', `--${option}`);
    assert.equal(run.code, 0, run.stdout);
    assert.ok(run.result.summary.extensions_used.includes(extension), `${option}: ${run.result.summary.extensions_used}`);
    assert.ok(run.result.summary.bytes < plain.result.summary.bytes / 2, `${option}: ${run.result.summary.bytes} B`);
    assert.equal(run.result.roundtrip.ok, true, JSON.stringify(run.result.roundtrip));
  }
  const webp = exportWith('asset.blend', 'webp.glb', '--webp');
  assert.equal(webp.code, 0, webp.stdout);
  assert.deepEqual(webp.result.summary.images, ['image/webp', 'image/webp']);
  assert.ok(webp.result.summary.extensions_used.includes('EXT_texture_webp'));

  assert.equal(exportWith('asset.blend', 'asset.fbx', '--draco').code, 2, 'glTF-only options are refused for FBX');
  assert.equal(exportWith('asset.blend', 'both.glb', '--draco', '--meshopt').code, 2);
});

test('export: FBX bakes the space transform only for static Blender meshes', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  buildFixture(folder, 'export_fixture', EXPORT_FIXTURE);
  buildFixture(folder, 'animated_fixture', ANIMATED_FIXTURE);
  const exportFbx = (model, name, ...options) => launch(['export', '--model', path.join(folder, model), '--out', path.join(folder, name), ...options]);
  const cases = [
    { model: 'asset.blend', options: [], bake: true, animation: false },
    { model: 'asset.blend', options: ['--source', 'unity'], bake: false, animation: false },
    { model: 'animated.blend', options: [], bake: false, animation: true },
  ];
  for (const [index, expected] of cases.entries()) {
    const run = exportFbx(expected.model, `case${index}.fbx`, ...expected.options);
    assert.equal(run.code, 0, run.stdout);
    assert.equal(run.result.settings.bake_space_transform, expected.bake, `${expected.model} ${expected.options}`);
    assert.equal(run.result.settings.bake_anim, expected.animation);
    assert.equal(run.result.animated, expected.animation);
    assert.ok(run.result.bake_space_transform_reason);
    assert.equal(run.result.roundtrip.ok, true);
  }
});

test('model loading: FBX leaf bones are dropped only when the file has them', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const bones = buildFixture(folder, 'leaf_bones_fixture', LEAF_BONES_FIXTURE);
  assert.deepEqual(bones['plain.fbx'], ['Mid', 'Root', 'Tip'], 'a chain without leaf bones keeps its last bone');
  assert.deepEqual(bones['leaves.fbx'], ['Mid', 'Root', 'Tip']);
});

test('construction kit: holding loops report Clamp Overlap, apply_modifiers realises instances, shared helpers are one', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const result = buildFixture(folder, 'kit_shared_fixture', KIT_SHARED_FIXTURE);
  for (const [name, shared] of Object.entries(result.shared)) assert.equal(shared, true, `${name} is the kit's own`);
  const RADIUS = 0.004;
  assert.equal(result.Wide.clamped, false);
  assert.ok(Math.abs(result.Wide.measured_radius - RADIUS) / RADIUS <= 0.05, `wide ${result.Wide.measured_radius}`);
  assert.equal(result.Slab.clamped, true, 'the 8 mm slab clamps every loop of the object');
  assert.ok(result.Slab.effective_corner_radius < RADIUS * 0.75);
  assert.ok(Math.abs(result.Slab.measured_radius - result.Slab.effective_corner_radius) / result.Slab.effective_corner_radius <= 0.05,
    `slab measured ${result.Slab.measured_radius} vs reported ${result.Slab.effective_corner_radius}`);
  assert.equal(result.warnings.length, 1, JSON.stringify(result.warnings));
  assert.match(result.warnings[0], /Slab/);
  assert.ok(result.apply.instances > 0);
  assert.equal(result.apply.instances_after, 0);
  assert.equal(result.apply.modifiers, 0);
  assert.equal(result.apply.vertices, result.apply.grid_vertices + result.apply.instances * 8, 'every instance is in the mesh');
});

test('construction kit: quad caps leave no pole, cage creases are honoured, design-line cages carry their sharpness', NEEDS_BLENDER, (t) => {
  const folder = scratch(t);
  const result = buildFixture(folder, 'kit_cage_fixture', KIT_CAGE_FIXTURE);
  const { quad, fan } = result;
  assert.deepEqual(quad.cap_corners, [4], 'the quad cap is all quads');
  assert.ok(quad.max_valence <= 4, `quad cap valence ${quad.max_valence}`);
  assert.equal(quad.audit.non_quads, 0);
  assert.ok(quad.audit.poles.every((pole) => pole.valence === 3), JSON.stringify(quad.audit.poles));
  assert.equal(quad.rim_sharp, true, 'cap rims stay sharp');
  assert.deepEqual(fan.cap_corners, [3]);
  assert.equal(fan.max_valence, 10, 'the fan pole has one edge per ring point');
  assert.ok(quad.triangles_level_2 < fan.triangles_level_2, `level 2: quad ${quad.triangles_level_2}, fan ${fan.triangles_level_2}`);
  assert.equal(result.tube_even.non_quads, 0);
  assert.ok(result.tube_odd.non_quads > 0, 'an odd ring falls back to the fan');
  assert.equal(result.bad_style, 'rejected');

  const { creases } = result;
  assert.equal(creases.creased_edges, 12);
  assert.equal(creases.use_creases, true, 'creases set before the call switch use_creases on');
  assert.ok(Math.abs(creases.creased_width - 1.0) < 1e-3, `creased cube ${creases.creased_width}`);
  assert.equal(creases.plain_edges, 0);
  assert.equal(creases.plain_use_creases, false);
  assert.ok(creases.plain_width < 0.95, `plain cube ${creases.plain_width}`);

  const { design } = result;
  assert.equal(design.faces, 12);
  assert.deepEqual(design.line_edges, { rim: 4, crest: 4, fold: 4, shoulder: 4 });
  assert.deepEqual(design.row_edges, { front: 3, r1: 3, r2: 3, r3: 3, rear: 3 });
  assert.deepEqual(design.rim_creases, [1, 1, 1, 1]);
  assert.deepEqual(design.fold_creases, [0.7, 0.7, 0.7, 0.7]);
  assert.deepEqual(design.front_creases, [1, 1, 1]);
  assert.deepEqual(design.shoulder_weights, [1, 1, 1, 1]);
  assert.equal(design.sharp_edges, 7, 'crisp chains (rim line, front station) are marked sharp');
  assert.ok(Math.abs(design.rim_mid_z - 0.11) < 1e-6, 'a crisp line keeps its traced points');
  assert.ok(design.crest_mid_z < 0.1 && design.crest_mid_z > 0.08, `the 20 mm crest kink is faired towards its neighbours (0.08 m): ${design.crest_mid_z}`);
  assert.equal(design.normals_up, true, 'faces wind by line order x station order');
  assert.equal(design.audit.non_quads, 0);
  assert.deepEqual(design.audit.poles, []);
  assert.equal(design.creased_edges, 11);
  assert.equal(design.use_creases, true);
  assert.deepEqual(design.modifiers, ['HoldingLoops', 'Subdivision']);
  assert.deepEqual(result.design_errors, ['rejected', 'rejected', 'rejected', 'rejected']);
});

test('no __pycache__ is written into the skill', NEEDS_BLENDER, () => {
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
