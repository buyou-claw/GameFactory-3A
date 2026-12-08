"""
operators/gen_tileset/operator.py

GenTilesetOperator — slices a tile atlas into a grid descriptor, verifies the
grid, and records the measurements a map editor and an engine importer need.

**Why this exists rather than a tile *generator*.** Producing tileset art is a
drawing task — this framework does not draw, and inventing a crude procedural
tileset and calling it generation would be worse than saying so. What it does own
is everything that makes an existing atlas safe to use: a uniform grid, a
consistent gutter, knowable tile dimensions, and a measurement of whether the
tiles actually join.

The frames/atlas come from wherever the caller got them (a licensed pack, an
artist's export, a generator wrapper). This operator turns one into a described,
scored artifact.

Output layout — two modes, chosen by whether ``output_dir`` is given:
  * per-game (default):  test_data/outputs/<game_id>/<run_id>/assets/tileset/<task_id>/
  * flat (legacy):       <output_dir>/<task_id>_tileset.json (+ _tileset.png)

Usage:
    from operators.gen_tileset.operator import GenTilesetOperator

    operator = GenTilesetOperator(run_id="default")
    result = operator.run({
        "game_id": "gameB_forest_adventure_ue",
        "task_id": "forest_ground",
        "atlas_path": "assets/tiles/forest_ground.png",
        "tile_width": 16, "tile_height": 16, "columns": 8, "rows": 4,
        "tileable": True,
    })
    print(result["tileset_path"], result["tileset_manifest_path"])
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

TASK_KIND = "tileset"

#: Fixed artifact filenames for per-game mode (`task_id` is already the directory).
ATLAS_FILENAME = "tileset.png"
MANIFEST_FILENAME = "tileset.json"
SCHEMA_VERSION = "gamefactory3a.tileset_manifest.v1"


class GenTilesetOperator:
    """Describe and verify one tile atlas. Needs no model and no GPU."""

    def __init__(
        self,
        output_dir: Optional[str] = None,
        run_id: str = "default",
        default_game_id: Optional[str] = None,
        tile_width: int = 16,
        tile_height: int = 16,
        margin: int = 0,
        spacing: int = 0,
    ):
        """
        Args:
            output_dir: Legacy flat output directory; ``None`` selects per-game layout.
            run_id: Run directory name used in per-game mode.
            default_game_id: Fallback when a task carries no game association.
            tile_width / tile_height: Tile size, overridable per task.
            margin: Padding around the whole grid, in pixels.
            spacing: Gutter between tiles, in pixels.
        """
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.tile_width = int(tile_width)
        self.tile_height = int(tile_height)
        self.margin = int(margin)
        self.spacing = int(spacing)
        self.output_dir = Path(output_dir) if output_dir else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Output mode resolution — the single place that branches on the mode
    # ------------------------------------------------------------------

    def _resolve_out_paths(self, inp: dict, task_id: str) -> tuple[str, Path, Path, Path]:
        if self.output_dir is not None:
            game_id = str(inp.get("game_id") or inp.get("game") or "")
            base = self.output_dir
            return (game_id, base, base / f"{task_id}_tileset.png",
                    base / f"{task_id}_tileset.json")

        from pipeline.common import paths

        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
        return game_id, task_dir, task_dir / ATLAS_FILENAME, task_dir / MANIFEST_FILENAME

    # ------------------------------------------------------------------

    def _resolve_atlas(self, inp: dict):
        """Open the source atlas, from an injected image or from a task path."""
        from PIL import Image

        injected = inp.get("atlas")
        if injected is not None:
            if not isinstance(injected, Image.Image):
                raise ValueError("`atlas` must be a PIL.Image.")
            return injected.convert("RGBA")

        source = inp.get("atlas_path") or inp.get("image_path")
        if not source:
            raise ValueError(
                "A tileset task needs an atlas: pass `atlas` (a PIL.Image) or "
                "`atlas_path`. This framework does not draw tileset art — see "
                "agent_skills/asset_qa/tileset/SKILL.md."
            )

        from pipeline.common import paths

        resolved = paths.resolve_input_path(source)
        if not Path(resolved).is_file():
            raise FileNotFoundError(f"atlas not found: {resolved}")
        return Image.open(resolved).convert("RGBA")

    def run(self, inp: dict) -> dict:
        """Slice and describe exactly one tile atlas from a task dict."""
        from operators.gen_tileset.funcs.tile_atlas import (
            duplicate_groups,
            expected_extent,
            is_power_of_two,
            slice_tiles,
        )

        task_id = str(inp.get("task_id", f"task_{int(time.time())}"))
        game_id, task_dir, atlas_target, manifest_target = self._resolve_out_paths(inp, task_id)

        t0 = time.time()
        atlas = self._resolve_atlas(inp)
        tile_w = int(inp.get("tile_width", self.tile_width))
        tile_h = int(inp.get("tile_height", self.tile_height))
        margin = int(inp.get("margin", self.margin))
        spacing = int(inp.get("spacing", self.spacing))

        # Derive the grid from the atlas when the task does not state it, so a
        # caller with a plain atlas is not forced to count tiles by hand.
        columns = inp.get("columns")
        rows = inp.get("rows")
        if columns and rows:
            columns, rows = int(columns), int(rows)
        else:
            stride_x = tile_w + spacing
            stride_y = tile_h + spacing
            columns = max((atlas.width - 2 * margin + spacing) // stride_x, 0)
            rows = max((atlas.height - 2 * margin + spacing) // stride_y, 0)

        tiles = slice_tiles(atlas, tile_w, tile_h, columns, rows, margin, spacing)
        elapsed = time.time() - t0

        expected_w, expected_h = expected_extent(tile_w, tile_h, columns, rows, margin, spacing)
        duplicates = duplicate_groups(tiles)
        tileable = bool(inp.get("tileable", False))

        manifest: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "task_id": task_id,
            "game_id": game_id or "_scratch",
            "run_id": self.run_id if self.output_dir is None else None,
            "tile_width": tile_w,
            "tile_height": tile_h,
            "columns": columns,
            "rows": rows,
            "tile_count": len(tiles),
            "margin": margin,
            "spacing": spacing,
            # Whether these tiles are supposed to join. Reported per artifact so the
            # seam metric is not applied to a decorative tile that should have edges.
            "tileable": tileable,
            "expected_atlas_width": expected_w,
            "expected_atlas_height": expected_h,
            "atlas_width": atlas.width,
            "atlas_height": atlas.height,
            "power_of_two": is_power_of_two(atlas.width) and is_power_of_two(atlas.height),
            "duplicate_groups": {digest: members for digest, members in duplicates.items()},
            "duplicate_tile_count": sum(len(members) - 1 for members in duplicates.values()),
            "tiles": [
                {
                    "index": tile["index"],
                    "column": tile["column"],
                    "row": tile["row"],
                    "x": tile["x"],
                    "y": tile["y"],
                    "width": tile_w,
                    "height": tile_h,
                }
                for tile in tiles
            ],
        }

        atlas_target.parent.mkdir(parents=True, exist_ok=True)
        atlas.save(atlas_target)
        manifest_target.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        result = {
            "task_id": task_id,
            "tileset_path": str(atlas_target),
            "tileset_manifest_path": str(manifest_target),
            "game_id": game_id,
            "task_kind": TASK_KIND,
            "output_dir": str(task_dir),
            "schema_version": SCHEMA_VERSION,
            "tile_width": tile_w,
            "tile_height": tile_h,
            "columns": columns,
            "rows": rows,
            "tile_count": len(tiles),
            "margin": margin,
            "spacing": spacing,
            "tileable": tileable,
            "duplicate_tile_count": manifest["duplicate_tile_count"],
            "atlas_width": atlas.width,
            "atlas_height": atlas.height,
            "elapsed_sec": round(elapsed, 2),
            "model": None,
        }

        if self.output_dir is None:
            from pipeline.common import paths

            paths.write_task_meta(task_dir, {
                **result,
                "run_id": self.run_id,
                "expected_atlas_width": expected_w,
                "expected_atlas_height": expected_h,
                "power_of_two": manifest["power_of_two"],
                "atlas_path": str(inp.get("atlas_path") or ""),
            })
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Run a list of tileset tasks sequentially."""
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """
        Score existing artifacts. Reads only — never regenerates.

        Raises nothing: `metrics.evaluate` reports failures as `0.0` metrics plus
        an `"error"` key.
        """
        from operators.gen_tileset.metrics import evaluate

        return evaluate(result, task)


__all__ = [
    "ATLAS_FILENAME",
    "MANIFEST_FILENAME",
    "SCHEMA_VERSION",
    "TASK_KIND",
    "GenTilesetOperator",
]
