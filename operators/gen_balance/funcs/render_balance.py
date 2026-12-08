"""
operators/gen_balance/funcs/render_balance.py

Render a derived design plus its simulation report as a human review copy.

Pure function: dicts in, Markdown string out. No disk, no model, no I/O.

This file exists because structural metrics cannot answer "is this the right
design for this game?". A reviewer needs the archetype table, the curve anchors
and the findings in one readable place. The Markdown is a **convenience copy**:
`balance.json` remains the source of truth and is the only file downstream code
should parse.
"""
from __future__ import annotations

from typing import Any

#: Curve rows are long; show anchors rather than every level.
MAX_CURVE_ANCHORS = 10

#: Cap the findings block so a deeply skewed design cannot produce a huge review copy.
MAX_FINDINGS = 20


def _fmt(value: Any) -> str:
    """Format a number for prose: integers stay integers, floats get 4 decimals."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:  # NaN
            return "n/a"
        return f"{value:.4f}".rstrip("0").rstrip(".") if value % 1 else f"{value:.0f}"
    return str(value)


def _curve_anchors(values: list) -> str:
    """Show at most `MAX_CURVE_ANCHORS` evenly spaced entries of a long curve."""
    if not values:
        return "_(empty)_"
    if len(values) <= MAX_CURVE_ANCHORS:
        return ", ".join(_fmt(v) for v in values)
    step = max((len(values) - 1) // (MAX_CURVE_ANCHORS - 1), 1)
    picked = [values[i] for i in range(0, len(values), step)][:MAX_CURVE_ANCHORS - 1]
    picked.append(values[-1])
    return ", ".join(_fmt(v) for v in picked) + f"  _(showing {len(picked)} of {len(values)})_"


def render_balance(
    spec: dict,
    report: dict | None = None,
    task: dict | None = None,
) -> str:
    """
    Build the Markdown review copy.

    Args:
        spec:   `design_balance()` output (`gamefactory3a.balance_spec.v1`).
        report: Optional `simulate()` output. When given, the measured times,
            win rates and findings are included; without it the copy documents
            only what was derived.
        task:   Optional original task dict, echoed as provenance.

    Returns:
        A Markdown document as a `str`.
    """
    report = report or {}
    task = task or {}
    archetypes = spec.get("archetypes", {})
    progression = spec.get("progression", {})
    economy = spec.get("economy", {})
    targets = spec.get("targets", {})

    lines: list[str] = []
    lines.append(f"# Balance design — {spec.get('name', 'untitled design')}")
    lines.append("")
    lines.append(f"- schema: `{spec.get('schema_version', 'unknown')}`")
    lines.append(f"- task: `{task.get('task_id', spec.get('task_id', 'n/a'))}`")
    lines.append(f"- genre: {spec.get('genre', 'n/a')}")
    lines.append(f"- seed: {_fmt(spec.get('seed', 'n/a'))}")
    if spec.get("pitch"):
        lines.append(f"- intent: {spec['pitch']}")
    lines.append("")

    if targets:
        lines.append("## Targets")
        lines.append("")
        lines.append("| target | value |")
        lines.append("|---|---|")
        for key in ("ttk_sec", "expected_ttk_sec", "expected_ttk_gap_ratio",
                    "balance_spread_max", "sink_ratio_target"):
            if key in targets:
                lines.append(f"| `{key}` | {_fmt(targets[key])} |")
        lines.append("")

    lines.append("## Archetypes")
    lines.append("")
    lines.append("| id | role | health | damage | interval (s) | armor | speed | dps | TTK (s) |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for identifier, entry in archetypes.items():
        lines.append(
            f"| `{identifier}` | {entry.get('role', '')} "
            f"| {_fmt(entry.get('health'))} | {_fmt(entry.get('damage'))} "
            f"| {_fmt(entry.get('attack_interval_sec'))} | {_fmt(entry.get('armor'))} "
            f"| {_fmt(entry.get('move_speed'))} | {_fmt(entry.get('dps_effective'))} "
            f"| {_fmt(entry.get('ttk_effective_sec'))} |"
        )
    lines.append("")

    lines.append("## Progression")
    lines.append("")
    lines.append(f"- max level: {_fmt(progression.get('max_level'))}")
    lines.append(f"- hours to max: {_fmt(progression.get('hours_to_max'))}")
    lines.append(f"- total XP to max: {_fmt(progression.get('total_xp_to_max'))}")
    lines.append(f"- stages: {_fmt(progression.get('stage_count'))}")
    lines.append("")
    lines.append(f"- XP per level (anchors): {_curve_anchors(progression.get('xp_curve', []))}")
    lines.append(f"- cumulative XP (anchors): {_curve_anchors(progression.get('cumulative_xp', []))}")
    lines.append(f"- stat scale (anchors): {_curve_anchors(progression.get('stat_scale', []))}")
    lines.append("")

    stage_power = progression.get("stage_power", {})
    if stage_power:
        lines.append("### Stage ramp")
        lines.append("")
        lines.append("| stage | difficulty | level scale | expected health | expected dps |")
        lines.append("|---|---|---|---|---|")
        for stage, entry in stage_power.items():
            lines.append(
                f"| {stage} | {_fmt(entry.get('difficulty'))} | {_fmt(entry.get('level_scale'))} "
                f"| {_fmt(entry.get('expected_health'))} | {_fmt(entry.get('expected_dps'))} |"
            )
        lines.append("")

    lines.append("## Economy")
    lines.append("")
    lines.append(f"- sources: {', '.join(f'`{k}` {_fmt(v)}' for k, v in (economy.get('sources') or {}).items())}")
    lines.append(f"- sinks: {', '.join(f'`{k}` {_fmt(v)}' for k, v in (economy.get('sinks') or {}).items())}")
    lines.append(f"- total sources / sinks: {_fmt(economy.get('total_sources'))} / {_fmt(economy.get('total_sinks'))}")
    lines.append(f"- net per stage: {_fmt(economy.get('net_per_stage'))}")
    lines.append(f"- sink ratio: {_fmt(economy.get('sink_ratio'))} "
                 f"(target {_fmt(economy.get('sink_ratio_target'))}, gap {_fmt(economy.get('sink_ratio_gap'))})")
    lines.append(f"- net over progression: {_fmt(economy.get('net_over_progression'))}")
    lines.append("")

    loot = spec.get("loot", {})
    if loot:
        lines.append("## Loot tables")
        lines.append("")
        lines.append("| tier | weights | normalized probabilities |")
        lines.append("|---|---|---|")
        for tier, entry in loot.items():
            weights = ", ".join(f"`{k}` {_fmt(v)}" for k, v in (entry.get("weights") or {}).items())
            probs = ", ".join(f"`{k}` {_fmt(v)}" for k, v in (entry.get("probabilities") or {}).items())
            lines.append(f"| `{tier}` | {weights} | {probs} |")
        lines.append("")

    if report:
        lines.append("## Simulation")
        lines.append("")
        lines.append(f"- trials per matchup: {_fmt(report.get('trials'))} "
                     f"(stochastic: {_fmt(report.get('stochastic'))})")
        lines.append(f"- mean TTK: {_fmt(report.get('ttk_mean_sec'))} s")
        lines.append(f"- TTK spread: {_fmt(report.get('ttk_spread'))}")
        lines.append(f"- stalemate rate: {_fmt(report.get('stalemate_rate'))}")
        lines.append("")
        ttk = report.get("ttk_sec", {})
        if ttk:
            lines.append("| archetype | mean TTK (s) | p05 | p95 |")
            lines.append("|---|---|---|---|")
            for identifier, entry in ttk.items():
                lines.append(
                    f"| `{identifier}` | {_fmt(entry.get('mean'))} "
                    f"| {_fmt(entry.get('p05'))} | {_fmt(entry.get('p95'))} |"
                )
            lines.append("")
        win_rate = report.get("duel_win_rate", {})
        if win_rate:
            lines.append("### Duel win rates")
            lines.append("")
            lines.append("| matchup | win rate |")
            lines.append("|---|---|")
            for matchup, rate in win_rate.items():
                lines.append(f"| `{matchup}` | {_fmt(rate)} |")
            lines.append("")

        findings = report.get("findings", [])[:MAX_FINDINGS]
        lines.append("## Findings")
        lines.append("")
        if not findings:
            lines.append("_(none recorded)_")
        for finding in findings:
            lines.append(f"- **{finding.get('severity', 'info')}** `{finding.get('code', '')}` — "
                         f"{finding.get('detail', '')}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("Generated from intent by deterministic derivation and seeded simulation. "
                 "`balance.json` is the source of truth; this file is a review copy.")
    lines.append("")
    return "\n".join(lines)


__all__ = ["MAX_CURVE_ANCHORS", "MAX_FINDINGS", "render_balance"]
