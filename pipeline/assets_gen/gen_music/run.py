"""
Music batch/demo runner.

One registered ``music`` task produces a delivery-ready looping bed: sample rate,
channel layout, integrated loudness against a target, a true-peak ceiling, and a
loop-seam measurement — all settled before the artifact exists. See
``agent_skills/asset_qa/music/SKILL.md``.

The model is injected; this runner does not pick one. A backend must expose::

    infer(prompt=..., duration_sec=..., seed=...) -> {"waveform": ..., "sample_rate": ...}

Examples:
    python pipeline/assets_gen/gen_music/run.py --game gameC_fps_tactical_ue
    python pipeline/assets_gen/gen_music/run.py --backend ace_step \
        --prompt "driving combat loop, 128 BPM, seamless" --duration 30 \
        --task-id combat_loop
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from pipeline.common import paths  # noqa: E402

TASK_KIND = "music"

#: Weight id per backend. `ace_step` is the recommended open route; the weights
#: themselves carry their own licence — verify it before shipping, per the Skill.
DEFAULT_CKPT = os.environ.get("AAAGF_MUSIC_CKPT", "ACE-Step/ACE-Step-v1-3.5B")

BACKENDS = ("ace_step", "musicgen", "audiogen")

DEFAULT_TASKS = paths.collect_jsonl(TASK_KIND)


def load_music_model(ckpt: str = DEFAULT_CKPT, device: str = "cuda", backend: str = "ace_step"):
    """
    Load the music backend.

    Args:
        ckpt:   Weights path or repo id.
        device: Inference device.
        backend: One of ``BACKENDS``.

    Returns:
        A loaded backend exposing ``infer(prompt=..., duration_sec=..., seed=...)``.

    Raises:
        RuntimeError: no wrapper for this backend ships with the repository yet, or
            its dependency is missing. The message states the required interface so
            a caller can inject their own backend instead.
    """
    print(f"[run] music backend: {backend} (weights: {ckpt}, device: {device})")
    raise RuntimeError(
        f"No music model wrapper ships with this repository for backend={backend!r}. "
        f"Music is the one asset family where the framework supplies the *pipeline* "
        f"(loudness, peak, loop seam, metadata) but not the generator. To run this end "
        f"to end, write a wrapper under models/gen_music/ that exposes "
        f"infer(prompt=..., duration_sec=..., seed=...) -> "
        f"{{'waveform': np.ndarray[channels, samples], 'sample_rate': int}} "
        f"and return it from load_music_model(), then pass it to make_operator(). "
        f"See agent_skills/asset_qa/music/SKILL.md — several widely used music "
        f"weights are non-commercial, so check the licence before shipping."
    )


def make_operator(model, output_dir=None,
                  run_id: str = paths.DEFAULT_RUN_ID,
                  default_game_id=None,
                  target_lufs: float = -16.0,
                  peak_ceiling_dbtp: float = -1.0):
    """Wire the loaded music model into the music operator. The only wiring point."""
    from operators.gen_music.operator import GenMusicOperator

    return GenMusicOperator(
        music_model=model,
        output_dir=output_dir,
        run_id=run_id,
        default_game_id=default_game_id,
        target_lufs=target_lufs,
        peak_ceiling_dbtp=peak_ceiling_dbtp,
    )


def generate(inp: dict, operator) -> dict:
    """Generate exactly one music bed from a task dict."""
    return operator.run(inp)


def run_from_jsonl(tasks_path, operator, game_filter=None) -> list[dict]:
    """Batch-drive ``generate()`` over a task list."""
    results: list[dict] = []
    for task, game_id in paths.iter_tasks(tasks_path, game_filter=game_filter):
        task_id = task.get("task_id", "?")
        print(f"[run] {game_id} :: {task_id} … ", end="", flush=True)
        result = generate(task, operator)
        results.append(result)
        print(
            f"ok  {result['duration_sec']}s @ {result['sample_rate']}Hz  "
            f"lufs={result['loudness_lufs']}  seam={result['loop_seam_ratio']}  "
            f"elapsed={result['elapsed_sec']}s"
        )
    return results


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--backend", choices=BACKENDS, default="ace_step",
                    help="Music backend to load.")
    ap.add_argument("--ckpt", default=DEFAULT_CKPT, help="Weights path or repo id.")
    ap.add_argument("--game", default=None,
                    help=f"Restrict to one game project (known: {paths.list_games()})")
    ap.add_argument("--tasks", default=None,
                    help="Explicit task list jsonl; overrides the --game lookup.")
    ap.add_argument("--run-id", default=paths.DEFAULT_RUN_ID,
                    help="Run directory name; 'auto' for a timestamp.")
    ap.add_argument("--out-dir", default=None,
                    help="Legacy flat output directory; bypasses the per-game layout.")
    ap.add_argument("--device", default="cuda", help="Inference device.")
    ap.add_argument("--target-lufs", type=float, default=-16.0,
                    help="Integrated loudness target the bed is normalized to.")
    ap.add_argument("--peak-ceiling-dbtp", type=float, default=-1.0,
                    help="True-peak ceiling in dBTP.")
    ap.add_argument("--prompt", default=None,
                    help="Single-demo mode: one bed from this prompt.")
    ap.add_argument("--duration", type=float, default=30.0,
                    help="Single-demo mode: bed length in seconds.")
    ap.add_argument("--task-id", default=None, help="Single-demo mode task id.")
    ap.add_argument("--no-loop", action="store_true",
                    help="Single-demo mode: a one-shot, so the seam is not scored.")
    ap.add_argument("--seed", type=int, default=42, help="Generation seed.")
    args = ap.parse_args()

    run_id = paths.new_run_id() if args.run_id == "auto" else args.run_id
    model = load_music_model(ckpt=args.ckpt, device=args.device, backend=args.backend)
    operator = make_operator(
        model,
        output_dir=args.out_dir,
        run_id=run_id,
        default_game_id=args.game,
        target_lufs=args.target_lufs,
        peak_ceiling_dbtp=args.peak_ceiling_dbtp,
    )

    if args.prompt:
        task = {
            "task_id": args.task_id or f"demo_{int(time.time())}",
            "prompt": args.prompt,
            "duration_sec": args.duration,
            "loop_required": not args.no_loop,
            "seed": args.seed,
        }
        if args.game:
            task["game_id"] = args.game
        print(f"[run] prompt: {args.prompt[:100]}")
        result = generate(task, operator)
        print(
            f"[run] ok  {result['duration_sec']}s @ {result['sample_rate']}Hz  "
            f"lufs={result['loudness_lufs']} (err {result['loudness_error_lu']})  "
            f"peak={result['true_peak_dbtp']}dBTP  seamless={result['loop_seamless']}"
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

    print(f"[run] done: {len(results)} bed(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
