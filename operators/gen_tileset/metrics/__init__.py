"""
operators/gen_tileset/metrics/__init__.py

Tileset scoring — reads the atlas and `tileset.json` the operator wrote and returns
flat, JSON-serializable metrics.

Contract (`agent_skills/develop_harness/operatar_require.md` R6):
  * single entry point `evaluate(result, task) -> dict[str, float]`
  * reads artifacts from `result["output_dir"]`; never regenerates anything
  * flat floats only
  * a missing or corrupt artifact yields `0.0` for the failing metrics plus an
    `"error"` string key, and never raises

The grid metrics are structural facts. The seam metric is the one that matters
most and is the easiest to skip: a tile whose opposite edges disagree renders as a
visible grid across the whole map, and every individual tile still looks fine.
Like the sprite foot-line gate, it is applied only to atlases that declare
themselves `tileable` — a decorative tile is *supposed* to have edges.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ATLAS_FILENAME = "tileset.png"
MANIFEST_FILENAME = "tileset.json"
EXPECTED_MANIFEST_VERSION = "gamefactory3a.tileset_manifest.v1"

#: A tileable atlas whose border is this much harder than its own interior shows
#: seams in game. 1.0 means "the join moves as much as the art already does".
SEAM_TOLERANCE = 2.0

#: Share of tiles that may be exact duplicates before it is worth reporting.
#: Duplicates are not a defect — autotiles are full of them — so this only feeds a
#: metric, never a failure.
DUPLICATE_SHARE_REPORT = 0.25

METRIC_KEYS = (
    "manifest_ok",
    "atlas_ok",
    "grid_exact",
    "tile_count",
    "tiles_power_of_two",
    "atlas_power_of_two",
    "seam_ok",
    "seam_gap",
    "duplicate_share",
    "empty_tile_share",
)


def _failed(message: str) -> dict[str, Any]:
    metrics: dict[str, Any] = {key: 0.0 for key in METRIC_KEYS}
    metrics["error"] = message
    return metrics


def evaluate(result: dict, task: dict | None = None) -> dict[str, Any]:
    """
    Score one tile atlas.

    Args:
        result: The operator's return dict. Only `output_dir` is used.
        task:   Original task dict. Read for a `tileable` override; the manifest's
                own declaration wins.

    Returns:
        Flat `{metric: float}`. On a missing or unreadable artifact every metric is
        `0.0` plus an `"error"` string.
    """
    from PIL import Image

    from operators.gen_tileset.funcs.tile_atlas import (
        duplicate_groups,
        edge_seam_gap,
        is_power_of_two,
        slice_tiles,
    )

    task = task or {}
    output_dir = result.get("output_dir")
    if not output_dir:
        return _failed("result has no output_dir")

    task_dir = Path(output_dir)
    manifest_path = task_dir / MANIFEST_FILENAME
    atlas_path = task_dir / ATLAS_FILENAME
    if not manifest_path.is_file():
        return _failed(f"{MANIFEST_FILENAME} not found in {task_dir}")
    if not atlas_path.is_file():
        return _failed(f"{ATLAS_FILENAME} not found in {task_dir}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return _failed(f"{MANIFEST_FILENAME} is unreadable: {exc}")
    if not isinstance(manifest, dict) or manifest.get("schema_version") != EXPECTED_MANIFEST_VERSION:
        return _failed(f"{MANIFEST_FILENAME} has an unexpected schema_version")

    metrics: dict[str, Any] = {key: 0.0 for key in METRIC_KEYS}
    metrics["manifest_ok"] = 1.0

    try:
        atlas = Image.open(atlas_path).convert("RGBA")
    except Exception as exc:  # a bad artifact is a score, not a crash
        metrics["error"] = f"could not open {ATLAS_FILENAME}: {exc}"
        return metrics
    metrics["atlas_ok"] = 1.0

    tile_w = int(manifest.get("tile_width", 0))
    tile_h = int(manifest.get("tile_height", 0))
    columns = int(manifest.get("columns", 0))
    rows = int(manifest.get("rows", 0))
    margin = int(manifest.get("margin", 0))
    spacing = int(manifest.get("spacing", 0))

    # ── grid ──────────────────────────────────────────────────────────────────
    # The declared grid must tile the atlas exactly. A one-pixel discrepancy means
    # the slices are subtly sheared, which produces a map that drifts.
    grid_exact = (
        tile_w > 0 and tile_h > 0 and columns > 0 and rows > 0
        and atlas.width == margin * 2 + columns * tile_w + max(columns - 1, 0) * spacing
        and atlas.height == margin * 2 + rows * tile_h + max(rows - 1, 0) * spacing
    )
    metrics["grid_exact"] = 1.0 if grid_exact else 0.0
    metrics["tile_count"] = float(columns * rows) if columns > 0 and rows > 0 else 0.0
    metrics["tiles_power_of_two"] = 1.0 if (
        is_power_of_two(tile_w) and is_power_of_two(tile_h)) else 0.0
    metrics["atlas_power_of_two"] = 1.0 if (
        is_power_of_two(atlas.width) and is_power_of_two(atlas.height)) else 0.0

    if not grid_exact:
        metrics["error"] = (
            f"declared grid {columns}x{rows} of {tile_w}x{tile_h} (margin {margin}, "
            f"spacing {spacing}) does not match atlas {atlas.width}x{atlas.height}"
        )
        return metrics

    tiles = slice_tiles(atlas, tile_w, tile_h, columns, rows, margin, spacing)

    # ── duplicates and emptiness (reported, never failed) ─────────────────────
    groups = duplicate_groups(tiles)
    duplicates = sum(len(members) - 1 for members in groups.values())
    metrics["duplicate_share"] = round(duplicates / len(tiles), 4) if tiles else 0.0
    metrics["duplicate_group_count"] = float(len(groups))

    empty = 0
    for tile in tiles:
        if tile["image"].convert("RGBA").getbbox() is None:
            empty += 1
    metrics["empty_tile_share"] = round(empty / len(tiles), 4) if tiles else 0.0

    # ── tileability ───────────────────────────────────────────────────────────
    tileable = bool(manifest.get("tileable", task.get("tileable", False)))
    gap = edge_seam_gap(tiles)
    metrics["seam_gap"] = gap
    if tileable:
        # `<=` with no lower bound: a gap of exactly 0.0 is a border that is
        # indistinguishable from the interior — a perfectly seamless tile, which
        # is the best possible result, not a measurement failure.
        metrics["seam_ok"] = 1.0 if gap <= SEAM_TOLERANCE else 0.0
    else:
        # Not declared tileable: the seam is not a defect, so it does not fail.
        # Blocking here would make the gate wrong for every decorative atlas.
        metrics["seam_ok"] = 1.0

    return metrics


__all__ = [
    "ATLAS_FILENAME",
    "DUPLICATE_SHARE_REPORT",
    "EXPECTED_MANIFEST_VERSION",
    "MANIFEST_FILENAME",
    "METRIC_KEYS",
    "SEAM_TOLERANCE",
    "evaluate",
]
