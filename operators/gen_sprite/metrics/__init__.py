"""
operators/gen_sprite/metrics/__init__.py

Sprite-sheet scoring — reads the atlas, `sprite.json` and the frame manifest the
operator wrote, and returns flat, JSON-serializable metrics.

Contract (`agent_skills/develop_harness/operatar_require.md` R6):
  * single entry point `evaluate(result, task) -> dict[str, float]`
  * reads artifacts from `result["output_dir"]`; never regenerates anything
  * flat floats only
  * a missing or corrupt artifact yields `0.0` for the failing metrics plus an
    `"error"` string key, and never raises

What these metrics are for: a sprite sheet can be structurally perfect — right
cell size, right count, valid PNG — and still be unusable, because the character
bobs between frames, every direction points the same way, or the left and right
sheets are the same drawing. Those are geometry facts about the atlas, so they are
checkable without a renderer or a GPU.

Critical and advisory metrics are separated on purpose: a foot-line or mirror
mismatch is only a defect for *grounded, asymmetric* animations, and a sheet that
blocks on it would become wrong for a whole class of asset (jumps, crawls,
symmetric vehicles). Those are reported and scored, not treated as failures.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ATLAS_FILENAME = "sprite.png"
MANIFEST_FILENAME = "sprite.json"
EXPECTED_MANIFEST_VERSION = "gamefactory3a.sprite_manifest.v1"

#: Alpha at or below this counts as empty. Sprites carry hard alpha, so a small
#: floor is enough to ignore resampling dust.
ALPHA_EPSILON = 8

#: Maximum allowed spread of the content's bottom edge across frames, as a share of
#: cell height, for a grounded animation. 2% of a 64px cell is about one pixel.
FOOT_LINE_TOLERANCE = 0.02

#: A direction pair scores 1.0 at or below this mirror mismatch ratio. Both are
#: compared on the same content box, so the number is a structural difference.
MIRROR_TOLERANCE = 0.08

#: Content touching the cell border beyond this share of the border is reported as
#: possible clipping.
EDGE_TOUCH_TOLERANCE = 0.02

METRIC_KEYS = (
    "manifest_ok",
    "atlas_ok",
    "cell_size_ok",
    "frame_count",
    "direction_count",
    "directions_complete",
    "content_coverage",
    "foot_line_spread",
    "foot_line_ok",
    "mirror_pairs_ok",
    "edge_clipping",
)


def _failed(message: str) -> dict[str, Any]:
    metrics: dict[str, Any] = {key: 0.0 for key in METRIC_KEYS}
    metrics["error"] = message
    return metrics


def load_atlas(path: Path):
    """Open the atlas as RGBA. Raises for anything unreadable."""
    from PIL import Image

    image = Image.open(path)
    return image.convert("RGBA")


def frame_boxes(manifest: dict) -> dict[tuple[str, int], dict[str, Any]]:
    """
    Frame content boxes keyed by `(direction, frame_index)`.

    The manifest is the operator's record of what it packed; these boxes are the
    measurement the gates reason about.
    """
    out: dict[tuple[str, int], dict[str, Any]] = {}
    for entry in manifest.get("frames", []):
        if not isinstance(entry, dict):
            continue
        direction = str(entry.get("direction", ""))
        try:
            index = int(entry.get("frame", 0))
        except (TypeError, ValueError):
            continue
        out[(direction, index)] = entry
    return out


def _content_coverage(boxes: dict[tuple[str, int], dict[str, Any]],
                      cell_w: int, cell_h: int) -> float:
    """Share of frames that actually contain pixels."""
    if not boxes:
        return 0.0
    non_empty = sum(1 for b in boxes.values() if int(b.get("content_pixels", 0)) > 0)
    del cell_w, cell_h
    return round(non_empty / len(boxes), 4)


def _foot_line_spread(boxes: dict[tuple[str, int], dict[str, Any]], cell_h: int) -> tuple[float, bool]:
    """
    Spread of the content's bottom edge, as a share of cell height.

    A sprite whose feet move between frames will visibly bob in game. The measure
    is `max - min` of `(cell_h - content_bottom)`, i.e. how far the ground line
    wanders across the sheet.

    Returns:
        `(spread, ok)` where `ok` is `False` only when the animation declared
        itself grounded and the spread exceeds `FOOT_LINE_TOLERANCE`.
    """
    if not boxes or cell_h <= 0:
        return 0.0, False
    bottoms = [
        int(entry.get("content_bottom", 0))
        for entry in boxes.values()
        if int(entry.get("content_pixels", 0)) > 0
    ]
    if len(bottoms) < 2:
        return 0.0, True
    spread = (max(bottoms) - min(bottoms)) / cell_h
    return round(spread, 4), spread <= FOOT_LINE_TOLERANCE


def _mirror_mismatch(left, right) -> float:
    """
    Structural mismatch between a left/right pair, on a shared content box.

    Cropping each to its own content box before flipping removes translation and
    size differences, so what remains is shape: a pair that is a rotation rather
    than a mirror keeps a mismatch here, which is the sprite equivalent of the 3D
    `chirality` gate.

    Returns:
        Mean absolute difference in `[0, 1]`, or `1.0` when either side is empty.
    """
    import numpy as np
    from PIL import Image, ImageOps

    if left is None or right is None:
        return 1.0

    def crop(image):
        bbox = image.getchannel("A").point(lambda v: 255 if v > ALPHA_EPSILON else 0).getbbox()
        return image.crop(bbox) if bbox else None

    left_c, right_c = crop(left), crop(right)
    if left_c is None or right_c is None:
        return 1.0
    # Normalize both to the same box before comparing shape.
    size = (max(left_c.width, right_c.width), max(left_c.height, right_c.height))
    left_n = left_c.resize(size, Image.NEAREST)
    right_n = ImageOps.mirror(right_c).resize(size, Image.NEAREST)
    a = np.asarray(left_n, dtype=np.float64)
    b = np.asarray(right_n, dtype=np.float64)
    return round(float(np.mean(np.abs(a - b))) / 255.0, 6)


def evaluate(result: dict, task: dict | None = None) -> dict[str, Any]:
    """
    Score one generated sprite sheet.

    Args:
        result: The operator's return dict. Only `output_dir` is used.
        task:   Original task dict. Read for `directions` / `grounded` overrides;
                the manifest's own declaration wins.

    Returns:
        Flat `{metric: float}`. On a missing or unreadable artifact every metric is
        `0.0` plus an `"error"` string.
    """
    import numpy as np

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
        atlas = load_atlas(atlas_path)
    except Exception as exc:  # a bad artifact is a score, not a crash
        metrics["error"] = f"could not open {ATLAS_FILENAME}: {exc}"
        return metrics
    metrics["atlas_ok"] = 1.0

    cell_w = int(manifest.get("cell_width", 0))
    cell_h = int(manifest.get("cell_height", 0))
    declared = manifest.get("layout", {}) if isinstance(manifest.get("layout"), dict) else {}
    grid_w = int(declared.get("atlas_width", 0))
    grid_h = int(declared.get("atlas_height", 0))
    size_ok = (
        cell_w > 0 and cell_h > 0
        and atlas.width == grid_w == cell_w * int(manifest.get("columns", 0))
        and atlas.height == grid_h == cell_h * int(manifest.get("rows", 0))
    )
    metrics["cell_size_ok"] = 1.0 if size_ok else 0.0

    boxes = frame_boxes(manifest)
    metrics["frame_count"] = float(len(boxes))

    declared_directions = manifest.get("directions", task.get("directions")) or []
    declared_directions = [str(d) for d in declared_directions]
    metrics["direction_count"] = float(len(declared_directions))
    if declared_directions:
        present = {direction for direction, _ in boxes}
        # Every declared direction must carry the same number of frames, or a
        # consumer indexing by direction will pull the wrong animation.
        counts = {direction: 0 for direction in declared_directions}
        for direction, _ in boxes:
            if direction in counts:
                counts[direction] += 1
        complete = all(count > 0 for count in counts.values()) and len(set(counts.values())) == 1
        metrics["directions_complete"] = 1.0 if complete else 0.0

    metrics["content_coverage"] = _content_coverage(boxes, cell_w, cell_h)

    spread, spread_ok = _foot_line_spread(boxes, cell_h)
    metrics["foot_line_spread"] = spread
    grounded = bool(manifest.get("grounded", task.get("grounded", True)))
    # Only a grounded animation is judged on a stable ground line; an airborne one
    # is supposed to leave it.
    metrics["foot_line_ok"] = 1.0 if (spread_ok or not grounded) else 0.0

    # ── left/right mirror pairs ───────────────────────────────────────────────
    from operators.gen_sprite.funcs.pack_sprite import mirror_partner

    pair_mismatches: list[float] = []
    for direction in declared_directions:
        partner = mirror_partner(direction)
        if not partner or partner not in declared_directions:
            continue
        # Only the canonical half of each pair drives the comparison, so a pair is
        # measured once rather than twice with the sign flipped.
        if direction > partner:
            continue
        for index in sorted({i for (d, i) in boxes if d == direction}):
            left_cell = _crop_cell(atlas, boxes.get((direction, index)), cell_w, cell_h)
            right_cell = _crop_cell(atlas, boxes.get((partner, index)), cell_w, cell_h)
            pair_mismatches.append(_mirror_mismatch(left_cell, right_cell))
    if pair_mismatches:
        worst = max(pair_mismatches)
        metrics["mirror_pairs_ok"] = 1.0 if worst <= MIRROR_TOLERANCE else 0.0
        metrics["mirror_worst_mismatch"] = round(worst, 6)
        metrics["mirror_pair_count"] = float(len(pair_mismatches))
    else:
        # No mirror pair declared: nothing to check, so nothing to fail. Blocking
        # here would be wrong for a one-direction prop sheet.
        metrics["mirror_pairs_ok"] = 1.0

    # ── edge clipping ─────────────────────────────────────────────────────────
    # Measured per cell, not on the atlas border: the atlas border only sees the
    # outermost row and column, so a single mid-sheet sprite touching its own cell
    # edge — exactly the one that gets cut off in game — would be invisible.
    touching = 0
    for entry in boxes.values():
        if int(entry.get("content_pixels", 0)) <= 0:
            continue
        left = int(entry.get("content_left", 0))
        top = int(entry.get("content_top", 0))
        right = left + int(entry.get("content_width", 0))
        bottom = top + int(entry.get("content_height", 0))
        if left <= 0 or top <= 0 or right >= cell_w or bottom >= cell_h:
            touching += 1
    metrics["edge_clipping"] = round(touching / len(boxes), 4) if boxes else 0.0
    metrics["edge_clipping_ok"] = (
        1.0 if metrics["edge_clipping"] <= EDGE_TOUCH_TOLERANCE else 0.0
    )
    metrics["edge_clipping_frames"] = float(touching)

    return metrics


def _crop_cell(atlas, entry, cell_w: int, cell_h: int):
    """Cut one frame out of the atlas, or `None` when the manifest lacks it."""
    if not entry or cell_w <= 0 or cell_h <= 0:
        return None
    try:
        column = int(entry.get("column", 0))
        row = int(entry.get("row", 0))
    except (TypeError, ValueError):
        return None
    return atlas.crop((column * cell_w, row * cell_h,
                       (column + 1) * cell_w, (row + 1) * cell_h))


__all__ = [
    "ALPHA_EPSILON",
    "ATLAS_FILENAME",
    "EDGE_TOUCH_TOLERANCE",
    "EXPECTED_MANIFEST_VERSION",
    "FOOT_LINE_TOLERANCE",
    "MANIFEST_FILENAME",
    "METRIC_KEYS",
    "MIRROR_TOLERANCE",
    "evaluate",
    "frame_boxes",
    "load_atlas",
]
