# The Gauntlet Workspace — resumable state

This is what makes the loop resumable days or weeks later: **nothing the loop needs lives in the
conversation — it all lives in files.** A brand-new session with zero context reads the workspace and knows
exactly where it was.

**One folder per gauntlet job.** `.agents/gauntlet/` is just the container; every job owns a self-contained
`.agents/gauntlet/<name>/` workspace, so any number of gauntlets — even for the same project — can run, park and
resume independently.

```
.agents/gauntlet/
├── cod-fps/                 # one gauntlet job
│   ├── loop-card.md         # The filled template — the loop's constitution:
│   │                        #   DELIVERABLE KIND, DELIVERABLE, OBJECTIVE,
│   │                        #   REFERENCE/BENCHMARK, RUBRIC + PASS THRESHOLD,
│   │                        #   OUT OF REACH, SUCCESS CONDITION, BOUNDARIES.
│   │                        #   Written once after the interview; the loop never edits it.
│   │                        #   A deliberate change is an AMENDMENT, appended and dated.
│   ├── brief.md             # Full interview answers (genre, camera, physics, assets,
│   │                        #   target FPS, scope cuts, ESM/UMD, ...).
│   ├── user-directions.md   # Every direction the user gives about the job, word for word,
│   │                        #   recorded before acting on it. Append-only — format below.
│   ├── cameras.md           # The LOCKED capture cameras — name, exact transform, fov,
│   │                        #   resolution, and which target image each one pairs with;
│   │                        #   solved cameras also record their residual (target-images.md § 5).
│   │                        #   Evidence not shot from these is inadmissible.
│   ├── coverage.json        # Modelled assets: each part's region on the whole-asset
│   │                        #   reference views — format below. Passes coverage-check.
│   ├── research/            # <part>-<topic>.md research notes, plus ADOPTED.md — the
│   │                        #   cumulative ledger of adopted techniques (format below).
│   ├── components.md        # Component inventory of supplied interactive GLTF/GLB
│   │                        #   assets (protected TOOLKIT.* / project PROJECT.* /
│   │                        #   authoring-only) — written in round 1, read on resume.
│   │                        #   Only exists when supplied assets carry component metadata.
│   ├── pipeline.md          # Pipeline state for the deliverable kind: project paths,
│   │                        #   Unity project root, licence tier, capture mode, bake tier,
│   │                        #   checkpoint cadence + last checkpoint round, dev-server port,
│   │                        #   .blend/FBX paths. Written round 1, re-verified on every
│   │                        #   resume (a resident Editor does NOT survive a pause).
│   ├── progress.md          # THE resume file — format below.
│   ├── rounds/
│   │   ├── round-01.md      # Append-only per-round journal: what was built, the critic's
│   │   ├── round-02.md      #   score + FULL gap list, gates, STRATEGY lines, evidence links.
│   │   └── ...
│   ├── reference/           # The bar: target.png (+ per-camera targets), user-supplied
│   │                        #   screenshots/clips. LOCKED at round 1.
│   └── evidence/            # Our side of the A/B: round-NN-<part>-<camera>.png,
│                            #   round-NN-<part>-metrics.json, exported-metadata dumps,
│                            #   round-NN-overlay.png + .json (modelled assets, every round).
└── racing-demo/             # another job, fully independent — same layout
    └── ...
```

## `progress.md` format

```markdown
# Gauntlet Progress
Name: cod-fps
Kind: web-game | unity
Template: gauntlet | bounded
Round: 12 (total, cumulative across all sessions)
Budgets: rounds 12/40 · no-improvement streak 0/3 · stall: none · bake tier: preview · last checkpoint: round 1

## Parts
- [x] P1 Movement & player controller — passed round 4 (9.0/10, gates all PASS)
- [~] P2 Weapon hands & viewmodel — attempt 3/5 · best 6.5 (round 9) · last 6.5 (round 11)
      top gap (round 11): "hand anatomy — thumb wrap and knuckle spacing vs reference/weapons-01.png"
      failed: "PBR metallic-only pass" (round 7 — 4.0; critic: plastic-looking; evidence/round-07-p2-hero.png)
      failed: "baked AO decals" (round 9 — 6.5; critic: anatomy still off vs reference/weapons-01.png)
- [ ] P3 Level lighting & atmosphere
- [ ] P4 Enemy AI & combat feel

## NEXT ACTION
Round 13 — P2: STALL APPROACHING (same top gap twice). Incremental tweaks are forbidden.
Replace the hand mesh outright rather than re-texturing it: re-source or re-model the
viewmodel hands, then re-capture evidence at 1080p from camera `hero` and re-run the
weapons critic.

## Blockers / awaiting user
(none)
```

- Part states: `- [ ]` pending · `- [~]` in-progress · `- [x]` critic-passed. Never flip `- [x]` for
  partial, skipped, self-reported, or `unverified` work.
- Every part carries its attempt count, **best and last score**, the **current top gap**, and a
  **failed-approaches log** ("tried X, scored Y, critic evidence Z, abandoned because W") so a resumed loop
  never retries what already lost — a changed strategy is forced, not hoped for.
- **`NEXT ACTION`** is always exactly one imperative instruction a completely cold session can execute
  first. When a stall tier is active, `NEXT ACTION` must say so and must name the forbidden move.

**Persistence rule (HARD):** update `progress.md` and append the round journal **after every round, before
starting the next**. If the session dies mid-round (limits, crash, user close), at most the in-flight round
is lost. Budgets count **cumulatively across sessions** — the round counter never resets on resume.

## Round journal format (`rounds/round-NN.md`)

```markdown
# Round 12 — P2 Weapon hands & viewmodel
Attempt: 3/5 · Bake tier: preview

## Built
<what actually changed — files, scene objects, settings. Not a narrative.>
STRATEGY: <only when a stall tier forced an architectural change — what was thrown away>

## Evidence
- evidence/round-12-p2-hero.png  (camera `hero`, 1920x1080)
- evidence/round-12-p2-metrics.json  (fps 58 · draws 412 · console 0 errors)
- evidence/round-12-overlay.png + .json  (modelled assets: every locked view + the whole-asset views)

## Whole-shape check (orchestrator, before the critic — modelled assets)
<one paragraph, written after opening every view of the overlay sheet: per view, does the whole
outline match (IoU, largest missing / extra region)? Which views are EVIDENCE-ONLY? Never from crops.>

## Directions and rules in force
user-directions.md D1–D9 (D4 superseded by D7) · ADOPTED.md R1–R6 governing P2

## Critic
WHOLE SHAPE: front yes (0.94) · side NO (0.86, nose missing 4.1 %) · top yes (0.93) · 3/4 EVIDENCE-ONLY
SCORE: 5.0 / 10 (axes 6.5 — Comp 1.5 · Light 1.5 · Mat 1.5 · Detail 1.5 · Motion 0.5 — capped: whole shape)
PREVIOUS: 6.5 / 10 (round 09)
GATES: perf PASS · console PASS · authority PASS · camera PASS · directions PASS · adopted FAIL (R4) · coverage PASS · camera accuracy PASS
VERDICT: FAIL
REGRESSION: none

### Gap list
GAP 01 [Materials] ...
GAP 02 [Detail] ...
GAP 03 ...

## Recorded
progress.md updated: attempt 3/5, stall -> approaching (same top gap twice)
```

## `user-directions.md` format — the user's words, verbatim

```markdown
# User directions — <name>
D1 · 2026-11-02 09:14 · applies to: all
> <the user's exact text, pasted whole — never paraphrased, trimmed or "cleaned up">

D2 · 2026-11-05 21:40 · applies to: P1, P3
> <exact text>

D3 · 2026-11-09 18:02 · applies to: P1 · SUPERSEDES D2 (for P1 only)
> <exact text>
```

- Recorded **the moment a direction arrives, before acting on it** — in the interview (the brief itself is D1),
  mid-round, at a park, on resume, or relayed by a plan run (`spec-composition.md`).
- **Append-only.** A later direction that replaces one says `SUPERSEDES D<n>` (and for which parts); the
  superseded entry stays, with `· SUPERSEDED by D<m>` appended to its header line. Nothing is ever deleted or
  reworded.
- **Every builder and critic brief carries the whole file verbatim** — never a summary or excerpt. The critic's
  *User directions* gate fails a round that breaks any line still in force, quoting it.

## `research/ADOPTED.md` format — the cumulative technique ledger

```markdown
# Adopted techniques — <name>
R1 · 2026-11-03 · source: research/p1-blueprint-method.md · governs: P1–P6
Rule: <one checkable sentence — what the builder does, and what evidence shows it was done>
Sources: <the URLs the note cites>

R4 · 2026-11-10 · source: research/p2-rounded-sections.md · governs: P2
Rule: ...
Sources: ...
AMENDED 2026-11-14 (round 23): <new wording> — reason: <why> — evidence: <round, measurement, overlay>
```

- Every research note's **adopted techniques become numbered rules here** (the note keeps the detail; the rule is
  the checkable sentence). A new note **adds** rules or **amends** existing ones; it never replaces the ledger.
- A rule leaves only by a dated `RETIRED <date> (round NN): reason — evidence` line; the entry stays.
- A rebuild, a STRATEGY swing or a "start over" **keeps the ledger** — it throws away the build, never the method.
- A job that models an asset from reference images seeds R1–R3 with the professional base method before round 1:
  **blueprint setup** (references registered to scale behind the model), **traced outlines** (each view's outline
  traced and built to), **whole silhouette first** (the overlay sheet in every view before any detail) —
  bt-blender's `blueprint`, `trace` and `overlay-sheet`. Later research refines them, never drops them.
- Builder briefs quote every rule that governs the part, verbatim; the critic's *Adopted techniques* gate fails
  the round, by rule number, when the evidence does not show one was followed.

## `coverage.json` format — every reference region belongs to a part (modelled assets)

```json
{
  "views": {
    "whole-side.png": {
      "parts": { "P1": [[412, 300], [655, 288], [660, 410], [405, 420]],
                 "P2": [[[120, 310], [300, 250], [310, 420]], [40, 380, 120, 430]] } }
  }
}
```

Written whenever the asset is split into parts (round 1, or any re-decomposition): each part's region on **every
whole-asset reference view**, keyed by the reference's name, file name or stem. A region is a polygon
`[[x, y], …]` or a box `[x0, y0, x1, y1]` in that reference's pixels, or a list of either. It must pass
`coverage-check --reference <name>=<whole-view.png> --parts coverage.json --out evidence/coverage.png` for every
view (it fails when any silhouette region belongs to no part; its `--help` is the authority on field names). A region
no part covers is a gap of the **nearest part**, never "not built yet". The critic's *Coverage* gate checks it.

## Resume protocol (`--resume [<name>]`, or auto-offered)

1. Resolve the job: explicit name → that job; one job in `.agents/gauntlet/` → resume it; several → list them and
   ask.
2. Read the Babylon Toolkit Agent Reference if not already remembered in this session.
3. Read `.agents/gauntlet/<name>/loop-card.md` → `user-directions.md` (whole) → `research/ADOPTED.md` →
   `progress.md` → `pipeline.md` → `cameras.md` → `coverage.json` and `components.md` (if present) → the last 1–2
   `rounds/*.md`. Anything the user says on resume is appended to `user-directions.md` before step 4.
4. Read the pipeline reference for the job's `Kind` and **re-run its prerequisite gate**. This is not
   optional on resume: a resident Unity Editor, a running dev server and a warm asset database do **not**
   survive a pause. Re-establish them and re-verify licence tier before building anything.
5. **Reality check:** verify the workspace still matches the project (files it claims exist do exist; the
   build still builds; git state sane; the locked cameras still exist in the scene). Log discrepancies and
   correct `progress.md` before looping — never resume against stale state.
6. Report a one-paragraph "resuming from" summary to the user (job name, kind, round counter, parts
   done/total, active stall tier, next action).
7. Execute `NEXT ACTION` and enter the round protocol. Chat history is never required — the files ARE the
   memory.
