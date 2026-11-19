"""
pipeline/assets_gen/gen_music/eval.py

Score music beds that a previous ``run.py`` produced. Generates nothing and loads
no model — it resolves each bed's artifacts and writes the scores to the run's
``eval/`` tree.

The loudness and peak figures are **re-measured from the WAV**, not read back out
of ``music.json``, so this is an independent check on the normalization the operator
claims to have applied. See ``operators/gen_music/metrics/``.

Usage, with EVAL=pipeline/assets_gen/gen_music/eval.py:

    python $EVAL --game gameC_fps_tactical_ue
    python $EVAL --game gameC_fps_tactical_ue --run-id baseline
    python $EVAL                                   # every game that has a bed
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

TASK_KIND = "music"


def load_results(game_id: str, run_id: str) -> list[dict]:
    """Read the results summary ``run.py`` wrote for one game and run."""
    summary = paths.results_summary_path(game_id, TASK_KIND, run_id)
    if not summary.is_file():
        raise FileNotFoundError(
            f"No {TASK_KIND} results for game={game_id!r} run_id={run_id!r} at {summary}. "
            f"Run pipeline/assets_gen/gen_music/run.py first."
        )
    return json.loads(summary.read_text(encoding="utf-8"))


def evaluate_results(results: list[dict], run_id: str) -> tuple[list[dict], dict]:
    """
    Score every bed and persist per-task metrics plus the aggregate.

    One task failing never aborts the sweep (pipeline_require.md R5.5).

    Returns:
        ``(scored, aggregate)``.
    """
    from operators.gen_music.metrics import evaluate

    scored: list[dict] = []
    for result in results:
        task_id = str(result.get("task_id", "?"))
        game_id = str(result.get("game_id") or paths.UNASSIGNED_GAME)
        try:
            metrics = evaluate(result, {"task_id": task_id})
        except Exception as exc:  # a broken artifact must not stop the sweep
            metrics = {"error": f"{type(exc).__name__}: {exc}"}
        scored.append({"task_id": task_id, "game_id": game_id, "metrics": metrics})

        out_dir = paths.eval_output_dir(game_id, TASK_KIND, task_id, run_id=run_id)
        (out_dir / "metrics.json").write_text(
            json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    return scored, _aggregate(scored, run_id)


def _aggregate(scored: list[dict], run_id: str) -> dict:
    """Mean of each numeric metric across beds, plus the task count."""
    buckets: dict[str, list[float]] = {}
    for entry in scored:
        for key, value in (entry.get("metrics") or {}).items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            buckets.setdefault(key, []).append(float(value))
    means = {key: round(sum(values) / len(values), 4) for key, values in sorted(buckets.items())}
    return {"task_kind": TASK_KIND, "run_id": run_id, "num_tasks": len(scored), "means": means}


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--game", default=None,
                    help=f"One game project (known: {paths.list_games()}); default is all.")
    ap.add_argument("--run-id", default=paths.DEFAULT_RUN_ID, help="Run directory to score.")
    ap.add_argument("--json", action="store_true", help="Print the aggregate as JSON.")
    args = ap.parse_args()

    games = [args.game] if args.game else paths.list_games()
    if not games:
        print("[eval] no game projects found under test_data/test_samples/.")
        return 0

    total = 0
    for game_id in games:
        try:
            results = load_results(game_id, args.run_id)
        except FileNotFoundError as exc:
            print(f"[eval] skip {game_id}: {exc}")
            continue

        scored, aggregate = evaluate_results(results, args.run_id)
        total += len(scored)

        summary_path = paths.eval_summary_path(game_id, args.run_id)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(aggregate, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        print(f"\n[eval] {game_id}  ({len(scored)} bed(s))")
        for entry in scored:
            metrics = entry["metrics"]
            if "error" in metrics:
                print(f"  · {entry['task_id']}: ERROR {metrics['error']}")
                continue
            print(
                f"  · {entry['task_id']}: srate_ok={metrics.get('sample_rate_ok')} "
                f"loudness_ok={metrics.get('loudness_ok')} "
                f"(err {metrics.get('loudness_error_lu')} LU) "
                f"peak_ok={metrics.get('peak_ok')} "
                f"seamless={metrics.get('loop_seamless')} "
                f"(ratio {metrics.get('loop_seam_ratio')}) "
                f"clipped={metrics.get('not_clipped')}"
            )
        print(f"  aggregate → {paths.rel_to_repo(summary_path)}")
        if args.json:
            print(json.dumps(aggregate, indent=2, ensure_ascii=False))

    print(f"\n[eval] done: {total} bed(s) scored")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
