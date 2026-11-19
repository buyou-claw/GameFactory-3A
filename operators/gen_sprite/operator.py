"""
operators/gen_sprite/operator.py

GenSpriteOperator — composes per-direction animation frames into a uniform sprite
atlas plus the frame manifest a game and an engine importer both need.

**Why there is no "sprite generator" here.** This framework does not draw pixels:
it has no model that produces pixel art, and pretending otherwise would be the
dishonest part of an asset pipeline. What it does own is everything *after* the
art exists — cell uniformity, direction completeness, frame alignment, left/right
correctness, and the engine hand-off. So the frames arrive from somewhere
(a licensed pack, an artist, or a generator the caller wired in) and this operator
turns them into a sheet that cannot silently be wrong.

Two frame sources, both injectable:

  * ``frame_source`` — a directory laid out as ``<dir>/<direction>/<frame>.png``.
  * ``frames``        — an in-memory ``{direction: [PIL.Image, ...]}`` mapping,
    which is what the harness stub uses and what a generator wrapper would return.

Output layout — two modes, chosen by whether ``output_dir`` is given:
  * per-game (default):  test_data/outputs/<game_id>/<run_id>/assets/sprite/<task_id>/
  * flat (legacy):       <output_dir>/<task_id>_sprite.png (+ _sprite.json)

Usage:
    from operators.gen_sprite.operator import GenSpriteOperator

    operator = GenSpriteOperator(run_id="default")
    result = operator.run({
        "game_id": "gameA_fighting_arena_ue",
        "task_id": "hero_walk_8way",
        "frame_source": "assets/hero/walk",
        "directions": ["down", "down_right", "right", "up_right",
                       "up", "up_left", "left", "down_left"],
        "cell_width": 64,
        "cell_height": 64,
    })
    print(result["sprite_path"], result["direction_count"])
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

TASK_KIND = "sprite"

#: Fixed artifact filenames for per-game mode (`task_id` is already the directory).
ATLAS_FILENAME = "sprite.png"
MANIFEST_FILENAME = "sprite.json"
SCHEMA_VERSION = "gamefactory3a.sprite_manifest.v1"


class GenSpriteOperator:
    """Pack and verify one sprite atlas. Needs no model and no GPU."""

    def __init__(
        self,
        output_dir: Optional[str] = None,
        run_id: str = "default",
        default_game_id: Optional[str] = None,
        cell_width: int = 64,
        cell_height: int = 64,
        scale_mode: str = "fit",
    ):
        """
        Args:
            output_dir: Legacy flat output directory; ``None`` selects per-game layout.
            run_id: Run directory name used in per-game mode.
            default_game_id: Fallback when a task carries no game association.
            cell_width / cell_height: Atlas cell size; every cell is exactly this.
            scale_mode: ``"fit"`` scales frames down to fit (never up), ``"center"``
                pastes at native size.
        """
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.cell_width = int(cell_width)
        self.cell_height = int(cell_height)
        self.scale_mode = scale_mode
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
            return (game_id, base, base / f"{task_id}_sprite.png",
                    base / f"{task_id}_sprite.json")

        from pipeline.common import paths

        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
        return game_id, task_dir, task_dir / ATLAS_FILENAME, task_dir / MANIFEST_FILENAME

    # ------------------------------------------------------------------
    # Frame resolution
    # ------------------------------------------------------------------

    def _resolve_frames(self, inp: dict) -> dict[str, list[Any]]:
        """
        Gather the frames to pack, from memory first, then from disk.

        Raises:
            ValueError: neither source is present, or the result is empty.
        """
        from operators.gen_sprite.funcs.pack_sprite import (
            discover_frames,
            frames_from_images,
            normalize_direction,
        )

        injected = inp.get("frames")
        if injected:
            if not isinstance(injected, dict):
                raise ValueError("`frames` must be a mapping of direction -> frames.")
            return frames_from_images(injected)

        source = inp.get("frame_source") or inp.get("frames_dir")
        if not source:
            raise ValueError(
                "A sprite task needs frames: pass `frames` (direction -> PIL images) or "
                "`frame_source` (a directory of <direction>/<frame>.png). This framework "
                "does not draw pixel art — see agent_skills/asset_qa/sprite/SKILL.md."
            )

        from pipeline.common import paths
        from PIL import Image

        # `discover_frames` returns paths; load them here so everything downstream
        # — and the manifest — works on images, which is what `pack_sprite` takes.
        discovered = discover_frames(paths.resolve_input_path(source),
                                     pattern=str(inp.get("frame_glob", "*.png")))
        grouped = {
            direction: [Image.open(frame) for frame in frames]
            for direction, frames in discovered.items()
        }
        # Honour an explicit direction subset/order when the task gives one.
        requested = inp.get("directions")
        if requested:
            wanted = [normalize_direction(d) for d in requested]
            missing = [d for d in wanted if d not in grouped]
            if missing:
                raise ValueError(
                    f"requested directions missing from {source}: {missing}. "
                    f"Found: {sorted(grouped)}"
                )
            grouped = {d: grouped[d] for d in wanted}
        return grouped

    def run(self, inp: dict) -> dict:
        """Pack exactly one sprite atlas from a task dict."""
        from operators.gen_sprite.funcs.pack_sprite import pack_sprite

        task_id = str(inp.get("task_id", f"task_{int(time.time())}"))
        game_id, task_dir, atlas_target, manifest_target = self._resolve_out_paths(inp, task_id)

        t0 = time.time()
        grouped = self._resolve_frames(inp)
        packed = pack_sprite(
            grouped,
            cell_width=int(inp.get("cell_width", self.cell_width)),
            cell_height=int(inp.get("cell_height", self.cell_height)),
            scale_mode=str(inp.get("scale_mode", self.scale_mode)),
            return_intermediate=True,
        )
        elapsed = time.time() - t0

        atlas = packed["atlas"]
        manifest: dict[str, Any] = packed["manifest"]
        manifest.update({
            "task_id": task_id,
            "game_id": game_id or "_scratch",
            "run_id": self.run_id if self.output_dir is None else None,
            "grounded": bool(inp.get("grounded", True)),
            "animation": inp.get("animation") or task_id,
        })

        atlas_target.parent.mkdir(parents=True, exist_ok=True)
        atlas.save(atlas_target)
        manifest_target.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        boxes = [f for f in manifest["frames"] if f["content_pixels"] > 0]
        result = {
            "task_id": task_id,
            "sprite_path": str(atlas_target),
            "sprite_manifest_path": str(manifest_target),
            "game_id": game_id,
            "task_kind": TASK_KIND,
            "output_dir": str(task_dir),
            "schema_version": SCHEMA_VERSION,
            "cell_width": manifest["cell_width"],
            "cell_height": manifest["cell_height"],
            "columns": manifest["columns"],
            "rows": manifest["rows"],
            "direction_count": len(manifest["directions"]),
            "frame_count": len(manifest["frames"]),
            "empty_frame_count": len(manifest["frames"]) - len(boxes),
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
                "directions": manifest["directions"],
                "frames_per_direction": manifest["frames_per_direction"],
                "scale_mode": manifest["scale_mode"],
                "frame_source": str(inp.get("frame_source") or ""),
                "grounded": manifest["grounded"],
            })
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Run a list of sprite tasks sequentially."""
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """
        Score existing artifacts. Reads only — never regenerates.

        Raises nothing: `metrics.evaluate` reports failures as `0.0` metrics plus
        an `"error"` key.
        """
        from operators.gen_sprite.metrics import evaluate

        return evaluate(result, task)


__all__ = [
    "ATLAS_FILENAME",
    "MANIFEST_FILENAME",
    "SCHEMA_VERSION",
    "TASK_KIND",
    "GenSpriteOperator",
]
