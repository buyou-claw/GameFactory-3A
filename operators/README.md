# operators/

Task **operators** — one per asset-generation task type.

Each operator directory has a uniform layout:

```
operators/<task>/
├── __init__.py
├── operator.py       # Top-level class, e.g. Gen3DObjectOperator
├── funcs/            # Decoupled steps (one file per logical function)
└── metrics/          # Task-specific evaluation code
```

`metrics/` is co-located with each operator on purpose — the evaluation logic
is tightly coupled to that operator's outputs (e.g., CG needs temporal-consistency
metrics; 3D-object needs Chamfer + PBR checks; motion needs foot-skate + jerk).

## Operators

| Operator | Class | Description | Steps in `funcs/` |
|---|---|---|---|
| `gen_tpose_image` | `GenTPoseImageOperator` | Character image → T-pose RGBA, ready for rigging | `gen_tpose_image` |
| `gen_3d_object` | `Gen3DObjectOperator` | Generate a single 3D asset from image / text | `art_plan`, `asset_import`, `asset_pack`, `mesh_cleanup` |
| `gen_3d_scene` | `Gen3DSceneOperator` | Reconstruct a 3D scene from a reference image, or compose ground + placed objects | `scene_mask`, `points_to_mesh`, `build_scene_mesh`, `scene_assets`, `appearance_assets` |
| `gen_motion` | `GenMotionOperator` | Rig a character, generate or fetch a clip, and retarget it | `rig_character`, `generate_motion`, `fetch_motion`, `retarget_motion` |
| `gen_audio` | `GenAudioOperator` | Generate character dialogue and game sound effects | `generate_dialogue`, `generate_sound_effect`, `prepare_reference_audio`, `resample_audio` |
| `gen_cg_video` | `GenCGVideoOperator` | Generate CG / cutscene video | — |
| `gen_balance` | `GenBalanceOperator` | Numeric design: intent → derived tables/curves → seeded simulation evidence | `validate_intent`, `design_balance`, `simulate`, `render_balance` |
| `gen_music` | `GenMusicOperator` | Music bed → normalized, loop-checked delivery audio + measurement report | `measure_loudness`, `loop_seams`, `write_music` |
| `gen_sprite` | `GenSpriteOperator` | Per-direction frames → uniform atlas + per-frame geometry manifest | `pack_sprite` |
| `gen_tileset` | `GenTilesetOperator` | Tile atlas → verified grid descriptor + seam measurements | `tile_atlas` |

`gen_motion` covers rigging, text-to-motion, library downloads, and retargeting
in one operator; `task_type` on the task selects the route, so there is no
separate `retarget` operator.

Two directories are reserved but not implemented yet — `operator.py` is empty in
both, so do not import them:

| Reserved | Intended scope | Current state |
|---|---|---|
| `process_input` | Parse text, preprocess image, extract character | Placeholder |
| `gen_ui` | HUD / front-end generation, with `agent/`, `prompts/`, `skills/` | Placeholder; the runnable UI path is `pipeline/code_gen/gen_ui/` |

Code generation for gameplay and UI has no operator layer: `pipeline/code_gen/gen_mechanic/`
and `pipeline/code_gen/gen_ui/` drive an agent against the engine adapters directly.

`metrics/` exposes a single `evaluate(result, task)` entry point per task and runs
without a model, weights, or a GPU. `gen_3d_scene` (boundary-edge ratio,
largest-component share, stretch p99), `gen_motion` (rig, BVH, and retarget artifact
checks), `gen_balance` (pacing, roster spread, head-to-head fairness, curve
monotonicity, loot validity), `gen_music` (sample rate, integrated loudness, true
peak, loop seam), `gen_sprite` (cell geometry, direction completeness, foot-line
spread, left/right mirror, edge clipping) and `gen_tileset` (grid exactness, power
of two, seam gap, duplicates) are implemented; the remaining `metrics/` packages
are empty placeholders.

## Operators that take no model

Four asset families need no injected model at all, and for two different reasons:

| Operator | Why there is no model |
|---|---|
| `gen_balance` | Numeric design is **derived**, not sampled: the injected object authors only an *intent*, and `funcs/` computes every number deterministically |
| `gen_sprite` | The framework **does not draw pixel art**. Frames arrive from a licensed pack, an artist, or a caller-wired generator; the operator owns alignment, direction completeness, and the engine hand-off |
| `gen_tileset` | Same as sprites: the atlas is the input, and the operator owns the grid, the gutter, and the seam measurement |
| `gen_music` | **Takes** a model (music cannot be derived from nothing), but the operator's real job is what happens afterwards — loudness normalization against a target, a true-peak ceiling, and the loop-seam measurement |

This split is the point of the framework: it supplies the pipeline, the constraints
and the evidence, and stays honest about which parts it cannot produce.

## Note on `gen_balance`

Numeric design is the one asset family with **no weight-backed model**. The
injected object authors a design *intent* only — archetype names and roles, design
axes, cadence, targets — and `funcs/` derives every stat, curve and probability
from it with plain arithmetic. That split is what makes a generated design
reproducible and scoreable on a CPU box, and it is enforced by the Skill at
`<REPO_PATH>/agent_skills/asset_qa/balance/SKILL.md`.

Two details are load-bearing and easy to "fix" wrongly:

- **The reference frame must stay self-consistent.** `BASE_HEALTH / BASE_DAMAGE`
  is a deliberate 8-second duel, and the default TTK target is anchored on the
  same figure. When those drifted apart, the calibration below faithfully scaled
  every archetype into a 100-second fight.
- **Role multipliers do not cancel across a mixed roster.** Damage is therefore
  calibrated in two passes: measure the roster's mean fight length under the
  emitted damage model, then scale damage by `paced_ttk / measured_mean`.
  `_verify_calibration()` asserts both the anchor and the emitted
  `ttk_effective_sec` values, so a regression fails loudly instead of shipping a
  design at the wrong tempo.

Fairness is measured by **head-to-head duels with both sides swinging at once**,
not by comparing marginal time-to-kill means — comparing means is biased toward
whoever has the lower mean, so every roster would report a 0% or 100% win rate.

## Note on `gen_3d_scene`

Its `funcs/` split exists to fix the perforated meshes the upstream
HunyuanWorldMirror code produces. Upstream answers "is this pixel valid?" and
"is this pixel on a discontinuity?" with the same deletion, which punches holes
through solid surfaces because a discontinuity belongs to the boundary *between*
two pixels, not to either one. So `scene_mask.py` only judges pixels and
`points_to_mesh.py` only judges faces, using a tangent-plane test that keeps a
ground plane receding at a grazing angle intact while still cutting where a
foreground silhouette meets the background. On real reference images that lifts
retained coverage from roughly 82% of pixels to over 99%.

Two artefacts survive that and are handled separately, because neither is a
continuity problem. Sky is predicted at a finite depth and has to be segmented
out by the operator's `sky_model`. And where the depth head blurs an occlusion
boundary into a ramp, the sheet spanning it passes every per-edge test; it is
caught instead by comparing each face's own normal against the ones it inherits.

Nothing under `operators/gen_3d_scene/` or `pipeline/assets_gen/gen_3d_scene/`
names a model: the operator takes `model`, `video_model` and `sky_model` as
injected dependencies, so swapping the Hunyuan backends for another scene
generator touches only `models/`. Three pipeline tools inspect the output
without needing weights or a GPU:

| Command | What it tells you |
|---|---|
| `eval.py --self-check` | Meshes synthetic scenes with known answers, against upstream's filtering |
| `eval.py --contract-check` | Whether `WorldPlayModel`'s calls still match the HY-WorldPlay checkout |
| `render.py scene.glb` | Rasterises the mesh offscreen, so holes and rubber sheets are visible |
