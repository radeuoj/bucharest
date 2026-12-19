"""Building styles, palette, reference overrides and the procedural atlas.

The atlas is deliberately small (512 x 512, 4 x 4 cells) and generated from
code: no photographs or external textures are embedded in the model.  Cell
patterns are near-white so they can be multiplied by per-vertex colours.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from dataclasses import asdict, dataclass, fields
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from config import ROOT, Config

# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------

VILLA_WALLS = (
    "#eadcc0",
    "#e2ca98",
    "#deb676",
    "#e8c5a1",
    "#dab3a4",
    "#cbd2b5",
    "#ead9aa",
    "#d5c4af",
    "#e6d2c4",
    "#b9c4c6",
)
VILLA_ROOFS = ("#a24e37", "#904634", "#7c4433", "#b15b3d", "#6e4135", "#954e3b")
PANEL_WALLS = (
    "#d0cabc",
    "#c5c0b3",
    "#d8cebc",
    "#cac4b6",
    "#dad3c1",
    "#c3c6b9",
    "#d3c5b1",
    "#bfc6c8",
)
PANEL_ROOFS = ("#5b5f63", "#66696c", "#55595d", "#706f6a")
HISTORIC_WALLS = (
    "#d9cfbb",
    "#cfc1a7",
    "#d8c7a4",
    "#c7b9a3",
    "#e0d4bc",
    "#b9b0a0",
)
SCHOOL_WALLS = ("#e3d5ae", "#d9c89c", "#dfcfa5", "#e7dcc0", "#d5c091")
SCHOOL_TRIMS = ("#6f7d63", "#77836d", "#8a8f7a", "#f0e8d8")
TRIM_WARMS = ("#f0e7d5", "#e7dfce", "#6e4d37", "#7b5a41", "#5f6b56")
TRIM_LIGHTS = ("#e9e4d8", "#dcd8cd", "#f0ece2", "#8a7a68")
SHUTTER_COLOURS = ("#4f6b58", "#5b715e", "#6b4f3a", "#3f5b63", "#7a6a4f", "#8a5a4a")
AWNING_COLOURS = ("#7f3f35", "#496a5a", "#5b617a", "#8a6a3f", "#6b4b56")
TREE_PALETTE = ("#4f7a3d", "#5c8a45", "#3f6b35", "#6b984b", "#7f8f45", "#4a6f3e")

NAMED_COLOURS = {
    "white": "#e9e5db",
    "grey": "#9b9d9d",
    "gray": "#9b9d9d",
    "lightgrey": "#c9c9c4",
    "lightgray": "#c9c9c4",
    "darkgrey": "#66686a",
    "darkgray": "#66686a",
    "black": "#3a3a3c",
    "beige": "#d8c7a4",
    "cream": "#eee4cf",
    "yellow": "#e3c46e",
    "orange": "#d47a3e",
    "red": "#a94e3b",
    "brown": "#7a5138",
    "green": "#7f9070",
    "blue": "#7e97aa",
    "terracotta": "#a8593f",
    "plaster": "#e6dcc6",
    "concrete": "#c3beb2",
    "brick": "#b26a55",
}


# ---------------------------------------------------------------------------
# Atlas layout and colour helpers
# ---------------------------------------------------------------------------

ATLAS_SIZE = 512
ATLAS_COLS = 4
ATLAS_ROWS = 4
CELL_PX = ATLAS_SIZE // ATLAS_COLS
TILE_NAMES = (
    "plain",
    "plaster",
    "brick",
    "stone",
    "panel",
    "wood",
    "glass",
    "roof_tile",
    "roof_shingle",
    "roof_flat",
    "asphalt",
    "paving",
    "grass",
    "ground",
    "gravel",
    "water",
)
TILES = {name: index for index, name in enumerate(TILE_NAMES)}
TILE_PAD_PX = 1.5


def hex_to_rgb(colour: str) -> tuple[int, int, int]:
    text = colour.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", text):
        raise ValueError(f"Not a hex colour: {colour!r}")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def _srgb_to_linear(value: float) -> float:
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def linear_rgba(colour: str | tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Return linear RGBA bytes suitable for glTF COLOR_0."""
    if isinstance(colour, str):
        r, g, b = hex_to_rgb(colour)
        return (
            round(_srgb_to_linear(r / 255.0) * 255),
            round(_srgb_to_linear(g / 255.0) * 255),
            round(_srgb_to_linear(b / 255.0) * 255),
            255,
        )
    if len(colour) == 3:
        return colour[0], colour[1], colour[2], 255
    return colour


def scale_linear(
    colour: tuple[int, int, int, int], factor: float
) -> tuple[int, int, int, int]:
    return (
        min(255, max(0, round(colour[0] * factor))),
        min(255, max(0, round(colour[1] * factor))),
        min(255, max(0, round(colour[2] * factor))),
        colour[3] if len(colour) > 3 else 255,
    )


def mix_linear(
    a: tuple[int, int, int, int],
    b: tuple[int, int, int, int],
    t: float,
) -> tuple[int, int, int, int]:
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
        255,
    )


def _cell_rect(tile: str) -> tuple[float, float, float, float]:
    index = TILES[tile]
    col = index % ATLAS_COLS
    row = index // ATLAS_COLS
    pad = TILE_PAD_PX / ATLAS_SIZE
    u0 = col / ATLAS_COLS + pad
    u1 = (col + 1) / ATLAS_COLS - pad
    # Trimesh UVs use a bottom-left origin; atlas rows are counted from top.
    v0 = 1.0 - (row + 1) / ATLAS_ROWS + pad
    v1 = 1.0 - row / ATLAS_ROWS - pad
    return u0, v0, u1, v1


def tile_rect(tile: str) -> tuple[float, float, float, float]:
    """Public alias for the UV rectangle of one atlas cell."""
    return _cell_rect(tile)


def shade(colour: str, factor: float) -> tuple[int, int, int, int]:
    """Scale a hex sRGB colour in linear space, returning linear RGBA bytes."""
    return scale_linear(linear_rgba(colour), factor)


def tile_uv(tile: str, u: float = 0.5, v: float = 0.5) -> tuple[float, float]:
    u0, v0, u1, v1 = _cell_rect(tile)
    return u0 + (u1 - u0) * u, v0 + (v1 - v0) * v


def _tile_pattern(name: str, rng: np.random.Generator) -> np.ndarray:
    n = CELL_PX
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)

    def fine(sigma: float = 0.0) -> np.ndarray:
        arr = rng.normal(0.0, 1.0, (n, n))
        if sigma > 0:
            arr = _blur(arr, sigma)
            std = arr.std() or 1.0
            arr = (arr - arr.mean()) / std
        return arr

    def smooth(cells: int) -> np.ndarray:
        small = rng.normal(0.0, 1.0, (cells, cells)).astype(np.float32)
        small -= small.mean()
        std = small.std() or 1.0
        small /= std
        img = Image.fromarray(small, mode="F").resize((n, n), Image.Resampling.BICUBIC)
        arr = np.asarray(img, dtype=np.float32)
        return (arr - arr.mean()) / (arr.std() or 1.0)

    arr = np.full((n, n), 240.0, dtype=np.float32)

    if name == "plain":
        arr += fine(0.6) * 2.2 + smooth(18) * 1.2
    elif name == "plaster":
        arr = 242.0 + smooth(6) * 4.2 + smooth(22) * 1.8 + fine(0.5) * 1.5
        # Faint vertical rain streaks, stronger near the top edge.
        columns = rng.normal(0.0, 1.0, (1, n))
        fade = np.linspace(1.0, 0.15, n, dtype=np.float32)[:, None]
        streaks = np.clip(columns, 0.0, 2.2) * 3.2 * fade
        arr -= streaks
    elif name == "brick":
        row_h = 16
        brick_w = 36
        arr[:] = 218.0
        for row, y0 in enumerate(range(0, n, row_h)):
            offset = (row % 2) * (brick_w // 2)
            for x in range(-brick_w, n + brick_w, brick_w):
                x0 = max(0, x + offset + 1)
                x1 = min(n, x + offset + brick_w - 1)
                y1 = min(n, y0 + row_h - 1)
                if x1 > x0 and y1 > y0 + 1:
                    arr[y0 + 1 : y1, x0:x1] = 242.0 + rng.normal(0.0, 4.2)
        arr += fine(0.0) * 1.8 + smooth(10) * 1.5
    elif name == "stone":
        row_h = 28
        arr[:] = 212.0
        for y0 in range(0, n, row_h):
            x = -int(rng.integers(0, 20))
            while x < n:
                width = int(rng.integers(38, 64))
                x0 = max(0, x + 1)
                x1 = min(n, x + width - 1)
                y1 = min(n, y0 + row_h - 1)
                if x1 > x0 and y1 > y0 + 1:
                    arr[y0 + 1 : y1, x0:x1] = 241.0 + rng.normal(0.0, 4.0)
                x += width
        arr += fine(0.0) * 2.0 + smooth(8) * 2.4
    elif name == "panel":
        arr = 239.0 + fine(0.0) * 2.0 + smooth(8) * 2.2
        for py in range(0, n, n // 2):
            for px in range(0, n, n // 2):
                arr[py + 2 : py + n // 2, px + 2 : px + n // 2] += rng.normal(0.0, 3.8)
        for y in (0, n // 2):
            arr[y : y + 2, :] = 197.0
        for x in (0, n // 2):
            arr[:, x : x + 2] = 197.0
        columns = rng.random((1, n)) < 0.10
        fade = np.linspace(1.0, 0.0, n, dtype=np.float32)[:, None] ** 1.4
        arr -= columns * fade * 12.0
    elif name == "wood":
        arr[:] = 236.0
        row_h = 16
        for y0 in range(0, n, row_h):
            arr[y0 : y0 + 2, :] = 170.0
            arr[y0 + 2 : y0 + 4, :] = 248.0
            arr[y0 + 4 : y0 + row_h, :] = 235.0 + rng.normal(0.0, 3.5)
        grain = np.asarray(
            Image.fromarray(rng.normal(0.0, 1.0, (n, 12)).astype(np.float32), mode="F").resize(
                (n, n), Image.Resampling.BICUBIC
            ),
            dtype=np.float32,
        )
        arr += grain * 4.0 + fine(0.0) * 1.5
    elif name == "glass":
        arr = 228.0 + smooth(7) * 5.0 + np.sin((xx + yy * 0.6) / 11.0) * 7.0
        for y in range(0, n, 32):
            arr[y : y + 3, :] = 158.0
        for x in range(0, n, 32):
            arr[:, x : x + 3] = 158.0
        arr += fine(0.0) * 1.4
    elif name == "roof_tile":
        arr = 236.0 + fine(0.0) * 2.0
        row_h = 16
        tile_w = 16
        for row, y0 in enumerate(range(0, n, row_h)):
            arr[y0 : y0 + 2, :] = 165.0
            arr[y0 + 2 : y0 + 4, :] = 247.0
            offset = (row % 2) * (tile_w // 2)
            for x in range(-tile_w, n + tile_w, tile_w):
                x0 = max(0, x + offset + 2)
                x1 = min(n, x + offset + tile_w)
                if x1 > x0:
                    arr[y0 + 4 : y0 + row_h, x0:x1] += rng.normal(0.0, 4.0)
                joint = x + offset
                if 0 <= joint < n:
                    arr[y0 + 4 : y0 + row_h, joint : min(n, joint + 2)] = 184.0
        arr += np.cos((xx % tile_w) / tile_w * 2.0 * math.pi) * 4.0
    elif name == "roof_shingle":
        arr = 226.0 + smooth(10) * 3.5 + fine(0.0) * 2.0
        row_h = 14
        width = 16
        for row, y0 in enumerate(range(0, n, row_h)):
            arr[y0 : y0 + 2, :] = 160.0
            offset = (row % 2) * (width // 2)
            for x in range(-width, n + width, width):
                x0 = max(0, x + offset + 1)
                x1 = min(n, x + offset + width)
                if x1 > x0:
                    arr[y0 + 2 : min(n, y0 + row_h), x0:x1] += rng.normal(0.0, 5.5)
                joint = x + offset
                if 0 <= joint < n:
                    arr[y0 + 2 : min(n, y0 + row_h), joint : min(n, joint + 1)] = 174.0
    elif name == "roof_flat":
        arr = 229.0 + smooth(10) * 5.0 + smooth(30) * 3.0 + fine(0.0) * 3.0
        specks = rng.random((n, n))
        arr[specks < 0.045] -= 24.0
        arr[specks > 0.965] += 10.0
    elif name == "asphalt":
        arr = 232.0 + smooth(12) * 3.0 + fine(0.0) * 5.0
        specks = rng.random((n, n))
        arr[specks < 0.055] += 12.0
        arr[specks < 0.015] -= 22.0
    elif name == "paving":
        arr[:] = 224.0
        row_h = 16
        paver_w = 24
        for row, y0 in enumerate(range(0, n, row_h)):
            offset = (row % 2) * (paver_w // 2)
            for x in range(-paver_w, n + paver_w, paver_w):
                x0 = max(0, x + offset + 1)
                x1 = min(n, x + offset + paver_w - 1)
                y1 = min(n, y0 + row_h - 1)
                if x1 > x0 and y1 > y0 + 1:
                    arr[y0 + 1 : y1, x0:x1] = 240.0 + rng.normal(0.0, 4.5)
        arr += fine(0.0) * 2.0 + smooth(8) * 2.0
    elif name == "grass":
        arr = 230.0 + smooth(10) * 7.0 + smooth(32) * 4.0 + fine(0.0) * 4.0
        blades = rng.random((n, n))
        arr[blades < 0.08] -= 14.0
        arr[blades > 0.93] += 8.0
    elif name == "ground":
        arr = 230.0 + smooth(6) * 6.0 + smooth(28) * 5.0 + fine(0.0) * 2.5
        specks = rng.random((n, n))
        arr[specks < 0.04] -= 12.0
    elif name == "gravel":
        arr = 231.0 + smooth(8) * 4.0 + fine(0.0) * 5.0
        specks = rng.random((n, n))
        arr[specks < 0.09] -= 18.0
        arr[specks > 0.93] += 9.0
    elif name == "water":
        arr = (
            232.0
            + np.sin((xx * 0.7 + yy * 0.35) / 5.0) * 7.0
            + smooth(8) * 4.0
            + fine(0.0) * 1.5
        )
    else:
        raise KeyError(f"Unknown atlas tile: {name}")

    return np.clip(arr, 150.0, 253.0).astype(np.uint8)


def _blur(arr: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return arr
    radius = max(1, int(math.ceil(sigma * 2.0)))
    offsets = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-(offsets**2) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()
    padded = np.pad(arr, radius, mode="reflect")
    temp = np.apply_along_axis(
        lambda row: np.convolve(row, kernel, mode="valid"), 1, padded
    )
    result = np.apply_along_axis(
        lambda col: np.convolve(col, kernel, mode="valid"), 0, temp
    )
    return result


@lru_cache(maxsize=1)
def make_atlas_image() -> Image.Image:
    """Build the deterministic 512 x 512 procedural atlas."""
    atlas = np.zeros((ATLAS_SIZE, ATLAS_SIZE, 3), dtype=np.uint8)
    for name, index in TILES.items():
        rng = np.random.default_rng(20261219 + index * 97)
        pattern = _tile_pattern(name, rng)
        row, col = divmod(index, ATLAS_COLS)
        cell = pattern[:, :, None]
        atlas[
            row * CELL_PX : (row + 1) * CELL_PX,
            col * CELL_PX : (col + 1) * CELL_PX,
            :,
        ] = cell
    return Image.fromarray(atlas, mode="RGB")


def atlas_array() -> np.ndarray:
    return np.asarray(make_atlas_image(), dtype=np.uint8)


# ---------------------------------------------------------------------------
# Building styles and reference overrides
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BuildingStyle:
    style: str
    wall: str
    trim: str
    roof: str
    window: str
    material: str = "plaster"
    roof_shape: str = "hipped"  # desired: flat, gabled or hipped
    roof_material: str = "roof_tile"
    balcony: bool = False
    door: str = "#5a3f2e"
    roof_height_m: float | None = None
    # Facade grammar: these fields make buildings of the same family read as
    # different houses/blocks rather than repeated copies.
    window_style: str = "casement"  # casement, tall, paired, wide, panel, curtain, shop, arched
    shutters: bool = False
    shutter_colour: str = "#4f6b58"
    balcony_style: str = "none"  # none, iron, panel, glass, stone
    ground_floor: str = "plain"  # plain, entrance, rusticated, shopfront
    string_courses: bool = True
    quoins: bool = False
    awning: bool = False
    awning_colour: str = "#7f3f35"
    dormers: bool = False
    source: str = "inferred"
    confidence: str = "inferred"


_OVERRIDE_FIELDS = {field.name for field in fields(BuildingStyle)}


def _clean_colour(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace(" ", "").replace("_", "")
    if re.fullmatch(r"#[0-9a-f]{6}", text):
        return text
    if re.fullmatch(r"#[0-9a-f]{3}", text):
        return "#" + "".join(ch * 2 for ch in text[1:])
    return NAMED_COLOURS.get(text)


def _tag_colour(tags: dict[str, str], key: str) -> str | None:
    value = tags.get(key)
    if not value:
        return None
    return _clean_colour(value.strip().split(";")[0])


@lru_cache(maxsize=4)
def _load_overrides_cached(path_text: str) -> dict[str, dict[str, Any]]:
    path = Path(path_text)
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    raw = data.get("buildings", data) if isinstance(data, dict) else {}
    overrides: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        if not isinstance(value, dict):
            continue
        cleaned = {
            field: field_value
            for field, field_value in value.items()
            if field in _OVERRIDE_FIELDS and field_value is not None
        }
        if cleaned:
            overrides[key] = cleaned
    return overrides


def load_overrides(cfg: Config) -> dict[str, dict[str, Any]]:
    return _load_overrides_cached(str(cfg.style_overrides_path))


def _rng_for(key: str) -> random.Random:
    digest = hashlib.md5(key.encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _roof_from_tags(tags: dict[str, str], default: str) -> str:
    shape = tags.get("roof:shape", "").strip().lower()
    if shape in {"gabled", "gable", "hipped", "flat"}:
        return "gabled" if shape == "gable" else shape
    if shape in {
        "skillion",
        "pyramidal",
        "dome",
        "round",
        "conical",
        "onion",
        "sawtooth",
        "side_hipped",
        "half-hipped",
    }:
        return "flat"
    return default


def _villa_roof_shape(tags: dict[str, str], rng: random.Random, default: str = "hipped") -> str:
    if tags.get("roof:shape"):
        return _roof_from_tags(tags, default)
    return rng.choices(("hipped", "gabled"), weights=(0.74, 0.26))[0]


def _infer_style(
    key: str,
    tags: dict[str, str],
    area_m2: float,
    levels: float,
    cfg: Config,
) -> BuildingStyle:
    rng = _rng_for(key)
    building_type = tags.get("building", "yes").strip().lower()
    name = tags.get("name", "").casefold()
    amenity = tags.get("amenity", "").strip().lower()
    named_block = name.startswith("bl.") or name.startswith("bloc") or name.startswith("bl ")
    is_embassy = any(word in name for word in ("ambasada", "consulat", "palat", "vila", "villa"))

    window = "#3d505d"
    door = "#5a3d2c"

    if (
        building_type in {"school", "college", "university", "faculty"}
        or amenity == "school"
    ):
        style = BuildingStyle(
            style="school",
            wall=rng.choice(SCHOOL_WALLS),
            trim=rng.choice(SCHOOL_TRIMS),
            roof=rng.choice(("#8d4c37", "#834536", "#96523b", "#7a4234")),
            window=window,
            material="plaster",
            roof_shape=_roof_from_tags(tags, "hipped"),
            roof_material="roof_tile",
            roof_height_m=3.2,
            door="#56654f",
            window_style="tall",
            balcony_style="none",
            ground_floor="entrance",
            string_courses=True,
            quoins=False,
        )
    elif building_type == "hospital":
        style = BuildingStyle(
            style="hospital",
            wall=rng.choice(("#bdb19c", "#c7bca7", "#b4a792")),
            trim=rng.choice(("#e3dac8", "#d8cfbc")),
            roof=rng.choice(("#7f4337", "#744035", "#8b4a38")),
            window=window,
            material="stone",
            roof_shape=_roof_from_tags(tags, "hipped"),
            roof_material="roof_tile",
            roof_height_m=3.4,
            door="#594235",
            window_style="tall",
            balcony_style="none",
            ground_floor="entrance",
            string_courses=True,
            quoins=True,
        )
    elif "biseric" in name or "church" in name:
        style = BuildingStyle(
            style="church",
            wall="#523b2d",
            trim="#2f2621",
            roof="#40372f",
            window="#b59a63",
            material="wood",
            roof_shape=_roof_from_tags(tags, "gabled"),
            roof_material="roof_shingle",
            roof_height_m=4.2,
            door="#33261f",
            window_style="arched",
            balcony_style="none",
            ground_floor="entrance",
            string_courses=False,
            quoins=False,
        )
    elif building_type == "apartments":
        if named_block or levels >= 5 or area_m2 >= 700:
            wall = rng.choice(PANEL_WALLS)
            roof = rng.choice(PANEL_ROOFS)
            style = BuildingStyle(
                style="panel_block",
                wall=wall,
                trim=rng.choice(TRIM_LIGHTS),
                roof=roof,
                window=window,
                material="panel",
                roof_shape=_roof_from_tags(tags, "flat"),
                roof_material="roof_flat",
                balcony=True,
                door="#4d5155",
                window_style="panel",
                balcony_style="panel",
                ground_floor="entrance",
                string_courses=False,
                quoins=False,
            )
        else:
            material = "brick" if rng.random() < 0.18 else "plaster"
            wall = (
                rng.choice(("#b26a55", "#c18168", "#b9775e"))
                if material == "brick"
                else rng.choice(VILLA_WALLS)
            )
            roof = rng.choice(VILLA_ROOFS)
            walkup = levels >= 3 or area_m2 >= 420
            modern = (not walkup) and rng.random() < 0.16
            neo = (not walkup) and (not modern) and rng.random() < 0.34
            balcony = (levels >= 2 and rng.random() < (0.55 if walkup else 0.35))
            style = BuildingStyle(
                style=(
                    "walkup"
                    if walkup
                    else "villa_modern"
                    if modern
                    else "villa_neo_romanian"
                    if neo
                    else "villa_interwar"
                ),
                wall=wall,
                trim=rng.choice(TRIM_WARMS),
                roof=roof,
                window=window,
                material=material,
                roof_shape=(
                    "flat"
                    if modern
                    else _villa_roof_shape(tags, rng)
                ),
                roof_material="roof_flat" if modern else "roof_tile",
                roof_height_m=2.8,
                balcony=balcony,
                door=door,
                window_style=(
                    "wide"
                    if modern
                    else rng.choice(("paired", "paired", "casement", "arched"))
                    if neo
                    else rng.choice(("paired", "paired", "casement"))
                    if walkup
                    else rng.choice(("tall", "tall", "casement", "paired"))
                ),
                shutters=(not modern) and rng.random() < (0.25 if walkup else 0.52),
                shutter_colour=rng.choice(SHUTTER_COLOURS),
                balcony_style=(
                    "glass"
                    if modern and balcony
                    else rng.choice(("iron", "iron", "stone"))
                    if balcony and (neo or walkup)
                    else "iron"
                    if balcony
                    else "none"
                ),
                ground_floor=(
                    "plain"
                    if modern
                    else "rusticated"
                    if rng.random() < (0.34 if walkup or neo else 0.14)
                    else "entrance"
                ),
                string_courses=not modern,
                quoins=neo or (not modern and not walkup and rng.random() < 0.22),
            )
    elif building_type == "office":
        if levels >= 4 or area_m2 >= 600:
            style = BuildingStyle(
                style="office",
                wall="#9fb1b8",
                trim="#d6d9d5",
                roof=rng.choice(PANEL_ROOFS),
                window="#54707c",
                material="glass",
                roof_shape=_roof_from_tags(tags, "flat"),
                roof_material="roof_flat",
                door="#4a565c",
                window_style="curtain",
                balcony_style="none",
                ground_floor="shopfront",
                string_courses=False,
                quoins=False,
            )
        else:
            villa_balcony = rng.random() < 0.45
            style = BuildingStyle(
                style="villa_large",
                wall=rng.choice(("#e6dbc5", "#dccfb5", "#e4d3ad")),
                trim=rng.choice(TRIM_WARMS),
                roof=rng.choice(VILLA_ROOFS),
                window=window,
                material="plaster",
                roof_shape=_villa_roof_shape(tags, rng),
                roof_material="roof_tile",
                roof_height_m=2.8,
                door=door,
                window_style="tall",
                balcony_style=("stone" if rng.random() < 0.35 else "iron")
                if villa_balcony
                else "none",
                balcony=villa_balcony,
                ground_floor="entrance",
                string_courses=True,
                quoins=rng.random() < 0.35,
            )
    elif building_type == "commercial":
        style = BuildingStyle(
            style="commercial",
            wall=rng.choice(("#d8cfbd", "#cfc8b9", "#e0d7c4", "#bfc3c1")),
            trim=rng.choice(("#7c8082", "#686d70", "#a59c8d")),
            roof=rng.choice(PANEL_ROOFS),
            window="#456070",
            material="panel",
            roof_shape=_roof_from_tags(tags, "flat"),
            roof_material="roof_flat",
            door="#4d5155",
            window_style="shop",
            balcony_style="none",
            ground_floor="shopfront",
            string_courses=False,
            quoins=False,
        )
    elif "piata" in name or "piața" in name or amenity == "marketplace":
        style = BuildingStyle(
            style="market",
            wall=rng.choice(("#d8c59b", "#dfd0ad", "#cfb98b")),
            trim=rng.choice(("#7b5a41", "#6d4d38")),
            roof=rng.choice(("#9c5339", "#8c4a37")),
            window=window,
            material="plaster",
            roof_shape=_roof_from_tags(tags, "hipped"),
            roof_material="roof_tile",
            roof_height_m=3.0,
            door="#5a3d2c",
            window_style="arched",
            balcony_style="none",
            ground_floor="shopfront",
            string_courses=True,
            quoins=False,
        )
    elif building_type == "detached":
        material = "brick" if rng.random() < 0.16 else "plaster"
        wall = (
            rng.choice(("#b26a55", "#c18168", "#bd7c63"))
            if material == "brick"
            else rng.choice(VILLA_WALLS)
        )
        modern = rng.random() < 0.14
        neo = (not modern) and rng.random() < 0.30
        balcony = rng.random() < 0.30
        style = BuildingStyle(
            style=(
                "villa_modern"
                if modern
                else "villa_neo_romanian"
                if neo
                else "villa_interwar"
            ),
            wall=wall,
            trim=rng.choice(TRIM_WARMS),
            roof=rng.choice(VILLA_ROOFS),
            window=window,
            material=material,
            roof_shape="flat" if modern else _villa_roof_shape(tags, rng),
            roof_material="roof_flat" if modern else "roof_tile",
            roof_height_m=2.8,
            balcony=balcony,
            door=door,
            window_style=(
                "wide"
                if modern
                else rng.choice(("paired", "paired", "tall", "arched"))
                if neo
                else rng.choice(("tall", "tall", "casement", "paired"))
            ),
            shutters=(not modern) and rng.random() < 0.55,
            shutter_colour=rng.choice(SHUTTER_COLOURS),
            balcony_style=(
                "glass"
                if modern and balcony
                else rng.choice(("iron", "iron", "stone"))
                if balcony and neo
                else "iron"
                if balcony
                else "none"
            ),
            ground_floor=(
                "plain"
                if modern
                else "rusticated"
                if neo and rng.random() < 0.45
                else "entrance"
            ),
            string_courses=not modern,
            quoins=neo or ((not modern) and rng.random() < 0.24),
        )
    elif building_type in {"yes", ""}:
        if is_embassy:
            style = BuildingStyle(
                style="villa_large",
                wall=rng.choice(("#e8ddc6", "#dfd2b7", "#e6d5b0")),
                trim=rng.choice(TRIM_WARMS),
                roof=rng.choice(VILLA_ROOFS),
                window=window,
                material="plaster",
                roof_shape=_villa_roof_shape(tags, rng),
                roof_material="roof_tile",
                roof_height_m=3.0,
                door=door,
                window_style="tall",
                shutters=rng.random() < 0.4,
                shutter_colour=rng.choice(SHUTTER_COLOURS),
                balcony=True,
                balcony_style=rng.choice(("iron", "stone", "none")),
                ground_floor="entrance",
                string_courses=True,
                quoins=rng.random() < 0.45,
            )
        elif levels >= 5:
            style = BuildingStyle(
                style="panel_block",
                wall=rng.choice(PANEL_WALLS),
                trim=rng.choice(TRIM_LIGHTS),
                roof=rng.choice(PANEL_ROOFS),
                window=window,
                material="panel",
                roof_shape=_roof_from_tags(tags, "flat"),
                roof_material="roof_flat",
                balcony=True,
                door="#4d5155",
                window_style="panel",
                balcony_style="panel",
                ground_floor="entrance",
                string_courses=False,
                quoins=False,
            )
        elif area_m2 >= 800:
            material = "stone" if rng.random() < 0.3 else "plaster"
            historic_balcony = rng.random() < 0.45
            historic_balcony_style = (
                rng.choice(("iron", "iron", "stone")) if historic_balcony else "none"
            )
            style = BuildingStyle(
                style="historic_block",
                wall=rng.choice(HISTORIC_WALLS),
                trim=rng.choice(TRIM_LIGHTS),
                roof=rng.choice(("#5c6063", "#66686a", "#7a4a38", "#8b4a38")),
                window=window,
                material=material,
                roof_shape=_roof_from_tags(tags, "hipped"),
                roof_material=rng.choice(("roof_shingle", "roof_tile", "roof_flat")),
                roof_height_m=3.0,
                balcony=historic_balcony,
                door=door,
                window_style=rng.choice(("tall", "tall", "arched", "paired")),
                shutters=rng.random() < 0.18,
                shutter_colour=rng.choice(SHUTTER_COLOURS),
                balcony_style=historic_balcony_style,
                ground_floor=(
                    "rusticated" if rng.random() < 0.5 else "entrance"
                ),
                string_courses=True,
                quoins=rng.random() < 0.65,
            )
        elif area_m2 >= 300:
            material = "brick" if rng.random() < 0.12 else "plaster"
            wall = (
                rng.choice(("#b26a55", "#bd7c63"))
                if material == "brick"
                else rng.choice(("#e7dcc5", "#dfd0b4", "#e5d3ad", "#d8c9b0", "#e8d9be"))
            )
            modern = rng.random() < 0.12
            neo = (not modern) and rng.random() < 0.32
            balcony = rng.random() < 0.30
            style = BuildingStyle(
                style=(
                    "villa_modern"
                    if modern
                    else "villa_neo_romanian"
                    if neo
                    else "villa_large"
                ),
                wall=wall,
                trim=rng.choice(TRIM_WARMS),
                roof=rng.choice(VILLA_ROOFS),
                window=window,
                material=material,
                roof_shape="flat" if modern else _villa_roof_shape(tags, rng),
                roof_material="roof_flat" if modern else "roof_tile",
                roof_height_m=3.0,
                balcony=balcony,
                door=door,
                window_style=(
                    "wide"
                    if modern
                    else rng.choice(("paired", "paired", "tall", "arched"))
                    if neo
                    else rng.choice(("tall", "tall", "casement", "paired"))
                ),
                shutters=(not modern) and rng.random() < 0.46,
                shutter_colour=rng.choice(SHUTTER_COLOURS),
                balcony_style=(
                    "glass"
                    if modern and balcony
                    else rng.choice(("iron", "iron", "stone"))
                    if balcony and neo
                    else "iron"
                    if balcony
                    else "none"
                ),
                ground_floor=(
                    "plain"
                    if modern
                    else "rusticated"
                    if neo and rng.random() < 0.4
                    else "entrance"
                ),
                string_courses=not modern,
                quoins=neo or ((not modern) and rng.random() < 0.28),
            )
        else:
            material = "brick" if rng.random() < 0.2 else "plaster"
            wall = (
                rng.choice(("#b26a55", "#c18168", "#b9775e"))
                if material == "brick"
                else rng.choice(VILLA_WALLS)
            )
            modern = rng.random() < 0.12
            neo = (not modern) and rng.random() < 0.38
            balcony = rng.random() < 0.25
            style = BuildingStyle(
                style=(
                    "villa_modern"
                    if modern
                    else "villa_neo_romanian"
                    if neo
                    else "villa_interwar"
                ),
                wall=wall,
                trim=rng.choice(TRIM_WARMS),
                roof=rng.choice(VILLA_ROOFS),
                window=window,
                material=material,
                roof_shape="flat" if modern else _villa_roof_shape(tags, rng),
                roof_material="roof_flat" if modern else "roof_tile",
                roof_height_m=2.8,
                balcony=balcony,
                door=door,
                window_style=(
                    "wide"
                    if modern
                    else rng.choice(("paired", "paired", "tall", "arched"))
                    if neo
                    else rng.choice(("tall", "tall", "casement", "paired"))
                ),
                shutters=(not modern) and rng.random() < 0.55,
                shutter_colour=rng.choice(SHUTTER_COLOURS),
                balcony_style=(
                    "glass"
                    if modern and balcony
                    else rng.choice(("iron", "iron", "stone"))
                    if balcony and neo
                    else "iron"
                    if balcony
                    else "none"
                ),
                ground_floor=(
                    "plain"
                    if modern
                    else "rusticated"
                    if neo and rng.random() < 0.4
                    else "entrance"
                ),
                string_courses=not modern,
                quoins=neo or ((not modern) and rng.random() < 0.26),
            )
    else:
        style = BuildingStyle(
            style="building",
            wall=rng.choice(VILLA_WALLS),
            trim=rng.choice(TRIM_WARMS),
            roof=rng.choice(VILLA_ROOFS + PANEL_ROOFS),
            window=window,
            material="plaster",
            roof_shape=_villa_roof_shape(tags, rng),
            roof_material="roof_tile",
            roof_height_m=2.8,
            door=door,
            window_style="casement",
            balcony_style="none",
            ground_floor="entrance",
            string_courses=True,
            quoins=False,
        )

    # Honour simple material / colour tags when present (overrides still win).
    updates: dict[str, Any] = {}
    material_tag = tags.get("building:material", "").strip().lower()
    material_map = {
        "plaster": "plaster",
        "brick": "brick",
        "stone": "stone",
        "concrete": "panel",
        "wood": "wood",
        "glass": "glass",
    }
    if material_tag in material_map:
        updates["material"] = material_map[material_tag]
    wall_tag = _tag_colour(tags, "building:colour")
    if wall_tag:
        updates["wall"] = wall_tag
    roof_tag = _tag_colour(tags, "roof:colour")
    if roof_tag:
        updates["roof"] = roof_tag
        if style.roof_shape != "flat":
            updates["roof_material"] = "roof_tile"
    if updates:
        style = BuildingStyle(**{**asdict(style), **updates})
    return style


def _derive_facade_extras(
    style: BuildingStyle, key: str
) -> BuildingStyle:
    """Fill in optional facade features that follow from the main style.

    Kept separate so the many style branches above stay readable and so the
    features remain deterministic for a given building key.
    """
    rng = _rng_for(key + ":extras")
    updates: dict[str, Any] = {}
    if style.ground_floor == "shopfront" and rng.random() < 0.6:
        updates["awning"] = True
        updates["awning_colour"] = rng.choice(AWNING_COLOURS)
    if (
        style.roof_shape in ("gabled", "hipped")
        and style.style
        in (
            "villa",
            "villa_large",
            "villa_neo_romanian",
            "villa_interwar",
            "historic_block",
            "walkup",
        )
        and rng.random() < 0.34
    ):
        updates["dormers"] = True
    if updates:
        return BuildingStyle(**{**asdict(style), **updates})
    return style


def choose_style(
    building_key: str,
    tags: dict[str, str],
    area_m2: float,
    levels: float,
    cfg: Config,
) -> BuildingStyle:
    base = _derive_facade_extras(
        _infer_style(building_key, tags, area_m2, levels, cfg), building_key
    )
    override = load_overrides(cfg).get(building_key)
    if not override:
        return base
    merged = asdict(base)
    for field, value in override.items():
        if field == "roof_height_m" and value is not None:
            value = float(value)
        merged[field] = value
    merged.setdefault("confidence", "override")
    if merged.get("source") == "inferred" and "source" in override:
        merged["source"] = override["source"]
    if "confidence" not in override and "source" in override:
        merged["confidence"] = "override"
    result = BuildingStyle(**merged)
    # When an override changes the archetype, do not blindly inherit facade
    # grammar from whatever the rule-based guess happened to be (for example a
    # church that the rules guessed as a modern villa must not keep shutters
    # and quoins).  Fields named explicitly in the override always win.
    updates: dict[str, Any] = {}
    if "style" in override:
        archetype = _OVERRIDE_GRAMMAR.get(result.style)
        if archetype is not None:
            for field, value in archetype.items():
                if field not in override:
                    updates[field] = value
        elif result.style in _VILLA_ARCHETYPES and base.style not in (
            "villa",
            "villa_large",
            "villa_neo_romanian",
            "villa_interwar",
            "walkup",
        ):
            for field, value in _OVERRIDE_VILLA_DEFAULTS.items():
                if field not in override:
                    updates[field] = value
    if updates:
        result = BuildingStyle(**{**asdict(result), **updates})
    # Never leave a balcony style configured on a building with no balconies.
    if result.balcony_style != "none" and not result.balcony:
        result = BuildingStyle(**{**asdict(result), "balcony_style": "none"})
    return result


_OVERRIDE_GRAMMAR: dict[str, dict[str, Any]] = {
    "church": dict(
        window_style="arched",
        ground_floor="entrance",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=False,
        string_courses=False,
        awning=False,
        dormers=False,
    ),
    "school": dict(
        window_style="tall",
        ground_floor="entrance",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=False,
        string_courses=True,
        awning=False,
        dormers=False,
    ),
    "hospital": dict(
        window_style="tall",
        ground_floor="entrance",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=True,
        string_courses=True,
        awning=False,
        dormers=False,
    ),
    "palace": dict(
        window_style="tall",
        ground_floor="entrance",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=True,
        string_courses=True,
        awning=False,
        dormers=False,
    ),
    "commercial": dict(
        window_style="shop",
        ground_floor="shopfront",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=False,
        string_courses=False,
        awning=True,
        awning_colour="#5b617a",
        dormers=False,
    ),
    "market": dict(
        window_style="arched",
        ground_floor="shopfront",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=False,
        string_courses=True,
        awning=True,
        awning_colour="#5b617a",
        dormers=False,
    ),
    "historic_block": dict(
        window_style="tall",
        ground_floor="rusticated",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=True,
        string_courses=True,
        awning=False,
        dormers=False,
    ),
    "villa_modern": dict(
        window_style="wide",
        ground_floor="plain",
        balcony=False,
        balcony_style="none",
        shutters=False,
        quoins=False,
        string_courses=False,
        awning=False,
        dormers=False,
    ),
}
_VILLA_ARCHETYPES = {
    "villa",
    "villa_large",
    "villa_neo_romanian",
    "walkup",
}
_OVERRIDE_VILLA_DEFAULTS: dict[str, Any] = dict(
    window_style="tall",
    ground_floor="entrance",
    string_courses=True,
    balcony_style="iron",
    awning=False,
    dormers=True,
)


def is_inferred(style: BuildingStyle) -> bool:
    return style.confidence == "inferred" or style.source == "inferred"


__all__ = [
    "ATLAS_COLS",
    "ATLAS_ROWS",
    "ATLAS_SIZE",
    "CELL_PX",
    "BuildingStyle",
    "ROOT",
    "TILES",
    "TILE_NAMES",
    "atlas_array",
    "choose_style",
    "hex_to_rgb",
    "is_inferred",
    "linear_rgba",
    "load_overrides",
    "make_atlas_image",
    "mix_linear",
    "scale_linear",
    "shade",
    "tile_rect",
    "tile_uv",
]
