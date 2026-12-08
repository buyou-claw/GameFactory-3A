"""
operators/gen_balance/funcs/simulate.py

Deterministic seeded simulation over a derived balance spec.

This is the evidence layer: the spec says what the numbers *are*, the simulation
says what they *do*. Three things are measured.

1. **Marginal time-to-kill.** Each archetype attacks a typical peer, alone, and
   the fight length distribution comes out of that.
2. **Head-to-head duels.** Both archetypes fight *simultaneously*, each swinging
   on its own cooldown, until one dies. The winner is recorded per trial, so the
   win rate reflects the actual exchange rather than a comparison of means.
3. **Economy.** Currency sources vs. sinks, and the sink ratio against target.

Why (2) exists as well as (1): comparing marginal means is a *biased* fairness
test. The side with the lower mean TTK then wins essentially every trial, so any
roster — balanced or not — reports a 0% or 100% win rate. Only simultaneous
combat lets per-hit variance decide close fights, which is what makes a win rate
near 0.5 meaningful evidence of balance.

Determinism: the RNG is seeded from `seed` alone, and the fight loop collapses to
one trial when the spec carries no variance. Same spec + same seed => identical
report, on any machine.

numpy is imported inside the function so this module imports on a box without it
(operator contract R1.6).
"""
from __future__ import annotations

from typing import Any

#: Fights longer than this are recorded as a stalemate rather than run forever.
#: An all-tank-ideal mirror is the realistic way to hit it.
MAX_DUEL_SEC = 300.0

#: Trial count for stochastic duels. Collapsed to 1 when the spec has neither
#: damage variance nor crit chance, because the outcome is then exact and
#: repeating it 2000 times would only waste time.
DEFAULT_TRIALS = 2000

#: Hard cap on swings per combatant inside one duel. Guards against a spec whose
#: damage rounds to zero for a particular matchup.
MAX_SWINGS = 100_000


def _is_stochastic(spec: dict) -> bool:
    axes = spec.get("design_axes", {})
    return (
        float(axes.get("damage_variance", 0.0)) > 0.0
        or float(axes.get("crit_chance", 0.0)) > 0.0
    )


def _resolve_trials(spec: dict, trials: int | None) -> int:
    if not _is_stochastic(spec):
        return 1
    return max(int(trials), 1) if trials is not None else DEFAULT_TRIALS


def _swing_multiplier(rng, variance: float, crit_chance: float, crit_multiplier: float) -> float:
    """
    One attack's damage multiplier.

    The uniform range is symmetric about 1.0, so raising `variance` widens the
    distribution without shifting expected damage — a critical hit is the only
    thing that moves the mean.
    """
    swing = float(rng.uniform(1.0 - variance, 1.0 + variance))
    if crit_chance > 0.0 and float(rng.random()) < crit_chance:
        swing *= crit_multiplier
    return swing


def _damage_per_swing(attacker: dict, defender: dict) -> float:
    """Expected damage one swing lands on the defender, after its armor."""
    return float(attacker["damage"]) * (1.0 - float(defender["armor"]))


def marginal_time_to_kill(
    attacker: dict,
    defender: dict,
    rng,
    *,
    variance: float = 0.0,
    crit_chance: float = 0.0,
    crit_multiplier: float = 1.5,
    max_sec: float = MAX_DUEL_SEC,
) -> float:
    """
    Simulate one archetype attacking a passive peer; return seconds to kill.

    Args:
        attacker / defender: Derived archetype entries from `design_balance()`.
        rng: A seeded object exposing `uniform(a, b)` and `random()`.
        variance, crit_chance, crit_multiplier: Attack roll parameters.
        max_sec: Stalemate cutoff, returned as-is when reached.

    Returns:
        Seconds until the defender dies, or `max_sec` for a stalemate.
    """
    health = float(defender["health"])
    interval = max(float(attacker["attack_interval_sec"]), 1e-6)
    per_swing = _damage_per_swing(attacker, defender)
    if per_swing <= 0.0:
        return max_sec

    elapsed = 0.0
    for _ in range(MAX_SWINGS):
        health -= per_swing * _swing_multiplier(rng, variance, crit_chance, crit_multiplier)
        elapsed += interval
        if health <= 0.0:
            return elapsed
        if elapsed >= max_sec:
            break
    return max_sec


def duel(
    first: dict,
    second: dict,
    rng,
    *,
    variance: float = 0.0,
    crit_chance: float = 0.0,
    crit_multiplier: float = 1.5,
    max_sec: float = MAX_DUEL_SEC,
) -> tuple[float, float] | None:
    """
    Fight two archetypes simultaneously until one dies.

    Each combatant swings on its own cooldown, with a random initial delay drawn
    from `[0, interval)` so the opening exchange is not always won by whoever the
    caller listed first. Both attack every round regardless of who is "ahead",
    which is what real-time combat does.

    Args:
        first / second: Derived archetype entries.
        rng: Seeded generator.
        variance, crit_chance, crit_multiplier: Attack roll parameters.
        max_sec: Stalemate cutoff.

    Returns:
        `(first_survival_sec, second_survival_sec)` — the time each combatant was
        still alive when the fight ended — or `None` if the duel stalemated.
    """
    health = {0: float(first["health"]), 1: float(second["health"])}
    interval = {
        0: max(float(first["attack_interval_sec"]), 1e-6),
        1: max(float(second["attack_interval_sec"]), 1e-6),
    }
    per_swing = {
        0: _damage_per_swing(first, second),
        1: _damage_per_swing(second, first),
    }
    if per_swing[0] <= 0.0 and per_swing[1] <= 0.0:
        return None

    # Stagger the opening swing inside each combatant's own cooldown.
    next_at = {
        0: float(rng.uniform(0.0, interval[0])),
        1: float(rng.uniform(0.0, interval[1])),
    }
    now = 0.0
    death: dict[int, float] = {}

    for _ in range(MAX_SWINGS):
        if len(death) == 2 or now >= max_sec:
            break
        attacker = 0 if next_at[0] <= next_at[1] else 1
        now = next_at[attacker]
        next_at[attacker] = now + interval[attacker]
        if attacker in death:
            continue

        target = 1 - attacker
        if target not in death:
            health[target] -= per_swing[attacker] * _swing_multiplier(
                rng, variance, crit_chance, crit_multiplier)
            if health[target] <= 0.0:
                death[target] = now

    if 0 not in death and 1 not in death:
        return None

    # A combatant that never died survived through the end of the fight.
    end = max(death.values()) if death else now
    return (end if 0 not in death else death[0], end if 1 not in death else death[1])


def reference_opponent(archetypes: dict) -> dict:
    """
    A synthetic "average roster member" every archetype can be measured against.

    Marginal time-to-kill samples are otherwise a mixture: a mirror matchup and a
    cross matchup have very different lengths, so their mean-vs-mean spread
    measures *matchup heterogeneity*, not how far apart the archetypes are. This
    reference is constructed once, so every archetype faces the same opponent and
    the resulting spread answers the question the design actually asks — "do the
    roles differ by more than the band I asked for?".

    Returns:
        An archetype-shaped dict with the roster's mean health, armor and
        damage-per-second, expressed as a 1-second attack interval.
    """
    entries = list(archetypes.values())
    if not entries:
        return {"health": 1.0, "armor": 0.0, "damage": 1.0, "attack_interval_sec": 1.0}
    count = len(entries)
    health = sum(float(e["health"]) for e in entries) / count
    armor = sum(float(e["armor"]) for e in entries) / count
    # Mean DPS across the roster, re-expressed as damage per swing at a 1s interval.
    dps = sum(float(e["dps_effective"]) for e in entries) / count
    return {
        "health": health,
        "armor": armor,
        "damage": dps,
        "attack_interval_sec": 1.0,
    }


def _percentiles(values, np) -> tuple[float, float, float]:
    arr = np.asarray(values, dtype=np.float64)
    return float(arr.mean()), float(np.percentile(arr, 5)), float(np.percentile(arr, 95))


def simulate(spec: dict, seed: int = 42, trials: int | None = None) -> dict[str, Any]:
    """
    Simulate a derived balance spec and return the evidence report.

    Args:
        spec: A `design_balance()` output (`gamefactory3a.balance_spec.v1`).
        seed: RNG seed. Same spec + same seed => identical report.
        trials: Trial count override; `None` uses `DEFAULT_TRIALS`, or 1 when the
            spec is deterministic.

    Returns:
        A `gamefactory3a.balance_report.v1` dict: marginal TTK percentiles per
        archetype, `ttk_spread`, head-to-head `duel_win_rate`, economy figures and
        `findings`.

    Raises:
        ValueError: the spec has fewer than two archetypes, so no duel exists.
    """
    import numpy as np

    archetypes = spec.get("archetypes") or {}
    ids = list(archetypes)
    if len(ids) < 2:
        raise ValueError(
            f"simulate() needs at least two archetypes to run a duel; got {len(ids)}."
        )

    axes = spec.get("design_axes", {})
    variance = float(axes.get("damage_variance", 0.0))
    crit_chance = float(axes.get("crit_chance", 0.0))
    crit_multiplier = 1.5
    resolved_trials = _resolve_trials(spec, trials)
    rng = np.random.default_rng(int(seed))
    roll = dict(variance=variance, crit_chance=crit_chance, crit_multiplier=crit_multiplier)

    # ── 1. Time-to-kill per archetype against one shared reference opponent ───
    reference = reference_opponent(archetypes)
    ttk_summary: dict[str, dict[str, float]] = {}
    means: list[float] = []
    for identifier, attacker in archetypes.items():
        samples = [
            marginal_time_to_kill(attacker, reference, rng, **roll)
            for _ in range(max(resolved_trials, 32))
        ]
        mean, p05, p95 = _percentiles(samples, np)
        ttk_summary[identifier] = {
            "mean": round(mean, 4), "p05": round(p05, 4), "p95": round(p95, 4),
        }
        means.append(mean)

    overall_mean = (sum(means) / len(means)) if means else 0.0
    spread = (
        (max(means) - min(means)) / overall_mean if overall_mean > 0 and len(means) > 1 else 0.0
    )

    # ── 2. Head-to-head duels; both sides fight at once ───────────────────────
    duel_win_rate: dict[str, float] = {}
    duel_outcomes: dict[str, dict[str, Any]] = {}
    stalemates = 0
    total_fights = 0

    for i, first in enumerate(ids):
        for second in ids[i + 1:]:
            wins = 0.0
            fought = 0
            for _ in range(resolved_trials):
                # Alternate who is listed first so the opening-delay draw is fair.
                for left, right in ((first, second), (second, first)):
                    outcome = duel(archetypes[left], archetypes[right], rng, **roll)
                    if outcome is None:
                        stalemates += 1
                        fought += 1
                        wins += 0.5  # a stalemate is neither side's win
                        continue
                    left_alive, right_alive = outcome
                    fought += 1
                    if left_alive > right_alive:
                        wins += 1.0 if left == first else 0.0
                    elif right_alive > left_alive:
                        wins += 1.0 if right == first else 0.0
                    else:
                        wins += 0.5
            rate = (wins / fought) if fought else 0.0
            key = f"{first}_vs_{second}"
            duel_win_rate[key] = round(rate, 4)
            duel_outcomes[key] = {"first": first, "second": second, "win_rate": round(rate, 4)}
            total_fights += fought

    economy = spec.get("economy", {})
    findings = _collect_findings(spec, duel_win_rate, spread, stalemates, total_fights)

    return {
        "schema_version": "gamefactory3a.balance_report.v1",
        "seed": int(seed),
        "trials": resolved_trials,
        "stochastic": resolved_trials > 1,
        "reference_opponent": {
            "health": round(reference["health"], 4),
            "armor": round(reference["armor"], 4),
            "dps": round(reference["damage"], 4),
        },
        "ttk_sec": ttk_summary,
        "ttk_mean_sec": round(overall_mean, 4),
        "ttk_spread": round(spread, 4),
        "duel_win_rate": duel_win_rate,
        "stalemate_rate": round(stalemates / total_fights, 4) if total_fights else 0.0,
        "economy": {
            "net_per_stage": economy.get("net_per_stage", 0.0),
            "sink_ratio": economy.get("sink_ratio", 0.0),
            "sink_ratio_target": economy.get("sink_ratio_target", 0.0),
        },
        "findings": findings,
    }


def _collect_findings(
    spec: dict,
    duel_win_rate: dict[str, float],
    spread: float,
    stalemates: int,
    total_fights: int,
) -> list[dict[str, str]]:
    """Turn the measured numbers into explicit, reviewable findings."""
    findings: list[dict[str, str]] = []
    targets = spec.get("targets", {})

    target_ttk = float(targets.get("ttk_sec", 0.0) or 0.0)
    expected_ttk = float(targets.get("expected_ttk_sec", 0.0) or 0.0)
    if target_ttk > 0 and expected_ttk > 0:
        gap = abs(expected_ttk - target_ttk) / target_ttk
        if gap > 0.35:
            findings.append({
                "code": "TTK_TARGET_DRIFT",
                "severity": "warn",
                "detail": (
                    f"derived time-to-kill {expected_ttk:.2f}s is {gap * 100:.0f}% away from the "
                    f"requested {target_ttk:.2f}s; adjust the tempo/durability/power axes"
                ),
            })

    spread_max = float(targets.get("balance_spread_max", 0.45) or 0.45)
    if spread > spread_max:
        detail = (
            f"time-to-kill spread {spread:.3f} exceeds the target {spread_max:.3f}; "
            f"archetypes differ more than the design intended"
        )
        # Spread alone does not decide whether a roster is broken: role diversity
        # shows up here even in a perfectly fair design. When head-to-head win
        # rates are all near 0.50, this is diversity rather than an imbalance, and
        # the reviewer should decide which one they asked for.
        if duel_win_rate and all(abs(rate - 0.5) <= 0.05 for rate in duel_win_rate.values()):
            detail += (
                " — but every head-to-head matchup resolves near 0.50, so this is role "
                "diversity rather than an advantage; widen the target if the roster is "
                "meant to feel this different"
            )
        findings.append({
            "code": "BALANCE_SPREAD_HIGH",
            "severity": "warn",
            "detail": detail,
        })

    worst = max((abs(rate - 0.5) for rate in duel_win_rate.values()), default=0.0)
    if worst > 0.10:
        dominant = max(duel_win_rate.items(), key=lambda kv: abs(kv[1] - 0.5))
        findings.append({
            "code": "DUEL_MATCHUP_SKEWED",
            "severity": "warn",
            "detail": (
                f"head-to-head matchup {dominant[0]} resolves at {dominant[1]:.2f} wins for the "
                f"first side; a role is favoured before player skill is a factor"
            ),
        })

    sink_ratio = float(spec.get("economy", {}).get("sink_ratio", 0.0) or 0.0)
    sink_target = float(spec.get("economy", {}).get("sink_ratio_target", 0.6) or 0.6)
    if sink_ratio < sink_target * 0.7:
        findings.append({
            "code": "ECONOMY_SINK_RATIO_LOW",
            "severity": "warn",
            "detail": (
                f"sinks absorb {sink_ratio:.2f} of sources against a {sink_target:.2f} target; "
                f"currency will inflate across the progression"
            ),
        })
    elif sink_ratio > sink_target * 1.5:
        findings.append({
            "code": "ECONOMY_SINK_RATIO_HIGH",
            "severity": "warn",
            "detail": (
                f"sinks absorb {sink_ratio:.2f} of sources against a {sink_target:.2f} target; "
                f"players will be starved of currency"
            ),
        })

    if total_fights and stalemates / total_fights > 0.10:
        findings.append({
            "code": "STALEMATE_RATE_HIGH",
            "severity": "warn",
            "detail": (
                f"{stalemates / total_fights:.2f} of simulated duels reached the "
                f"{MAX_DUEL_SEC:.0f}s cutoff; damage cannot overcome mitigation"
            ),
        })

    if not findings:
        findings.append({
            "code": "NO_FINDINGS",
            "severity": "info",
            "detail": "all measured gates are inside their targets",
        })
    return findings


__all__ = [
    "DEFAULT_TRIALS",
    "MAX_DUEL_SEC",
    "MAX_SWINGS",
    "duel",
    "marginal_time_to_kill",
    "simulate",
]
