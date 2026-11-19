"""Numeric-design backends: deterministic intent expansion and LLM intent authoring.

Numeric design is the one asset family with no weight-backed model. Both wrappers
here satisfy `infer(...) -> dict` and are interchangeable for
`operators.gen_balance.operator.GenBalanceOperator`.
"""

from .llm_designer_model import INTENT_KEYS, LLMDesignerModel
from .table_designer_model import DESIGN_AXES, KNOWN_ROLES, TableDesignerModel

__all__ = [
    "DESIGN_AXES",
    "INTENT_KEYS",
    "KNOWN_ROLES",
    "LLMDesignerModel",
    "TableDesignerModel",
]
