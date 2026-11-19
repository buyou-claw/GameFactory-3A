"""Decoupled steps for sprite authoring: discover frames -> pack atlas -> measure.

Pure functions over PIL images and paths; no disk writes, no model, no GPU.
"""

from .pack_sprite import (
    ALPHA_THRESHOLD,
    EIGHT_WAY,
    content_box,
    discover_frames,
    frames_from_images,
    normalize_direction,
    pack_sprite,
)

__all__ = [
    "ALPHA_THRESHOLD",
    "EIGHT_WAY",
    "content_box",
    "discover_frames",
    "frames_from_images",
    "normalize_direction",
    "pack_sprite",
]
