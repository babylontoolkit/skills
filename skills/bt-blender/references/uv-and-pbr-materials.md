# UV layout and PBR materials: seams, texel density, lightmap UVs, bakes and channel packing

**Load this when** a mesh needs UVs that will carry a texture, when a procedural or node material must become
textures an engine can use, or when a texture set must be packed for a specific engine. That covers:
- unwrapping generated or modelled meshes;
- making texel density consistent;
- adding a lightmap UV;
- baking base colour, ORM and normal maps;
- choosing colour spaces;
- wiring a material so the glTF exporter writes the texture set you expect;
- counting material slots as draw calls.

**What it assumes.** The Agent Reference's Blender guide (`references/unity-blender-cli.md`) covers the
baseline, and this file goes deeper without repeating it:
- §8.4a: the bake traps (Cycles, active image node, `save()`, base colour through Emission, packed float bakes
  shipping too dark, the `lightmap_pack` margin clamp, the cage extrusion), the high-to-low checklist, the
  artefact table, the PBR sanity values and metal F0 values;
- §7.1: the 5.x Principled input names.

Sibling references:
- `hard-surface.md` §6: trim sheets and decals;
- `environments.md` §8: lightmap resolution per piece in a level;
- `game-engine-export.md`: export settings.

**Helpers.**
- `scripts/blender/uv_layout.py`:
  - seams and unwraps: `mark_seams_from_sharp`, `unwrap`, `box_project`;
  - packing: `pack`, `add_lightmap_uv`;
  - measuring: `islands`, `texel_density`, `set_texel_density`, `overlap`, `island_gap_pixels`, `bounds`.
- `scripts/blender/materials_pbr.py`:
  - colour: `srgb_to_linear`, `linear_to_srgb`;
  - materials: `principled_material`, `textured_material`, `gltf_material_output`, `replace_materials`;
  - baking: `bake_maps`, `bake_channel`;
  - packing: `pack_orm`, `unity_metallic_smoothness`, `hdrp_mask_map`, `save_png`, `load_pixels`.

Every recipe below is a complete script: run `node <skill>/scripts/bt-blender.mjs run recipe.py <out folder>`.

---

## 1. The professional workflow

1. **Choose the texturing route per asset** before cutting a seam:

   | Route | UVs | When |
   |---|---|---|
   | **Tiling material** | World-scale projection (`box_project`), may run past 0..1 and overlap | Walls, ground, generated buildings, anything large and uniform |
   | **Trim sheet** | Strips mapped onto trim rows (`hard-surface.md` §6) | Manufactured detail on many assets sharing one material |
   | **Unique texture / bake** | Non-overlapping 0..1 islands at one texel density | Props and heroes with baked detail, AO, or painted wear |
   | **Atlas** | Several assets' unique islands packed into one 0..1 square | Many small props drawn with one material |
   | **Palette / colour ID** | Islands collapsed onto flat colour swatches | Low-poly stylised; no density concerns |

2. **Seams on hard edges** (section 2), then unwrap.
3. **Equalise texel density** across islands, then pack **without rescaling** (section 3).
4. **Pack with margins given in pixels** at the texture's size (section 3).
5. **Add a lightmap UV** if the asset will be lightmapped (section 4).
6. **Build or bake the material** (sections 5–6), pack channels for the target engine (section 7).
7. **Export, validate, look** in the engine; check the draw calls per material slot (section 8).

---

## 2. Seams and unwraps

**Every hard edge must be a UV seam.** A tangent-space normal map is baked against the low poly's vertex
normals. Where the normals split (a hard edge), the bake needs a UV split too, or the two faces share texels
that must hold two different corrections: a visible seam or gradient. Seams are free on hard edges, because
the vertices are split there anyway. `mark_seams_from_sharp(obj, angle_degrees)` marks:
- edges already marked sharp;
- edges whose faces meet above the angle;
- open boundaries.

| Unwrap | Use for | Measured / notes |
|---|---|---|
| **Seams + `unwrap(ANGLE_BASED)`** | Hard surface, anything with straight edges and patterns | Islands follow your seams; straight panel edges stay straight |
| **Seams + `CONFORMAL`** | Hard surface where edge straightness matters more than area | Less area-faithful than angle-based |
| **Seams + `MINIMUM_STRETCH`** (SLIM) | Organic shapes, characters | Least area distortion; slowest |
| **`smart_project`** (`construction_kit.smart_unwrap`) | Generated organic meshes (rocks, roots), bake targets nobody paints by hand | Cuts by angle (50–66°); many small islands; measured on a 1,200-triangle rock: 49 islands, density spread 1.12 |
| **`box_project`** | Tiling and trim materials on architecture | Every face at `metres_per_tile`; overlap by design |

**Unwrapping does not equalise density.** Measured on a chamfered 1 m cube: angle-based unwrap then pack
left the 7 islands between 305 and 430 px/m (spread 1.41). `set_texel_density` brought every island to
exactly 256.0.

---

## 3. Texel density and packing

**Texel density** = sqrt(UV area / world area) x texture size, in pixels per metre, per island
(`texel_density(obj, size)` returns the mean, min, max, spread and each island). A consistent asset keeps the
spread near 1. A consistent *game* keeps every asset near the same target at its viewing distance.

| Target (px/m) | Typical use |
|---|---|
| 128–256 | Far scenery, large architecture on tiling materials, mobile |
| 256–512 | Third-person props and environment on the web (the common default is 512 for third person) |
| 1024 | First-person close-ups, hero props |

The size budget follows: an asset of surface area A m² at density D px/m needs A x D² pixels before margins.
Measured: a 1 m cube (6 m²) at 256 px/m needs 1.5 squares of a 512 texture: it cannot fit. `pack(…, scale=False)`
raises with the factor to lower the density by instead of silently spilling past 1.0. At 128 px/m it fills
0.375 of the square.

**The workflow that keeps density:** `set_texel_density(obj, target, size)` scales each island about its own
centre, then `pack(obj, size, margin_pixels, scale=False)` arranges them without rescaling.

**Margins in pixels.** `pack` and `unwrap` take `margin_pixels` at the texture size and pass Blender a FRACTION
margin (pixels / size). Measured on 5.3.0, that margin applies **per island side**:
- islands ended 15 px apart for an 8 px margin at 1024, and 7 px apart for 4 px at 256 (the gap measure is
  exact for odd gaps and one low for even ones);
- the outer islands sat exactly one margin (8/1024, 4/256) from the border.

So pass the bake's edge padding as `margin_pixels`. The gutter between islands then comes out at twice the
padding, which is the rule that stops neighbouring islands bleeding into each other's mip levels.

| Texture | Edge padding = `margin_pixels` | Gutter between islands (2x) |
|---|---|---|
| 256 | 2 | 4 |
| 512 | 4 | 8 |
| 1024 | 8 | 16 |
| 2048 | 16 | 32 |
| 4096 | 32 | 64 |

These numbers reconcile two common rules that look contradictory: 8 px at 2K counted per side, and 16 px at
2K counted as padding.

**Pack shape and time** (measured on 5.3.0, 49 rock islands; a 7-island crate):

| `shape` | Time | Coverage | Use |
|---|---|---|---|
| `AABB` | 0.08 s (0.00 s on the crate) | 53.1 % | While iterating; as tight as the others on boxy islands |
| `CONVEX` | 2.8 s | 53.1 % | Never better than AABB in these tests |
| `CONCAVE` (default) | 3–7 s (up to 9.5 s on 7 islands) | 58.2 % | The final pack of organic islands |

Rotations are quarter turns (`CARDINAL`), so texel rows stay aligned with straight island edges.

---

## 4. Lightmap UVs (UV2)

Unity reads lightmap UVs from `Mesh.uv2` (the second UV channel); the glTF exporter writes the second UV map as
`TEXCOORD_1`; the Toolkit needs UV2 on every lightmapped mesh (authored, or `generateSecondaryUV` on the model
importer: `unity-authoring-recipes.md` §4). Unity's rules for a lightmap UV:
- inside 0..1;
- no overlapping charts;
- a wide enough margin between charts;
- low angle and area distortion against the mesh.

`add_lightmap_uv(obj, lightmap_size, margin_pixels, method="auto")` makes one from the texture UVs:
- copies UV0's islands, so the seams are already on hard edges, where a lightmap needs them too;
- scales every island to the same density (`average_islands_scale`);
- packs them with the margin at the **lightmap's** resolution;
- re-projects with Smart UV Project (66 degrees) when the copy overlaps itself (`self_overlap` > 0), which a
  tiling or box-projected UV0 does: copied, such maps overlapped by 349-448 texels on modular kit pieces
  (Blender 5.3.0). `method="copy"` or `"smart"` forces one route; a mesh without UV0 always gets `"smart"`;
- leaves UV0 the active and render map, so it stays `TEXCOORD_0`.

Size the margin for the resolution the piece will really get in the level (`environments.md` §8:
`lightmap_resolution` from the scene's texels per metre). A margin set for a 1024 lightmap bleeds on a piece
that gets 64 texels.

Verify UV2 with `overlap(obj, "UVLightmap", 1024)` (overlap texels 0, inside the unit square),
`self_overlap(obj, "UVLightmap", 1024)` (0: no chart folds over itself) and
`island_gap_pixels(obj, "UVLightmap", lightmap_size)` (≥ 2 x margin - 1). qa-check's UV test reads the active
map on a 128 x 128 raster; `--uv-map UVLightmap` (or `--uv-map 1`) gates the lightmap instead.

Measured on the crate: 0 overlapping texels at 1024, islands 7 px apart at 256 for a 4 px margin, and the
layers in order `UVMap`, `UVLightmap` with UVMap active.

---

## 5. Principled BSDF on 5.3, and what the glTF exporter writes

| Principled input (5.3 name) | glTF | Notes (measured on 5.3.0 unless marked) |
|---|---|---|
| Base Color | `baseColorFactor` / `baseColorTexture` | Socket values are linear: sRGB 0.6 was written as 0.3185. Image textures must be sRGB |
| Metallic, Roughness | `metallicFactor`, `roughnessFactor` / `metallicRoughnessTexture` (B, G) | From Separate Color B and G of one image, the exporter writes that image as is |
| Normal (through a Normal Map node, tangent space) | `normalTexture`, `scale` = Strength | Image Non-Color; +Y up (OpenGL) |
| (glTF Material Output group, `Occlusion`) | `occlusionTexture` | A custom node group named exactly `glTF Material Output` with a float input `Occlusion`; R of the ORM image. Measured: occlusion and metallic-roughness then share one texture index |
| Emission Color, Emission Strength | `emissiveFactor`, `KHR_materials_emissive_strength` (strength 4 -> `emissiveStrength: 4`) | Color linear |
| Alpha < 1 | `alphaMode: BLEND` | `DITHERED` render method still exported BLEND; the Blender manual's route to `MASK` is a Round or Greater Than math node on the alpha |
| Coat Weight, Coat Roughness | `KHR_materials_clearcoat` | |
| Transmission Weight | `KHR_materials_transmission` | IOR 1.5 (the default) wrote no `KHR_materials_ior` |
| Specular IOR Level, Specular Tint | `KHR_materials_specular` | |
| Sheen Weight | `KHR_materials_sheen` | |
| Anisotropic | `KHR_materials_anisotropy` | |
| Thin Film Thickness | — | Not exported |
| `use_backface_culling` False (the default for a new material) | `doubleSided: true` | Closed meshes should be single-sided; `principled_material` and `textured_material` turn culling on |

BabylonJS's glTF loader reads all of these extensions into `PBRMaterial`. When you build the material in code
instead, an ORM texture needs:
- `useAmbientOcclusionFromMetallicTextureRed`;
- `useRoughnessFromMetallicTextureGreen`;
- `useMetallnessFromMetallicTextureBlue`;
- `useRoughnessFromMetallicTextureAlpha = false`.

---

## 6. Baking node materials to textures

`bake_maps(obj, folder, prefix, size, margin_pixels, bake_ao)` bakes the object's own materials (procedural
noise, ramps, bump, several slots) into one glTF texture set:

| Channel | Bake | Target | Written as |
|---|---|---|---|
| Base colour | Principled `Base Color` routed through an Emission override, `EMIT` | Float image, Non-Color (raw linear) | `_BaseColor.png`, sRGB-encoded by `linear_to_srgb` |
| Roughness, metallic | Same override per input, `EMIT` | Float, Non-Color | G and B of `_ORM.png`, linear |
| Ambient occlusion | `AO`, 128 samples | Float, Non-Color | R of `_ORM.png` (1 when not baked) |
| Normal | `NORMAL`, tangent space, +X +Y +Z | Float, Non-Color | `_Normal.png`, linear |

Baking into float, Non-Color images and encoding in numpy makes the bytes on disk independent of colour
management and of the packed-float trap (§8.4a). Measured: a lid of linear base colour (0.2, 0.4, 0.6), metallic
1, roughness 0.25 came out as base colour bytes (124, 170, 203) and ORM bytes (255, 64, 255), exactly the
expected values. The normal map's mean was (127.6, 127.6, 255).

**Bump on 5.3 defaults to a 1 mm Distance.** The Bump node's `Distance` input is 0.001. With it, a noise bump
at strength 1 baked to a normal map whose red channel varied by 0.001 (flat to the eye). Set `Distance` to the
real relief in metres (0.005–0.02 for paint chips, panel dents and wood grain).

**Edge padding is the bake margin.** `bake_maps(…, margin_pixels=)` uses the same pixel value as the UV pack
(section 3 table), with `EXTEND` margins.

---

## 7. Channel packing per engine

| Engine / shader | Map | R | G | B | A | Helper |
|---|---|---|---|---|---|---|
| glTF, BabylonJS | ORM | Occlusion | Roughness | Metallic | — | `pack_orm` |
| Unity URP / Built-in Lit | Metallic Map (Smoothness Source = Metallic Alpha) | Metallic | — | — | Smoothness = 1 - roughness | `unity_metallic_smoothness` |
| Unity URP / Built-in Lit | Occlusion Map | (Unity samples G) | Occlusion | — | — | Write AO to G (or to all three) |
| Unity HDRP Lit | Mask Map | Metallic | Occlusion | Detail mask | Smoothness | `hdrp_mask_map` |

The two engines meet through the Toolkit: a Unity URP material exports as glTF metallic-roughness. The
exporter bakes `_MetallicGlossMap` into a metal-roughness texture (smoothness from alpha), takes occlusion
from `_OcclusionMap`'s green channel and re-renders `_BumpMap` (`unity-authoring-recipes.md` §2). So an asset
going **Blender -> Unity -> BabylonJS** gets URP maps; an asset going **Blender -> BabylonJS** gets ORM.

---

## 8. Material slots are draw calls

The glTF exporter writes one primitive per material slot. BabylonJS draws each primitive (a submesh) with its
own draw call, in every pass that draws the mesh: main, shadow and depth. Five slots on a prop are five draws,
times the passes, times every copy that does not instance.

| Practice | Why |
|---|---|
| 1 material per prop, 2 at most (an opaque one plus glass or a decal) | Draws scale with slots |
| Share materials across variants and props: an atlas or trim sheet | One material can batch and instance |
| Delete unused slots | qa-check warns; some exporters still emit them |
| Bake several procedural slots into one texture set, then `replace_materials` | The recipe below turns two slots into one |
| Keep transparent parts in their own slot only when they really blend | Blended primitives are sorted and drawn separately |

---

### Recipe: unwrap at a fixed density, bake two materials into one ORM set, add UV2, export

```python
# recipe: crate-bake
import os, sys
import bpy
import construction_kit as kit
import materials_pbr as pbr
import uv_layout

out = sys.argv[sys.argv.index("--") + 1]
SIZE, MARGIN, DENSITY = 512, 4, 128.0
kit.clear_default_scene()
bpy.ops.mesh.primitive_cube_add(size=1.0)
crate = bpy.context.active_object
crate.name = "Crate"
bevel = crate.modifiers.new("Bevel", "BEVEL")
bevel.width = 0.03
bevel.segments = 1
kit.apply_modifiers(crate)

uv_layout.mark_seams_from_sharp(crate, 40)                 # the chamfers are 45-degree hard edges
uv_layout.unwrap(crate, SIZE, MARGIN)
print("after unwrap", uv_layout.texel_density(crate, SIZE)["spread"])
uv_layout.set_texel_density(crate, DENSITY, SIZE)
uv_layout.pack(crate, SIZE, MARGIN, scale=False, shape="AABB")
print("after density", uv_layout.texel_density(crate, SIZE)["spread"])

# Two procedural materials: painted wood with a noise bump, and a metal lid.
paint = bpy.data.materials.new("Paint")
nodes, links = paint.node_tree.nodes, paint.node_tree.links
shader = nodes["Principled BSDF"]
noise = nodes.new("ShaderNodeTexNoise")
noise.inputs["Scale"].default_value = 8.0
ramp = nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].color = (*pbr.srgb_to_linear((0.55, 0.35, 0.2)), 1.0)
ramp.color_ramp.elements[1].color = (*pbr.srgb_to_linear((0.75, 0.55, 0.35)), 1.0)
links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
links.new(ramp.outputs["Color"], shader.inputs["Base Color"])
roughness = nodes.new("ShaderNodeMapRange")
roughness.inputs["To Min"].default_value, roughness.inputs["To Max"].default_value = 0.45, 0.85
links.new(noise.outputs["Fac"], roughness.inputs["Value"])
links.new(roughness.outputs["Result"], shader.inputs["Roughness"])
bump = nodes.new("ShaderNodeBump")
bump.inputs["Distance"].default_value = 0.01               # metres of relief; 5.3 defaults to 0.001
links.new(noise.outputs["Fac"], bump.inputs["Height"])
links.new(bump.outputs["Normal"], shader.inputs["Normal"])
metal = pbr.principled_material("Metal", base_color_srgb=(0.78, 0.78, 0.8), metallic=1.0, roughness=0.3)
crate.data.materials.append(paint)
crate.data.materials.append(metal)
max(crate.data.polygons, key=lambda polygon: polygon.center.z).material_index = 1

maps = pbr.bake_maps(crate, os.path.join(out, "textures"), "Crate", size=SIZE, margin_pixels=MARGIN, bake_ao=True)
pbr.save_png(pbr.unity_metallic_smoothness(maps["orm_pixels"]), os.path.join(out, "textures", "Crate_MetallicSmoothness.png"))
pbr.replace_materials(crate, pbr.textured_material("Crate", maps["base_color"], maps["orm"], maps["normal"]))
uv_layout.add_lightmap_uv(crate, lightmap_size=256, margin_pixels=2, shape="AABB")
print("uv2", uv_layout.overlap(crate, "UVLightmap", 1024), uv_layout.island_gap_pixels(crate, "UVLightmap", 256))
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, "crate.blend"))
```

Then `export --model crate.blend --out crate.glb --tangents on`. Measured:
- texel density spread 1.47 after the unwrap, 1.00 after `set_texel_density`;
- UV2 with 0 overlapping texels, islands 3 px apart at 256 for a 2 px margin;
- the GLB carries `TANGENT`, `TEXCOORD_0` and `TEXCOORD_1`, three PNGs (base colour, ORM, normal) and one
  single-sided material with occlusion and metal-roughness on the same texture;
- 0 validator errors.

---

## 9. Pitfalls

| Symptom | Cause | Fix |
|---|---|---|
| Normal-map seams or gradients along hard edges | A hard edge inside a UV island | `mark_seams_from_sharp`, re-unwrap |
| Some parts blurry, others crisp | Density never equalised (unwrap and pack keep relative island sizes) | `set_texel_density`, then `pack(scale=False)` |
| Islands spill past 1.0 | Density too high for the texture | `pack(scale=False)` raises with the factor: lower the density or raise the size |
| Mip-level bleeding between islands | Margin counted as the gap, not per side | `margin_pixels` = padding; the gutter comes out at twice it |
| `add_lightmap_uv` leaves no active UV map | UV layer references go stale after a layer is added or Edit Mode exits | Look layers up again by name (the helper does) |
| Lightmap bleeding in Unity | UV2 margin sized for a bigger lightmap than the piece gets | Size it at the piece's lightmap resolution (`environments.md` §8) |
| Baked base colour darker than the material | DIFFUSE colour pass (§8.4a) | `bake_maps` uses the Emission override |
| Baked normal map flat | Bump `Distance` left at 0.001 on 5.3 | Set the relief in metres |
| Roughness reads as metal in Unity | ORM fed to the URP Metallic slot | `unity_metallic_smoothness` (R metal, A smoothness) |
| AO missing in the GLB | Occlusion wired to nothing the exporter reads | `gltf_material_output(material)` and link R to `Occlusion` |
| Doubled draw calls on a closed prop | New materials are double-sided | `use_backface_culling = True` (the helpers do) |
| Alpha-tested foliage exported as BLEND | Render method alone does not choose MASK | Round / Greater Than on alpha, or set the alpha mode in the engine |

---

## 10. Verification checklist

1. Seams on every hard edge: no island contains an edge sharper than the shading angle.
2. `texel_density(obj, size)`: every island within ±10 % of the target, spread ≤ 1.1 (≤ 1.3 for organic
   smart-projected assets).
3. `bounds` inside 0..1 for unique and atlas UVs; `overlap(obj, None, size)` = 0 texels unless stacking is
   intended.
4. `island_gap_pixels(obj, uv, size)` ≥ 2 x padding - 1 for UV0 at the texture size and UV2 at the lightmap size.
5. Image colour spaces: base colour and emission sRGB; ORM, normal, metallic-smoothness and masks Non-Color.
6. Bake sanity: known-value probe bytes, normal map mean about (128, 128, 255), roughness standard deviation
   ≥ 0.02 (§8.4a's table).
7. Export summary: `TANGENT` present with a normal map, `TEXCOORD_1` present with a lightmap UV, the expected
   texture count; occlusion and metal-roughness on one texture; `validate-gltf` 0 errors.
8. One material per prop (two at most), no unused slots, single-sided unless the mesh is open.

---

## Sources

- Polycount wiki: Texture Coordinates (seams on hard edges, straight UV perimeters), Normal Map (hard edges,
  tangent space), Edge Padding (padding per texture size) — http://wiki.polycount.com/wiki/Texture_Coordinates ,
  http://wiki.polycount.com/wiki/Normal_map , http://wiki.polycount.com/wiki/Edge_padding
- Foundry Modo documentation, Texel Density — https://learn.foundry.com/modo/content/help/pages/uving/texel_density.html
- Vertex School, "Texel Density Guide" (512 px/m third person, 1024 first person) —
  https://www.vertexschool.com/texel-density-guide
- Unity Manual, Generating lightmap UVs (rules for UV2) —
  https://docs.unity.com/en-us/engine/6000.6/manual/lighting-overview/direct-and-indirect-lighting/lightmapping/lighting-gi-uvs/generating-lightmapping-uvs
- Unity Manual, URP Lit shader (Metallic Map alpha as smoothness, occlusion map) —
  https://docs.unity.com/en-us/engine/6000.0/manual/materials-and-shaders/built-in/shaders-in-universalrp/reference/lit-shader
- Khronos, glTF 2.0 specification (metallicRoughness channels, occlusion R, normal +Y, colour spaces) —
  https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html
- Blender Manual, glTF 2.0 add-on (custom glTF Material Output group, alpha modes, extensions) —
  https://docs.blender.org/manual/en/latest/addons/import_export/scene_gltf2.html
- Babylon.js documentation, Master the PBR Material (metallic texture channel flags) —
  https://doc.babylonjs.com/features/featuresDeepDive/materials/using/masterPBR/
- Adobe, "The PBR Guide, Part 2" (albedo ranges, metal reflectance, texel density and metal edges) —
  https://www.adobe.com/learn/substance-3d-designer/web/the-pbr-guide-part-2
- EL4CTEO/blender-skills (MIT, © 2026 EL4CTEO): texel-density measurement per island and its spread target,
  seams from sharp edges, ORM packing with numpy; ideas re-implemented and re-measured here, no code taken.
