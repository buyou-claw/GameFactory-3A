"""
Balance batch/demo runner.

One registered ``balance`` task derives a numeric design: combat stats,
progression curves, economy parameters and loot tables, plus the seeded
simulation evidence that says what those numbers actually do.

Two routes, selected with ``--backend``:
  * ``llm``   — an LLM authors the design *intent* (default). With no injected
                backend the wrapper falls back to a deterministic offline intent,
                so the chain is runnable today with no API key and no network.
  * ``table`` — no LLM at all; the deterministic expander normalizes intent only.

Either route feeds ``operators/gen_balance/funcs/``, which derives every number.
See ``agent_skills/asset_qa/balance/SKILL.md`` for why the split is mandatory.

Examples:
    python pipeline/assets_gen/gen_balance/run.py --game gameC_fps_tactical_ue
    python pipeline/assets_gen/gen_balance/run.py --backend table
    python pipeline/assets_gen/gen_balance/run.py --backend llm \
        --design-brief "Three archetypes for a cyberpunk arena, fast TTK." \
        --task-id combat_core
    python pipeline/assets_gen/gen_balance/run.py --archetypes vanguard:tank,ranger:duelist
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

TASK_KIND = "balance"

#: No weights are involved: numeric design is derived, not sampled. The value is
#: kept so the standard ``--ckpt`` precedence still works for the LLM route, which
#: will point at a model id once a backend object is wired in.
DEFAULT_CKPT = os.environ.get("AAAGF_BALANCE_DESIGNER_CKPT", "")

BACKENDS = ("llm", "table")

DEFAULT_TASKS = paths.collect_jsonl(TASK_KIND)

#: Demo brief used when no ``--tasks`` / ``--game`` list supplies one.
DEFAULT_DESIGN_BRIEF = (
    "Three archetypes for a tactical arena shooter: one durable front-liner, one "
    "mobile damage dealer, one support. No dominant pick, time-to-kill around "
    "eight seconds, and an economy that does not inflate over the progression."
)


def load_design_model(ckpt: str = DEFAULT_CKPT, device: str = "cpu", backend: str = "llm"):
    """
    Load the numeric-design intent author for the selected backend.

    Args:
        ckpt:   Reserved for a future LLM backend id; the wrappers are
                weight-free today and ignore it.
        device: Recorded on the wrapper; both routes run on CPU.
        backend: ``"llm"`` or ``"table"``.

    Returns:
        A loaded wrapper exposing ``infer(intent_or_brief, seed=...) -> dict``.
    """
    if backend == "table":
        from models.gen_balance.table_designer_model import TableDesignerModel

        print("[run] Loading TableDesignerModel (deterministic intent expansion, no LLM)")
        return TableDesignerModel(model_path=ckpt, device=device)

    from models.gen_balance.llm_designer_model import LLMDesignerModel

    # No backend object is injected: the wrapper authors the intent offline from
    # the brief. Wire a reasoning model here to hand intent authoring to an LLM.
    print("[run] Loading LLMDesignerModel (offline intent author; inject a backend for LLM use)")
    return LLMDesignerModel(backend=None, device=device, model_path=ckpt)


def make_operator(model, output_dir=None,
                  run_id: str = paths.DEFAULT_RUN_ID,
                  default_game_id=None,
                  trials=None):
    """Wire the loaded design model into the balance operator. The only wiring point."""
    from operators.gen_balance.operator import GenBalanceOperator

    return GenBalanceOperator(
        design_model=model,
        output_dir=output_dir,
        run_id=run_id,
        default_game_id=default_game_id,
        trials=trials,
    )


def generate(inp: dict, operator) -> dict:
    """Generate exactly one numeric design from a task dict."""
    return operator.run(inp)


def parse_archetypes(spec: str) -> list[dict[str, str]] | None:
    """Parse ``"id:role,id:role"`` into the intent's archetype list."""
    if not spec:
        return None
    out: list[dict[str, str]] = []
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" in chunk:
            identifier, role = chunk.split(":", 1)
        else:
            identifier, role = chunk, "duelist"
        out.append({"id": identifier.strip(), "role": role.strip()})
    return out or None


def run_from_jsonl(tasks_path, operator, game_filter=None) -> list[dict]:
    """Batch-drive ``generate()`` over a task list."""
    results: list[dict] = []
    for task, game_id in paths.iter_tasks(tasks_path, game_filter=game_filter):
        task_id = task.get("task_id", "?")
        print(f"[run] {game_id} :: {task_id} … ", end="", flush=True)
        result = generate(task, operator)
        results.append(result)
        print(
            f"ok  ttk={result['ttk_mean_sec']}s  spread={result['ttk_spread']}  "
            f"archetypes={result['archetype_count']}  elapsed={result['elapsed_sec']}s"
        )
    return results


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--backend", choices=BACKENDS, default="llm",
                    help="Intent route: 'llm' (offline fallback available) or 'table'.")
    ap.add_argument("--ckpt", default=DEFAULT_CKPT, help="Reserved designer checkpoint id.")
    ap.add_argument("--game", default=None,
                    help=f"Restrict to one game project (known: {paths.list_games()})")
    ap.add_argument("--tasks", default=None,
                    help="Explicit task list jsonl; overrides the --game lookup.")
    ap.add_argument("--run-id", default=paths.DEFAULT_RUN_ID,
                    help="Run directory name; 'auto' for a timestamp.")
    ap.add_argument("--out-dir", default=None,
                    help="Legacy flat output directory; bypasses the per-game layout.")
    ap.add_argument("--device", default="cpu",
                    help="Recorded on the wrapper; both routes are CPU-only.")
    ap.add_argument("--trials", type=int, default=None,
                    help="Simulation trials per matchup; default is 2000, or 1 when deterministic.")
    ap.add_argument("--design-brief", default=None,
                    help="Single-demo mode: design brief for one ad-hoc design.")
    ap.add_argument("--task-id", default=None, help="Single-demo mode task id.")
    ap.add_argument("--name", default=None, help="Single-demo mode design name.")
    ap.add_argument("--archetypes", default=None,
                    help="Override the roster, e.g. 'vanguard:tank,ranger:duelist'.")
    ap.add_argument("--target-ttk", type=float, default=None,
                    help="Override the requested time-to-kill in seconds.")
    ap.add_argument("--seed", type=int, default=42, help="Design and simulation seed.")
    args = ap.parse_args()

    run_id = paths.new_run_id() if args.run_id == "auto" else args.run_id
    model = load_design_model(ckpt=args.ckpt, device=args.device, backend=args.backend)
    operator = make_operator(
        model,
        output_dir=args.out_dir,
        run_id=run_id,
        default_game_id=args.game,
        trials=args.trials,
    )

    single_demo = bool(args.design_brief or args.archetypes or args.task_id)
    if single_demo:
        task: dict = {
            "task_id": args.task_id or f"demo_{int(time.time())}",
            "design_brief": args.design_brief or DEFAULT_DESIGN_BRIEF,
            "seed": args.seed,
        }
        if args.game:
            task["game_id"] = args.game
        if args.name:
            task["name"] = args.name
        archetypes = parse_archetypes(args.archetypes or "")
        if archetypes:
            task["archetypes"] = archetypes
        if args.target_ttk is not None:
            task["targets"] = {"ttk_sec": args.target_ttk}
        print(f"[run] design brief: {task['design_brief'][:100]}")
        result = generate(task, operator)
        print(
            f"[run] ok  archetypes={result['archetype_count']}  "
            f"ttk={result['ttk_mean_sec']}s  spread={result['ttk_spread']}  "
            f"sink_ratio={result['sink_ratio']}  findings={result['finding_count']}"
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
        print(f"[run] legacy flat summary: {paths.rel_to_repo(Path(args.out_dir, 'results_summary.json'))}")
    else:
        for path in paths.write_results_summary(results, TASK_KIND, run_id):
            print(f"[run] summary: {paths.rel_to_repo(path)}")

    print(f"[run] done: {len(results)} design(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
