# Sprite — atlas authoring, alignment gates, and engine hand-off

Use this Skill when a game plan requires **2D character or prop sprites**: walk
cycles, directional sheets, attack animations, VFX frames.

Paths are written from the repository root as `<REPO_PATH>/...`; see the Path
convention section of `<REPO_PATH>/agent_skills/setting_overview.md`.

## What this asset type does and does not do

**It does not draw.** This framework has no model that produces pixel art, and
pretending otherwise would be the dishonest part of an asset pipeline. The frames
arrive from somewhere — a licensed pack, an artist's export, or a generator the
caller wired in — and `GenSpriteOperator` turns them into a sheet that cannot
silently be wrong.

What it owns, and why that is the useful half:

| Owned | Why it matters |
|---|---|
| Uniform cell geometry | Every cell identical, so an engine index is a multiplication rather than a lookup |
| Direction completeness | A direction with fewer frames than its siblings pulls the wrong animation |
| Frame alignment | A character that bobs between frames reads as broken motion |
| Left/right correctness | A mirrored pair that is a copy is a character facing the wrong way |
| The engine hand-off | `SpriteFrames` / `AnimatedSprite2D` construction, not a bare PNG |
| A scoreable artifact | `metrics/evaluate` returns numbers a pipeline can gate on |

## Input contract

Frames are supplied one of two ways, and both are first-class:

```
<frame_source>/<direction>/<frame>.png      # on disk, sorted by stem
{"direction": [PIL.Image, ...], ...}        # in memory, for an injected generator
```

Direction spellings are normalized, so `n`/`north`/`face_up`/`walk_up` all resolve
to `up`. The canonical 8-way order is `up, up_right, right, down_right, down,
down_left, left, up_left` — a consumer can index by angle without a lookup table.

> **Frame order is the animation.** Frames are sorted by filename stem, so
> `00.png, 01.png, 02.png` is the order they play in. A pack whose frames sort
> lexicographically wrong (`1, 10, 2`) must be renamed or passed in memory; the
> operator will not guess.

## Output artifacts

| File | Schema | Contents |
|---|---|---|
| `sprite.png` | — | The atlas: directions as rows, frames as columns, every cell `cell_width`×`cell_height` |
| `sprite.json` | `gamefactory3a.sprite_manifest.v1` | Grid, per-frame cell coordinates, **and the measured content box of every frame** |
| `meta.json` | — | Run metadata, written in per-game mode only |

The per-frame content box is the load-bearing part of the manifest. It is measured
on the **composited cell** — after paste, clipping included — so it describes what
the atlas actually holds rather than what the source frame contained. Measuring the
source and translating by the paste offset was an earlier bug: with a negative
offset it reported content at coordinates that no longer existed.

```json
{
  "cell_width": 64, "cell_height": 64, "columns": 4, "rows": 8,
  "directions": ["up", "up_right", "...", "up_left"],
  "grounded": true,
  "frames": [
    {"direction": "up", "frame": 0, "row": 0, "column": 0,
     "content_left": 12, "content_top": 2, "content_width": 11,
     "content_height": 27, "content_bottom": 29, "content_pixels": 279}
  ]
}
```

## Quality gates

`metrics/evaluate` returns these keys. All are plain floats.

| Metric | Meaning | Healthy |
|---|---|---|
| `manifest_ok` | `sprite.json` exists, parses, and carries the expected version | `1.0` |
| `atlas_ok` | `sprite.png` opens as RGBA | `1.0` |
| `cell_size_ok` | The atlas is exactly `columns`×`cell_width` by `rows`×`cell_height` | `1.0` |
| `frame_count` | Number of cells in the manifest | matches the intent |
| `direction_count` | Declared directions | matches the intent |
| `directions_complete` | Every declared direction has frames, and all have the **same count** | `1.0` |
| `content_coverage` | Share of frames containing pixels | `1.0`; less means empty cells |
| `foot_line_spread` | Max-minus-min of the content's bottom edge, over cell height | `<= 0.02` for a grounded animation |
| `foot_line_ok` | Whether that spread is inside tolerance — **skipped when `grounded: false`** | `1.0` |
| `mirror_pairs_ok` | Every left/right pair is a real reflection | `1.0` |
| `mirror_worst_mismatch` | Structural mismatch of the worst pair, in `[0, 1]` | `<= 0.08` |
| `edge_clipping` | Share of frames whose content touches its cell border | `<= 0.02` |

Two of these are deliberately conditional, because blocking on them would make the
gate wrong for a whole class of asset:

- **`foot_line_ok`** is skipped when the animation declares `grounded: false`. A
  jump, a crawl, or a knockback is *supposed* to leave the ground line.
- **`mirror_pairs_ok`** passes when no `left_*`/`right_*` pair is declared. A
  single-direction prop sheet has nothing to mirror.

## The mirror gate is the one to understand

It is the sprite equivalent of the 3D `chirality` gate, and it fails in the tidy
way that makes it worth spelling out.

Comparing a left direction against its right counterpart measures **shape on a
shared content box**: both are cropped to their own content, resized to a common
size, one is flipped, and the mean absolute difference is taken. Cropping removes
translation and scale differences, so what remains is the drawing itself.

**This gate only works if the art carries lateral asymmetry.** A horizontally
symmetric shape — a plain rectangle, a symmetric vehicle, a blob — is *identical*
to its own mirror, so a copy and a reflection are the same picture and the gate
measures nothing. That is not a gate bug: for such a sprite there is genuinely
nothing wrong with the copy. It does mean a test fixture built from a symmetric
shape cannot exercise this gate, and an early version of the harness stub made
exactly that mistake — the stub drew a solid rectangle, the gate reported a
perfect score, and it was right to.

## Integrating with an engine

Do not hand-build engine paths. Resolve the task identity through the selected
engine's public client the same way every other asset type does. For Godot 4:

```python
source = {"game_id": "...", "run_id": "...", "task_kind": "sprite",
          "task_id": "hero_walk", "artifact_key": "sprite_path"}
godot.assets.import_sprite(source, animation="walk", fps=10)
```

which builds `SpriteFrames` (one track per direction) and a ready `AnimatedSprite2D`
scene rather than leaving a loose PNG in `res://`. See
`<REPO_PATH>/agent_skills/engine_context/godot_api.md`.

## Reviewing a generated sheet

Structural metrics do not tell you whether the animation *reads*. Before accepting:

1. **Watch it animate.** Step through the frames in order and at speed. A gate can
   confirm the feet do not move; it cannot confirm the motion looks like walking.
2. **Check the frame order.** Sorted-by-stem is deterministic, not necessarily
   correct. An eight-frame cycle that plays backwards passes every gate.
3. **Check the direction set against the game.** Eight directions of walk for a
   top-down game with four-way movement is wasted atlas; four is a visible gap in
   an eight-way twin-stick game.
4. **Look at it in the engine at gameplay scale.** Alignment defects that are two
   pixels at native size are obvious on screen and invisible in the atlas.
5. **Record provenance and licence** for the frame source next to the artifact if
   it came from outside. This is a hard requirement for licensed packs.

## Boundaries

- Sprites are a **visual asset**, not gameplay. Animation state machines, hit
  frames and collision are mechanic-owned; this produces the sheet and its
  geometry, not the logic that plays it.
- Never compensate an alignment defect in gameplay code by offsetting the sprite.
  Fix it in the frame source or the cell geometry, where the next consumer inherits
  the fix.
