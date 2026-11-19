"""
pipeline/common/artifact_eval.py

Shared scoring sweep for task kinds whose ``eval.py`` differs only in names.

Several asset kinds — ``sprite``, ``tileset`` and future atlas-like families —
score the same way: read the run's results summary, call that kind's
``metrics.evaluate`` on each already-existing artifact, write one ``metrics.json``
per task, and aggregate the means. Duplicating that control flow per kind means a
fix to the sweep has to be applied in several places.

What belongs here is only the part the contracts already agree on. Kind-specific
decisions (which summary to read, which metrics to highlight, what the aggregate
means) stay in each ``eval.py``. This is not a runner: it generates nothing and
imports no model, per ``pipeline_require.md`` R5.

Called from the per-kind ``eval.py`` as::

    from pipeline.common.artifact_eval import run_eval_cli
    raise SystemExit(run_eval_cli(TASK_KIND, "operators.gen_sprite.metrics", __doc__))
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from pipeline.common import paths

#: Metrics where a higher value is the healthy direction, used for the CLI summary.
DEFAULT_HIGHLIGHT: tuple[str, ...] = ()


def load_results(game_id: str, task_kind: str, run_id: str) -> list[dict]:
    """Read the results summary ``run.py`` wrote for one game and run."""
    summary = paths.results_summary_path(game_id, task_kind, run_id)
    if not summary.is_file():
        raise FileNotFoundError(
            f"No {task_kind} results for game={game_id!r} run_id={run_id!r} at {summary}. "
            f"Run pipeline/assets_gen/gen_{task_kind}/run.py first."
        )
    return json.loads(summary.read_text(encoding="utf-8"))


def evaluate_results(task_kind: str, metrics_module: str, results: Sequence[dict],
                     run_id: str) -> tuple[list[dict], dict]:
    """
    Score every result and persist per-task metrics plus the aggregate.

    One task failing never aborts the sweep (``pipeline_require.md`` R5.5): its
    ``metrics.json`` records the error and the sweep continues.

    Args:
        task_kind: Registered kind, used for path resolution.
        metrics_module: Import path of the module exposing ``evaluate``.
        results: Result dicts from the run summary.
        run_id: Run directory to score.

    Returns:
        ``(scored, aggregate)`` where each scored entry is
        ``{task_id, game_id, metrics}``.
    """
    evaluate = importlib.import_module(metrics_module).evaluate

    scored: list[dict] = []
    for result in results:
        task_id = str(result.get("task_id", "?"))
        game_id = str(result.get("game_id") or paths.UNASSIGNED_GAME)
        try:
            metrics = evaluate(result, {"task_id": task_id})
        except Exception as exc:  # a broken artifact must not stop the sweep
            metrics = {"error": f"{type(exc).__name__}: {exc}"}
        scored.append({"task_id": task_id, "game_id": game_id, "metrics": metrics})

        out_dir = paths.eval_output_dir(game_id, task_kind, task_id, run_id=run_id)
        (out_dir / "metrics.json").write_text(
            json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    buckets: dict[str, list[float]] = {}
    for entry in scored:
        for key, value in (entry.get("metrics") or {}).items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            buckets.setdefault(key, []).append(float(value))
    aggregate = {
        "task_kind": task_kind,
        "run_id": run_id,
        "num_tasks": len(scored),
        "means": {key: round(sum(v) / len(v), 4) for key, v in sorted(buckets.items())},
    }
    return scored, aggregate


def _describe(task_id: str, metrics: dict[str, Any], highlight: Sequence[str]) -> str:
    """One-line-per-task summary for the CLI."""
    if "error" in metrics:
        return f"  · {task_id}: ERROR {metrics['error']}"
    keys = list(highlight) or [k for k in sorted(metrics) if isinstance(metrics[k], float)]
    parts = ", ".join(f"{key}={metrics[key]}" for key in keys[:6] if key in metrics)
    return f"  · {task_id}: {parts}"


def run_eval_cli(task_kind: str, metrics_module: str, description: str | None = None,
                 highlight: Sequence[str] = DEFAULT_HIGHLIGHT) -> int:
    """
    Standard ``eval.py`` command line for a kind.

    Returns:
        Process exit code.
    """
    ap = argparse.ArgumentParser(
        description=description,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--game", default=None,
                    help=f"One game project (known: {paths.list_games()}); default is all.")
    ap.add_argument("--run-id", default=paths.DEFAULT_RUN_ID, help="Run directory to score.")
    ap.add_argument("--json", action="store_true", help="Print each aggregate as JSON.")
    args = ap.parse_args()

    games = [args.game] if args.game else paths.list_games()
    if not games:
        print("[eval] no game projects found under test_data/test_samples/.")
        return 0

    total = 0
    for game_id in games:
        try:
            results = load_results(game_id, task_kind, args.run_id)
        except FileNotFoundError as exc:
            print(f"[eval] skip {game_id}: {exc}")
            continue

        scored, aggregate = evaluate_results(task_kind, metrics_module, results, args.run_id)
        total += len(scored)

        summary_path = paths.eval_summary_path(game_id, args.run_id)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(aggregate, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        print(f"\n[eval] {game_id}  ({len(scored)} {task_kind} artifact(s))")
        for entry in scored:
            print(_describe(entry["task_id"], entry["metrics"], highlight))
        print(f"  aggregate → {paths.rel_to_repo(summary_path)}")
        if args.json:
            print(json.dumps(aggregate, indent=2, ensure_ascii=False))

    print(f"\n[eval] done: {total} {task_kind} artifact(s) scored")
    return 0


__all__ = [
    "DEFAULT_HIGHLIGHT",
    "evaluate_results",
    "load_results",
    "run_eval_cli",
]
