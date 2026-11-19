"""
operators/gen_balance/funcs/validate_intent.py

Normalize a numeric-design intent into the canonical shape the derivation needs.

Pure function: dict in, dict out. No disk, no model, no I/O. Normalization is
deliberately forgiving — a thin or sloppy intent is clamped into a *usable*
design rather than rejected, because rejecting it would leave the batch with no
artifact to score. Genuine structural errors (a non-dict intent) still raise.
"""
from __future__ import annotations

from typing import Any

#: Roles the derivation understands. Unknown roles collapse to "duelist".
KNOWN_ROLES = ("tank", "duelist", "bruiser", "assassin", "support")

#: Every design axis, with the bounds a hand-written intent is clamped into.
AXIS_BOUNDS: dict[str, tuple[float, float]] = {
    "power": (0.5, 1.8),
    "tempo": (0.6, 1.5),
    "durability": (0.6, 1.8),
    "damage_variance": (0.0, 0.5),
    "crit_chance": (0.0, 0.4),
    "armor_scale": (0.0, 1.5),
    "xp_growth": (1.0, 2.0),
    "stat_growth": (0.0, 0.12),
}

SYSTEM_DEFAULTS: dict[str, Any] = {
    "name": "untitled design",
    "genre": "action",
    "pitch": "",
    "archetypes": [{"id": "vanguard", "role": "tank"}, {"id": "ranger", "role": "duelist"}],
    "progression": {"max_level": 30, "levels_per_hour": 2.5, "stage_count": 10},
    "economy": {"sources": {"quest": 150.0, "defeat": 60.0},
                "sinks": {"upgrade": 90.0, "consumable": 30.0}},
    "loot": {"tier1": {"common": 0.90, "rare": 0.20, "epic": 0.04},
             "tier2": {"common": 0.95, "rare": 0.35, "epic": 0.10},
             "tier3": {"common": 1.00, "rare": 0.50, "epic": 0.18}},
    "targets": {"ttk_sec": 8.0, "balance_spread_max": 0.45, "sink_ratio_target": 0.6},
}


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _as_float(value: Any, default: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    # Reject NaN/inf so a broken LLM reply cannot poison the artifact.
    if out != out or out in (float("inf"), float("-inf")):
        return default
    return out


def _as_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        out = int(value)
    except (TypeError, ValueError):
        out = default
    return int(_clamp(out, low, high))


def normalize_archetypes(raw: Any) -> list[dict[str, str]]:
    """
    Normalize the archetype list to `[{"id": slug, "role": known_role}]`.

    Accepts bare id strings or `{"id"/"name", "role"}` dicts; unknown roles
    degrade to `"duelist"`. Duplicate ids are dropped, keeping the first.
    """
    if not raw:
        return [dict(item) for item in SYSTEM_DEFAULTS["archetypes"]]
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            identifier, role = item, "duelist"
        elif isinstance(item, dict):
            identifier = str(item.get("id") or item.get("name") or "").strip()
            role = str(item.get("role") or "duelist").strip().lower()
        else:
            continue
        if not identifier:
            continue
        slug = identifier.lower().replace(" ", "_")
        if slug in seen:
            continue
        seen.add(slug)
        out.append({"id": slug, "role": role if role in KNOWN_ROLES else "duelist"})
    return out or [dict(item) for item in SYSTEM_DEFAULTS["archetypes"]]


def normalize_axes(raw: Any) -> dict[str, float]:
    """Clamp every design axis into its published bounds; missing axes take the midpoint."""
    raw = raw if isinstance(raw, dict) else {}
    axes: dict[str, float] = {}
    for axis, (low, high) in AXIS_BOUNDS.items():
        default = round((low + high) / 2.0, 4)
        axes[axis] = round(_clamp(_as_float(raw.get(axis), default), low, high), 4)
    return axes


def normalize_progression(raw: Any) -> dict[str, Any]:
    """Clamp progression knobs so a curve can always be expanded."""
    raw = raw if isinstance(raw, dict) else {}
    default = SYSTEM_DEFAULTS["progression"]
    return {
        "max_level": _as_int(raw.get("max_level"), default["max_level"], 2, 200),
        "levels_per_hour": round(_clamp(
            _as_float(raw.get("levels_per_hour"), default["levels_per_hour"]), 0.1, 100.0), 4),
        "stage_count": _as_int(raw.get("stage_count"), default["stage_count"], 1, 200),
    }


def normalize_economy(raw: Any) -> dict[str, dict[str, float]]:
    """Normalize currency sources and sinks to non-negative floats."""
    raw = raw if isinstance(raw, dict) else {}
    default = SYSTEM_DEFAULTS["economy"]

    def _bucket(value: Any, fallback: dict[str, float]) -> dict[str, float]:
        if not isinstance(value, dict) or not value:
            return dict(fallback)
        out = {str(k): max(_as_float(v, 0.0), 0.0) for k, v in value.items()}
        return out or dict(fallback)

    return {
        "sources": _bucket(raw.get("sources"), default["sources"]),
        "sinks": _bucket(raw.get("sinks"), default["sinks"]),
    }


def normalize_loot(raw: Any) -> dict[str, dict[str, float]]:
    """Normalize loot tiers so every probability sits in `[0, 1]`."""
    if isinstance(raw, dict) and raw:
        tiers: dict[str, dict[str, float]] = {}
        for tier, weights in raw.items():
            if not isinstance(weights, dict) or not weights:
                continue
            tiers[str(tier)] = {
                str(k): round(_clamp(_as_float(v, 0.0), 0.0, 1.0), 4)
                for k, v in weights.items()
            }
        if tiers:
            return tiers
    return {tier: dict(weights) for tier, weights in SYSTEM_DEFAULTS["loot"].items()}


def normalize_targets(raw: Any) -> dict[str, float]:
    """Clamp the acceptance targets to physically meaningful ranges."""
    raw = raw if isinstance(raw, dict) else {}
    default = SYSTEM_DEFAULTS["targets"]
    return {
        "ttk_sec": round(_clamp(_as_float(raw.get("ttk_sec"), default["ttk_sec"]), 0.5, 120.0), 4),
        "balance_spread_max": round(_clamp(
            _as_float(raw.get("balance_spread_max"), default["balance_spread_max"]), 0.01, 5.0), 4),
        "sink_ratio_target": round(_clamp(
            _as_float(raw.get("sink_ratio_target"), default["sink_ratio_target"]), 0.0, 1.0), 4),
    }


def normalize_intent(intent: Any) -> dict[str, Any]:
    """
    Normalize a full intent into the canonical shape `design_balance()` consumes.

    Args:
        intent: Any mapping, typically the `infer()` return of
            `models.gen_balance.TableDesignerModel` or `LLMDesignerModel`.
            Already-normalized input round-trips unchanged.

    Returns:
        The canonical intent with keys `name`, `genre`, `pitch`, `archetypes`,
        `design_axes`, `progression`, `economy`, `loot`, `targets`.

    Raises:
        TypeError: `intent` is not a dict.
    """
    if not isinstance(intent, dict):
        raise TypeError(f"normalize_intent expects a dict, got {type(intent).__name__}.")

    name = str(intent.get("name") or SYSTEM_DEFAULTS["name"]).strip()
    return {
        "name": name[:120] or SYSTEM_DEFAULTS["name"],
        "genre": str(intent.get("genre") or SYSTEM_DEFAULTS["genre"]).strip() or "action",
        "pitch": str(intent.get("pitch") or SYSTEM_DEFAULTS["pitch"]).strip()[:2000],
        "archetypes": normalize_archetypes(intent.get("archetypes")),
        "design_axes": normalize_axes(intent.get("design_axes")),
        "progression": normalize_progression(intent.get("progression")),
        "economy": normalize_economy(intent.get("economy")),
        "loot": normalize_loot(intent.get("loot")),
        "targets": normalize_targets(intent.get("targets")),
    }
