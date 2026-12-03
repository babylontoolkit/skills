# Third-party notices

bt-blender is MIT licensed (Copyright (c) Mackey Kinard). Parts of its scripts are adapted from the
MIT-licensed projects below. Each adapted file names its source in its header and carries the notice;
this file collects the full licence texts. All of them were reviewed line by line and changed while
porting (each file header lists what was fixed).

| Our file | Adapted from | Copyright |
|---|---|---|
| `scripts/blender/qa_check.py` | [EL4CTEO/blender-skills](https://github.com/EL4CTEO/blender-skills) `skills/blender-asset-qa/scripts/qa_check.py` (commit e21818b) | (c) 2026 EL4CTEO |
| `scripts/blender/assembly_check.py` | [calebrisc/blender-modeler](https://github.com/calebrisc/blender-modeler) `scripts/check_geometry.py` (commit c8f2459) | (c) 2026 Cale Briscoe |
| `scripts/blender/construction_kit.py` (`sdf_inflate` field) | [colinurbs/claude-modeling-skills](https://github.com/colinurbs/claude-modeling-skills) `skills/reference-modeling/scripts/sdf_mesher.py` (commit cbdac4f) | (c) 2026 Colin Urban |
| `scripts/validate_gltf.mjs` | [colinurbs/claude-modeling-skills](https://github.com/colinurbs/claude-modeling-skills) `skills/game-asset-modeling/tools/khronos_validate.mjs` (commit cbdac4f) | (c) 2026 Colin Urban |
| `scripts/blender/world_gate.py`, `scripts/blender/ortho_views.py` | majidmanzarpour/blender-game-skills, mirrored as [Godsified/blender-game-skills-for-claude](https://github.com/Godsified/blender-game-skills-for-claude) `skills/blender-image-to-3d/scripts/world_gate.py` (commit f0ef293) | (c) 2026 Majid Manzarpour |

## Ideas credited, no code copied

These shaped the workflow; the text and code here are our own, so no licence notice is required.

- RobLe3/cc-blender-skill: checking that the reference views agree with each other before fitting (`view_consistency.py`).
- elithril/blender-kiln (Nicolas Dolphens): converting float bakes to sRGB bytes before glTF export, measuring on
  world-space vertices rather than `bound_box`, starting from an empty factory scene, welding while keeping split
  normals, and counting the sharp edges a shading pass marks.
- arjun988/blender-skills: the written pre-flight brief (forward axis, size, primary masses and their shape
  language), the modifier-stack order with boolean hygiene, the ordered gap triage for reviews, and for
  vehicles the split into separately animated objects and the per-LOD table of what each level keeps.
- EL4CTEO/blender-skills: `blender-environment-kits/kit_check.py` (the grid-footprint check, the pivot check and
  texel density held within 25 % of the kit's median, in `environment_kit.kit_report`); `bind_mesh.py` and
  `rigify_build.py` (heat weighting with a voxel-proxy fallback when heat leaves vertices unweighted, in
  `rigging_tools.bind_auto`, and the deform-only game skeleton, in `rigging_tools.game_skeleton`).
- majidmanzarpour/blender-game-skills: the build-template toolbox (loft, spin, tube, apply modifiers) and the render at in-game pixel height.
- NASA OpenVSP: the rounded-rectangle cross-section with keystone (`rounded_section`).

The Khronos glTF-Validator itself is not bundled; `validate_gltf.mjs` loads the user's own installation
of the `gltf-validator` npm package (Apache-2.0, The Khronos Group Inc.).

---

## EL4CTEO/blender-skills

```
MIT License

Copyright (c) 2026 EL4CTEO

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## calebrisc/blender-modeler

```
MIT License

Copyright (c) 2026 Cale Briscoe

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## colinurbs/claude-modeling-skills

```
MIT License

Copyright (c) 2026 Colin Urban

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## majidmanzarpour/blender-game-skills (Godsified/blender-game-skills-for-claude)

```
MIT License

Copyright (c) 2026 Majid Manzarpour

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
