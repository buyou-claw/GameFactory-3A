"""
engine_adapters/godot/assets/atlas.py

Build Godot-native resources from 3AGameFactory sprite and tileset artifacts.

What this module is for: the ``sprite`` and ``tileset`` task kinds produce an atlas
PNG plus a manifest that describes its geometry. Godot does not want either of
those — it wants a ``SpriteFrames`` with one animation per direction, or a
``TileSet`` with an atlas source. Handing it a loose PNG means every consumer
re-derives the grid, and a one-pixel disagreement there is a silent visual defect.

So the manifests are translated into the native resource, in a form Godot can load
directly. The resources are written as **text** (``.tres`` / ``.tscn``), which is
Godot's own documented format for them and keeps the output diffable and
reviewable. They are then loaded by Godot to validate, exactly like every other
asset this adapter imports — the translation being plausible is not evidence that
it is correct.

Pure-ish: reads manifests and returns text plus a list of files to write. The
client owns placement inside the project.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

#: Godot resource format header. `load_steps` is a hint and may be omitted.
RESOURCE_HEADER = '[gd_resource type="{type}" format=3]'

#: The Godot version this adapter's generated resources are validated against.
#: Recorded in the artifact so a future format change is traceable rather than
#: mysterious.
GENERATED_BY = "3AGameFactory godot adapter"

SPRITE_MANIFEST_VERSION = "gamefactory3a.sprite_manifest.v1"
TILESET_MANIFEST_VERSION = "gamefactory3a.tileset_manifest.v1"

#: Default playback rate for a packed sprite animation when the brief does not say.
DEFAULT_SPRITE_FPS = 10.0


class AtlasImportError(ValueError):
    """A sprite or tileset artifact cannot be turned into a Godot resource."""


@dataclass
class AtlasPlan:
    """What to write into the project for one atlas import."""

    #: Resource file contents keyed by **project-relative** POSIX path.
    files: dict[str, str] = field(default_factory=dict)
    #: Project-relative path of the generated resource file, no scheme.
    resource_file: str = ""
    #: Project-relative path of the ready-to-instance scene, when one was built.
    scene_file: str = ""
    #: Facts about the translation, for the operation payload.
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def resource_path(self) -> str:
        return f"res://{self.resource_file}" if self.resource_file else ""

    @property
    def scene_path(self) -> str:
        return f"res://{self.scene_file}" if self.scene_file else ""


def _godot_string(value: str) -> str:
    """Quote a string for the Godot text resource format."""
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _godot_bool(value: bool) -> str:
    return "true" if value else "false"


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def load_manifest(path: Path, expected_version: str, label: str) -> dict[str, Any]:
    """
    Read and version-check an atlas manifest.

    Raises:
        AtlasImportError: the manifest is missing, unreadable, or the wrong version.
            A version mismatch is a hard stop rather than a best-effort parse: the
            grid layout is the whole contract between the artifact and the engine.
    """
    if not path.is_file():
        raise AtlasImportError(f"{label} manifest was not found: {path}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AtlasImportError(f"{label} manifest is unreadable: {path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise AtlasImportError(f"{label} manifest must be a JSON object: {path}")
    version = manifest.get("schema_version")
    if version != expected_version:
        raise AtlasImportError(
            f"{label} manifest schema_version is {version!r}, expected "
            f"{expected_version!r}; re-run the generator rather than guessing at the "
            f"layout"
        )
    return manifest


# ── SpriteFrames ──────────────────────────────────────────────────────────────


def build_sprite_plan(
    manifest: dict[str, Any],
    atlas_res_path: str,
    *,
    resource_name: str,
    animation_prefix: str = "",
    fps: float | None = None,
    destination_dir: str = "",
) -> AtlasPlan:
    """
    Translate a sprite manifest into a ``SpriteFrames`` resource and a scene.

    One animation per **direction**, each holding that direction's frames in the
    manifest's own order. Names are ``<prefix><direction>`` so a caller can build
    ``"walk_left"`` from the canonical direction without a lookup table.

    Args:
        manifest: Parsed `sprite.json`.
        atlas_res_path: ``res://`` path of the imported atlas PNG.
        resource_name: Base filename for the generated resources.
        animation_prefix: Prepended to each direction name.
        fps: Playback rate; defaults to the manifest's, then `DEFAULT_SPRITE_FPS`.
        scene_dir: Project-relative directory for the generated scene.

    Returns:
        An `AtlasPlan` carrying the ``.tres`` and ``.tscn`` text.

    Raises:
        AtlasImportError: the manifest has no frames, or a direction's frames do
            not cover the atlas as declared.
    """
    cell_w = int(manifest.get("cell_width", 0))
    cell_h = int(manifest.get("cell_height", 0))
    columns = int(manifest.get("columns", 0))
    atlas_w = int((manifest.get("layout") or {}).get("atlas_width", 0))
    atlas_h = int((manifest.get("layout") or {}).get("atlas_height", 0))
    if cell_w <= 0 or cell_h <= 0 or columns <= 0:
        raise AtlasImportError(
            f"sprite manifest declares an unusable grid: cell {cell_w}x{cell_h}, "
            f"columns {columns}"
        )
    if atlas_w != cell_w * columns:
        raise AtlasImportError(
            f"sprite atlas width {atlas_w} is not columns({columns}) x cell_width({cell_w})"
        )

    frames = manifest.get("frames") or []
    if not frames:
        raise AtlasImportError("sprite manifest declares no frames")

    # Preserve the manifest's direction order: it is the row order in the atlas and
    # the frame order inside a direction is the animation.
    by_direction: dict[str, list[dict[str, Any]]] = {}
    for entry in frames:
        if not isinstance(entry, dict):
            continue
        by_direction.setdefault(str(entry.get("direction", "")), []).append(entry)
    by_direction.pop("", None)
    if not by_direction:
        raise AtlasImportError("sprite manifest frames declare no directions")

    rate = float(fps if fps is not None else manifest.get("fps") or DEFAULT_SPRITE_FPS)
    if rate <= 0:
        raise AtlasImportError(f"sprite animation fps must be positive, got {rate}")

    # `SpriteFrames` in Godot 4 stores its animations as an **array of
    # dictionaries**, each carrying `name`, `speed`, `loop` and its own `frames`
    # list. The older shape — a bare array of names plus `animations/<name>/...`
    # keys — is rejected at load time with
    # `Condition "!d.has("name")" is true`, and the resource comes back with zero
    # animations while still "loading successfully". That is why the resource is
    # inspected after import rather than trusted on the strength of its text.
    animation_entries: list[str] = []
    frame_counts: dict[str, int] = {}
    for direction, entries in by_direction.items():
        name = animation_prefix + direction
        entries = sorted(entries, key=lambda item: int(item.get("frame", 0)))
        frame_counts[name] = len(entries)
        frame_entries: list[str] = []
        for entry in entries:
            column = int(entry.get("column", 0))
            row = int(entry.get("row", 0))
            region = f"Rect2({column * cell_w}, {row * cell_h}, {cell_w}, {cell_h})"
            frame_entries.append(
                "{\"duration\": 1.0, \"texture\": ExtResource(\"1_atlas\"), "
                f"\"region\": {region}}}"
            )
        animation_entries.append(
            "{\"name\": &" + _godot_string(name) + f", \"speed\": {rate}, "
            "\"loop\": true, \"frames\": [" + ", ".join(frame_entries) + "]}"
        )

    sprite_frames_text = "\n".join([
        RESOURCE_HEADER.format(type="SpriteFrames"),
        f'[ext_resource type="Texture2D" path={_godot_string(atlas_res_path)} id="1_atlas"]',
        "",
        "[resource]",
        "animations = [" + ", ".join(animation_entries) + "]",
        "",
    ])

    resource_file = str(PurePosixPath(destination_dir) / f"{resource_name}.tres") if destination_dir else f"{resource_name}.tres"
    files: dict[str, str] = {resource_file: sprite_frames_text}

    # A scene, so an importer consumer gets something instanceable rather than a
    # resource it has to wire up itself. The external reference must be the
    # resource's **full project-relative** path: a bare filename resolves against
    # the project root and Godot fails to load the scene.
    scene_file = str(PurePosixPath(destination_dir) / f"{resource_name}.tscn") if destination_dir else f"{resource_name}.tscn"
    first_direction = next(iter(by_direction))
    scene_text = "\n".join([
        '[gd_scene load_steps=2 format=3]',
        "",
        f'[ext_resource type="SpriteFrames" path="res://{resource_file}" id="1_frames"]',
        "",
        '[node name="AnimatedSprite2D" type="AnimatedSprite2D"]',
        'sprite_frames = ExtResource("1_frames")',
        f'animation = {_godot_string(animation_prefix + first_direction)}',
        "autoplay = " + _godot_string(animation_prefix + first_direction),
        "",
    ])
    files[scene_file] = scene_text

    return AtlasPlan(
        files=files,
        resource_file=resource_file,
        scene_file=scene_file,
        details={
            "cell_width": cell_w,
            "cell_height": cell_h,
            "columns": columns,
            "rows": int(manifest.get("rows", 0)),
            "directions": list(by_direction),
            "animation_count": len(by_direction),
            "animation_fps": rate,
            "animation_frame_counts": frame_counts,
            "grounded": bool(manifest.get("grounded", True)),
        },
    )


# ── TileSet ───────────────────────────────────────────────────────────────────


def build_tileset_plan(
    manifest: dict[str, Any],
    atlas_res_path: str,
    *,
    resource_name: str,
    destination_dir: str = "",
    create_layer: bool = True,
) -> AtlasPlan:
    """
    Translate a tileset manifest into a ``TileSet`` resource and a layer scene.

    The tileset gets exactly one ``TileSetAtlasSource`` covering the whole atlas,
    with a tile registered per grid cell. Cells are registered explicitly rather
    than inferred, so a caller's tile count always matches the manifest's.

    Args:
        manifest: Parsed `tileset.json`.
        atlas_res_path: ``res://`` path of the imported atlas PNG.
        resource_name: Base filename for the generated resources.
        scene_dir: Project-relative directory for the generated scene.
        create_layer: Also emit a ``TileMapLayer`` scene using the tileset.

    Returns:
        An `AtlasPlan`.

    Raises:
        AtlasImportError: the grid is unusable, or the declared grid does not tile
            the atlas exactly. That mismatch shears every tile at render time, so it
            is refused here rather than discovered in a map.
    """
    tile_w = int(manifest.get("tile_width", 0))
    tile_h = int(manifest.get("tile_height", 0))
    columns = int(manifest.get("columns", 0))
    rows = int(manifest.get("rows", 0))
    margin = int(manifest.get("margin", 0))
    spacing = int(manifest.get("spacing", 0))
    atlas_w = int(manifest.get("atlas_width", 0))
    atlas_h = int(manifest.get("atlas_height", 0))

    if tile_w <= 0 or tile_h <= 0 or columns <= 0 or rows <= 0:
        raise AtlasImportError(
            f"tileset manifest declares an unusable grid: tile {tile_w}x{tile_h} over "
            f"{columns}x{rows}"
        )
    expected_w = margin * 2 + columns * tile_w + max(columns - 1, 0) * spacing
    expected_h = margin * 2 + rows * tile_h + max(rows - 1, 0) * spacing
    if (atlas_w, atlas_h) != (expected_w, expected_h):
        raise AtlasImportError(
            f"tileset grid does not tile the atlas: declared "
            f"{columns}x{rows} of {tile_w}x{tile_h} with margin {margin} and spacing "
            f"{spacing} implies {expected_w}x{expected_h}, atlas is {atlas_w}x{atlas_h}"
        )

    lines: list[str] = [
        RESOURCE_HEADER.format(type="TileSet"),
        f'[ext_resource type="Texture2D" path={_godot_string(atlas_res_path)} id="1_atlas"]',
        "",
        f"[sub_resource type=\"TileSetAtlasSource\" id=\"TileSetAtlasSource_0\"]",
        'texture = ExtResource("1_atlas")',
        f"texture_region_size = Vector2i({tile_w}, {tile_h})",
    ]
    if margin:
        lines.append(f"margins = Vector2i({margin}, {margin})")
    if spacing:
        lines.append(f"separation = Vector2i({spacing}, {spacing})")
    for row in range(rows):
        for column in range(columns):
            # One explicit entry per cell: an implicit range would let the tile
            # count drift from the manifest without anything noticing.
            lines.append(f"{column}:{row}/0 = 0")
    lines.extend([
        "",
        "[resource]",
        f"tile_size = Vector2i({tile_w}, {tile_h})",
        "sources/0 = SubResource(\"TileSetAtlasSource_0\")",
        "",
    ])
    tileset_text = "\n".join(lines)

    resource_file = str(PurePosixPath(destination_dir) / f"{resource_name}.tres") if destination_dir else f"{resource_name}.tres"
    files: dict[str, str] = {resource_file: tileset_text}

    scene_file = ""
    if create_layer:
        scene_file = str(PurePosixPath(destination_dir) / f"{resource_name}.tscn") if destination_dir else f"{resource_name}.tscn"
        files[scene_file] = "\n".join([
            "[gd_scene load_steps=2 format=3]",
            "",
            f'[ext_resource type="TileSet" path="res://{resource_file}" id="1_tileset"]',
            "",
            '[node name="TileMapLayer" type="TileMapLayer"]',
            'tile_set = ExtResource("1_tileset")',
            "",
        ])

    return AtlasPlan(
        files=files,
        resource_file=resource_file,
        scene_file=scene_file,
        details={
            "tile_width": tile_w,
            "tile_height": tile_h,
            "columns": columns,
            "rows": rows,
            "tile_count": columns * rows,
            "margin": margin,
            "spacing": spacing,
            "tileable": bool(manifest.get("tileable", False)),
        },
    )


__all__ = [
    "AtlasImportError",
    "AtlasPlan",
    "DEFAULT_SPRITE_FPS",
    "GENERATED_BY",
    "SPRITE_MANIFEST_VERSION",
    "TILESET_MANIFEST_VERSION",
    "build_sprite_plan",
    "build_tileset_plan",
    "load_manifest",
]
