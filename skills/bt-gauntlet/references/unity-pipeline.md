# Pipeline: `unity`

**Deliverable:** anything authored in Unity and shipped through the Babylon Toolkit exporter as interactive
glTF — a whole game level, or an individual asset in it. Baked GI, IBL, light and reflection probes, terrain,
fog, post-processing volumes, physics, the Recast navmesh, Animator state machines and gameplay components for
scenes; geometry, UVs, PBR maps, LODs and skinning for models.

> ### Unity is the editor; BabylonJS is the engine
>
> Nothing here builds a Unity game or player. The level is authored in the Unity Editor exactly as a detailed
> Unity game level would be — a Mario Kart-style track, a harbour, a landscape — and exported to glTF, where the
> toolkit runtime recreates every subsystem. **The goal is Unity→Babylon parity.** So build the level in Unity,
> judge it in Unity every round, and **count on the parity** — confirming it with browser checkpoints at
> **milestones** (§ 6.B), not every round. How each feature crosses (directly, by a bake, or by a toolkit
> equivalent) is the Agent Reference's
> [Unity Authoring Recipes](https://raw.githubusercontent.com/babylontoolkit/agent/main/references/unity-authoring-recipes.md) §0.

> ### Unity is the content-creation tool and the asset manager. Blender is a tool inside it.
>
> There is **one** Unity pipeline. The entire Unity ecosystem — asset packs, importers, lighting, physics,
> the prefab workflow — is the authoring surface, and `extras.metadata.components` is what makes the exported
> glTF *interactive* rather than dumb geometry.
>
> **Blender is used for low-level model and asset creation and edits.** It does geometry, UVs, bakes, LODs
> and skinning — **in place**, for files that already live in the Unity project, so GUIDs and importer
> settings survive. Its job ends the moment the model is back in Unity. From there the model is simply an
> asset in a scene: it gets its materials, colliders, LOD group, rig and Babylon Toolkit components there,
> and it is judged there, lit by that scene. Blender **cannot** write components — those come from Unity,
> and only under a Pro licence.
>
> **The loop stays in Unity. Do NOT export every round.** Evidence is a Unity camera snapshot of the locked
> camera (§ 6.A). A bake → export → dev-server → browser round trip on every iteration costs
> minutes and tells the critic nothing extra about the art. **Do export at milestones** — round 1, whenever a
> major part group passes, and the final integration pass — so parity is confirmed as the level grows.
>
> **Export when you are ready** — the user's call, by prompt or from the Unity Export buttons: the whole
> scene as a **game level** (`selection == null`, full scene metadata), or one asset as an **asset
> container** (`selection != null`, components but no scene metadata). A model used in a level ships inside
> that level's export; there is nothing asset-specific to do for it. See § 6.B.

> **Required reading before round 1.** Read the Agent Reference's
> [Unity Exporter Instructions](https://raw.githubusercontent.com/babylontoolkit/agent/main/references/unity-exporter-cli.md)
> and [Unity Authoring Recipes](https://raw.githubusercontent.com/babylontoolkit/agent/main/references/unity-authoring-recipes.md)
> in full — and, for any round that touches Blender, the
> [Blender Headless CLI Instructions](https://raw.githubusercontent.com/babylontoolkit/agent/main/references/unity-blender-cli.md).
> Section numbers below (§4B, §8, §10 …) refer to whichever is named. Builder subagents must be given them
> too — a subagent does not inherit your context.

---

## 1. Prerequisite gate — before round 1, and again on every resume

**A gauntlet that starts without these spends its whole budget polishing something that never exports.**
Run the gate, write the result to `.agents/gauntlet/<name>/pipeline.md`, and refuse to start if it fails.

```bash
unity command bt_status --project-path "$PROJ"
```

| Must be true | Why it is fatal |
|---|---|
| `pro : True` | **Community silently drops Terrain**, every physics and collision block, the Animator state machine, AudioSource, NavMeshAgent, CharacterController, ParticleSystem, Canvas, VideoPlayer, **PostProcess volumes**, camera AA and **LOD groups**. The export still succeeds and still writes scene metadata — it just quietly omits them. See §0. |
| An Editor is reachable | `unity command` needs a live Editor (§6). |
| **The Editor can render the locked cameras** | In-loop evidence is a real Unity render. `-nographics` has no graphics device. With the URP **GPU Resident Drawer** on, camera captures showed **only the skybox** (a failed drawer registration hides every renderer). Run the Editor **with graphics** (copilot resident Editor, or a GUI Editor via `unity open` + `set_autotick --enable true`) and the drawer **off**: `unity command eval 'return RenderPathTools.DisableResidentDrawerReport();'` (the §4B bootstrap does it). Verify on round 1 that the snapshot shows **scene geometry**, not just sky. |
| All three packages installed | `com.unity.pipeline` + `org.khronos.unitygltf` + `com.babylontoolkit.editor` (§4.1). |
| Scene Exporter bootstrap has run | Seeds layers, FreeImage, shader list and root namespace, and writes `package.json` (§5.1). Headless is fine: the `bt-bootstrap.cs` script (§4B) replicates the panel's `OnEnable`. |
| `npm install` run in the project root | Any build with `CompileProjectScript` needs the local `tsc` (§5.2). |
| `unity list --format json \| grep bt_` returns the eight `bt_*` commands | The shipped CLI bridge (`com.babylontoolkit.editor` 9.22.3+, §11). If empty: `recompile` + `recompile_status`. |
| `baking : False` | A lightmap bake in progress hard-blocks every export. |

The combined three-things check from §0, worth running verbatim:

```bash
unity command eval 'string r = UnityTools.GetRootPath();
return "pro="   + ToolkitManager.IsPro()
     + " tsc="  + System.IO.File.Exists(System.IO.Path.Combine(r, CanvasTools.CVPanel.TscLocalPath))
     + " scene=" + UnityEditor.SceneManagement.EditorSceneManager.GetActiveScene().path;' \
  --project-path "$PROJ"
# want: pro=True tsc=True scene=Assets/Scenes/<the one you meant>.unity
```

**Licence is a loop-card boundary, not a warning.** If `pro` is `False`, park immediately and tell the user
that a valid `Assets/[Config]/license.json` is required — the two service grant paths
(`HasActiveSubscription()`, `GenerateDeveloperLicense()`) are documented as **not live yet**.

**When Blender is in scope**, also check:

```bash
blender --version
blender -b --factory-startup --python-exit-code 1 \
        --python-expr "import bpy; print('bpy', bpy.app.version_string)"
```

### `pipeline.md` for this kind

```markdown
# Pipeline — unity
Unity project : /abs/path/UnityProject
Editor mode   : copilot (graphics on, GPU Resident Drawer off)   <- REQUIRED; -nographics cannot render
Editor version: 6000.5.10f1
Toolkit       : 9.22.3   licence: professional
Scene         : Assets/Scenes/Level01.unity     <- authored, rendered and judged here
Export root   : /abs/path/UnityProject/Export
Dev server    : http://localhost:8888   (started via bt_devserver_start)
Player page   : /index.html?scene=Level01.gltf  (needs a web-project build — § 6.B)
Bake tier     : preview | production
Capture mode  : unity-snapshot (in-loop)  ·  export+browser (milestone checkpoints)
Checkpoints   : round 1 calibration done [y/n] · milestones: <part groups> · last checkpoint round N
Blender       : 5.1.2 (/Applications/Blender.app/Contents/MacOS/Blender)  [if in scope]
Model assets  : Assets/Models/mech.fbx  — write mode IN PLACE, backup mech.fbx.bak
```

> **None of this survives a pause.** A resident Editor, a warm asset database and a running dev server are
> all session-scoped. On resume, re-launch and re-run the gate before touching anything.

---

## 2. Build surface — the Unity scene

Everything runs against the **live active scene** through the CLI. The Editor keeps its in-memory state in
sync; raw file edits cannot.

```bash
# builders: a real .cs file (using directives allowed), run with a long timeout — Unity Editor Commands §5.1
unity command run_script --file AgentScripts/Round12Lighting.cs --entry Round12Lighting.Build \
  --timeout_ms 300000 --timeout 300 --project-path "$PROJ" --format json
# one-liners: unity command eval '...'   (no using directives; ~5 s main-thread limit)
```

Prefer the typed commands (`create_gameobject`, `set_component_properties`, `set_lighting_settings`,
`bake_lighting`, `create_animator_controller`, …) where one exists. Check `data.result.success` on
`run_script` — a compile error still returns an outer `success: true`.

> ⚠️ **Never hand-edit `.unity`, `.prefab` or `.asset` YAML while a live Editor is reachable.** fileIDs and
> GUIDs are easy to get wrong, the Editor will not see the change until a reimport, and it is very easy to
> write valid-looking YAML into the wrong scene. Only edit files directly when `unity status` /
> `unity command` show no reachable Editor — and say so explicitly in the round journal.

### The LightingSettings trap — round 1 must handle it

A scene created with `EditorSceneManager.NewScene` in batch mode has **no LightingSettings asset**, and the
export throws `Lightmapping.lightingSettings is null`. Worse, *reading* the property throws when unset, so a
plain null-check raises the very error it checks for. Probe with `TryGetLightingSettings`, and note the order
and the `MarkSceneDirty` — without it the assignment is never written to disk and the *second* export of that
scene fails, which reads as "the fix stopped working" (§8.1):

```
NewScene -> build hierarchy -> SaveScene -> assign LightingSettings
         -> MarkSceneDirty -> SaveOpenScenes -> AssetDatabase.SaveAssets -> BuildProject
```

```bash
grep -n "m_LightingSettings" Assets/Scenes/Level01.unity
#  bad: m_LightingSettings: {fileID: 0}
# good: m_LightingSettings: {fileID: 4890085278179872738, guid: 64c317a2..., type: 2}
```

Scenes authored in the GUI already have one.

---

## 3. Blender — the low-level modelling tool

Used when a round needs geometry, UVs, bakes, LODs or skinning that Unity cannot do. **Its output is the
model back in the Unity project — nothing further.**

**The canonical invocation — use all four flags every time:**

```bash
blender --background --factory-startup --python-exit-code 1 \
        --python /path/to/script.py -- arg1 arg2
```

> ⚠️ **A Python exception does not fail the process.** Blender prints the traceback and exits `0`. Without
> `--python-exit-code 1` the loop records a crashed round as a success and hands the critic stale evidence.

Introspect before relying on any operator — names moved in 5.x (`bpy.ops.wm.fbx_import` is native now):

```python
print(sorted(n for n in dir(bpy.ops.export_scene) if not n.startswith('_')))
print(bpy.ops.export_scene.gltf.__doc__)
```

### In place vs. new file — the rule that protects the whole project

| | **Edit in place** (overwrite the FBX) | **Create a new model** (new path) |
|---|---|---|
| Unity GUID | ✅ preserved | ❌ new GUID |
| Existing scene / prefab references | ✅ all survive and pick up the change | ➖ referenced by nothing |
| Importer settings — rig, avatar, clips, scale | ✅ preserved (`.meta` untouched) | ❌ **reset to defaults** |
| Use for | iterating on an asset already in scenes | variants, LODs, experiments |

**A gauntlet iterates on the same asset for many rounds. In place is the default, and this is a hard rule:**

- **Always back up first** — the write is destructive: `cp "$FBX" "$FBX.bak"`.
- **Never delete-then-recreate.** Removing the file removes its `.meta`, destroying the GUID and breaking
  every scene and prefab that referenced it. Overwrite the bytes; leave the `.meta` alone.
- A round that genuinely needs a new path (an LOD, a variant) must **copy the importer settings across** —
  Unity will not (`unity-blender-cli.md` §8.3) — and say so in the round journal.

After every Blender write, refresh Unity and confirm the GUID survived:

```bash
cp "$FBX" "$FBX.bak"
blender --background --factory-startup --python-exit-code 1 \
        --python /tmp/round-07-bevels.py -- "$FBX" "$FBX"     # same path in and out
unity command eval 'UnityEditor.AssetDatabase.Refresh(UnityEditor.ImportAssetOptions.ForceSynchronousImport); return "ok";' --project-path "$PROJ"

unity command eval 'string p="Assets/Models/mech.fbx";
var i=(UnityEditor.ModelImporter)UnityEditor.AssetImporter.GetAtPath(p);
return UnityEditor.AssetDatabase.AssetPathToGUID(p) + " rig=" + i.animationType + " scale=" + i.globalScale;' \
  --project-path "$PROJ"
```

**Conventions to preserve for BabylonJS:** ≤ 4 influences per vertex, weights normalised to 1.0, bone names
matching the Unity Avatar/Animator rig, and `add_leaf_bones=False` on FBX export.

**Textures are generated, not procedural.** Use `generate_image` for albedo, normals, roughness masks and
detail maps. It goes to the backend recorded in `pipeline.md`: the toolkit's `kie-image` MCP by default, the
Higgsfield API (`node "$HF_API" <model-path> … --out <dir>`, then move the saved file to
`Assets/Textures/<map>.png`), or the Higgsfield CLI (`node scripts/hf-generate.mjs <model> … --out Assets/Textures/<map>.png`),
per `target-images.md` §1a. Substituting
procedural noise or flat colours for maps the target needs is a gate failure, and the commonest reason an
asset reads as plastic. Image generation through the project's configured generation tools (kie by default, Higgsfield) for textures, decals and art is **authorised asset generation, not a "paid service" needing approval** — a spec, plan or loop card never bans it unless the user does, and a ban on image-to-3D (generated meshes) never extends to 2D image generation.

**Image → starting mesh.** When a model part starts from nothing, an image-to-3D model can turn the locked
target's subject into a GLB blockout. Pick the generator in this order and record it in `pipeline.md`:

1. **Hi3D**, when the project's `.env` has `HI3D_ACCESS_KEY` + `HI3D_SECRET_KEY`. It is the preferred mesh generator
   ([Hi3D API](https://raw.githubusercontent.com/babylontoolkit/agent/main/references/web-hi3d-api.md)):
   ```
   HI3D_API="https://raw.githubusercontent.com/babylontoolkit/agent/main/references/hi3d/hi3d-api.mjs"
   node "$HI3D_API" image-to-3d --estimate --file images=<subject.png> --set face=100000
   node "$HI3D_API" image-to-3d --out <round-dir> --name blockout --file images=<subject.png> --set face=100000
   ```
   45 credits ($0.90) at the default `hi3dv3.0` / `2048quality`. For 2–4 views, use
   `--view front=… --view back=… --view left=… --view right=…` in place of `--file images=…`. Hi3D's order differs
   from Tripo's, and `--view` gets it right. For a cheap shape iteration, use
   `--set model=hitem3dv2.1 --set resolution=1536fast` (25 credits). Never resubmit a task that timed out; resume it
   with `--task <task_id>`.
2. **Higgsfield API**, when `.env` has `HIGGSFIELD_API_KEY` (`HF_API` is the installed wrapper, `target-images.md` §1a):
   `node "$HF_API" tripo3d/h3.1/image-to-3d --out <round-dir> --file image_url=<subject.png>`, then move the saved
   `.glb` to `<round-dir>/blockout.glb` (`tripo3d/h3.1/multiview-to-3d` with `--file image_urls[]=…` for 2–4 views,
   in Tripo's order: front, left, back, right). Run `--estimate` first.
3. **Higgsfield CLI**, when it is signed in:
   `node scripts/hf-generate.mjs tripo_h3_1_image_to_3d --image-references <subject.png> --out <round-dir>/blockout.glb`
   (9 credits; `tripo_h3_1_multiview_to_3d` for 2–4 views). Run `--cost` first.

Log the cost of each one. Confirm the result with `file blockout.glb` (`glTF binary`). Then run `bt-unwrap` on it
with the same reference views, or import it into Blender, and refine it like any other source mesh: retopo, UVs,
LODs, weights under the gates above. It is a head start on the silhouette, never a finished asset. Its topology and UVs will not pass the
model rubric untouched.

---

## 4. Where the work is judged

In the **scene it belongs to**, from **locked cameras**, under a **frozen lighting rig**. For scene-level
work that is simply the level. For an individual asset it is the level the asset lives in — more truthful
than an artificial rig, because the model is lit by the lighting it will really have, next to the props it
will really sit beside. Use a dedicated lookdev scene only for a library asset with no home yet.

Locked cameras are real Unity cameras named `gauntlet_<slug>`, recorded in `cameras.md` with exact
transforms, fov and resolution — three to five, including a detail crop. They export with the level, so the
same viewpoints are available at a checkpoint. Changing the rig or the cameras mid-run is a loop card
amendment that resets the affected parts' score history.

---

## 5. Part taxonomy — pick what is in scope

Round 1 records the checklist in `progress.md`. A job takes the scene block, the asset block, or both.

### Scene parts

| Part | Owns | Exported metadata it drives |
|---|---|---|
| **Landform & terrain** | heightmap, terrain layers, splat weights, trees/details | Terrain component (**Pro-gated**) |
| **Blockout & composition** | major masses, silhouette, sightlines, framing at each locked camera | geometry |
| **Set dressing & scatter** | props, clutter, decals, LOD groups | geometry, LOD (**Pro-gated**) |
| **Materials & surfacing** | albedo/roughness/metallic/normal, texel density, wear | materials, textures |
| **Light rig** | sun (Mixed) angle + colour temp, Baked fills and practicals, shadow distance and softness | `light` components, `sunposition`, `sunrotation` — Baked lights cross as lightmaps + probes |
| **GI / lightmap bake** | lightmapper, mixed-lighting mode, resolution, bounces, denoiser, AO, UV padding | `lightmapbakemode`, `shadowmaskmode`, lightmap + shadowmask textures |
| **Light probes** | `LightProbeGroup` / APV coverage wherever dynamic objects move | `lightprobes` + `<scene>.lightprobes.bin`, `TOOLKIT.LightProbeNetwork` |
| **IBL / skybox / ambient** | skybox material or cubemap, ambient mode/source, SH, sky reflections | `skybox`, `skyreflections`, `createpolynomials`, `ambientlighting`, `ambientskymode`, `ambientskysource`, `ambientskycolor`, `ambientgroundcolor`, `ambientlightintensity` |
| **Reflection probes** | placement, resolution, box projection, intensity | `reflectionprobeintensity` |
| **Atmosphere & fog** | fog type/mode/colour/density, height fog, volumetrics | `fogtype`, `fogmode`, `fogcolor`, `fogdensity`, `fogstart`, `fogend`, `fogvolumetric`, `fogbaseheight`, `fogmaximumheight`, `fogmeanfreepath`, `foganisotropy` |
| **Image processing** | exposure, tonemapping, gamma, clear colour | `exposure`, `tonemapping`, `gammacorrection`, `imageprocessing`, `clearcolor` |
| **Post-processing volumes** | grade, bloom, vignette, DOF, AA on the camera | `TOOLKIT.PostProcessor` components (the whole colour grade baked to a LUT), camera `antialiasing` (**Pro-gated**) |
| **Navigation** | walkable surfaces, agent radius/height/slope, the toolkit **Recast** bake | `navigation.prebaked` → `scenes/<scene>.nav.bin` |
| **Physics & colliders** | colliders, rigidbodies, physics materials, triggers, vehicles (`RaycastWheel`) | node `physics` / `collision`, `TOOLKIT.RigidbodyPhysics` (**Pro-gated**) |
| **Animation & FX** | Animator controllers, particles, audio sources | `TOOLKIT.AnimationState`, `ShurikenParticles`, `AudioSource` (**Pro-gated**) |
| **Gameplay components** | TypeScript script components (e.g. the racing starter's checkpoints, track manager, kart controllers) | `extras.metadata.components` `script` entries |
| **Perf & budget** | draw calls, texture format, lightmap memory, render groups | `webptextures`, `ktxtextures`, `webplightmaps`, `ktxlightmaps`, `rendergroups`, `freezeactivemeshes`, `prewarmup`, `performancepriority` |

### Asset parts (Blender + Unity)

| Part | Owns | Where |
|---|---|---|
| **Silhouette & proportion** | primary forms, scale against reference, thumbnail readability | Blender |
| **Secondary forms** | panel breaks, bevels, boolean/remesh cleanup | Blender |
| **UVs & texel density** | unwrap, seam placement, uniform px/m, atlas packing | Blender |
| **Baked maps** | high-to-low normal and AO bakes, curvature, cavity | Blender |
| **PBR materials** | albedo, roughness, metallic, normal, AO | Blender → Unity materials |
| **Detail pass** | wear, edge damage, grime in crevices, micro-normal | Blender |
| **Topology & LODs** | tri budget, decimate chain, recalculated normals | Blender → Unity **LODGroup** (Pro-gated) |
| **Rig & skinning** | ≤ 4 influences/vertex, normalised weights, matching bone names | Blender → Unity Animator |
| **Unity assembly** | prefab hierarchy, materials assigned, colliders / physics proxies, LODGroup, Animator, Toolkit script components | **Unity** |
| **Integration** | scale, orientation, pivot, naming, `add_leaf_bones=False` | Blender + Unity importer settings |

---

## 6. Verify recipe — the round's step 4

Two modes. **Almost every round uses mode A.**

### 6.A In-loop verification — Unity snapshot (the default, every round)

#### 1. Bake

```bash
unity command bake_lighting --project-path "$PROJ"
until unity command lighting_bake_status --project-path "$PROJ" --result-only 2>/dev/null | grep -q completed; do sleep 5; done
unity command save_scene --project-path "$PROJ"
```

(`--result-only` prints the status as a JSON-encoded string — match `completed` without quotes.)

**Bake tiering is the dominant cost** now that the export is out of the loop. Converge on a **preview** tier
(low lightmap resolution, few bounces, fast/no denoiser); switch to **production** only for the final rounds
and the integration pass. Record the tier in `progress.md` and every round journal — *a preview-tier score is
not comparable to a production-tier score*, and the critic must be told which it is looking at. Skip the bake
entirely on rounds that change nothing GI-dependent (a roughness tweak, a prop move) and say so.

#### 2. Snapshot the locked camera

Render the actual camera through the actual pipeline, straight to a PNG (§ 1). No export, no server, no
browser. `capture_game_view` renders a named camera through URP; without `--save_path` it returns the PNG
inline, so decode it to wherever the evidence lives (a `--save_path` would land under `Assets/` and be imported):

```bash
unity command capture_game_view --camera gauntlet_hero --width 1920 --height 1080 \
  --project-path "$PROJ" --result-only | jq -r .base64 | base64 -d \
  > ".agents/gauntlet/<name>/evidence/round-12-p7-hero.png"
file ".agents/gauntlet/<name>/evidence/round-12-p7-hero.png"      # PNG image data, 1920 x 1080
```

> Do not hand-roll `Camera.Render()` into a `RenderTexture` from `eval`: under URP in a batch Editor that
> wrote an **all-black** frame, while `capture_game_view` of the same camera rendered the lit scene
> (verified, Unity 6000.5.10f1).

Repeat per locked camera. **Look at the image** — an empty file means no graphics device, and a sky-only
frame means the GPU Resident Drawer is on (§ 1), not a dark or empty scene.

#### 3. Collect what Unity can measure

Into `evidence/round-NN-<part>-metrics.json`, via `UnityEditor.UnityStats` after the render: `drawCalls`,
`batches`, `setPassCalls`, `triangles`, `vertices`, lightmap count and memory — and, for asset parts,
triangle/vertex counts, material and texture counts, texture memory, texel density, max influences per
vertex, whether weights normalise to 1.0, LOD chain ratios. These are **Unity-side indicators, not the
BabylonJS perf gate**; they catch a scene going wildly heavy, they do not predict browser FPS.

#### 4. Measure the part against the references (reference-match parts)

When the part is modelled from reference views, measure it at stations along its length in every judging view —
the reference's edges traced on the full-resolution image, ours from the locked-camera frame or the Blender twin's
part mask at the same scale — and write `evidence/round-NN-<part>-stations.json` with annotated images
(`critic-rubrics.md` § 1, *Station measurements*). The builder iterates on these numbers before it hands the round to
the critic; the critic verifies them.

#### 5. The overlay sheet — whole silhouette, every view, every round (modelled assets)

Stations come after the whole shape, never instead of it. From this round's locked-camera captures, build ONE sheet
that lays our outline over the reference on **every** locked view plus the whole-asset reference views (e.g. each
panel of a turnaround sheet):

```bash
overlay-sheet --pair side=reference/side.png,evidence/round-12-side.png \
              --pair front=reference/front.png,evidence/round-12-front.png \
              --pair 3q=reference/3q-01.png,evidence/round-12-3q.png \
              --out .agents/gauntlet/<name>/evidence/round-12-overlay.png
# straight views straight from the Blender twin instead:  overlay-sheet --spec refs/spec.json --model asset.blend --out …
```

It reports per-view IoU, reference-only / model-only % and the largest missing and extra regions; keep its JSON
beside the PNG. Mark views whose solved camera fails the camera-accuracy gate EVIDENCE-ONLY
(`target-images.md` § 5). Then open the sheet, every view, and write the orchestrator's whole-shape paragraph in the
round journal before the critic is spawned (`SKILL.md`, round step 4).

For modelled assets the builder's toolbox is the **`bt-blender`** skill, always at its **parity tier** (`build
--parity`, the skill's `references/parity.md`): a gauntlet scores against locked targets, so the lighter checks
of a standard build never apply here. Its construction kit (lofted rounded
sections, subdivision cages, bevels) builds the part, `blueprint` and `trace` set up the registered references and
their traced outlines, and its `overlay-sheet` (whole silhouette, every view), `coverage-check` (every reference
region owned by a part — run at decomposition), `measure_stations` (size and form), `world_gate`
(silhouette at true world scale), `review_render` (the asset at its in-game pixel height), `assembly_check` and
`qa_check` produce the round's evidence. A model that will be exported as glTF is also run through its Khronos
validation at each export checkpoint.

That is the whole in-loop verify. Seconds, not minutes.

### 6.B Checkpoint verification — export + browser (at milestones)

Checkpoints confirm the Unity→Babylon parity the loop relies on. Run one:

1. **At round 1** — calibration: proves the chain works before investing 40 rounds, and records what actually
   crosses the export boundary.
2. **At each milestone** — when a major **part group** passes: landform + terrain, blockout + composition, light
   rig + GI bake + probes, materials + set dressing, post-processing + atmosphere, gameplay components. Agree the
   milestone groups in the interview and record them in `pipeline.md`.
3. **At the end** — the integration pass (production bake).

Between milestones the loop stays in Unity. A fixed every-N cadence also exists; set it in the loop card, off by
default.

**What you export is the user's call — by prompt, or from the Unity Export buttons.**

#### Game level (the default)

```bash
unity command bt_export_level --scene Assets/Scenes/Level01.unity --geometryOnly false --project-path "$PROJ" --timeout 900
unity command bt_devserver_start --project-path "$PROJ"
jq '.scenes[0].extras.metadata
    | {license, renderpipeline, lightmapbakemode, shadowmaskmode, skybox, lightprobes, navigation,
       ambientlighting, ambientskymode, exposure, tonemapping, fogmode, sunposition}' \
  "$PROJ/Export/scenes/Level01.gltf" > evidence/checkpoint-NN-metadata.json
```

`selection == null` gates the **entire scene-metadata block** — skybox, ambient/IBL, SH, reflection probe
intensity, fog, tonemapping, exposure, gravity, navmesh, sun position: 73 keys versus a container's 23 (§10).
**Any asset in the scene ships inside this export**, with its components, lit by the baked lighting. Nothing
asset-specific is required.

#### Asset container (when you want one)

For a standalone reusable asset — a prop instantiated many times at runtime, or one shared across levels:

```bash
unity command bt_export_prefab --paths "Props/Mech" --filename mech \
  --folder "$PROJ/Export/containers" --metadata true --project-path "$PROJ"
```

`selection != null` means **no** scene metadata, `PrefabFileFormat`, and it writes straight into the folder
given with no `scenes/` subfolder. Correct for a container; wrong for anything meant to carry a scene look.

#### Either way

- **`metadata: true` is what makes the output interactive** — it emits `extras.metadata.components`. Set it
  `false` only for pure geometry or animation-only exports. Which components survive is **licence-gated**.
- Scene metadata is at `scenes[0].extras.metadata`; per-object components at
  `nodes[i].extras.metadata.components`. Neither is at the document root.
- **Always pass `--scene`** on a level export. A fresh Editor session opens the *template's* default scene
  and would silently export that one (§8.1).
- `bt_export_level` throws on `EditorApplication.isCompiling` and on `Lightmapping.isRunning`.
- `BuildProject` calls `SaveOpenScenes()` and `SaveSettings()` — **anything you toggle in memory is persisted
  to disk.** Snapshot and restore, as the shipped bridge does for `geometryOnly`.
- ⚠️ `bt_export_level` defaults to `--geometryOnly true`, which skips the web-project emit — so
  `/index.html` 404s. Run `bt_build_project` (or `--geometryOnly false`) once so the player page exists, or
  point your own BabylonJS loader at the raw `scenes/*.gltf` URL. Decide at the round-1 checkpoint and record
  it in `pipeline.md`.

| URL | Serves |
|---|---|
| `http://localhost:8888/index.html` | the generated web project, default scene |
| `http://localhost:8888/index.html?scene=Level01.gltf` | the player pointed at one scene (**file name, not a path**) |
| `http://localhost:8888/scenes/Level01.gltf` | the raw exported asset |
| `http://localhost:8888/containers/mech.glb` | an asset container written to an explicit folder |

### 6.C What the Unity snapshot cannot tell you

The honest reason checkpoints exist at all:

- **It renders through Unity's pipeline, not BabylonJS.** A URP/HDRP frame is not what the toolkit runtime
  produces. In-loop scores measure "is the Unity scene right", the correct question while authoring — only a
  checkpoint answers "does it survive export". Material translation is where an *asset* most often diverges.
- **Browser perf and load time** are unmeasurable in Unity. `UnityStats` draw calls are an indicator.
- **Console errors** in the toolkit runtime only appear in the browser.
- **Whether components actually exported** is only visible in the emitted glTF.

So: parts pass on Unity evidence for the **visual rubric**; the **perf, console, component and
export-boundary gates** are evaluated at checkpoints and at the final integration pass. A part that passed
in-loop and then fails a checkpoint gate is **reopened** — log it as a failed approach with the checkpoint as
evidence.

---

## 7. Extra critic inputs and gates

Added to the standard contract in `critic-rubrics.md`. **Which rubric applies depends on the part**: scene
parts use the scene/level rubric; asset parts judged against a locked target of the same object use the
**reference-match model rubric** with its shape caps and the shape-fidelity gate; other asset parts use the
model/asset rubric. **Which gates apply depends on the
evidence mode.**

### In-loop rounds (Unity snapshot)

**Inputs:** the Unity camera snapshot(s), the `UnityStats` metrics, **the bake tier**, the overlay sheet (modelled
assets), and the previous round's snapshot and verdict.

| Gate | Fails when |
|---|---|
| **Camera lock + frozen rig** | evidence not rendered from the `cameras.md` transforms, or the rig changed |
| **Bake tier honesty** | the journal does not state the tier, or a production score is compared to a preview one |
| **Snapshot validity** | the PNG is empty or degenerate — no graphics device, not a dark scene |
| **Component authority** | a protected `TOOLKIT.*` component reimplemented, bypassed or deleted without the replacement-evidence checklist |
| **Unity budget indicators** | draw calls / triangles / lightmap memory / tri budget past the loop card's Unity-side ceiling |
| **Engine-legal skinning** *(asset parts)* | any vertex has > 4 influences, or weights do not normalise to 1.0 |
| **Rig names** *(asset parts)* | bone names no longer match the Unity Avatar/Animator rig |
| **Transform hygiene** *(asset parts)* | scale, orientation or pivot wrong at import |
| **GUID survival** *(asset parts)* | an in-place round changed the GUID, or importer settings were reset |
| **No placeholder maps** *(asset parts)* | flat-colour or procedural-noise stand-ins for maps the target needs |

### Checkpoint rounds (export + browser)

**Additional inputs:** the exported metadata dump, the browser frame, browser perf and console log — **and
the Unity snapshot of the same camera from the same round**, so the two are directly comparable.

| Gate | Fails when |
|---|---|
| **Export boundary** | a metadata key a passed part owns is absent, default, or contradicts what the round claims it set |
| **Licence tier** | `extras.metadata.license` is not `"professional"` |
| **Right export shape** | a level export has `properties: false` (a selection was passed), or a container carries scene metadata it should not |
| **Components present** | `nodes[i].extras.metadata.components` is missing what the asset is supposed to carry |
| **Perf** | the loop card's browser FPS / draw-call / load-time budget is missed |
| **Console** | any error in the browser console |

**The Unity-vs-export gap.** A checkpoint is the only place this is visible, and it is the whole reason
checkpoints exist. With both frames of the same camera in hand, the critic must state **which side of the
boundary the gap is on**:

- *Unity frame right, browser frame wrong* → the export path or the material/metadata translation. Do not
  re-light the scene or re-model the asset. Reopen the part with the export as the named gap.
- *Both wrong the same way* → it is genuinely the art; carry on in-loop.

---

## 8. Scope the target — most of Unity crosses

The goal is parity, and most of a Unity level crosses. Volumes (grade baked to a LUT, bloom, vignette, DOF,
motion blur, film grain, lens distortion, chromatic aberration), HDRP SSAO/SSR, lightmaps in every mixed-lighting
mode, light probes, baked reflection probes, IBL, fog, terrain, Animator state machines, particles, physics and
the Recast navmesh all carry. The short list that does **not** is the Agent Reference's Unity Authoring Recipes
§22, each item with a Babylon-side substitute:
- URP renderer features (SSAO, custom passes);
- Panini projection and screen-space lens flare;
- realtime GI and realtime reflection probes;
- cookies, Timeline, VFX Graph, and trail/line renderers.

During the interview's target-reachability pass, check the target against that list:
- Something that can be *approximated* on the BabylonJS side (a baked reflection probe for SSR, a Babylon
  SSAO2 pipeline from a script component for URP SSAO) goes in **Approximable**, with that approach.
- Only what has no substitute goes in **`OUT OF REACH`**. Critics are instructed not to raise gaps against it.

A gap found at a checkpoint that none of this explains is a **toolkit parity gap**. Record it with both frames
for the toolkit instead of re-authoring the scene around it.

> The precise URP/HDRP boundary is worth **measuring on your first real export** rather than assuming. Export
> one scene with the effects you care about, dump `scenes[0].extras.metadata`, and record what actually
> landed in `pipeline.md`. Do that before finalizing the rubric for a job that leans on them.

---

## 9. Known failure modes — check these before blaming the art

| Symptom | Cause | Fix |
|---|---|---|
| Export produced geometry but no terrain / physics / LODs / components | community licence | §0 — install a valid `license.json`; the log line is `Pro Tools Disabled` |
| Snapshot PNG is empty or 0 bytes | Editor started with `-nographics` — no graphics device | copilot mode / batchmode with graphics; § 1 |
| Rounds take minutes each | exporting every round instead of snapshotting | § 6.A — export is a checkpoint, not a step |
| Scores jump around for no reason | preview- and production-tier bakes being compared | record the tier every round |
| `Lightmapping.lightingSettings is null` | programmatic scene with no LightingSettings asset | § 2, and remember `MarkSceneDirty` |
| The fix "stopped working" on the second export | `MarkSceneDirty` was missed, so the assignment never persisted | check `m_LightingSettings` in the `.unity` file |
| `A lightmap bake is in progress.` | `Lightmapping.isRunning` | poll it out before exporting |
| Exported the wrong scene | fresh session opened the template default | always pass `--scene` |
| `/index.html` 404s | `--geometryOnly true` skipped the web-project emit | § 6.B |
| Skybox/fog missing from a level export | a non-null selection made it a container | §10 — `selection == null` for a level |
| An asset is missing from the level export | it is not in the exported scene, or the wrong scene was exported | check the model root path; pass `--scene` |
| Exporter settings changed on their own | `BuildProject` calls `SaveSettings()` every run | snapshot and restore what you toggle |
| A crashed Blender round recorded as success | missing `--python-exit-code 1` | always pass all four canonical flags |
| `bpy.ops.import_scene.fbx` not found | operator names moved in 5.x | enumerate the operators in *this* build |
| Every scene reference to a model broke | wrote to a new path, or delete-then-recreate | edit in place; never remove the `.meta` |
| Model imports at 1/100 scale or on its side | FBX unit mismatch, or a generated asset's orientation | `transform_apply` after fixing scale/rotation |
| Unity Hub cannot open the project | copilot mode leaves a resident Editor holding the lock | `bt-stop-editor.sh <ProjectPath>` (§4B.3) |
| `unity command` cannot connect | Safe Mode, a sandboxed shell blocking loopback, or several Editors (`AMBIGUOUS_EDITOR`) | `unity pipeline list`; pass `--project-path`; gate on `unity command` |
| Snapshot shows only the sky | The URP GPU Resident Drawer is on | `RenderPathTools.DisableResidentDrawerReport()` (reloads the scene) — § 1 |
| A Baked light "missing" from the export | Expected — Baked lights cross as lightmaps + light probes | Nothing to fix; but its **children** were skipped too — never parent under a Baked light |
| Dynamic objects flat in the browser | No light-probe network: no active `SceneController`, ambient not Skybox, no IBL bake, or no probe group | Fix and re-bake (Recipes §5) |
| No navigation in the export | Unity's navmesh was baked, not the toolkit Recast surface | Bake `UniRcNavMeshSurface` (Recipes §12) |
