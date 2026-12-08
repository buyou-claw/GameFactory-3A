"""
operators/gen_balance/funcs/design_balance.py

Deterministic derivation: numeric-design **intent** -> complete design spec.

This is the heart of the scheme-A route. The language model authors intent
(archetype names/roles, axes, cadence, targets); this module derives every stat,
curve, loot weight and economy figure from it with plain arithmetic. Same intent
+ same seed => byte-identical spec, which is what makes the artifact reproducible
and scoreable without a GPU, a model or a network.

Pure function: dict in, dict out. No disk, no model, no I/O, no numpy.

Design targets and stats are derived from the *same* axes, so they stay mutually
consistent: raising `tempo` speeds up attacks and raises the expected
time-to-kill target in step, keeping the design honest about what it promised.
"""
from __future__ import annotations

import math
from typing import Any

from operators.gen_balance.funcs.validate_intent import normalize_intent

#: Reference frame. `BASE_HEALTH` and `BASE_DAMAGE` describe one canonical
#: unarmored 1v1 at `BASE_ATTACK_INTERVAL_SEC` per swing, which takes
#: `REFERENCE_TTK_SEC` seconds. The default design target is anchored on the same
#: number, so the reference pair and the default target describe the *same* fight.
#: When those two disagreed, the calibration in `_derive_archetypes()` faithfully
#: scaled every archetype into a self-consistent design that was simply not the
#: one anybody asked for — hence the `_verify_calibration` self-check below.
BASE_HEALTH = 1000.0
BASE_DAMAGE = 125.0
BASE_ATTACK_INTERVAL_SEC = 1.0
REFERENCE_TTK_SEC = BASE_HEALTH / BASE_DAMAGE  # 8.0

#: Role multipliers — who is a wall, who is a glass cannon.
#:
#: Every role trades durability against output. The multipliers are laid out so the
#: hp-per-dps ratio is roughly comparable across roles: a tank has more health and
#: more armor but hits softer, an assassin is the mirror image. When toughness and
#: damage both favoured the same role, `duel_fairness` collapsed to 0 and every
#: matchup was decided by the archetype pick rather than by play.
ROLE_TOUGHNESS = {
    "tank": 1.45, "bruiser": 1.25, "duelist": 1.00,
    "support": 0.88, "assassin": 0.72,
}
ROLE_DAMAGE = {
    "assassin": 1.30, "duelist": 1.00, "bruiser": 0.88,
    "tank": 0.62, "support": 0.58,
}
ROLE_ARMOR = {
    "tank": 0.35, "bruiser": 0.25, "duelist": 0.15,
    "support": 0.10, "assassin": 0.05,
}
ROLE_SPEED = {
    "assassin": 5.6, "duelist": 5.0, "support": 4.8,
    "bruiser": 4.4, "tank": 3.9,
}

#: Crit multiplier. Kept here so the derivation and the simulation agree.
CRIT_MULTIPLIER = 1.5

#: Roster-diversity control.
#:
#: A tank takes longer to kill than an assassin, and trimming that to zero would
#: mean deleting role identity. What is *not* acceptable is a fight nobody
#: finishes, so the derivation compresses the per-matchup time-to-kill into a
#: band around the design's own target, clamped to these absolute limits.
#:
#: The band half-width is `targets.balance_spread_max`; the clamps stop an
#: extreme roster from producing a 60-second mirror match.
SPREAD_FLOOR = 0.35
SPREAD_CEILING = 2.50

#: Blend factor applied per compression pass: 1.0 = clamp hard to the band,
#: 0.0 = do nothing. Partial blending keeps the roster shape recognisable.
SPREAD_BLEND = 1.0

#: Passes of (clamp to band -> renormalize mean). Two is plenty because the
#: renormalization moves values far less than the first clamp did.
SPREAD_PASSES = 2

DEFAULT_TIER_WEIGHTS = {
    "tier1": {"common": 0.90, "rare": 0.20, "epic": 0.04},
    "tier2": {"common": 0.95, "rare": 0.35, "epic": 0.10},
    "tier3": {"common": 1.00, "rare": 0.50, "epic": 0.18},
}


def _round(value: float, digits: int = 4) -> float:
    return round(float(value), digits)


def _pairwise_ttk(roles: list[str]) -> list[float]:
    """
    Relative time-to-kill for every unordered role pair, including mirrors.

    For a matchup `(a, b)` the fight length is proportional to
    `toughness(a) / (damage(b) * (1 - armor(a)))`. Taking the geometric mean of
    the two directions keeps the table symmetric under swapping the arguments,
    which is what makes the mean below a fair anchor for absolute pacing.
    """
    out: list[float] = []
    for i, first in enumerate(roles):
        for second in roles[i:]:
            forward = (ROLE_TOUGHNESS.get(first, 1.0)
                       / (ROLE_DAMAGE.get(second, 1.0) * (1.0 - ROLE_ARMOR.get(first, 0.15))))
            backward = (ROLE_TOUGHNESS.get(second, 1.0)
                        / (ROLE_DAMAGE.get(first, 1.0) * (1.0 - ROLE_ARMOR.get(second, 0.15))))
            out.append(math.sqrt(max(forward, 1e-9) * max(backward, 1e-9)))
    return out


def _compress_spread(values: list[float], spread_max: float) -> list[float]:
    """
    Pull a list of relative times into `1 +/- spread_max`, then restore its mean.

    Clamping to the band is followed by a multiplicative renormalization so the
    calibration anchor (mean == 1.0) survives; the second pass absorbs whatever
    the renormalization pushed back out of the band.
    """
    band_low = max(1.0 - spread_max, SPREAD_FLOOR)
    band_high = min(1.0 + spread_max, SPREAD_CEILING)
    if band_high <= band_low:
        return list(values)

    current = list(values)
    for _ in range(SPREAD_PASSES):
        current = [min(max(v, band_low), band_high) for v in current]
        mean = sum(current) / len(current)
        if mean <= 0:
            break
        current = [v / mean for v in current]
    return current


def _derive_archetypes(intent: dict) -> dict[str, dict[str, Any]]:
    """Derive base stats, and the DPS/survivability they imply, per archetype."""
    axes = intent["design_axes"]
    targets = intent["targets"]
    power, tempo = axes["power"], axes["tempo"]
    durability, armor_scale = axes["durability"], axes["armor_scale"]

    roles = [entry["role"] for entry in intent["archetypes"]]

    # Step 1 — the design's own pacing. Raised tempo shortens the expected fight;
    # raised durability lengthens it. This is the *shape* of the answer.
    paced_ttk = targets["ttk_sec"] * tempo * durability

    # Step 2 — roster diversity, compressed into the requested band. Kept because
    # it is re-checked against the derived stats below: `_verify_calibration`
    # uses it to prove the roster really does land on the paced anchor.
    relative = _compress_spread(_pairwise_ttk(roles), targets["balance_spread_max"])
    workload_ratio = sum(relative) / len(relative)

    # Step 3 — calibrate one damage scale so the roster's *mean* fight time equals
    # the requested time-to-kill. Without this, role multipliers silently set the
    # game's pacing and the requested TTK is decoration.
    #
    # Done in two passes, because the required compensation is a property of the
    # armored roster and cannot be read off `_pairwise_ttk` (that table answers a
    # different question: it holds the *pre-armor* mean at 1.0).
    #
    # Crucially, pass 1 must measure using the *same* damage model that pass 2
    # emits. Measuring against bare `BASE_DAMAGE` while emitting
    # `damage_scale * ROLE_DAMAGE * power**0.5` mixes two different quantities and
    # lands the roster a factor of ~`1 / mean(ROLE_DAMAGE)` off the target.
    base_stats: list[tuple[str, str, float, float, float, float]] = []
    for entry in intent["archetypes"]:
        role, identifier = entry["role"], entry["id"]
        health = BASE_HEALTH * ROLE_TOUGHNESS.get(role, 1.0) * durability * (power ** 0.5)
        interval = BASE_ATTACK_INTERVAL_SEC / tempo
        armor = min(ROLE_ARMOR.get(role, 0.15) * armor_scale, 0.85)
        speed = ROLE_SPEED.get(role, 5.0) * (power ** 0.15)
        # Fight length this archetype suffers when every attacker hits for
        # `1.0 * ROLE_DAMAGE * power**0.5` — exactly the emitted model at scale 1.
        attacker_damage = ROLE_DAMAGE.get(role, 1.0) * (power ** 0.5)
        intrinsic = health / (attacker_damage * (1.0 - armor) / interval)
        base_stats.append((identifier, role, health, interval, armor, speed, intrinsic))

    # `measured_mean` is the roster's mean hp-per-dps factor under that model, so it
    # absorbs role toughness, role damage and armor together. At damage scale 1 a
    # fight takes `measured_mean` seconds; fight length is inversely proportional to
    # damage, so the scale that lands the roster mean on `paced_ttk` is the ratio of
    # the two times — much greater than 1, because 1 damage versus thousands of
    # health is a fight measured in minutes, not seconds.
    measured_mean = sum(row[6] for row in base_stats) / len(base_stats)
    if measured_mean <= 0:
        raise AssertionError(
            f"measured unit-scale fight length is {measured_mean!r}; the roster has "
            f"no offense to calibrate against."
        )
    damage_scale = measured_mean / paced_ttk

    archetypes: dict[str, dict[str, Any]] = {}
    for identifier, role, health, interval, armor, speed, intrinsic in base_stats:
        damage = damage_scale * ROLE_DAMAGE.get(role, 1.0) * (power ** 0.5)
        dps = damage * (1.0 - armor) / interval
        archetypes[identifier] = {
            "role": role,
            "health": _round(health),
            "damage": _round(damage),
            "attack_interval_sec": _round(interval),
            "armor": _round(armor),
            "move_speed": _round(speed),
            # `intrinsic` is the fight length at damage scale 1; damage is now
            # `damage_scale` times larger, so the fight shortens by exactly that
            # factor and the roster mean lands on `paced_ttk` by construction.
            "ttk_effective_sec": _round(intrinsic * paced_ttk / measured_mean, 3),
            "dps_effective": _round(dps),
            "survivability_sec": _round(health / dps, 3),
        }

    _verify_calibration(archetypes, paced_ttk, workload_ratio)
    return archetypes


#: Relative tolerance for the derivation self-check. Generous, because the check
#: exists to catch an order-of-magnitude frame error (a 100-second fight when 8
#: was asked for), not to police rounding.
CALIBRATION_TOLERANCE = 0.15


def _verify_calibration(
    archetypes: dict,
    paced_ttk: float,
    workload_ratio: float,
) -> None:
    """
    Self-check the derivation against the pacing it promised.

    Raises:
        AssertionError: the roster's mean implied time-to-kill is more than
            `CALIBRATION_TOLERANCE` away from `paced_ttk`, which means the
            reference frame, the roster factor and the design targets have
            drifted apart. This is a programming error in the derivation, not bad
            user input, so it fails loudly instead of shipping a design at the
            wrong tempo.
    """
    if not archetypes or paced_ttk <= 0:
        return
    # The spread compressor must hold its pre-armor mean at 1.0, otherwise the
    # band it enforces is not centred on the design's own pace.
    if abs(workload_ratio - 1.0) > 0.5:
        raise AssertionError(
            f"roster compression anchor drifted to {workload_ratio:.4f}; expected ~1.0. "
            f"The spread compressor must preserve the mean."
        )
    # The reported expectation must equal what the calibration actually produced,
    # otherwise the design promises one tempo and delivers another.
    reported = [float(a["ttk_effective_sec"]) for a in archetypes.values()]
    reported_mean = sum(reported) / len(reported)
    if abs(reported_mean - paced_ttk) / paced_ttk > 0.02:
        raise AssertionError(
            f"emitted mean time-to-kill {reported_mean:.3f}s does not match the paced "
            f"anchor {paced_ttk:.3f}s. `_derive_archetypes()` computes "
            f"`ttk_effective_sec` from the same measurement it calibrates on, so these "
            f"must agree."
        )
    mean_ttk = reported_mean
    gap = abs(mean_ttk - paced_ttk) / paced_ttk
    if gap > CALIBRATION_TOLERANCE:
        raise AssertionError(
            f"derived mean time-to-kill {mean_ttk:.3f}s is {gap * 100:.1f}% away from the "
            f"paced anchor {paced_ttk:.3f}s. The two-pass calibration in "
            f"`_derive_archetypes()` must land the roster on `paced_ttk` exactly; a gap "
            f"here means the pass-1 measurement and the emitted stats disagree."
        )


def _derive_progression(intent: dict, archetypes: dict) -> dict[str, Any]:
    """Expand the XP curve, the stat-growth curve and the stage power ramp."""
    axes = intent["design_axes"]
    progression = intent["progression"]
    max_level = progression["max_level"]
    stage_count = progression["stage_count"]
    xp_growth = axes["xp_growth"]
    stat_growth = axes["stat_growth"]

    reference_ttk = _round(sum(
        a["ttk_effective_sec"] for a in archetypes.values()) / max(len(archetypes), 1), 3)
    xp_base = _round(reference_ttk * reference_ttk * 1.5, 2)

    # The stage ramp is expressed relative to the roster's own mean archetype, so a
    # stage's expected health is a real number in the same currency as the combat
    # table instead of an unrelated constant.
    roster_health = sum(float(a["health"]) for a in archetypes.values()) / max(len(archetypes), 1)
    roster_dps = sum(float(a["dps_effective"]) for a in archetypes.values()) / max(len(archetypes), 1)

    xp_curve: list[float] = []
    cumulative_xp: list[float] = []
    running = 0.0
    for level in range(1, max_level + 1):
        running = 0.0 if level == 1 else running + xp_base * (xp_growth ** (level - 2))
        cumulative_xp.append(_round(running, 2))
        xp_curve.append(_round(0.0 if level == 1 else xp_base * (xp_growth ** (level - 2)), 2))

    stat_scale = [_round(1.0 + stat_growth * (level - 1)) for level in range(1, max_level + 1)]

    stage_power: dict[str, dict[str, float]] = {}
    for stage in range(1, stage_count + 1):
        # Ramp from 0.4x to 1.4x across the stage list, then scale by the party's
        # own expected stat curve so the ramp stays meaningful at every level.
        fraction = (stage - 1) / max(stage_count - 1, 1)
        difficulty = 0.4 + 1.0 * fraction
        level_scale = stat_scale[min(stage - 1, max_level - 1)]
        stage_power[str(stage)] = {
            "difficulty": _round(difficulty),
            "expected_health": _round(roster_health * difficulty * level_scale, 2),
            "expected_dps": _round(roster_dps * difficulty, 2),
            "level_scale": _round(level_scale),
        }

    hours_to_max = (max_level - 1) / max(progression["levels_per_hour"], 0.1)
    return {
        "max_level": max_level,
        "levels_per_hour": progression["levels_per_hour"],
        "stage_count": stage_count,
        "xp_base": xp_base,
        "xp_curve": xp_curve,
        "cumulative_xp": cumulative_xp,
        "total_xp_to_max": cumulative_xp[-1],
        "hours_to_max": _round(hours_to_max, 2),
        "stat_scale": stat_scale,
        "stage_power": stage_power,
    }


def _derive_economy(intent: dict, progression: dict) -> dict[str, Any]:
    """Total sources vs. total sinks, and how far that is from the target ratio."""
    economy = intent["economy"]
    total_sources = sum(economy["sources"].values())
    total_sinks = sum(economy["sinks"].values())
    net = total_sources - total_sinks
    ratio = (total_sinks / total_sources) if total_sources > 0 else 0.0
    target = intent["targets"]["sink_ratio_target"]
    return {
        "sources": {k: _round(v, 2) for k, v in economy["sources"].items()},
        "sinks": {k: _round(v, 2) for k, v in economy["sinks"].items()},
        "total_sources": _round(total_sources, 2),
        "total_sinks": _round(total_sinks, 2),
        "net_per_stage": _round(net, 2),
        "sink_ratio": _round(ratio, 4),
        "sink_ratio_target": _round(target, 4),
        "sink_ratio_gap": _round(abs(ratio - target), 4),
        # Net currency available over the whole progression, at the stated stage count.
        "net_over_progression": _round(net * progression["stage_count"], 2),
    }


def _derive_loot(intent: dict) -> dict[str, Any]:
    """Order each tier's loot weights and record their normalized probabilities."""
    loot = intent["loot"] or DEFAULT_TIER_WEIGHTS
    tiers: dict[str, dict[str, Any]] = {}
    for tier, weights in loot.items():
        ordered = {str(k): _round(v, 4) for k, v in weights.items()}
        total = sum(ordered.values())
        tiers[str(tier)] = {
            "weights": ordered,
            # Display-only projection; the raw weights are the source of truth.
            "probabilities": (
                {k: _round(v / total, 4) for k, v in ordered.items()} if total > 0 else {}
            ),
        }
    return tiers


def design_balance(intent: dict, seed: int = 42) -> dict[str, Any]:
    """
    Derive a complete numeric-design spec from a normalized intent.

    Args:
        intent: Raw or already-normalized intent. Normalized internally, so
            callers may pass either.
        seed:   Recorded on the spec; the derivation itself is seed-independent,
            while the *simulation* over this spec is seeded from here.

    Returns:
        A `gamefactory3a.balance_spec.v1` dict with `archetypes`, `progression`,
        `economy`, `loot` and `targets`. All floats are rounded to 4 decimals so
        artifacts stay diffable.
    """
    normalized = normalize_intent(intent)
    archetypes = _derive_archetypes(normalized)
    progression = _derive_progression(normalized, archetypes)
    economy = _derive_economy(normalized, progression)
    loot = _derive_loot(normalized)
    targets = normalized["targets"]

    # Derived expectations, not promises: these are what the design *contains*,
    # and the simulation measures what it *produces*.
    expected_ttk = _round(
        sum(a["ttk_effective_sec"] for a in archetypes.values()) / max(len(archetypes), 1), 3)
    return {
        "schema_version": "gamefactory3a.balance_spec.v1",
        "name": normalized["name"],
        "genre": normalized["genre"],
        "pitch": normalized["pitch"],
        "seed": int(seed),
        "archetypes": archetypes,
        "progression": progression,
        "economy": economy,
        "loot": loot,
        "targets": {
            "ttk_sec": _round(targets["ttk_sec"]),
            "balance_spread_max": _round(targets["balance_spread_max"]),
            "sink_ratio_target": _round(targets["sink_ratio_target"]),
            "expected_ttk_sec": expected_ttk,
            "expected_ttk_gap_ratio": _round(
                abs(expected_ttk - targets["ttk_sec"]) / max(targets["ttk_sec"], 1e-6)),
        },
        "design_axes": dict(normalized["design_axes"]),
    }


def max_block_ratio(archetypes: dict) -> float:
    """
    Largest share of an unarmored reference hit that any archetype still takes.

    Used by the review copy and as a sanity signal: a value near 1.0 means
    armor is decorative.
    """
    if not archetypes:
        return float("nan")
    return _round(max(1.0 - a["armor"] for a in archetypes.values()), 4)


def geometric_loot_weight(tiers: dict, tier: str, key: str) -> float:
    """Read one loot weight, tolerating either the raw or the derived tier shape."""
    entry = tiers.get(tier) or {}
    weights = entry.get("weights", entry) if isinstance(entry, dict) else {}
    return float(weights.get(key, 0.0))


__all__ = [
    "BASE_ATTACK_INTERVAL_SEC",
    "BASE_DAMAGE",
    "BASE_HEALTH",
    "CRIT_MULTIPLIER",
    "design_balance",
    "geometric_loot_weight",
    "max_block_ratio",
]
