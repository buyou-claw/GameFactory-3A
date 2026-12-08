"""Decoupled steps for tileset authoring: slice the atlas -> measure the grid.

Pure functions over PIL images; no disk writes, no model, no GPU.
"""

from .tile_atlas import (
    EDGE_NEIGHBOUR_COLUMNS,
    duplicate_groups,
    edge_seam_gap,
    expected_extent,
    is_power_of_two,
    slice_tiles,
)

__all__ = [
    "EDGE_NEIGHBOUR_COLUMNS",
    "duplicate_groups",
    "edge_seam_gap",
    "expected_extent",
    "is_power_of_two",
    "slice_tiles",
]
