"""
LLMDesignerModel — numeric-design **intent** author, backed by an injected LLM.

Reference: `<REPO_PATH>/agent_skills/asset_qa/balance/SKILL.md`

This wrapper is the scheme-A route: a language model reads the design brief and
authors a *design intent* (archetype names and roles, prose pitch, design axes,
progression and economy cadence). It deliberately does **not** author final stats,
curve values or loot probabilities — those are derived deterministically by
`<REPO_PATH>/operators/gen_balance/funcs/` from the intent plus a seed. See the
Skill for why that split is mandatory rather than stylistic.

The backend is injected, never imported: any object exposing `infer(prompt, ...)`
works, which is what keeps this wrapper swappable (OpenAI / Anthropic / a local
OpenAI-compatible server) and keeps the CPU smoke harness weight-free.

Usage:
    from models.gen_balance import LLMDesignerModel

    model = LLMDesignerModel(backend)              # backend.infer(prompt) -> str | dict
    intent = model.infer("A cyberpunk arena brawler with three archetypes.")

    # No backend at all — derived from the brief, fully offline:
    intent = LLMDesignerModel().infer("...")
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

#: Keys the design model is allowed to author. Anything else in its reply is
#: dropped before the intent reaches the operator, so a chatty model cannot
#: smuggle hand-written stats past the derivation.
INTENT_KEYS = (
    "name", "genre", "pitch", "archetypes", "design_axes",
    "progression", "economy", "loot", "targets",
)

#: Spelled-out counts a brief may use instead of digits.
NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "两种": 2, "三种": 3, "四种": 4, "五种": 5, "六种": 6,
}

#: Archetype ids used by the offline route, paired with their roles by index.
OFFLINE_ARCHETYPE_PRESETS = (
    ("vanguard", "tank"),
    ("ranger", "duelist"),
    ("adept", "bruiser"),
    ("juggernaut", "tank"),
    ("wraith", "assassin"),
    ("warden", "support"),
)


class LLMDesignerModel:
    """Author a numeric-design intent with an injected LLM, or offline."""

    def __init__(
        self,
        backend: Optional[Any] = None,
        device: str = "cpu",
        model_path: str = "",
        max_new_tokens: int = 2048,
        **model_specific: Any,
    ):
        """
        Args:
            backend: Any object exposing `infer(prompt: str, **kw) -> str | dict`.
                When `None`, `infer()` falls back to a deterministic offline
                intent derived from the brief, so the whole chain runs with no
                network and no API key.
            device:        Recorded only; the LLM runs wherever `backend` runs it.
            model_path:    Accepted for interface parity (`model_require.md` R2.1).
            max_new_tokens: Forwarded to the backend when it accepts it.
            **model_specific: Stored verbatim for `load()`/`unload()` round-trip.
        """
        self.backend = backend
        self.device = device
        self.model_path = model_path
        self.max_new_tokens = int(max_new_tokens)
        self.model_specific = dict(model_specific)
        self._loaded = backend is not None

    # ------------------------------------------------------------------
    # Lifecycle (model_require.md R4)
    # ------------------------------------------------------------------

    def load(self) -> None:
        """Mark the wrapper ready. Idempotent; the backend owns its own weights."""
        self._loaded = True

    def unload(self) -> None:
        """
        Release the backend and mark the wrapper unloaded. Idempotent.

        After `unload()`, `infer()` transparently falls back to the offline
        route rather than failing, per `model_require.md` R4.3/R4.4.
        """
        backend = getattr(self, "backend", None)
        if backend is not None:
            unload = getattr(backend, "unload", None)
            if callable(unload):
                unload()
        self.backend = None
        self._loaded = False

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------

    def infer(self, brief: str, seed: int = 42, **kwargs: Any) -> dict:
        """
        Author a design intent from a natural-language brief.

        Args:
            brief: The design brief — genre, feel, how many archetypes, pacing.
            seed:  Passed to the backend when it accepts one, and recorded on the
                returned intent so the derivation downstream is reproducible.
            **kwargs: `prompt` (alias for `brief`), `genre`, and any extra
                backend passthrough.

        Returns:
            An intent dict limited to `INTENT_KEYS`, plus `seed` and
            `intent_source` (`"llm"` or `"offline"`). Values are NOT yet
            normalized — the operator's `validate_intent()` step does that.
        """
        brief = str(kwargs.pop("prompt", brief) or "")
        genre = str(kwargs.pop("genre", "") or "")

        if self.backend is None:
            return self._offline_intent(brief, genre=genre, seed=seed)

        prompt = str(kwargs.pop("rendered_prompt", "") or brief)
        raw = self._call_backend(prompt, seed=seed, **kwargs)
        parsed = self._parse(raw)
        if parsed is None:  # backend answered something unusable
            fallback = self._offline_intent(brief, genre=genre, seed=seed)
            fallback["intent_source"] = "offline-fallback"
            return fallback

        parsed = {k: v for k, v in parsed.items() if k in INTENT_KEYS}
        parsed.setdefault("name", brief[:60] or "untitled design")
        parsed.setdefault("genre", genre or "action")
        parsed["seed"] = int(seed)
        parsed["intent_source"] = "llm"
        return parsed

    # ------------------------------------------------------------------
    # Backend plumbing
    # ------------------------------------------------------------------

    def _call_backend(self, prompt: str, seed: int, **kwargs: Any) -> Any:
        """Call the injected backend across the small set of shape variants."""
        backend_infer = getattr(self.backend, "infer", None)
        if not callable(backend_infer):
            raise TypeError(
                "LLMDesignerModel backend must expose infer(prompt, ...); "
                f"got {type(self.backend).__name__}."
            )
        attempts = (
            {"seed": seed, "max_new_tokens": self.max_new_tokens, **kwargs},
            {"seed": seed, **kwargs},
            {},
        )
        last_error: Optional[TypeError] = None
        for extra in attempts:
            try:
                return backend_infer(prompt, **extra)
            except TypeError as exc:  # backend does not accept these kwargs
                last_error = exc
                continue
        raise TypeError(f"Backend infer() rejected every calling convention: {last_error}")

    @staticmethod
    def _parse(raw: Any) -> Optional[dict]:
        """Best-effort extraction of a JSON object from a backend reply."""
        if isinstance(raw, dict):
            return raw
        if not isinstance(raw, str):
            return None
        text = raw.strip()
        fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if fenced:
            text = fenced.group(1)
        else:
            start, end = text.find("{"), text.rfind("}")
            if start == -1 or end <= start:
                return None
            text = text[start:end + 1]
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    # ------------------------------------------------------------------
    # Offline route — the same contract, no network, no key
    # ------------------------------------------------------------------

    @staticmethod
    def _offline_intent(brief: str, genre: str = "", seed: int = 42) -> dict:
        """
        Derive a structured intent from the brief itself.

        This is not a "placeholder": it reads the brief for signals it can act on
        (an explicit archetype count, tempo/pacing words, boss or economy
        mentions) and emits a real intent that the deterministic derivation turns
        into a complete, scoreable design. It exists so the chain is testable
        offline and so a missing API key degrades instead of failing.
        """
        text = brief.lower()

        count = 3
        digits = re.search(r"\b(\d+)\s*(?:个|种)?\s*(?:archetype|class|职业|角色)", text)
        if digits:
            count = int(digits.group(1))
        # Spelled-out counts, longest first so "three" is not matched as "three"
        # inside a longer word and "one" cannot shadow a later explicit number.
        for word, value in sorted(NUMBER_WORDS.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"\b{word}\b", text):
                count = value
                break
        count = min(max(count, 2), 6)
        archetypes = [
            {"id": identifier, "role": role}
            for identifier, role in OFFLINE_ARCHETYPE_PRESETS[:count]
        ]

        fast = any(w in text for w in ("fast", "quick", "frenetic", "快", "节奏快", "爽"))
        slow = any(w in text for w in ("slow", "tactical", "deliberate", "慢", "硬核", "写实"))
        tanky = any(w in text for w in ("tank", "beefy", "durable", "肉", "耐打"))

        axes: dict[str, float] = {}
        if fast:
            axes.update({"tempo": 1.3, "durability": 0.9})
        if slow:
            axes.update({"tempo": 0.8, "durability": 1.3})
        if tanky:
            axes["durability"] = 1.5
        if any(w in text for w in ("crit", "暴击", "lucky")):
            axes["crit_chance"] = 0.25

        return {
            "name": (brief.strip().splitlines() or ["untitled design"])[0][:60] or "untitled design",
            "genre": genre or ("tactical" if slow else "action"),
            "pitch": brief.strip()[:400],
            "archetypes": archetypes,
            "design_axes": axes,
            "progression": {"max_level": 30, "levels_per_hour": 2.0 if slow else 3.0, "stage_count": 10},
            "economy": {"sources": {"quest": 150.0, "defeat": 60.0, "salvage": 40.0},
                        "sinks": {"upgrade": 110.0, "consumable": 35.0, "repair": 25.0}},
            "loot": {"tier1": {"common": 0.90, "rare": 0.20, "epic": 0.04},
                     "tier2": {"common": 0.95, "rare": 0.35, "epic": 0.10},
                     "tier3": {"common": 1.00, "rare": 0.50, "epic": 0.18}},
            "targets": {"ttk_sec": 4.5 if fast else (12.0 if slow else 8.0),
                        "balance_spread_max": 0.45,
                        "sink_ratio_target": 0.6},
            "seed": int(seed),
            "intent_source": "offline",
        }

    # ------------------------------------------------------------------

    def __call__(self, brief: str, seed: int = 42, **kwargs: Any) -> dict:
        """Alias for `infer()`."""
        return self.infer(brief, seed=seed, **kwargs)
