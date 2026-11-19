"""
operators/gen_tileset/funcs/tile_atlas.py

Slice a tile atlas into its individual tiles, and measure whether they can
actually be laid next to each other.

Two things decide whether a tile set is usable, and both are geometry:

  * **Consistency** — every tile the same size, the atlas a whole number of tiles
    across, the gutter the same everywhere. An off-by-one gutter shears the whole
    map at render time, which is easy to ship and painful to diagnose.
  * **Tileability** — whether a tile's opposite edges agree. A floor tile whose
    top row does not blend into the row above it shows a grid of seams in game,
    and no amount of art quality hides it.

Pure functions: PIL images in, PIL images and measurements out. No disk writes.
"""
from __future__ import annotations

from typing import Any

#: A tile edge is judged on its own columns before being compared to the atlas.
EDGE_NEIGHBOUR_COLUMNS = 2

#: Reported in place of infinity for a flat tile that carries a visible border.
#:
#: A tile with no interior texture has nothing to hide a border in, so any non-zero
#: border offset is a visible line and the ratio is unbounded. Infinity is the
#: mathematically correct answer and a JSON hazard — `json.dump` emits the
#: non-standard `Infinity` token — so the value is capped at a finite sentinel that
#: is unambiguously far outside any tolerance.
FLAT_TILE_SENTINEL = 1.0e6


def slice_tiles(atlas, tile_width: int, tile_height: int,
                columns: int, rows: int, margin: int = 0, spacing: int = 0) -> list[dict[str, Any]]:
    """
    Cut an atlas into tiles using a Tiled-style grid descriptor.

    Args:
        atlas: Source `PIL.Image`.
        tile_width / tile_height: Tile size in pixels.
        columns / rows: Grid extent.
        margin: Pixels of padding around the whole grid.
        spacing: Pixels of gutter between tiles.

    Returns:
        `[{"index", "column", "row", "x", "y", "image"}]`.

    Raises:
        ValueError: a non-positive tile size or grid extent.
    """
    if tile_width <= 0 or tile_height <= 0 or columns <= 0 or rows <= 0:
        raise ValueError(
            f"tile size and grid must be positive; got {tile_width}x{tile_height} "
            f"over {columns}x{rows}"
        )

    out: list[dict[str, Any]] = []
    for row in range(rows):
        for column in range(columns):
            x = margin + column * (tile_width + spacing)
            y = margin + row * (tile_height + spacing)
            out.append({
                "index": row * columns + column,
                "column": column,
                "row": row,
                "x": x,
                "y": y,
                "image": atlas.crop((x, y, x + tile_width, y + tile_height)),
            })
    return out


def expected_extent(tile_width: int, tile_height: int, columns: int, rows: int,
                    margin: int = 0, spacing: int = 0) -> tuple[int, int]:
    """Atlas size a grid descriptor implies, gutters and margin included."""
    width = margin * 2 + columns * tile_width + max(columns - 1, 0) * spacing
    height = margin * 2 + rows * tile_height + max(rows - 1, 0) * spacing
    return width, height


def is_power_of_two(value: int) -> bool:
    """True for 1, 2, 4, 8, … — the sizes older hardware tiling wants."""
    return value > 0 and (value & (value - 1)) == 0


def duplicate_groups(tiles: list[dict[str, Any]]) -> dict[str, list[int]]:
    """
    Group tiles by exact pixel content, using a hash of the RGBA bytes.

    Returns:
        `{digest: [tile indices]}` for groups with more than one member.
    """
    import hashlib

    groups: dict[str, list[int]] = {}
    for tile in tiles:
        image = tile["image"].convert("RGBA")
        digest = hashlib.sha256(image.tobytes()).hexdigest()
        groups.setdefault(digest, []).append(tile["index"])
    return {digest: members for digest, members in groups.items() if len(members) > 1}


def edge_seam_gap(tiles: list[dict[str, Any]], band: int = EDGE_NEIGHBOUR_COLUMNS) -> float:
    """
    How much a tile's border stands out from its own interior, averaged over tiles.

    The measurement behind "does this atlas render as a visible grid".

    Note carefully what this is *not*. Comparing a tile's right edge column with its
    left edge column does not work: for an atlas of identical sealed tiles — each a
    filled square with a dark outline, the classic "looks fine per tile, shows a
    grid in game" mistake — those two columns are byte-identical, so the difference
    is zero and the gate passes a sheet that renders as graph paper. Measured, not
    assumed.

    What actually makes a seam visible is that the border **differs from the
    tile's own interior**. Tile two copies of a sealed tile and the join shows the
    interior colour, interior colour, then the dark outline of the next tile — a
    line. So this compares the border ring against the interior, normalized by how
    much the interior varies on its own.

    Args:
        tiles: Sliced tiles from `slice_tiles`.
        band: Width of the interior reference region, in pixels.

    Returns:
        `border_vs_interior / interior_variation`, averaged over tiles. Around or
        below `1.0` means the border is no more remarkable than the art's own
        texture; high values mean a visible grid. `0.0` when nothing is measurable.
    """
    import numpy as np

    ratios: list[float] = []
    for tile in tiles:
        array = np.asarray(tile["image"].convert("RGBA"), dtype=np.float64)
        height, width = array.shape[0], array.shape[1]
        if height < 2 * band + 2 or width < 2 * band + 2:
            continue

        interior = array[band:height - band, band:width - band]
        if interior.size == 0:
            continue
        interior_mean = interior.reshape(-1, interior.shape[-1]).mean(axis=0)

        # The border ring: one-pixel edge all the way round.
        ring = np.concatenate([
            array[0, :, :].reshape(-1, array.shape[-1]),
            array[-1, :, :].reshape(-1, array.shape[-1]),
            array[:, 0, :].reshape(-1, array.shape[-1]),
            array[:, -1, :].reshape(-1, array.shape[-1]),
        ])
        border_offset = float(np.sqrt(np.mean((ring - interior_mean) ** 2)))

        # The interior's own texture, as the scale to judge that offset against.
        texture = float(np.sqrt(np.mean(
            (interior.reshape(-1, interior.shape[-1]) - interior_mean) ** 2)))
        if texture <= 0.0:
            # A completely flat tile has no texture to hide a border in: any
            # non-zero border offset is a visible line, so it is the whole signal.
            ratios.append(0.0 if border_offset <= 0.0 else FLAT_TILE_SENTINEL)
            continue
        ratios.append(border_offset / texture)

    if not ratios:
        return 0.0
    return round(float(np.mean(ratios)), 6)


__all__ = [
    "EDGE_NEIGHBOUR_COLUMNS",
    "FLAT_TILE_SENTINEL",
    "duplicate_groups",
    "edge_seam_gap",
    "expected_extent",
    "is_power_of_two",
    "slice_tiles",
]
