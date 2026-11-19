"""
operators/gen_sprite/funcs/pack_sprite.py

Pack per-direction animation frames into a uniform sprite atlas, and measure the
geometry a game depends on.

This is the "assembly" half of the sprite family: the frames themselves come from
wherever the caller got them (an artist, a generator, a licensed pack), and this
step makes them a sheet an engine can index — every cell the same size, directions
as rows, frames as columns — while recording where each frame's content actually
sits.

Why measure while packing: a sprite sheet's usability is geometry, not pixels. A
character that bobs between frames, or a left/right pair that is the same drawing,
is a defect that is invisible in any single frame and obvious in play. Recording
the content box per frame at pack time is what lets `metrics/` catch both without
a renderer.

Pure-ish: takes PIL images and paths, returns an image and a manifest. **No disk
writes** — the operator owns placement.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

#: Alpha above this counts as content. Sprites carry hard alpha.
ALPHA_THRESHOLD = 8

#: Directions in the conventional 8-way order, so a consumer can index by angle.
EIGHT_WAY = (
    "up", "up_right", "right", "down_right",
    "down", "down_left", "left", "up_left",
)

#: Direction pairs that must mirror each other, as `(left, right)`.
#:
#: The sprite equivalent of the 3D `chirality` gate: negating the lateral axis
#: produces a mirror, while flipping both axes is a 180-degree rotation and
#: preserves handedness — which is how a "left" sheet ends up being the right-hand
#: drawing. `metrics/` checks each pair on a shared content box.
MIRROR_PAIRS = (
    ("left", "right"),
    ("up_left", "up_right"),
    ("down_left", "down_right"),
)

#: Aliases accepted from tasks and manifests, mapped onto `EIGHT_WAY` spellings.
DIRECTION_ALIASES = {
    "n": "up", "north": "up", "s": "down", "south": "down",
    "e": "right", "east": "right", "w": "left", "west": "left",
    "ne": "up_right", "nw": "up_left",
    "se": "down_right", "sw": "down_left",
    "walk_up": "up", "walk_down": "down", "walk_left": "left", "walk_right": "right",
    "face_up": "up", "face_down": "down", "face_left": "left", "face_right": "right",
}


def normalize_direction(name: str) -> str:
    """Map a direction spelling onto the canonical form used by `EIGHT_WAY`."""
    slug = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    if slug in DIRECTION_ALIASES:
        return DIRECTION_ALIASES[slug]
    if slug.startswith("left_"):
        return slug
    if slug.startswith("right_"):
        return slug
    return slug


def discover_frames(source_dir: str | Path, pattern: str = "*.png") -> dict[str, list[Path]]:
    """
    Group source frames by direction.

    Layout expected on disk (the convention sprite tooling already uses):

        <source_dir>/<direction>/<frame>.png

    Frames are sorted by their stem so `01.png`…`08.png` pack in order, and the
    numbering is preserved in the manifest as the frame index.

    Returns:
        `{direction: [frame paths in order]}` with directions sorted canonically.

    Raises:
        FileNotFoundError: no frames were found at all.
    """
    root = Path(source_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"frame source directory does not exist: {root}")

    grouped: dict[str, list[Path]] = {}
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        frames = sorted(child.glob(pattern))
        if frames:
            grouped[normalize_direction(child.name)] = frames

    if not grouped:
        raise FileNotFoundError(
            f"no frames found under {root}. Expected <source_dir>/<direction>/<frame>.png"
        )
    ordered = sorted(grouped, key=_direction_sort_key)
    return {direction: grouped[direction] for direction in ordered}


def _direction_sort_key(direction: str) -> tuple[int, str]:
    """Canonical directions first, in 8-way order; anything else alphabetical after."""
    if direction in EIGHT_WAY:
        return (EIGHT_WAY.index(direction), "")
    return (len(EIGHT_WAY), direction)


def frames_from_images(
    grouped: dict[str, Iterable[Any]],
) -> dict[str, list[Any]]:
    """
    Normalize caller-supplied PIL images into the same shape `pack_sprite` expects.

    Accepts either already-opened images or paths, so a runnable caller can inject
    in-memory frames — which is what the harness stub does — without writing
    temporary files.
    """
    from PIL import Image

    out: dict[str, list[Any]] = {}
    for direction, frames in grouped.items():
        images = []
        for frame in frames:
            images.append(frame if isinstance(frame, Image.Image) else Image.open(frame))
        if images:
            out[normalize_direction(direction)] = images
    return {d: out[d] for d in sorted(out, key=_direction_sort_key)}


def content_box(image, threshold: int = ALPHA_THRESHOLD):
    """
    Bounding box of non-transparent pixels, or `None` when the frame is empty.

    The measurement backing the foot-line and mirror gates: it says where the
    drawing actually is inside its cell.
    """
    if image is None:
        return None
    alpha = image.convert("RGBA").getchannel("A").point(
        lambda value: 255 if value > threshold else 0
    )
    return alpha.getbbox()


def pack_sprite(
    grouped_frames: dict[str, list[Any]],
    *,
    cell_width: int = 64,
    cell_height: int = 64,
    scale_mode: str = "fit",
    return_intermediate: bool = False,
) -> dict[str, Any]:
    """
    Compose direction rows and frame columns into one RGBA atlas.

    Args:
        grouped_frames: `{direction: [PIL images in frame order]}`.
        cell_width / cell_height: Cell size in pixels; every cell is exactly this.
        scale_mode: `"fit"` scales each frame down to fit the cell preserving aspect
            (never upscales), `"center"` pastes at native size and crops overflow.
        return_intermediate: Also return the per-frame content boxes.

    Returns:
        `{"atlas": PIL.Image, "manifest": {...}}` plus `"intermediates"` when asked.
        The manifest carries the layout, per-frame cell coordinates and content
        boxes — the facts `metrics/` scores.

    Raises:
        ValueError: no frames, or a non-positive cell size.
    """
    from PIL import Image

    if cell_width <= 0 or cell_height <= 0:
        raise ValueError(f"cell size must be positive, got {cell_width}x{cell_height}")
    if not grouped_frames:
        raise ValueError("pack_sprite needs at least one direction with frames.")

    directions = sorted(grouped_frames, key=_direction_sort_key)
    columns = max(len(grouped_frames[d]) for d in directions)
    rows = len(directions)
    atlas = Image.new("RGBA", (cell_width * columns, cell_height * rows), (0, 0, 0, 0))

    frames: list[dict[str, Any]] = []
    for row, direction in enumerate(directions):
        for column, frame in enumerate(grouped_frames[direction]):
            rgba = frame.convert("RGBA")
            pasted, offset = _fit_into_cell(rgba, cell_width, cell_height, scale_mode)
            atlas.paste(pasted, (column * cell_width, row * cell_height))

            # Measure the **composited cell**, so the manifest describes what the
            # atlas actually holds — clipping included.
            box, pixels = measure_cell(pasted)
            if box is None:
                frames.append(_empty_frame(direction, column, row, cell_width,
                                           cell_height, offset))
                continue

            content_left, content_top, content_right, content_bottom = box
            frames.append({
                "direction": direction,
                "frame": column,
                "row": row,
                "column": column,
                "x": column * cell_width,
                "y": row * cell_height,
                "width": cell_width,
                "height": cell_height,
                "content_pixels": pixels,
                "content_left": content_left,
                "content_top": content_top,
                "content_width": content_right - content_left,
                "content_height": content_bottom - content_top,
                # Absolute bottom edge inside the cell: the ground line.
                "content_bottom": content_bottom,
                "paste_offset": list(offset),
            })

    manifest = {
        "schema_version": "gamefactory3a.sprite_manifest.v1",
        "cell_width": cell_width,
        "cell_height": cell_height,
        "columns": columns,
        "rows": rows,
        "directions": directions,
        "frames_per_direction": columns,
        "scale_mode": scale_mode,
        "layout": {
            "atlas_width": atlas.width,
            "atlas_height": atlas.height,
        },
        "frames": frames,
    }
    result: dict[str, Any] = {"atlas": atlas, "manifest": manifest}
    if return_intermediate:
        result["intermediates"] = {
            "directions": directions,
            "columns": columns,
            "rows": rows,
            "frames": frames,
        }
    return result


def _empty_frame(direction: str, column: int, row: int,
                 cell_width: int, cell_height: int,
                 offset: tuple[int, int]) -> dict[str, Any]:
    """Manifest row for a frame that contains no pixels above the alpha threshold."""
    return {
        "direction": direction,
        "frame": column,
        "row": row,
        "column": column,
        "x": column * cell_width,
        "y": row * cell_height,
        "width": cell_width,
        "height": cell_height,
        "content_pixels": 0,
        "content_left": 0,
        "content_top": 0,
        "content_width": 0,
        "content_height": 0,
        "content_bottom": 0,
        "paste_offset": list(offset),
    }


def _count_content(image) -> int:
    """Number of pixels above the alpha threshold."""
    import numpy as np

    alpha = np.asarray(image.convert("RGBA"))[:, :, 3]
    return int(np.count_nonzero(alpha > ALPHA_THRESHOLD))


def _fit_into_cell(image, cell_width: int, cell_height: int,
                   scale_mode: str) -> tuple[Any, tuple[int, int]]:
    """
    Place one frame into a transparent cell, returning the cell and paste offset.

    `fit` scales *down* only: upscaling pixel art would destroy the grid, so a
    frame smaller than the cell is centered at native size.
    """
    from PIL import Image

    cell = Image.new("RGBA", (cell_width, cell_height), (0, 0, 0, 0))
    frame = image
    if scale_mode == "fit" and (frame.width > cell_width or frame.height > cell_height):
        ratio = min(cell_width / frame.width, cell_height / frame.height)
        new_size = (max(int(frame.width * ratio), 1), max(int(frame.height * ratio), 1))
        frame = frame.resize(new_size, Image.NEAREST)
    offset = ((cell_width - frame.width) // 2, (cell_height - frame.height) // 2)
    # Clip the paste rectangle to the cell: PIL does not clip, so a negative
    # offset would silently drop the overflow and leave the cell's alpha untouched
    # where the frame fell outside — which is precisely what the edge gate needs
    # to see.
    cell.paste(frame, offset, frame)
    return cell, offset


def measure_cell(cell) -> tuple[tuple[int, int, int, int] | None, int]:
    """
    Content bounding box and pixel count of a **composited cell**.

    Measures the cell after pasting, not the source frame, so what is reported is
    what the atlas actually contains — including the effect of clipping when a
    frame does not fit. An earlier revision measured the source frame and
    translated the box by the (possibly negative) paste offset, which reported
    content at negative coordinates that no longer existed in the cell.

    Returns:
        `(box, pixels)` where box is `(left, top, right, bottom)` or `None` when
        the cell is empty.
    """
    import numpy as np

    alpha = np.asarray(cell.convert("RGBA"))[:, :, 3]
    mask = alpha > ALPHA_THRESHOLD
    pixels = int(np.count_nonzero(mask))
    if pixels == 0:
        return None, 0
    rows = np.any(mask, axis=1)
    columns = np.any(mask, axis=0)
    top, bottom = int(np.argmax(rows)), int(len(rows) - 1 - np.argmax(rows[::-1]))
    left, right = int(np.argmax(columns)), int(len(columns) - 1 - np.argmax(columns[::-1]))
    return (left, top, right + 1, bottom + 1), pixels


def mirror_partner(direction: str) -> str | None:
    """
    The direction `direction` must mirror, or `None` when it has no partner.

    Uses the shared `MIRROR_PAIRS` table so the packer, the scorer and any frame
    source all agree on which pairs are supposed to be reflections. Prefixes such
    as an animation name (`walk_left`) resolve on their suffix.
    """
    slug = normalize_direction(direction)
    for left, right in MIRROR_PAIRS:
        if slug == left or slug.endswith("_" + left):
            return slug[: -len(left)] + right
        if slug == right or slug.endswith("_" + right):
            return slug[: -len(right)] + left
    return None


__all__ = [
    "ALPHA_THRESHOLD",
    "DIRECTION_ALIASES",
    "EIGHT_WAY",
    "MIRROR_PAIRS",
    "content_box",
    "discover_frames",
    "frames_from_images",
    "measure_cell",
    "mirror_partner",
    "normalize_direction",
    "pack_sprite",
]
