"""
operators/gen_balance/operator.py

GenBalanceOperator — turns one numeric-design task into a derived balance spec,
a deterministic simulation report, and a human review copy.

The operator is intentionally model-agnostic: inject anything implementing
``infer(intent_or_brief, seed=...) -> dict``
(``models.gen_balance.TableDesignerModel`` or ``LLMDesignerModel``). It is also
valid to inject nothing at all — the task dict is then treated as the intent —
which is how parametrized, non-AI numeric design is expressed.

Pipeline inside ``run()``:
    intent  ->  validate_intent  ->  design_balance  ->  simulate  ->  render

Every step is deterministic: the same intent and seed produce byte-identical
artifacts. That is the whole point of this asset type — see
``<REPO_PATH>/agent_skills/asset_qa/balance/SKILL.md``.

Output layout — two modes, chosen by whether ``output_dir`` is given:
  * per-game (default):  test_data/outputs/<game_id>/<run_id>/assets/balance/<task_id>/
  * flat (legacy):       <output_dir>/<task_id>_balance.json (+ _report.json, _balance.md)

Usage:
    from models.gen_balance import TableDesignerModel
    from operators.gen_balance.operator import GenBalanceOperator

    operator = GenBalanceOperator(TableDesignerModel(), run_id="default")
    result = operator.run({
        "game_id": "gameA_cyberpunk_shooter",
        "task_id": "combat_core",
        "design_brief": "Three archetypes, no dominant pick, fast TTK.",
    })
    print(result["balance_path"])
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

TASK_KIND = "balance"

#: Fixed artifact filenames for per-game mode (`task_id` is already the directory).
BALANCE_FILENAME = "balance.json"
REPORT_FILENAME = "balance_report.json"
MARKDOWN_FILENAME = "balance.md"

#: Task fields that override the authored intent. Kept explicit so an unrelated
#: task key can never leak into the design.
INTENT_OVERRIDE_FIELDS = (
    "name", "genre", "pitch", "archetypes", "design_axes",
    "progression", "economy", "loot", "targets",
)


class GenBalanceOperator:
    """Derive, simulate and export one numeric design."""

    def __init__(
        self,
        design_model: Optional[Any] = None,
        output_dir: Optional[str] = None,
        run_id: str = "default",
        default_game_id: Optional[str] = None,
        trials: Optional[int] = None,
    ):
        """
        Args:
            design_model: Optional intent author exposing
                ``infer(brief, seed=...) -> dict``. ``None`` means "the task dict
                is the intent" — valid, and used for parametric designs.
            output_dir:   Legacy flat output directory. ``None`` selects the
                per-game layout.
            run_id:       Run directory name used in per-game mode.
            default_game_id: Fallback when a task carries no game association.
            trials:       Simulation trial override; ``None`` lets the simulator
                choose (1 trial when the design is deterministic).
        """
        self.design_model = design_model
        self.run_id = run_id
        self.default_game_id = default_game_id
        self.trials = trials
        self.output_dir = Path(output_dir) if output_dir else None
        if self.output_dir is not None:
            self.output_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Output mode resolution — the single place that branches on the mode
    # ------------------------------------------------------------------

    def _resolve_out_paths(self, inp: dict, task_id: str) -> tuple[str, Path, dict[str, Path]]:
        """Return `(game_id, task_dir, {artifact_key: path})` for the active mode."""
        if self.output_dir is not None:
            game_id = str(inp.get("game_id") or inp.get("game") or "")
            base = self.output_dir
            return game_id, base, {
                "balance_path": base / f"{task_id}_balance.json",
                "report_path": base / f"{task_id}_report.json",
                "markdown_path": base / f"{task_id}_balance.md",
            }

        from pipeline.common import paths

        game_id = paths.infer_game_id(inp, fallback=self.default_game_id)
        task_dir = paths.task_output_dir(game_id, TASK_KIND, task_id, run_id=self.run_id)
        return game_id, task_dir, {
            "balance_path": task_dir / BALANCE_FILENAME,
            "report_path": task_dir / REPORT_FILENAME,
            "markdown_path": task_dir / MARKDOWN_FILENAME,
        }

    # ------------------------------------------------------------------
    # Intent resolution
    # ------------------------------------------------------------------

    def _resolve_intent(self, inp: dict, seed: int) -> dict:
        """
        Produce the intent to derive from.

        Priority: everything the task declares explicitly is merged **over** what
        the injected model authored, so an operator can pin archetypes or axes
        without giving up model-authored pacing.
        """
        overrides = {key: inp[key] for key in INTENT_OVERRIDE_FIELDS if inp.get(key) is not None}
        brief = str(inp.get("design_brief") or inp.get("brief") or inp.get("requirement") or "")

        authored: dict = {}
        if self.design_model is not None:
            infer = getattr(self.design_model, "infer", None)
            if not callable(infer):
                raise TypeError(
                    "design_model must expose infer(brief, seed=...) -> dict; "
                    f"got {type(self.design_model).__name__}."
                )
            payload = {**overrides, "seed": seed}
            if brief:
                payload["design_brief"] = brief
            authored = infer(payload, seed=seed) or {}

        intent = {**authored, **overrides}
        if not intent.get("name"):
            intent["name"] = brief.strip().splitlines()[0][:60] if brief.strip() else "untitled design"
        if not intent.get("pitch") and brief:
            intent["pitch"] = brief.strip()[:400]
        return intent

    # ------------------------------------------------------------------

    def run(self, inp: dict) -> dict:
        """Derive, simulate and write one numeric design from a task dict."""
        from operators.gen_balance.funcs import (
            design_balance,
            normalize_intent,
            render_balance,
            simulate,
        )

        task_id = str(inp.get("task_id", f"task_{int(time.time())}"))
        seed = int(inp.get("seed", 42))
        game_id, task_dir, targets = self._resolve_out_paths(inp, task_id)

        t0 = time.time()
        raw_intent = self._resolve_intent(inp, seed)
        intent = normalize_intent(raw_intent)
        spec = design_balance(intent, seed=seed)

        # The task may request a simulation trial count; explicit operator
        # configuration wins so a batch can be tuned in one place.
        trials = self.trials if self.trials is not None else inp.get("trials")
        report = simulate(spec, seed=seed, trials=trials)

        # Echo resolved identity into the artifact so a downstream consumer can
        # address it without reading meta.json.
        spec["task_id"] = task_id
        spec["game_id"] = game_id or "_scratch"
        spec["run_id"] = self.run_id if self.output_dir is None else None

        markdown = render_balance(spec, report, task={**inp, "task_id": task_id})
        elapsed = time.time() - t0

        targets["balance_path"].parent.mkdir(parents=True, exist_ok=True)
        targets["balance_path"].write_text(
            _dump_json(spec), encoding="utf-8")
        targets["report_path"].write_text(
            _dump_json(report), encoding="utf-8")
        targets["markdown_path"].write_text(markdown, encoding="utf-8")

        result = {
            "task_id": task_id,
            "balance_path": str(targets["balance_path"]),
            "report_path": str(targets["report_path"]),
            "markdown_path": str(targets["markdown_path"]),
            "game_id": game_id,
            "task_kind": TASK_KIND,
            "output_dir": str(task_dir),
            "schema_version": spec["schema_version"],
            "report_schema_version": report["schema_version"],
            "archetype_count": len(spec["archetypes"]),
            "max_level": spec["progression"]["max_level"],
            "ttk_mean_sec": report["ttk_mean_sec"],
            "ttk_spread": report["ttk_spread"],
            "sink_ratio": spec["economy"]["sink_ratio"],
            "trials": report["trials"],
            "finding_count": len(report["findings"]),
            "intent_source": raw_intent.get("intent_source", "task"),
            "elapsed_sec": round(elapsed, 2),
            "model": type(self.design_model).__name__ if self.design_model is not None else None,
        }

        if self.output_dir is None:
            from pipeline.common import paths

            paths.write_task_meta(task_dir, {
                **result,
                "run_id": self.run_id,
                "seed": seed,
                "design_brief": str(inp.get("design_brief") or ""),
                "intent": intent,
                "design_axes": spec["design_axes"],
                "targets": spec["targets"],
            })
        return result

    def run_batch(self, inputs: list[dict]) -> list[dict]:
        """Run a list of numeric-design tasks sequentially."""
        return [self.run(inp) for inp in inputs]

    def eval(self, result: dict, task: dict) -> dict:
        """
        Score existing artifacts. Reads only — never regenerates.

        Raises nothing: `metrics.evaluate` reports failures as `0.0` metrics plus
        an `"error"` key.
        """
        from operators.gen_balance.metrics import evaluate

        return evaluate(result, task)


def _dump_json(payload: Any) -> str:
    """Stable JSON serialization: sorted keys, indented, UTF-8 friendly."""
    import json

    return json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False)


__all__ = [
    "BALANCE_FILENAME",
    "INTENT_OVERRIDE_FIELDS",
    "MARKDOWN_FILENAME",
    "REPORT_FILENAME",
    "TASK_KIND",
    "GenBalanceOperator",
]
