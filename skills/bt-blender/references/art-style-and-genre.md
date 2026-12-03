# Art style and genre: shape, proportion, rendering style, budgets, readability and value

**Load this when** a brief names a look ("stylised", "low-poly", "hand-painted", "realistic") or a genre and
platform, before the first blockout. Style decides proportions, bevel sizes, how detail is carried, the
texture and triangle budgets, and what must read at play size. Use it alongside `hard-surface.md`,
`vehicles.md` or `environments.md`, which cover the techniques themselves.

**Helpers.** `scripts/blender/style_palette.py`: `palette_image`, `palette_material`, `paint_faces`,
`flat_shade`, `lightness`, `value_report` and `silhouette_pixel_height`.

---

## 1. Shape language and big-medium-small

- **Circles** read as friendly and harmless, **squares** as sturdy and reliable, **triangles** as aggressive
  (21 Draw). Mix them on purpose: a square, imposing mass with a round face stays approachable. Apply the
  language to bodies, props and architecture alike.
- **Big, medium, small.** Block the big masses first, then the medium forms, then the small details. Keep a
  hierarchy of focal points, and spend triangles where they show on the silhouette edge (80.lv, stylised
  optimisation).
- **Exaggerate what serves the game.** Function should show in the shape: a ranged character's bow, a tank's
  bulk (Riot, *Clarity in League*). Small screens lose small forms, so enlarge hands, tools and pickups
  (Android / Arm).
- **Stylise by simplifying.** Fortnite removes all parallel lines from real objects. Sea of Thieves builds
  complexity from simple, "wonky" but believably deformed parts (Habrador's GDC notes). Breath of the Wild's
  art "makes it easy to lie" without losing the feeling of reality.

## 2. Stylised versus realistic proportions

| Choice | Stylised | Realistic |
|---|---|---|
| Proportions | Exaggerated: big heads, hands, wheels, doors; chunky trims | Measured from references (`measure-stations`) |
| Smallest modelled thing | "Nothing smaller than a mailbox" (Fortnite's level rule); clutter is texture | Down to the size that reads at the closest camera |
| Bevels | Wide and soft, one absolute width per kit, sized for the camera distance | Small, crisp, often from normal maps or trims |
| Edges at distance | Chunky foliage and solid shapes; no thin cards | Thin parts allowed if LODs remove them |
| Silhouette | Unique even when edges are optimised away (Meta) | Correct first, then readable |

No source gives numeric stylised bevel widths. Set one absolute width per kit at the camera distance, and
check it in a review render. Bevelled edges at distance become long thin triangles, which are slow on mobile
and flicker on shiny materials (Android / Arm).

## 3. Rendering style decides the mesh

| Style | Mesh and UVs | Material and draws | Notes |
|---|---|---|---|
| **Low-poly flat** (palette atlas) | Faceted, flat-shaded (`flat_shade`). UVs collapsed into colour cells (`paint_faces`) | **One material and one tiny atlas for every asset**: one draw per asset, and a re-skin is an image swap | Nearest filtering, or cells wide enough that filtering never reaches a neighbour. Flat shading costs about 3-4 times the vertices of smooth shading |
| **Hand-painted** | Smooth, low to mid poly. Unique UVs, generous islands | Base colour only, often unlit. Light, AO and edge wear are painted in | Detail is broad, so texel density can sit at or below the third-person figure. Characters are often under 5k tris with 1024 textures (80.lv) |
| **Stylised shading over PBR inputs** | As PBR | Albedo, packed metal / AO / emissive / roughness, normal and a ramp | Valorant: diffuse from one N·L through an artist ramp, cheap baked environments, a 144 fps budget on 2012 integrated GPUs |
| **Realistic PBR** | Mid-poly or high-to-low (`hard-surface.md`) | Metal / roughness | Dielectric albedo between 30-50 and 240 sRGB ("coal is dark, but it is not 0.0 black"). Metallic is 0 or 1. No lighting in the base colour (Adobe, *The PBR Guide*) |

## 4. Budgets by genre and platform

The figures marked *starting point* are working defaults.

| Camera and genre | Texel density | Hero / unit triangles | Notes |
|---|---|---|---|
| First person | 1024 px/m (Maxon 10.24 px/cm) | Weapon 10-20k, props 1-5k (*starting point*) | The camera reaches every surface |
| Third person, racing, action | 512 px/m (Maxon 5.12; CryEngine 512) | Hero 10-20k, props 0.5-5k (*starting point*) | Vehicles: see `vehicles.md` |
| Top-down, strategy, isometric | 256 px/m or lower (Maxon 2.56) | Units about 360, buildings about 3k, a lone hero 11k (Arm's mobile demo) | More objects on screen, fewer triangles each |
| Web catalogue or viewer asset | 2K textures | ≤ 150k mobile, ≤ 250k desktop, < 20 / < 100 draws per item | Khronos 3D Commerce publishing targets |
| Standalone VR | As third person | 750k-1M triangles per frame on Quest 2, UI included | Meta. Prefer a strong non-photoreal style |

Everywhere: keep triangles above about 10 px on screen (Arm), under 65,535 vertices per mesh, and about a
50 % cut per LOD level.

## 5. Silhouette readability at play size

- **Read order.** TF2 is read team first (colour), then class (silhouette), then weapon. Each must survive
  "a variety of distances". League must show facing direction in the silhouette alone. Skins and variants
  never change the primary read.
- **Test groups, not only singles.** Overwatch heroes read alone but blur in a crowd. Remove small details, or
  bring their values closer together.
- **Test at the real size.** Find the on-screen height with `silhouette_pixel_height(height, distance, fov,
  screen_height)`, then run `review-render --pixel-height <that>`. Anything under about 10 px goes into the
  texture or goes away (no source gives a smaller floor than Arm's 10 px triangle rule).
- **Squint and desaturate.** If the render does not read when squinting, or in greyscale, fix the values
  before adding detail (Ice Wyrm Games).

## 6. Palette and value

- **Value carries the read; colour carries identity.** Gameplay elements get the brightest, highest-contrast
  values. Large areas use narrow, quieter ranges: "If everything is drawing attention, nothing will."
- **Saturation as a signal.** Left 4 Dead greys everything below a saturation threshold while pickups and
  exits stay vivid. TF2 uses muted colours with small saturated areas.
- **One restricted palette for a whole world.** TF2 shares one palette across characters, weapons and maps.
  Lock large-area colours early, and keep colours "from a small band" except focal ones. 60-30-10 (dominant,
  secondary, accent) is a practitioner rule borrowed from interior design, useful as a starting split.
- **Check it numerically.** `value_report(colours, focal_indices)` gives each colour's L* and fails a focal
  colour within 20 L* of any large-area colour.

### Recipe: a palette-atlas prop with a value check

```python
"""A low-poly tree painted from a shared palette atlas: one closed lathed solid, flat-shaded, each face mapped
into its colour cell, one material. Checks the palette's value structure and the prop's on-screen height.
Saves palette_prop.blend and palette.png."""
import json
import os
import sys

import bpy

import construction_kit as kit
import style_palette as palette

out_folder = sys.argv[sys.argv.index("--") + 1]
COLOURS = [(0.36, 0.23, 0.14),   # 0 bark
           (0.20, 0.48, 0.22),   # 1 foliage
           (0.10, 0.26, 0.14),   # 2 foliage underside
           (0.42, 0.50, 0.30),   # 3 ground, the largest area
           (1.00, 0.80, 0.15)]   # 4 pickup gold: the focal colour
FOCAL = [4]
TRUNK_TOP = 0.6                  # metres: where the foliage starts
PROP_HEIGHT = 2.0
DOWN_FACING_Z = -0.5             # a face whose normal Z is below this faces the ground
VIEW_DISTANCE, VERTICAL_FOV, SCREEN_HEIGHT = 20.0, 60.0, 1080     # the game camera this prop is judged in

kit.clear_default_scene()
# One closed solid: trunk up to TRUNK_TOP, the foliage's flat underside, then the cone to the tip.
tree = kit.profile_spin("Tree_Pine", [(0.0, 0.0), (0.12, 0.0), (0.12, TRUNK_TOP), (0.6, TRUNK_TOP), (0.0, PROP_HEIGHT)],
                        steps=7, axis="Z")
palette.flat_shade(tree)
atlas = palette.palette_image("Palette_World", COLOURS, path=os.path.abspath(os.path.join(out_folder, "palette.png")))
tree.data.materials.append(palette.palette_material("World_Palette", atlas))
for polygon in tree.data.polygons:
    if polygon.normal.z < DOWN_FACING_Z and polygon.center.z >= TRUNK_TOP:
        colour = 2                                       # the shaded underside of the foliage
    elif polygon.center.z < TRUNK_TOP:
        colour = 0                                       # trunk sides and base
    else:
        colour = 1
    palette.paint_faces(tree, [polygon.index], colour)

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_folder, "palette_prop.blend"))
print(json.dumps({"values": palette.value_report(COLOURS, FOCAL),
                  "pixel_height": round(palette.silhouette_pixel_height(PROP_HEIGHT, VIEW_DISTANCE, VERTICAL_FOV,
                                                                         SCREEN_HEIGHT), 1)}))
```

Then gate it:
- `values` passes: gold stands more than 20 L* from every other colour.
- `qa-check --model palette_prop.blend --profile game` passes. Palette UVs stack many faces in one cell, which
  the web profile reports as overlap.
- `review-render --model palette_prop.blend --out review --pixel-height <pixel_height>` still reads as a
  tree at that height (about 94 px at 20 m on a 1080 p screen).

---

## Sources

- 21 Draw, "Why Is Shape Language So Important" — https://www.21-draw.com/why-is-shape-language-so-important/
- Riot Games, "Clarity in League" and "VALORANT Shaders and Gameplay Clarity" —
  https://www.leagueoflegends.com/en-us/news/dev/clarity-in-league/ ,
  https://www.riotgames.com/en/news/valorant-shaders-and-gameplay-clarity
- Team Fortress Wiki, "Artstyle" (quoting Valve's NPAR 2007 paper) — https://wiki.teamfortress.com/wiki/Artstyle ;
  Game Developer, "How Valve Makes Art to Enhance Gameplay" — https://gamedeveloper.com/art/in-depth-how-valve-makes-art-to-enhance-gameplay
- 80.lv, "Comparing Team Fortress 2 and Overwatch Art Direction" —
  https://80.lv/articles/comparing-team-fortress-2-and-overwatch-art-direction
- Habrador, "Stylized graphics: Fortnite and Sea of Thieves" (GDC 2018 notes) —
  https://blog.habrador.com/2018/08/stylized-graphics-fortnite-sea-of-thieves.html
- Thumbsticks, "GDC17: Designing Zelda: Breath of the Wild" — https://www.thumbsticks.com/gdc17-designing-zelda-breath-of-the-wild/
- Android Developers / Arm, "Optimize geometry" — https://developer.android.com/games/optimize/geometry
- Adobe Substance, "The PBR Guide – Part 2" — https://www.adobe.com/learn/substance-3d-designer/web/the-pbr-guide-part-2
- Maxon Cinema 4D Help, "Texel Density" — https://help.maxon.net/c4d/en-us/Content/html/Texel_Density.html
- Khronos 3D Commerce, Publishing Targets —
  https://github.com/mlimper/3DC-Asset-Creation/blob/main/asset-creation-guidelines/full-version/sec99_PublishingTargets/PublishingTargets.md
- Meta, "Art Direction for All-in-One VR Performance" — https://developers.meta.com/vr/blog/art-direction-for-all-in-one-vr-performance/
- Low Poly Palette add-on documentation (palette atlas layout) — https://superhivemarket.com/products/low-poly-palette/docs
- 80.lv, "Optimization of Stylized Game Assets" and "Tips on Creating Stylized 3D Content" —
  https://80.lv/articles/optimization-of-stylized-game-assets , https://80.lv/articles/tips-on-creating-stylized-3d-content/
- Radiator Blog, "Bevels in video games" — https://www.blog.radiator.debacle.us/2017/07/bevels-in-video-games.html
- Ice Wyrm Games, "Reducing Visual Confusion in Your Game" — https://icewyrmgames.github.io/research/reducing-visual-confusion-in-your-game
- itch.io, "Color palettes and the 60-30-10 rule" — https://itch.io/blog/478705/a-short-recommendation-color-palettes-and-the-60-30-10-rule
