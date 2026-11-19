"""Decoupled steps for numeric-design generation: validate -> derive -> simulate -> render.

Each step is a pure function over dicts or plain values and writes nothing to
disk; the operator owns artifact placement. See
`<REPO_PATH>/agent_skills/asset_qa/balance/SKILL.md` for the schemas and the
generation policy that requires derivation to stay deterministic.
"""

from .design_balance import design_balance, max_block_ratio
from .render_balance import render_balance
from .simulate import simulate
from .validate_intent import normalize_intent, normalize_axes

__all__ = [
    "design_balance",
    "max_block_ratio",
    "normalize_axes",
    "normalize_intent",
    "render_balance",
    "simulate",
]
