"""
Tileset batch/demo runner.

One registered ``tileset`` task slices a tile atlas into a grid descriptor, verifies
that the declared grid actually matches the atlas, and measures whether the tiles
join. See ``agent_skills/asset_qa/tileset/SKILL.md``.

**This runner does not draw tileset art**, and neither does the framework. The atlas
is the input; what this owns is the grid, the gutter, the tile dimensions, and the
seam measurement that decides whether the atlas renders as a map or as graph paper.

Examples:
    # From a task list
    python pipeline/assets_gen/gen_tileset/run.py --game gameB_forest_adventure_ue

    # One ad-hoc atlas; the grid is derived from the image when not stated
    python pipeline/assets_gen/gen_tileset/run.py \
        --atlas-path assets/tiles/forest_ground.png \
        --tile-width 16 --tile-height 16 --tileable --task-id forest_ground
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pipeline.common import paths  # noqa: E402

TASK_KIND = "tileset"

DEFAULT_TASKS = paths.collect_jsonl(TASK_KIND)


def load_atlas(atlas_path: str):
    """
    Open a source tile atlas.

    There is no model to load for this asset family: the atlas *is* the input. This
    function exists so the runner honours the same ``load_*`` → ``make_operator`` →
    ``generate`` shape as every other task kind.

    Returns:
        A `PIL.Image` in RGBA.
    """
    from PIL import Image

    resolved = paths.resolve_input_path(atlas_path)
    if not Path(resolved).is_file():
        raise FileNotFoundError(f"atlas not found: {resolved}")
    print(f"[run] atlas source: {paths.rel_to_repo(resolved)}")
    return Image.open(resolved).convert("RGBA")


def make_operator(atlas=None, output_dir=None,
                  run_id: str = paths.DEFAULT_RUN_ID,
                  default_game_id=None,
                  tile_width: int = 16,
                  tile_height: int = 16,
                  margin: int = 0,
                  spacing: int = 0):
    """Wire the atlas source into the tileset operator. The only wiring point."""
    from operators.gen_tileset.operator import GenTilesetOperator

    del atlas  # the atlas travels per task, not on the operator
    return GenTilesetOperator(
        output_dir=output_dir,
        run_id=run_id,
        default_game_id=default_game_id,
        tile_width=tile_width,
        tile_height=tile_height,
        margin=margin,
        spacing=spacing,
    )


def generate(inp: dict, operator) -> dict:
    """Slice and describe exactly one tile atlas from a task dict."""
    return operator.run(inp)


def run_from_jsonl(tasks_path, operator, game_filter=None) -> list[dict]:
    """Batch-drive ``generate()`` over a task list."""
    results: list[dict] = []
    for task, game_id in paths.iter_tasks(tasks_path, game_filter=game_filter):
        task_id = task.get("task_id", "?")
        # Resolve a repo-relative atlas_path so a task list works from any CWD.
        for key in ("atlas_path", "image_path"):
            if task.get(key):
                task[key] = str(paths.resolve_input_path(task[key]))
        print(f"[run] {game_id} :: {task_id} … ", end="", flush=True)
        result = generate(task, operator)
        results.append(result)
        print(
            f"ok  {result['columns']}x{result['rows']} tiles of "
            f"{result['tile_width']}x{result['tile_height']}  "
            f"duplicates={result['duplicate_tile_count']}  elapsed={result['elapsed_sec']}s"
        )
    return results


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--game", default=None,
                    help=f"Restrict to one game project (known: {paths.list_games()})")
    ap.add_argument("--tasks", default=None,
                    help="Explicit task list jsonl; overrides the --game lookup.")
    ap.add_argument("--run-id", default=paths.DEFAULT_RUN_ID,
                    help="Run directory name; 'auto' for a timestamp.")
    ap.add_argument("--out-dir", default=None,
                    help="Legacy flat output directory; bypasses the per-game layout.")
    ap.add_argument("--atlas-path", default=None,
                    help="Single-demo mode: source tile atlas image.")
    ap.add_argument("--tile-width", type=int, default=16, help="Tile width in pixels.")
    ap.add_argument("--tile-height", type=int, default=16, help="Tile height in pixels.")
    ap.add_argument("--columns", type=int, default=None,
                    help="Grid columns; derived from the atlas when omitted.")
    ap.add_argument("--rows", type=int, default=None,
                    help="Grid rows; derived from the atlas when omitted.")
    ap.add_argument("--margin", type=int, default=0, help="Padding around the grid.")
    ap.add_argument("--spacing", type=int, default=0, help="Gutter between tiles.")
    ap.add_argument("--tileable", action="store_true",
                    help="These tiles are meant to join, so the seam gate applies.")
    ap.add_argument("--task-id", default=None, help="Single-demo mode task id.")
    args = ap.parse_args()

    run_id = paths.new_run_id() if args.run_id == "auto" else args.run_id
    operator = make_operator(
        output_dir=args.out_dir,
        run_id=run_id,
        default_game_id=args.game,
        tile_width=args.tile_width,
        tile_height=args.tile_height,
        margin=args.margin,
        spacing=args.spacing,
    )

    if args.atlas_path:
        task = {
            "task_id": args.task_id or f"demo_{int(time.time())}",
            "atlas_path": str(paths.resolve_input_path(args.atlas_path)),
            "tile_width": args.tile_width,
            "tile_height": args.tile_height,
            "margin": args.margin,
            "spacing": args.spacing,
            "tileable": args.tileable,
        }
        if args.game:
            task["game_id"] = args.game
        if args.columns and args.rows:
            task["columns"] = args.columns
            task["rows"] = args.rows
        print(f"[run] atlas: {paths.rel_to_repo(task['atlas_path'])}")
        result = generate(task, operator)
        print(
            f"[run] ok  {result['columns']}x{result['rows']} tiles  "
            f"{result['atlas_width']}x{result['atlas_height']}px  "
            f"tileable={result['tileable']}  duplicates={result['duplicate_tile_count']}"
        )
        results = [result]
    else:
        tasks_path = paths.resolve_tasks_path(TASK_KIND, args.tasks, args.game)
        print(f"[run] tasks: {paths.rel_to_repo(tasks_path)}")
        results = run_from_jsonl(tasks_path, operator, game_filter=args.game)
        if not results:
            print("[run] no tasks matched — nothing to do.")
            return 0

    if args.out_dir:
        Path(args.out_dir, "results_summary.json").write_text(
            json.dumps(results, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        print(f"[run] legacy flat summary: "
              f"{paths.rel_to_repo(Path(args.out_dir, 'results_summary.json'))}")
    else:
        for path in paths.write_results_summary(results, TASK_KIND, run_id):
            print(f"[run] summary: {paths.rel_to_repo(path)}")

    print(f"[run] done: {len(results)} atlas(es)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
