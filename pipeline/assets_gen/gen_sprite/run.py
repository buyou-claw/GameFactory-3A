"""
Sprite/demo runner.

One registered ``sprite`` task composes per-direction animation frames into a
uniform atlas plus the frame manifest a game and an engine importer both need.
See ``agent_skills/asset_qa/sprite/SKILL.md``.

**This runner does not draw pixel art**, and neither does the framework. The frames
are the input, from wherever the caller obtained them — a licensed pack, an artist's
export, or a generator wrapper. What this owns is everything after that: cell
uniformity, direction completeness, foot-line stability, left/right correctness,
and the engine hand-off.

Examples:
    # From a directory of <direction>/<frame>.png
    python pipeline/assets_gen/gen_sprite/run.py --game gameA_fighting_arena_ue

    # One ad-hoc sheet
    python pipeline/assets_gen/gen_sprite/run.py \
        --frames-dir assets/hero/walk --task-id hero_walk \
        --directions down,down_right,right,up_right,up,up_left,left,down_left
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pipeline.common import paths  # noqa: E402

TASK_KIND = "sprite"

DEFAULT_TASKS = paths.collect_jsonl(TASK_KIND)


def load_frames(frames_dir: str, pattern: str = "*.png"):
    """
    Load a frame set from ``<frames_dir>/<direction>/<frame>.png``.

    There is no model to load for this asset family: the frames *are* the input, and
    the operator's job starts once they exist. This function exists so the runner
    honours the same ``load_*`` → ``make_operator`` → ``generate`` shape as every
    other task kind.

    Returns:
        `{direction: [PIL.Image]}`.
    """
    from operators.gen_sprite.funcs.pack_sprite import discover_frames, frames_from_images

    print(f"[run] frame source: {frames_dir}")
    return frames_from_images(discover_frames(frames_dir, pattern=pattern))


def make_operator(frames=None, output_dir=None,
                  run_id: str = paths.DEFAULT_RUN_ID,
                  default_game_id=None,
                  cell_width: int = 64,
                  cell_height: int = 64):
    """Wire the frame source into the sprite operator. The only wiring point."""
    from operators.gen_sprite.operator import GenSpriteOperator

    del frames  # frames travel per task, not on the operator
    return GenSpriteOperator(
        output_dir=output_dir,
        run_id=run_id,
        default_game_id=default_game_id,
        cell_width=cell_width,
        cell_height=cell_height,
    )


def generate(inp: dict, operator) -> dict:
    """Pack exactly one sprite atlas from a task dict."""
    return operator.run(inp)


def run_from_jsonl(tasks_path, operator, game_filter=None) -> list[dict]:
    """Batch-drive ``generate()`` over a task list."""
    results: list[dict] = []
    for task, game_id in paths.iter_tasks(tasks_path, game_filter=game_filter):
        task_id = task.get("task_id", "?")
        # Resolve a repo-relative frame_source so a task list works from any CWD.
        if task.get("frame_source"):
            task["frame_source"] = str(paths.resolve_input_path(task["frame_source"]))
        print(f"[run] {game_id} :: {task_id} … ", end="", flush=True)
        result = generate(task, operator)
        results.append(result)
        print(
            f"ok  {result['direction_count']}dir x {result['columns']}f  "
            f"{result['atlas_width']}x{result['atlas_height']}px  "
            f"elapsed={result['elapsed_sec']}s"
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
    ap.add_argument("--frames-dir", default=None,
                    help="Single-demo mode: <dir>/<direction>/<frame>.png.")
    ap.add_argument("--frame-glob", default="*.png", help="Frame filename pattern.")
    ap.add_argument("--directions", default=None,
                    help="Single-demo mode: comma-separated direction subset/order.")
    ap.add_argument("--task-id", default=None, help="Single-demo mode task id.")
    ap.add_argument("--cell-width", type=int, default=64, help="Atlas cell width.")
    ap.add_argument("--cell-height", type=int, default=64, help="Atlas cell height.")
    ap.add_argument("--grounded", dest="grounded", action="store_true", default=True,
                    help="Animation keeps its feet on a ground line (default).")
    ap.add_argument("--airborne", dest="grounded", action="store_false",
                    help="Animation leaves the ground, so the foot-line gate is skipped.")
    args = ap.parse_args()

    run_id = paths.new_run_id() if args.run_id == "auto" else args.run_id
    operator = make_operator(
        output_dir=args.out_dir,
        run_id=run_id,
        default_game_id=args.game,
        cell_width=args.cell_width,
        cell_height=args.cell_height,
    )

    if args.frames_dir:
        import time

        task = {
            "task_id": args.task_id or f"demo_{int(time.time())}",
            "frame_source": str(paths.resolve_input_path(args.frames_dir)),
            "frame_glob": args.frame_glob,
            "grounded": args.grounded,
            "cell_width": args.cell_width,
            "cell_height": args.cell_height,
        }
        if args.game:
            task["game_id"] = args.game
        if args.directions:
            task["directions"] = [d.strip() for d in args.directions.split(",") if d.strip()]
        print(f"[run] frames: {paths.rel_to_repo(task['frame_source'])}")
        result = generate(task, operator)
        print(
            f"[run] ok  {result['direction_count']} direction(s) x {result['columns']} frame(s)  "
            f"{result['atlas_width']}x{result['atlas_height']}px  "
            f"empty_frames={result['empty_frame_count']}"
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

    print(f"[run] done: {len(results)} sheet(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
