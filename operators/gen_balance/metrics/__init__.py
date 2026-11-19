"""
operators/gen_balance/metrics/__init__.py

Numeric-design scoring — reads the artifacts `GenBalanceOperator` wrote and
returns flat, JSON-serializable metrics.

Contract (`agent_skills/develop_harness/operatar_require.md` R6):
  * single entry point `evaluate(result, task) -> dict[str, float]`
  * reads artifacts from `result["output_dir"]`; never regenerates anything
  * flat floats only — no nesting, no numpy scalars
  * a missing or corrupt artifact yields `0.0` for the failing metrics plus an
    `"error"` string key, and never raises

Runs with no model, no weights, no GPU and no network.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SPEC_FILENAME = "balance.json"
REPORT_FILENAME = "balance_report.json"
MARKDOWN_FILENAME = "balance.md"
EXPECTED_SPEC_VERSION = "gamefactory3a.balance_spec.v1"

#: Every metric this module can return, so `eval.py` can aggregate a stable key set.
METRIC_KEYS = (
    "schema_ok",
    "archetype_count",
    "ttk_mean_sec",
    "ttk_spread",
    "duel_fairness",
    "curve_monotonic",
    "sink_ratio",
    "loot_valid",
)


def _failed(message: str) -> dict[str, Any]:
    """Zeroed metrics plus an error string — the contract's failure shape."""
    metrics: dict[str, Any] = {key: 0.0 for key in METRIC_KEYS}
    metrics["error"] = message
    return metrics


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _is_monotonic_non_decreasing(values: list) -> bool:
    """True when every entry is a real number and none decreases."""
    if not isinstance(values, list) or len(values) < 2:
        return False
    previous = None
    for value in values:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False
        if value != value:  # NaN
            return False
        if previous is not None and value < previous - 1e-9:
            return False
        previous = value
    return True


def _duel_fairness(win_rate: dict) -> float:
    """`1.0` when every matchup resolves at 0.50; falls to 0 for a swept pairing."""
    rates = [
        float(rate) for rate in win_rate.values()
        if isinstance(rate, (int, float)) and not isinstance(rate, bool)
    ]
    if not rates:
        return 0.0
    worst = max(abs(rate - 0.5) for rate in rates)
    return round(max(1.0 - worst * 2.0, 0.0), 4)


def _loot_valid(loot: dict) -> float:
    """`1.0` when every tier has at least one positive weight in `[0, 1]`."""
    if not isinstance(loot, dict) or not loot:
        return 0.0
    for entry in loot.values():
        weights = entry.get("weights", entry) if isinstance(entry, dict) else None
        if not isinstance(weights, dict) or not weights:
            return 0.0
        values = [v for v in weights.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if not values or any(v < 0.0 or v > 1.0 for v in values):
            return 0.0
        if max(values) <= 0.0:
            return 0.0
    return 1.0


def evaluate(result: dict, task: dict | None = None) -> dict[str, Any]:
    """
    Score one generated numeric design.

    Args:
        result: The operator's return dict. Only `output_dir` is used.
        task:   Original task dict. Read for an optional `targets` override; the
                artifacts' own embedded targets take precedence.

    Returns:
        Flat `{metric: float}`. On a missing or unreadable artifact, every metric
        is `0.0` and an `"error"` string explains why.
    """
    task = task or {}
    output_dir = result.get("output_dir")
    if not output_dir:
        return _failed("result has no output_dir")

    task_dir = Path(output_dir)
    spec_path = task_dir / SPEC_FILENAME
    if not spec_path.exists():
        return _failed(f"{SPEC_FILENAME} not found in {task_dir}")

    try:
        spec = _read_json(spec_path)
    except (json.JSONDecodeError, OSError) as exc:
        return _failed(f"{SPEC_FILENAME} is unreadable: {exc}")

    if not isinstance(spec, dict):
        return _failed(f"{SPEC_FILENAME} is not a JSON object")

    metrics: dict[str, Any] = {key: 0.0 for key in METRIC_KEYS}

    # ── schema ────────────────────────────────────────────────────────────────
    required_sections = ("archetypes", "progression", "economy", "loot", "targets")
    missing = [key for key in required_sections if not spec.get(key)]
    version_ok = spec.get("schema_version") == EXPECTED_SPEC_VERSION
    if missing or not version_ok:
        detail = []
        if not version_ok:
            detail.append(f"schema_version is {spec.get('schema_version')!r}")
        if missing:
            detail.append(f"missing sections {missing}")
        return _failed("; ".join(detail))
    metrics["schema_ok"] = 1.0

    archetypes = spec.get("archetypes") or {}
    metrics["archetype_count"] = float(len(archetypes))

    # ── progression curves ────────────────────────────────────────────────────
    progression = spec.get("progression") or {}
    xp_curve = progression.get("xp_curve")
    stat_scale = progression.get("stat_scale")
    max_level = progression.get("max_level")
    curves_ok = (
        isinstance(max_level, int)
        and isinstance(xp_curve, list)
        and isinstance(stat_scale, list)
        and len(xp_curve) == max_level
        and len(stat_scale) == max_level
        and _is_monotonic_non_decreasing(xp_curve)
        and _is_monotonic_non_decreasing(stat_scale)
    )
    metrics["curve_monotonic"] = 1.0 if curves_ok else 0.0

    # ── economy ───────────────────────────────────────────────────────────────
    economy = spec.get("economy") or {}
    sink_ratio = economy.get("sink_ratio")
    if isinstance(sink_ratio, (int, float)) and not isinstance(sink_ratio, bool):
        metrics["sink_ratio"] = round(float(sink_ratio), 4)

    # ── loot ──────────────────────────────────────────────────────────────────
    metrics["loot_valid"] = _loot_valid(spec.get("loot") or {})

    # ── simulation evidence ───────────────────────────────────────────────────
    report_path = task_dir / REPORT_FILENAME
    if not report_path.exists():
        metrics["error"] = (
            f"{REPORT_FILENAME} not found; simulated evidence is required to score "
            f"ttk_mean_sec, ttk_spread and duel_fairness"
        )
        return metrics

    try:
        report = _read_json(report_path)
    except (json.JSONDecodeError, OSError) as exc:
        metrics["error"] = f"{REPORT_FILENAME} is unreadable: {exc}"
        return metrics
    if not isinstance(report, dict):
        metrics["error"] = f"{REPORT_FILENAME} is not a JSON object"
        return metrics

    mean = report.get("ttk_mean_sec")
    if isinstance(mean, (int, float)) and not isinstance(mean, bool):
        metrics["ttk_mean_sec"] = round(float(mean), 4)
        # Fold the gap to the requested target in as a 0..1 quality score, so a
        # design that missed its pacing target scores below one that hit it.
        target = float((spec.get("targets") or {}).get("ttk_sec") or 0.0)
        if target > 0:
            gap = abs(float(mean) - target) / target
            metrics["ttk_mean_sec"] = round(max(1.0 - gap, 0.0), 4)
            metrics["ttk_mean_sec_actual"] = round(float(mean), 4)

    spread = report.get("ttk_spread")
    if isinstance(spread, (int, float)) and not isinstance(spread, bool):
        spread_max = float((spec.get("targets") or {}).get("balance_spread_max") or 0.45)
        metrics["ttk_spread"] = round(float(spread), 4)
        metrics["ttk_spread_ok"] = 1.0 if float(spread) <= spread_max else 0.0

    metrics["duel_fairness"] = _duel_fairness(report.get("duel_win_rate") or {})
    metrics["stalemate_rate"] = float(report.get("stalemate_rate") or 0.0)

    findings = report.get("findings") or []
    metrics["finding_count"] = float(len(findings))
    metrics["warning_count"] = float(
        sum(1 for f in findings if isinstance(f, dict) and f.get("severity") == "warn")
    )

    return metrics


__all__ = ["EXPECTED_SPEC_VERSION", "METRIC_KEYS", "evaluate"]
