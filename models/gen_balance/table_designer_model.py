"""
TableDesignerModel — deterministic numeric-design intent expander.

Reference: `<REPO_PATH>/agent_skills/asset_qa/balance/SKILL.md`

**This wrapper loads no weights and needs no GPU.** Numeric design is derived, not
sampled: numeric design intent is a small structured dict, and every table, curve
and probability in the design is a pure, seeded function of it. That is what makes
a generated numeric design reproducible and scoreable on a CPU box.

Why a "model" wrapper still exists here: the operator contract needs an injected
object with a uniform interface (`model_require.md`), and the LLM route
(`<REPO_PATH>/models/gen_balance/llm_designer_model.py`) authors the *intent* that
this wrapper expands. Both satisfy `infer(intent, seed=...) -> dict` so
`GenBalanceOperator` swaps between them unchanged.

What `infer()` does **not** do: it never invents numbers. It reads
`design_axes` from the intent, clamps them to published bounds, and returns the
normalized intent. All arithmetic lives in
`<REPO_PATH>/operators/gen_balance/funcs/` so the operator owns the artifact.

Usage:
    from models.gen_balance import TableDesignerModel
    model = TableDesignerModel()
    intent = model.infer({"name": "cyber arena", "archetypes": [{"id": "vanguard"}, ...]})
"""

from __future__ import annotations

from typing import Any

#: Design axes the deterministic route honours, with their published bounds.
#:
#: An intent may set any subset; missing axes fall back to the midpoint. Bounds
#: are enforced here so a hand-written intent cannot produce a degenerate design
#: (zero health, negative damage, a 40-second time-to-kill) that the derivation
#: would then faithfully reproduce.
DESIGN_AXES: dict[str, tuple[float, float]] = {
    "power": (0.5, 1.8),        # overall stat magnitude relative to the baseline
    "tempo": (0.6, 1.5),        # attack rate; higher = faster, lower-damage hits
    "durability": (0.6, 1.8),   # health relative to offense
    "damage_variance": (0.0, 0.5),  # per-hit RNG spread around the mean
    "crit_chance": (0.0, 0.4),  # chance of a 1.5x hit
    "armor_scale": (0.0, 1.5),  # how much archetype roles differ in mitigation
    "xp_growth": (1.0, 2.0),    # per-level XP multiplier
    "stat_growth": (0.0, 0.12),  # per-level stat growth
}

#: Roles understood by the derivation. An unknown role falls back to "duelist".
KNOWN_ROLES = ("tank", "duelist", "bruiser", "assassin", "support")


class TableDesignerModel:
    """Expand and clamp numeric-design intent. No weights, no device, no I/O."""

    def __init__(self, model_path: str = "", device: str = "cpu", **model_specific: Any):
        """
        Args:
            model_path: Accepted for interface parity with weight-backed wrappers
                (`model_require.md` R2.1). Unused — nothing is loaded from disk.
            device:     Accepted and recorded, but always effectively CPU.
            **model_specific: Stored verbatim so `load()`/`unload()` round-trip.
        """
        self.model_path = model_path
        self.device = device
        self.model_specific = dict(model_specific)
        self._loaded = True  # nothing to load; keeps `unload()`/`infer()` symmetric

    # ------------------------------------------------------------------
    # Lifecycle (model_require.md R4) — trivial, but present and idempotent
    # ------------------------------------------------------------------

    def load(self) -> None:
        """No-op load. Idempotent."""
        self._loaded = True

    def unload(self) -> None:
        """No-op unload. Idempotent, and safe before any `infer()`."""
        self._loaded = False

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------

    def infer(self, intent: dict | None = None, seed: int = 42, **kwargs: Any) -> dict:
        """
        Normalize a numeric-design intent.

        Args:
            intent: Partial intent. Recognized keys: `name`, `genre`, `pitch`,
                `archetypes` (list of `{id, role, ...}` or bare id strings),
                `design_axes`, `progression`, `economy`, `loot`, `targets`.
                A bare intent may also be passed as `name` via `**kwargs`.
            seed:   Recorded on the returned intent; the derivation is seeded from
                it so the same intent always yields the same design.
            **kwargs: `name`/`archetypes` shorthand when no `intent` dict is given.

        Returns:
            A normalized intent dict carrying every key the derivation expects:
            `name`, `genre`, `pitch`, `archetypes` (list of `{"id", "role"}`),
            `design_axes` (all of `DESIGN_AXES`, clamped), `progression`,
            `economy`, `loot`, `targets`, and `seed`.
        """
        if intent is None:
            intent = kwargs
        if not isinstance(intent, dict):
            raise TypeError(
                f"TableDesignerModel.infer expects an intent dict, got {type(intent).__name__}."
            )

        normalized: dict[str, Any] = {
            "name": str(intent.get("name") or "untitled design"),
            "genre": str(intent.get("genre") or "action"),
            "pitch": str(intent.get("pitch") or ""),
            "archetypes": self._normalize_archetypes(intent.get("archetypes")),
            "design_axes": self._normalize_axes(intent.get("design_axes")),
            "progression": self._normalize_progression(intent.get("progression")),
            "economy": self._normalize_economy(intent.get("economy")),
            "loot": self._normalize_loot(intent.get("loot")),
            "targets": self._normalize_targets(intent.get("targets")),
            "seed": int(seed if seed is not None else intent.get("seed", 42)),
        }
        return normalized

    # ------------------------------------------------------------------
    # Normalizers — each clamps to a usable design instead of raising, so a
    # thin or sloppy intent still produces a scoreable artifact.
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_archetypes(raw: Any) -> list[dict[str, str]]:
        default = [{"id": "vanguard", "role": "tank"},
                   {"id": "ranger", "role": "duelist"}]
        if not raw:
            return default
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw if isinstance(raw, (list, tuple)) else [raw]:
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
        return out or default

    @staticmethod
    def _normalize_axes(raw: Any) -> dict[str, float]:
        raw = raw if isinstance(raw, dict) else {}
        axes: dict[str, float] = {}
        for axis, (low, high) in DESIGN_AXES.items():
            mid = (low + high) / 2.0
            try:
                value = float(raw.get(axis, mid))
            except (TypeError, ValueError):
                value = mid
            axes[axis] = round(min(max(value, low), high), 4)
        return axes

    @staticmethod
    def _normalize_progression(raw: Any) -> dict[str, int | float]:
        raw = raw if isinstance(raw, dict) else {}
        max_level = int(raw.get("max_level", 30) or 30)
        return {
            "max_level": min(max(max_level, 2), 200),
            "levels_per_hour": max(float(raw.get("levels_per_hour", 2.5) or 2.5), 0.1),
            "stage_count": min(max(int(raw.get("stage_count", 10) or 10), 1), 200),
        }

    @staticmethod
    def _normalize_economy(raw: Any) -> dict[str, Any]:
        raw = raw if isinstance(raw, dict) else {}
        sources = raw.get("sources")
        sinks = raw.get("sinks")
        sources = {"quest": 150.0, "defeat": 60.0} if not isinstance(sources, dict) or not sources else sources
        sinks = {"upgrade": 90.0, "consumable": 30.0} if not isinstance(sinks, dict) or not sinks else sinks
        return {
            "sources": {str(k): max(float(v), 0.0) for k, v in sources.items()},
            "sinks": {str(k): max(float(v), 0.0) for k, v in sinks.items()},
        }

    @staticmethod
    def _normalize_loot(raw: Any) -> dict[str, dict[str, float]]:
        if isinstance(raw, dict) and raw:
            tiers = {
                str(tier): {str(k): min(max(float(v), 0.0), 1.0) for k, v in weights.items()}
                for tier, weights in raw.items()
                if isinstance(weights, dict) and weights
            }
            if tiers:
                return tiers
        return {
            "tier1": {"common": 0.90, "rare": 0.20, "epic": 0.04},
            "tier2": {"common": 0.95, "rare": 0.35, "epic": 0.10},
            "tier3": {"common": 1.00, "rare": 0.50, "epic": 0.18},
        }

    @staticmethod
    def _normalize_targets(raw: Any) -> dict[str, float]:
        raw = raw if isinstance(raw, dict) else {}
        return {
            "ttk_sec": max(float(raw.get("ttk_sec", 8.0) or 8.0), 0.5),
            "balance_spread_max": min(max(float(raw.get("balance_spread_max", 0.45) or 0.45), 0.01), 5.0),
            "sink_ratio_target": min(max(float(raw.get("sink_ratio_target", 0.6) or 0.6), 0.0), 1.0),
        }

    # ------------------------------------------------------------------

    def __call__(self, intent: dict | None = None, seed: int = 42, **kwargs: Any) -> dict:
        """Alias for `infer()`."""
        return self.infer(intent, seed=seed, **kwargs)
