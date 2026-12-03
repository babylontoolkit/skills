# Critic Contract, Rubrics and the Stall Ladder

The critic is the only thing standing between a gauntlet and a builder that grades its own homework.
This document defines exactly what a critic receives, what it must return, and how the loop reacts.
`SKILL.md` § *The Round Protocol* step 5 is the entry point; everything below is the detail.

---

## 1. What a critic receives — and what it must never see

A critic is a **fresh-context subagent**. It gets a fixed input set:

| Input | Why |
|---|---|
| `loop-card.md` | the objective, the bar, the success condition |
| `user-directions.md` — the **whole file, verbatim** | the user's own words; the *User directions* gate |
| The `research/ADOPTED.md` rules that govern the part, verbatim | the *Adopted techniques* gate |
| The part's entry from `progress.md` | what this round was trying to fix |
| `reference/` — the target image(s) for this part's camera | the bar, as pixels |
| `evidence/round-NN-<part>-<camera>.png` | our current result, from the **locked camera** |
| `evidence/round-NN-<part>-metrics.json` | FPS, draw calls, console errors, load time, export metadata |
| `evidence/round-NN-overlay.png` + `.json` *(modelled assets)* | the whole silhouette over the reference in every locked view and the whole-asset views, per-view IoU, largest missing / extra regions |
| `coverage.json` + its `coverage-check` result *(modelled assets)* | the *Coverage* gate |
| The **previous round's** screenshot and verdict for this part, when one exists | so scores are comparable and regressions are visible |
| `components.md` when it exists | component-authority enforcement |
| `cameras.md` | to confirm the evidence was shot from the locked transform, and each solved view's residual (*Camera accuracy*) |
| The pipeline's extra criteria (see the pipeline reference for the deliverable kind) | export boundary, GUID survival, etc. |

**Reference first — before it opens any evidence.** The critic studies the target views that judge the part, at full
resolution, and writes a **DEFINING FEATURES** list: the part's outline in each judging view, its proportions, and
every signature feature with its shape, position, size and orientation, in measurable terms (pixels on the named
reference, angles, ratios). It also states each surface's **form language** — rounded and flowing (edges rolling
over a radius, highlights sweeping continuously), faceted (flat planes meeting at crisp creases), or a mix with named
crisp lines — read from the highlights and shading, not only the outline. Labelling a rounded surface "faceted" sends
every later round building the wrong form. The list is fixed before the critic sees our result or the previous verdict, so it can
only be anchored to the target. The critic then compares each feature against the evidence, view by view, at the same
scale (its own crops and overlays — the builder's overlays are a convenience, not the judgment), and marks it MATCH,
CLOSE (right shape, small offset — say how much) or WRONG/MISSING. It judges the target image itself, never a previous
verdict's description of it.

**Whole shape first — after DEFINING FEATURES, before any crop or detail score.** For a modelled asset the critic
opens the overlay sheet and answers, for **every** locked view and every whole-asset reference view, one line:
*does the whole shape match?* — `yes` / `no`, the view's IoU, and its largest missing and extra region (where, and %
of the reference silhouette). `yes` needs IoU ≥ 0.90 **and** no single missing or extra region over 1 % of the
reference silhouette's area (a loop card may tighten both); anything else is `no`. A view marked EVIDENCE-ONLY
(*Camera accuracy*, below) is reported but neither scores nor caps. **Any `no` caps the part at 5.0 / 10 and makes
the silhouette in that view GAP 01**, whatever the crops, stations or materials show. Close-up and station scoring
come only after this step — a part can measure well at every station and still be the wrong overall shape. A round
with no overlay sheet fails the *Shape fidelity* gate.

**Station measurements — measure, never eyeball.** The Agent Reference's Blender guide (`unity-blender-cli.md`
§ 8.4b) makes station measurement the method for any model built from reference images; the loop adds that the
critic re-checks the numbers. When a part is modelled from a set of reference views, every round's evidence includes the part measured at **stations** along its length in every judging view: width in the front
and top views, height and thickness in the side view, depth where a view shows it. Each station gives reference
against ours at that view's own scale, with the delta in pixels, metres and percent, and the station lines drawn on
both images (`evidence/round-NN-<part>-stations.json` + `round-NN-<part>-stations-<view>.png`). Whole-silhouette IoU
cannot replace this: a part can sit in the right place, be 15 % too fat, and still score a good IoU. Stations
measure **form** as well as size: at two or three stations per part, also measure the cross-section's corner radii
and judge whether the shading rolls continuously or breaks into flat facets. A part that is rounded in the reference
and blocky or faceted in ours is a WRONG defining feature, whatever its widths measure. Grade each
station **MATCH** ≤ 3 % (or ≤ 1 cm), **CLOSE** ≤ 6 %, **WRONG** > 6 %. A WRONG station is a WRONG defining feature
(the outline of that view), and missing station evidence fails the shape-fidelity gate. Where two reference views
genuinely disagree, grade that dimension against the split the loop recorded, not against either view alone.

**It must never see:** the builder's rationale, its chain of decisions, its summary of what it did, its
own claim of success, or the round journal's narrative. The critic grades pixels, numbers and behaviour —
never effort or intent.

> If the host has no subagent tool, the critique step still runs, but under the same discipline: look only
> at the inputs above. Say `no subagent tool available` plainly in the round journal.

---

## 2. What a critic must return

### 2.1 A scored rubric — the same axes every round

Fractional scores allowed. The axes depend on the deliverable kind; the pipeline reference names which
table applies.

**Scene / level / in-game visual rubric** — for `web-game` jobs and for **scene parts** of a `unity` job (lighting, GI, IBL, probes, atmosphere, composition, set dressing) — **10 points**:

| Axis | Points | What it covers |
|---|---|---|
| **Composition** | 0–2 | Camera, framing, layout. Position and scale of every major element vs. the target. Silhouette of the scene as a whole. |
| **Lighting & Atmosphere** | 0–3 | Colour palette, exposure, contrast, shadow shape and softness, bounce/GI, ambient, fog and depth cueing, reflections, glow. Is the scene too dark or too bright vs. the target? |
| **Materials & Surfacing** | 0–2 | Every surface: albedo, roughness, metallic, normal detail, translucency, wetness. Nothing blocky, plasticky or fake unless the target is too. |
| **Detail & Density** | 0–2 | Set dressing, clutter, wear, edge damage, decals, scatter, small-scale variation. Does the frame hold up under a fine-toothed comb? |
| **Motion & Life** | 0–1 | Animation, wind, particles, flicker, ambient movement. Score `n/a` and redistribute to Detail when the part is genuinely static. |

**Reference-match model rubric** — the default for **asset parts judged against a locked target of the same object**
(a turnaround, orthographic views, a product shot): fidelity to the target dominates, because a part with the wrong
shape must never score near a pass on the strength of clean topology or materials — **10 points**:

| Axis | Points | What it covers |
|---|---|---|
| **Shape Fidelity** | 0–4 | Outline and proportions in **every** judging view (camera-solved views included), and every DEFINING FEATURE's shape, position, size and orientation against the target. |
| **Surface & Material** | 0–2 | Material separation and read, roughness/metal, normal detail, seams, no stretched UVs. |
| **Detail Density** | 0–2 | Panel lines, bevels, small forms, wear — where the target has them. |
| **Topology & Efficiency** | 0–1 | Triangle budget, clean normals, LOD chain. |
| **Integration Readiness** | 0–1 | Scale, orientation, pivot, naming, skinning hygiene. |

**Shape caps (mandatory, this rubric):** any DEFINING FEATURE WRONG/MISSING in any judging view → Shape Fidelity
≤ 2.0 and the **total ≤ 6.5**, whatever the other axes earn; two or more → total ≤ 5.5; the whole shape `no` in any
scored view (§ 1, *Whole shape first*) → **total ≤ 5.0**.

**Model / asset rubric** — for **asset parts** of a `unity` job with no same-object target (an original asset judged
against a mood or style target) (an individual model: silhouette, UVs, bakes, materials, topology, rig) — **10 points**:

| Axis | Points | What it covers |
|---|---|---|
| **Silhouette & Proportion** | 0–2 | Read at thumbnail size; proportions against the target and against real-world reference. |
| **Surface & Material** | 0–3 | PBR maps, roughness variation, normal/AO detail, texel density, seams, no stretched UVs. |
| **Detail Density** | 0–2 | Panel lines, wear, bevels, small forms. Detail where the eye goes, not uniformly smeared. |
| **Topology & Efficiency** | 0–2 | Triangle budget, sensible edge flow, LOD chain, no n-gons where they matter, clean normals. |
| **Integration Readiness** | 0–1 | Scale, orientation, pivot, naming, ≤ 4 influences/vertex and weights normalised for skinned meshes. |

### 2.2 A full, prioritized gap list — not one gap

**This is the single most important change from earlier versions of this skill.** The critic returns
**every** gap it can find, ordered most-impactful first, each one actionable:

```
GAP 01  [Lighting]  Key light is ~40° too high and far too neutral. Target has a low
                    warm sun (~12° elevation, ~3200K) throwing long shadows across the
                    courtyard from camera-left. Fix: rotate the directional light to
                    (12, -145, 0), set colour to #FFB870, intensity ~2.4, re-bake.
GAP 02  [Materials] Cobblestones read as flat plastic — no normal map bound and roughness
                    is uniform 0.5. Fix: bake or generate a normal + roughness pair,
                    roughness range 0.35–0.8 with dirt in the crevices.
GAP 03  [Detail]    Target has standing water and wet edges along the gutters; ours is
                    bone dry. Fix: add a wetness mask ...
...
```

Rules the critic must follow:

- **Be nitpicky and precise.** A gigantic list is correct when the product is nowhere near the target.
- **Never write non-actionable feedback.** "This tree looks fake" is banned. Name *what* creates the
  impression and *how* to fix it: "the trunk has no bark normal map and the canopy is a single opaque
  card — swap to layered alpha-tested branch planes with a translucency map."
- **Say when something needs to be thrown away.** If the model, layout or lighting rig needs a full
  redesign, say so. Do not sugarcoat and do not settle.
- **Order a model's gaps by the fix order, then by impact.** For a modelled asset the fixes land in this
  order, because each step changes what the next is judged on: **camera → silhouette → form (blockiness,
  rounding) → materials → lighting → features → micro-detail.** A materials gap never outranks an open
  silhouette or form gap.
- **Name primitive soup.** A model that reads as an assembly of boxes, cylinders and spheres, with new
  primitives added after the blockout where the target shows one continuous surface built by loft, spin,
  subdivision or a bevelled section, is a form gap even when every measurement passes. Say which surfaces
  should be one continuous build and with which technique.
- **Show differences in colour.** For silhouette and form gaps, the critic's own evidence includes a coloured
  difference overlay (reference-only pixels in one colour, ours-only in another) and a zoomed crop at the
  station, so the builder sees exactly where and by how much.
- **Stay inside the reachable set.** The loop card's `OUT OF REACH` list names things the pipeline
  physically cannot deliver (§ target-image reachability in `SKILL.md`). Do not raise gaps against those.

The **top gap** — `GAP 01` — is what gets recorded in `progress.md` as the named gap for the round, and is
what the stall ladder watches. The rest of the list stays in the round journal and is the builder's queue.

### 2.3 Hard gates — pass/fail, never scored

Scores can be gamed; gates cannot. **A part PASSES only when the rubric score meets the loop card's
threshold AND every gate passes.**

| Gate | Fails when |
|---|---|
| **Perf** | the loop card's FPS / draw-call / load-time / memory budget is missed |
| **Console** | any error in the browser console (warnings are reported, not fatal, unless the card says otherwise) |
| **Component authority** | a protected `TOOLKIT.*` component was reimplemented, bypassed or deleted without the full replacement-evidence checklist in the round journal |
| **Coding practices** | any code the round created or changed breaks the Agent Reference's **Coding Practices — ENFORCED**: TypeScript or JavaScript that is not clean and professional (needless `any` or loose typing, code converted to the other language unasked), one- or two-letter or obfuscated names (outside the allowed loop counters, axis/`uv` names, toolkit aliases and names that bind to exported data), dead code or leftover `console.log`, or code a developer new to the project could not read and maintain. **JSDoc never fails this gate**: list missing or thin JSDoc as a low-priority entry in the gap list. Quote the offending lines |
| **Game UI performance** | any HUD, overlay or GUI the round created or changed breaks the Agent Reference's **Game UI Performance — ENFORCED**: a per-frame value (speed, RPM, needles, timers, bars, markers) set through React state, props, context or a store, or posted on the EventBus per frame; a state setter, `dispatch(` or `EventBus.PostMessage(` inside `requestAnimationFrame`, a frame-loop hook, a render observable or `update()`; `width` / `height` / `top` / `left` / `innerHTML` / SVG geometry written per frame or layout read in the loop; a Babylon GUI control assigned every frame without a changed-value check; a frame loop on a menu, splash, preloader or landing page, or driving motion CSS could do (a real-time hero that pauses off-screen and at rest is allowed); a HUD loop still writing while its HUD is hidden or the game is paused. Quote the offending lines |
| **User directions** | the round breaks any line of `user-directions.md` still in force (not superseded), or a brief carried a summary instead of the whole file — quote the line |
| **Adopted techniques** | a `research/ADOPTED.md` rule that governs the part has no evidence in the round that it was followed — fail with the rule number (`R4`) |
| **Shape fidelity** *(reference-match parts)* | any DEFINING FEATURE is WRONG/MISSING in any judging view, any station measurement is WRONG (> 6 %), or the round has no station evidence or no overlay sheet — a part with the wrong shape cannot pass, whatever it scores |
| **Coverage** *(modelled assets)* | `coverage.json` is missing or older than the current decomposition, or `coverage-check` reports a reference silhouette region that belongs to no part |
| **Camera accuracy** *(solved views)* | a view was scored whose solved camera has no recorded residual in `cameras.md`, or whose residual is over the threshold (`target-images.md` § 5) — that view is EVIDENCE-ONLY until re-solved |
| **Assembly** *(modelled assets)* | a part floats, leaves a visible gap, or is not attached where the target shows it joined — measured by the `bt-blender` skill's `assembly_check`, never by eye alone |
| **Asset QA** *(modelled assets)* | the `bt-blender` skill's `qa_check` reports an error the round introduced: z-fighting, inside-out or inconsistently wound faces, overlapping UVs where unique UVs are required, wrong texture colour space, more than four bone influences, empty material slots |
| **Camera lock** | the evidence was not captured from the transform recorded in `cameras.md` |
| **Pipeline gate** | whatever the deliverable kind's pipeline reference declares (export-boundary integrity, GUID survival, licence tier …) |

### 2.4 The verdict line

```
PART: P3 Level lighting & atmosphere
WHOLE SHAPE: n/a (scene part) — modelled assets: one line per view, e.g. side NO (0.86, nose missing 4.1 %)
SCORE: 6.5 / 10   (Comp 1.5 · Light 1.5 · Mat 1.5 · Detail 1.5 · Motion 0.5)
PREVIOUS: 5.0 / 10 (round 09)
GATES: perf PASS · console PASS · authority PASS · camera PASS · export PASS · directions PASS · adopted PASS
VERDICT: FAIL
TOP GAP: GAP 01 — key light elevation and colour temperature
REGRESSION: none
```

---

## 3. Continuity between rounds

The critic is fresh-context, but it is **not** memoryless about the score. It always receives the previous
round's screenshot and verdict for that part, with this instruction:

> Score first from your own reference-first comparison; only then read the previous verdict and explain any
> difference from its score. Maintain consistency with the prior judgment — the same axes, the same standards, so the
> two scores are comparable. Do not feel obliged to match or increase the score. **If the product regressed, score it
> worse and say what regressed.**

Without this, round-over-round scores are not on the same scale, and the no-improvement counter in
`progress.md` measures nothing.

---

## 4. The stall ladder

**Research trigger — earlier than the ladder.** When a gap the critic named in one round is still in the next
round's gap list, it has survived a fix round. Before the builder touches it again, it researches how professional
technical artists handle that situation; for Blender or Unity work that means Blender and Unity technical artists.
The research is a thorough web search across several independent professional sources (official manuals,
artist and studio breakdowns, Polycount, 80.lv, GDC talks, technical-artist write-ups). The builder writes the
findings with their sources to `.agents/gauntlet/<name>/research/<part>-<topic>.md`, and the next round adopts the
technique, rebuilding rather than patching. Its journal names the research note and the technique used. A builder
unsure how to approach a part at all researches the same way before its first round. Research never overrides the
references: the technique stays only if the critic's measurements then show the part matching.

**Research accumulates in a ledger.** The note's adopted techniques become numbered rules in
`research/ADOPTED.md` (`workspace.md`) the same round — rule, source note, sources, date, the parts it governs. A
new note adds or amends rules; it never replaces earlier ones, and a rule leaves only by a dated amendment giving the
reason and evidence. Builder briefs quote the rules that govern the part; the *Adopted techniques* gate checks them.
For a part modelled from reference images the ledger starts with the professional base method — blueprint setup,
traced outlines, whole silhouette first (bt-blender's `blueprint`, `trace`, `overlay-sheet`); later research
refines it, never drops it.
Trace evidence is the `trace-adherence` evidence, never the stamp: a trace stamp written outside the build (a
separate stamping step, or after a gate refusal) is an *Adopted techniques* gate FAIL, and the critic reads the
trace gate's adherence results (`adherence_<view>.png`, off-trace stretches, curve shares) to judge "built on the
traces".

Repetition without a changed strategy is a boundary event, not persistence. Two tiers, both with concrete
triggers, both checked in the round protocol's gate check.

### Tier 1 — STALL APPROACHING

Fires when **either** is true for a part:

- the best score for that part has not improved by **≥ 1.0 point in 2 rounds**, or
- the critic has named the **same top gap twice in a row**.

Response — **incremental tweaks are forbidden for the next round on that part.** Step back and look for the
architectural cause: the assets are simply not good enough; the lighting rig is wrong in kind, not degree;
the camera is in the wrong place; the layout does not match the target's structure; the material system
cannot express what the target shows. Make **one dramatic change**, grounded in the research note for that gap (the research trigger above has always fired by now), and record it in the round journal as:

```
STRATEGY: <what is being thrown away and what replaces it>
```

The swing throws away the **build**, never the method: `research/ADOPTED.md`, `user-directions.md` and the
overlay discipline carry over unchanged. A "start over" brief that drops an adopted rule fails the *Adopted
techniques* gate unless the ledger carries a dated amendment retiring it, with evidence.

### Tier 2 — STALLED

Fires when the Tier 1 architectural swing scored **the same or worse**.

Response — **stop. Do not spend another round guessing at a different dramatic change.** Park the job,
write the status, and escalate to the user with:

- the target image and the two most recent evidence screenshots side by side, with the latest overlay sheet (every view),
- the standing gap list,
- what the architectural swing changed and what it scored,
- a specific question: is the current state good enough, or is something fundamental wrong with the target?

Record both tiers in `progress.md` under `Budgets:` as `stall: none | approaching | stalled`.

---

## 5. The integration critic

Run once, when the success condition is met, before reporting DONE. Fresh context, sees the whole artifact
end to end rather than one part. Local quality can rise while the whole becomes inconsistent — this is the
pass that catches it.

It checks: consistency of lighting and material language across parts, seams and transitions, whether the
sum still answers the loop card's OBJECTIVE, and every hard gate measured on the complete artifact rather
than per part. It returns the same rubric + gap list shape. A FAIL here reopens the parts it names.
