# Parity build: the measured pipeline

Load this file only for a **parity build** (`/bt-blender build … --parity`, a `bt-gauntlet` job, a spec or plan
with `proof: parity`) or for the `measure` verb. A standard build never needs it: it follows `SKILL.md` steps 1
to 4.

In a parity build the reference images are the acceptance test. Every view's silhouette, every station, corner
radius and design curve is measured and gated, on every construction pass, until the gates pass. It costs several
times a standard build, so it is run only when it is asked for.

A parity build replaces `SKILL.md` steps 1 to 4 with steps 1 to 6 below. The construction kit and its API
(`SKILL.md` step 3), QA (step 5), export (step 6), the traps (step 7), the conventions and the tool launcher are
the same in both tiers and stay in `SKILL.md`.

**Coming from a standard build.** The brief, `refs/spec.json`, `refs/traces.json` and the build script carry
over. Parity adds the view-consistency check, the blueprint, the design curves, the stamps and the gates; the
build script gains `kit.load_blueprint`, curve reads and `kit.stamp_traces`.

Work through scripts saved to disk (`build_<asset>.py`). Save the .blend after every step and keep each tool's
JSON as evidence.

---

## 1. Asset brief (full)

Write the standard brief (`SKILL.md` step 1), then add:
- every dimension marked *measured* (from which view) or *inferred*;
- each view: orthographic or perspective, and what it can and cannot show;
- the form language of each primary mass read from the highlights, with a radius: "rounded, about 4 cm shoulder
  radius" or "faceted, crisp edges", never just "hard surface";
- everything no view shows, with the assumption made;
- later: the view decisions of step 2, the blockout's object list of step 4, and every decision that settles a
  measurement.

## 2. References and the view-consistency check

1. Put the straight views in `refs/` and write `refs/spec.json` (format below) with `pixels_per_metre` and
   `origin_pixel` for each view, plus `"known_dimensions": {"x": ..., "y": ..., "z": ...}` from the brief.
2. Run `view-consistency --spec refs/spec.json`. It compares every pair of views that share a world axis, grades
   the size difference like a station, flags views whose ends disagree by more than `--registration-tolerance`
   (1 cm; usually a wrong origin pixel), and checks the known dimensions.
3. Any WRONG pair must be settled before fitting: fix a registration, or decide which view wins on that axis and
   write the decision and the reason into the brief. Fitting a model to views that disagree makes every station
   argue with another one.

## 3. Blueprint and trace: mandatory before any geometry

Model ON the references, never from numbers typed from them. Professionals set the views up as blueprints at real
scale, trace the outlines and build the surfaces on the traced curves. Here that is two tools and a stamp:

1. `blueprint --spec refs/spec.json --out blueprint.blend`. Every view becomes an image plane in its own view plane,
   at the exact scale and position of its registration, behind the subject, low opacity, visible only in its own
   axis-aligned view. Each view gets an orthographic camera, and a wire box marks the known dimensions. The build
   script starts with `kit.load_blueprint("blueprint.blend")`. With `--model asset.blend` it also writes
   `blueprint_<view>.png`, the model drawn over each reference at world scale.
2. `trace --spec refs/spec.json --out refs/traces.json [--curves refs/curves.json]`. It writes every view's outline,
   in pixels and in world metres on the view plane, and `trace_<view>.png` previews. Pick the design lines in pixels
   in `curves.json` (top line, shoulder line, plan edge, a flank's crease), and pair a curve with a second view for
   3D points (format in the tool's `--help`). Check the previews: a traced outline that misses the subject is fixed
   here (crop, `background_tolerance`), never later in the model.
3. The build script reads `traces = kit.load_traces("refs/traces.json")`. Blockout sections, loft stations, cage
   design lines and tube paths come from `traces.curve(name)` and `traces.outline_boundary(view, axis, value,
   side)`, never from hand-typed tables. The TraceSet records every curve and view the build reads, and the same
   build script stamps what it built: `kit.stamp_traces(parts, "refs/traces.json",
   curves_used=traces.accessed_curves)`. The stamp holds the file's SHA-256 and that provenance.
4. Put `"require_traces": "traces.json"` in the spec, and `"trace_adherence": {"Shell": ["side_top",
   "plan_edge"]}` for the curves each part must follow. From then on `world-gate` and `measure-stations` run the
   **trace gate**, and it passes only when both halves pass:
   - **stamps**: every measured part carries the current file's stamp (re-tracing makes old stamps stale). A
     stamp with no recorded curves is reported as *attestation only*, and fails when the spec lists
     `trace_adherence`; so does a stamp that does not record a curve the spec makes that part follow.
   - **adherence**: the stamped geometry follows the traces. In every traced view the parts' silhouette, rendered
     through that view's registration, is compared with the traced outline both ways; any stretch longer than
     5 px farther than 3 px from it fails, reported as image column / row ranges and world ranges. Every curve
     in `trace_adherence` is sampled and measured to the surface of the parts that list it (BVH): it fails when
     fewer than 95 % of its points lie within 5 mm. List a curve under every part it runs over.
   `trace-adherence --spec refs/spec.json --model asset.blend` runs the same gate on its own (it measures even
   unstamped parts) and writes `adherence_<view>.png`: the traced outline coloured by distance (green within
   tolerance, yellow at it, red at twice it) over the model boundary in blue.

**A stamp is written only by the build code, from the traces it consumed.** A gate refusal is never answered by
stamping (a separate stamping script, re-stamping every mesh, stamping parts typed from constants): fix the build
so the refused parts come from the traced curves. A stamp without the geometry behind it fails adherence anyway,
and a critic treats a stamp written outside the build as a gate FAIL.

**Parts and coverage.** When the asset is built as parts (body, nose, flanks, pods), draw each part's region on
the whole-asset references in `coverage.json` and pass `coverage-check --reference refs/left.png --reference
refs/top.png --parts coverage.json --out coverage.png` (99 % of the silhouette by default) before building. Its
unclaimed regions are the parts nobody was going to build.

## 4. Blockout of the whole silhouette, then the primitive gate

Block the WHOLE asset first: every primary mass at its traced size, on the traced curves, with the kit's lofts,
spins and tubes (coarse: 3 to 5 stations, 2 segments per corner). No region of any view may be left for later. Run
`overlay-sheet --spec refs/spec.json --model blockout.blend --out blockout_sheet.png --min-iou 0.85`, `world-gate
--min-iou 0.85` and `review-render`. The blockout passes when every view's IoU is at least 0.85, the sheet shows no
large missing (red) or extra (blue) region in any view, and the proportions read right.

**Gate: no new primitives after the blockout.** Record the blockout's object list in the brief. From here on,
objects are only refined (more stations, radii, cages, bevels, details on existing parts). A new object needs a
line in the brief that says what it is and why the blockout missed it. Piling primitives onto a failing shape
hides the real error. Re-measure instead.

## 5. Construction on the traces

Build with the kit exactly as `SKILL.md` step 3 describes (the form table, the kit API, the modifier order). A
parity build script differs in three lines: it loads the blueprint, reads design curves as well as outlines, and
stamps what it built:

```python
import construction_kit as kit           # run with: node <skill>/scripts/bt-blender.mjs run build_asset.py

kit.clear_default_scene()                 # --factory-startup loads a default Cube; never measure it
kit.load_blueprint("blueprint.blend")     # the references at world scale (helpers start with "_")
traces = kit.load_traces("refs/traces.json")
stations = []
for y in station_positions:               # wherever the traced outlines change
    width = 2 * traces.outline_boundary("top", "y", y, "max")
    height = traces.outline_boundary("left", "y", y, "max")
    stations.append((y, kit.rounded_section(width, height, 0.08, 0.03, segments=6)))
shell = kit.loft("Shell", stations)
kit.shade_smooth(shell, design_line_edges=cap_rims)
kit.stamp_traces([shell], "refs/traces.json", curves_used=traces.accessed_curves)
```

Corner radii come from step 6's measurements, not from the eye: width from the top view, height from the side
view, corner radii from the front view.

## 6. Measure

Run these after EVERY construction pass. Judge the whole shape in every view on the overlay sheet before any
detail, then fix the worst WRONG station first:

- **Whole silhouette, every view**: `overlay-sheet --spec refs/spec.json --model asset.blend --out sheet.png`
  (or `--pair name=reference.png,capture.png` for captures from the game's locked cameras, perspective included).
  Each tile shows the reference outline (amber) and the model outline (cyan), missing regions in red and extra
  regions in blue, with IoU, reference-only and model-only percentages and the largest missing / extra regions.
  A big red blob is a region nobody built: fix it before touching anything smaller.

- **Stations**: `measure-stations --spec refs/spec.json --model asset.blend`. Each station's silhouette extent is
  graded **MATCH** (<= 3 % or <= 1 cm), **CLOSE** (<= 6 %) or **WRONG** (> 6 %). MISSING means one side has no
  silhouette there. Exit 1 while any station or corner is WRONG or MISSING. The evidence image puts reference,
  model and overlay side by side, with station lines coloured by grade.
- **Corner radius**, graded within 15 %. On reference images and `frame` captures, by circle fit: the flats
  beside a corner are fitted as lines, the outline points more than 1 px off both flats form the arc, and a Kasa
  fit refined by Gauss-Newton gives the radius. On the model, by **equal depth**: the distance d from the flats'
  corner to the section gives r = d / (1 / sin(a / 2) - 1), because a subdivided corner is not a circle (a 0.05 m
  corner read 0.0499 by equal depth, 0.0449 by circle fit). The report keeps both (`model_radius_method`,
  `model_circle_fit_radius_m`). Ask for corners in the spec (`"corners": [{"name", "quadrant", "region"}]`).
- **Shading continuity**: the largest dihedral across smooth edges of the evaluated mesh (`--max-dihedral`, 20
  degrees), plus luminance ramps across rolls (`"ramps"`). A ramp that steps in one pixel is a crease where the
  reference rolls.
- **World-scale silhouette gate**: `world-gate --spec refs/spec.json --model asset.blend`. IoU per view (pass at
  `--min-iou` 0.9), reference-only and model-only percentages, band-by-band width differences and registration
  (size ratios and centre offsets in metres), with a diff image.
- **In-game review render**: `review-render --model asset.blend --out review --pixel-height <px>` (or
  `--distance <m> --fov <deg>`, `--screen-height` 1080). It renders the clay / parts / wire contact sheet and the
  asset at its real on-screen height, with a 4x enlargement. Judge the hero features at that size. Detail that
  does not survive there belongs in the texture.

Grade honestly. Never move a reference registration or a station to make a number pass. Fix the model, or record
the decision in the brief.

Then QA and export: `SKILL.md` steps 5 and 6.

## Research in a parity build

The Agent Reference's research rule applies in full. A flaw that survives one fix round (the same station still
WRONG, the same shading artefact) is a research trigger: stop patching, research how professional technical
artists solve that exact problem, write the findings with their sources to `research/<part>-<topic>.md`, add the
adopted technique as a numbered rule in `research/ADOPTED.md`, and rebuild the part with it. The technique stays
only if the measurements then show the part matching.

---

# Parity fields of the stations spec

The base spec (views, registration, `crop`, `background_tolerance`, `frame`) is in `SKILL.md`. A parity build
adds:

```json
{
  "model": "asset.blend",
  "objects": ["Shell"],
  "known_dimensions": {"x": 0.46, "y": 1.0, "z": 0.30},
  "require_traces": "traces.json",
  "trace_adherence": {"Shell": ["side_top", "plan_edge"]},
  "trace_tolerance_px": 3, "trace_curve_tolerance_m": 0.005,
  "views": [{
    "name": "front", "view": "front", "image": "front.png",
    "pixels_per_metre": 1000, "origin_pixel": [400, 450],
    "crop": [0, 0, 800, 500], "background_tolerance": 0.08,
    "frame": "captures/front.png",
    "stations": {"axis": "z", "count": 6, "positions": [0.12]},
    "corners": [{"name": "shoulder", "quadrant": "top_right", "region": [520, 180, 700, 330]}],
    "ramps": [{"name": "roll", "axis": "z", "position": 0.25}]
  }]
}
```

- `stations.axis` is one of the view's two image axes; each station measures the silhouette across it.
- `frame` (optional) replaces the model render with a capture from the game's own locked camera. Use it to judge
  the asset where it is actually seen.
- `require_traces` (set once the traces exist): `world-gate` and `measure-stations` run the trace gate first and
  fail, without measuring, while any measured object lacks a `bt_traces` stamp matching that file's current
  SHA-256 (`kit.stamp_traces`), or while the stamped geometry leaves the traced outlines (step 3). The message
  names the unstamped, stale and attestation-only parts and the off-trace regions; the gate's report is
  `trace_gate` in the tool's JSON, with the adherence evidence images in the tool's evidence folder.
- `trace_adherence` (optional): {part: [curve names]}, the design curves each part's surface must follow (a curve
  is measured against every part that lists it). With it, attestation-only stamps fail. Parts not listed are
  checked against the outlines only.
- `trace_tolerance_px` / `trace_curve_tolerance_m` (optional): the gate's outline tolerance (default 3 px) and
  curve-to-surface tolerance (default 0.005 m); `trace-adherence` options override them.
- `world-gate` also runs on a single view without a spec:
  `--image --view --pixels-per-metre --origin-pixel [--crop]`.

# Parity limits

- A trace stamp is an attestation; only the adherence half of the gate measures it. A stamp is written only by the
  build code from the traces it consumed; a gate refusal is never answered by stamping: fix the build. Adherence
  sees the outer outline in each straight view and the listed curves, so a wrong surface that no view's outline
  and no listed curve crosses (a dent in the middle of a panel) still needs `measure-stations` and zebra checks.
- Trap, confirmed on Blender 5.3.0: a part typed 2 cm off over a quarter of its length, stamped by a separate
  step, passed a stamp-only gate. Adherence fails it (17 mm, the stretch y -0.60 to -0.34 m reported), which is
  why the trace gate measures adherence too.
