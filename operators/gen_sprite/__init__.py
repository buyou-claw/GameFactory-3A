"""Sprite operator: per-direction frames -> uniform atlas + frame manifest."""

from .operator import ATLAS_FILENAME, MANIFEST_FILENAME, SCHEMA_VERSION, TASK_KIND, GenSpriteOperator

__all__ = [
    "ATLAS_FILENAME",
    "MANIFEST_FILENAME",
    "SCHEMA_VERSION",
    "TASK_KIND",
    "GenSpriteOperator",
]
