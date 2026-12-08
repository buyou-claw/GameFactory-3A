# Tileset — grid verification, seam gates, and engine hand-off

Use this Skill when a game plan requires **tile-based 2D maps**: ground, walls,
autotile terrain, interior kits, decorative props laid on a grid.

Paths are written from the repository root as `<REPO_PATH>/...`; see the Path
convention section of `<REPO_PATH>/agent_skills/setting_overview.md`.

## What this asset type does and does not do

**It does not draw tileset art.** The atlas arrives from somewhere — a licensed
pack, an artist's export, a generator the caller wired in — and
`GenTilesetOperator` turns it into a grid descriptor plus the measurements that
decide whether it renders as a map or as graph paper.

| Owned | Why it matters |
|---|---|
| Grid verification | A one-pixel discrepancy shears every tile and the map drifts |
| Gutter and margin | An inconsistent gutter is easy to ship and painful to diagnose |
| Tile dimensions on record | Importers and editors need them stated, not guessed |
| The seam measurement | The defect that is invisible per tile and obvious per map |
| Duplicate reporting | Autotiles are full of duplicates; knowing how many is atlas economy |
| The engine hand-off | `TileSet` built from the atlas, not a loose PNG |

## Input contract

```python
{
    "atlas": PIL.Image,            # or "atlas_path": "<repo-relative>.png",
    "tile_width": 16, "tile_height": 16,
    "columns": 8, "rows": 4,       # omitted -> derived from the atlas
    "margin": 0, "spacing": 0,
    "tileable": True,              # are these tiles meant to join?
}
```

`columns`/`rows` are derived from the atlas when the task omits them, so a caller
with a plain atlas is not forced to count tiles by hand. `margin` and `spacing`
follow the Tiled convention: padding around the whole grid and a gutter between
tiles, in pixels.

## Output artifacts

| File | Schema | Contents |
|---|---|---|
| `tileset.png` | — | The atlas, copied into the run so the artifact is self-contained |
| `tileset.json` | `gamefactory3a.tileset_manifest.v1` | Grid, gutter, dimensions, tile coordinates, duplicate groups |
| `meta.json` | — | Run metadata, written in per-game mode only |

## Quality gates

`metrics/evaluate` returns these keys. All are plain floats.

| Metric | Meaning | Healthy |
|---|---|---|
| `manifest_ok` | `tileset.json` exists, parses, carries the expected version | `1.0` |
| `atlas_ok` | `tileset.png` opens as RGBA | `1.0` |
| `grid_exact` | The declared grid tiles the atlas **exactly** | `1.0` |
| `tile_count` | `columns × rows` | matches the intent |
| `tiles_power_of_two` | Tile width and height are powers of two | `1.0` |
| `atlas_power_of_two` | Atlas width and height are powers of two | `1.0` |
| `seam_ok` | Tile borders do not stand out from their own interior — **skipped when `tileable: false`** | `1.0` |
| `seam_gap` | The measured ratio behind it; `1.0` is balanced, `1e6` is a flat tile with a visible border | `<= 2.0` |
| `duplicate_share` | Share of tiles that are exact pixel duplicates | reported, never failed |
| `empty_tile_share` | Share of fully transparent tiles | reported, never failed |

A failed `grid_exact` returns early with an `"error"` naming the mismatch, because
every other measurement would be taken on misaligned slices and would be noise.

## The seam gate is the one to understand

It catches the mistake that gives this asset type its reputation: **every tile looks
correct on its own, and the map renders as a grid.**

The obvious implementation is wrong, and it was measured rather than assumed.
Comparing a tile's right edge column against its left edge column fails: for an
atlas of identical *sealed* tiles — each a filled square with a dark outline —
those two columns are byte-identical, so the difference is zero and the gate passes
a sheet that renders as graph paper. Adjacent identical tiles genuinely do form a
continuous sequence in that sense.

What makes a seam visible is that the **border differs from the tile's own
interior**. Tile two sealed tiles and the join shows interior, interior, then the
next tile's outline — a line. So the gate measures:

```
border_vs_interior / interior_variation
```

- A noisy terrain tile scores near `1.0`: its border is no more remarkable than its
  own texture, and the seam disappears into it.
- A sealed tile with a dark outline scores very high, or `1e6` when the tile is
  completely flat and has no texture to hide the border in.
- A plain solid-colour tile scores `0.0`, which is correct: a solid tile has no
  border to see.

**A flat tile with a visible border is reported as `1e6`, not infinity.** Infinity
is the mathematically correct answer and a JSON hazard — `json.dump` emits the
non-standard `Infinity` token — so it is capped at a finite sentinel that is
unambiguously outside any tolerance.

## Decorative atlases must declare `tileable: false`

A tile with an intentional painted edge — a crate, a wall cap, a sign — is
*supposed* to have a border. Scoring it on the seam would be wrong, so the gate is
skipped unless the atlas declares itself tileable. Declare it honestly: a `true` on
a decorative atlas produces a finding about a defect that is not one, and a `false`
on an autotile terrain hides the one that is.

## Integrating with an engine

Do not hand-build engine paths. For Godot 4:

```python
source = {"game_id": "...", "run_id": "...", "task_kind": "tileset",
          "task_id": "forest_ground", "artifact_key": "tileset_path"}
godot.assets.import_tileset(source, tile_width=16, tile_height=16, columns=8, rows=4)
```

which builds a `TileSet` with one atlas source and a `TileMapLayer` scene rather
than leaving a loose PNG in `res://`. See
`<REPO_PATH>/agent_skills/engine_context/godot_api.md`.

## Reviewing a generated atlas

Structural metrics cannot tell you whether a map *looks* right. Before accepting:

1. **Lay out a test map.** A 10×10 patch of the same tile is the fastest way to see
   seams, drift, and whether an autotile set is actually complete.
2. **Check the terrain logic, not just the borders.** A blob/47-tile autotile needs
   all 47 arrangements. A gate can confirm each tile is seamless; only a layout
   test confirms the *set* covers every neighbour arrangement.
3. **Check the duplicate share.** A high share is not a defect, but it is atlas
   memory. A 4 096-tile atlas that is 60% duplicates is usually a packing bug.
4. **Confirm the palette holds at gameplay scale.** Tiles authored for a 16px grid
   read very differently when the camera shows 40 of them at once.
5. **Record provenance and licence** for the art source next to the artifact. This
   is a hard requirement for licensed packs.

## Boundaries

- A tileset is a **visual asset**, not level design. Terrain rules, collision
  shapes, autotile neighbour logic and map layout are mechanic-owned. This produces
  the atlas and the grid; it does not decide where tiles go.
- Never compensate a tile offset in gameplay code by nudging the camera or the
  layer transform. Fix the grid descriptor, where every consumer inherits the fix.
