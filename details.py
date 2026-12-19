"""Procedural low-poly detail for the GTA-style look pass.

Buildings get plinths, cornices, window grids, doors, balconies, pitched
roofs, chimneys, parapets and rooftop boxes.  The street layer gets painted
zebra crossings and lane dashes, OSM foot/cycle ways become raised paths, and
decorative trees are scattered inside mapped green areas.

Nothing here downloads textures or photos: every surface uses the small
procedural atlas from ``style.py`` multiplied by per-vertex colours.
"""

from __future__ import annotations

import math
import random
from typing import Iterable

from shapely import union_all
from shapely.geometry import Point, Polygon
from shapely.geometry.polygon import orient as _orient

from buildings import Building, RoofSpec, _inradius
from config import Config
from fetch import Crossing, Pathway, Road
from mesh import (
    MeshBuilder,
    fit_rect_uv,
    iter_polygons,
    polygonal,
    triangulate_geometry,
)
from style import linear_rgba, scale_linear, shade, tile_rect


# ---------------------------------------------------------------------------
# Small colour helpers (all non-hex colours are linear RGBA tuples)
# ---------------------------------------------------------------------------


def _scale(colour, factor: float) -> tuple[int, int, int, int]:
    if isinstance(colour, str):
        return shade(colour, factor)
    return scale_linear(colour, factor)


def _lerp_colour(a, b, t: float) -> tuple[int, int, int, int]:
    ca = linear_rgba(a) if isinstance(a, str) else a
    cb = linear_rgba(b) if isinstance(b, str) else b
    return (
        round(ca[0] + (cb[0] - ca[0]) * t),
        round(ca[1] + (cb[1] - ca[1]) * t),
        round(ca[2] + (cb[2] - ca[2]) * t),
        255,
    )


# ---------------------------------------------------------------------------
# Building facades and roofs
# ---------------------------------------------------------------------------


def _wall_tile(style) -> str:
    return {
        "plaster": "plaster",
        "brick": "brick",
        "stone": "stone",
        "panel": "panel",
        "wood": "wood",
        "glass": "panel",  # glass offices get a curtain-wall window grid
    }.get(style.material, "plaster")


def _trim_tile(style) -> str:
    if style.material == "wood":
        return "wood"
    if style.material == "stone":
        return "stone"
    return "plaster"


def _window_frame_colour(style) -> str:
    if style.style == "panel_block":
        return "#e9e5da"
    if style.material == "glass" or style.window_style == "curtain":
        return "#8d9aa0"
    if style.material == "wood":
        return "#3a2a20"
    if style.material == "stone":
        return "#efe9dc"
    if style.style == "villa_modern":
        return "#d8d6ce"
    return style.trim


def _wall_quad(
    builder: MeshBuilder,
    rec: dict,
    z0: float,
    z1: float,
    offset: float,
    colour,
    tile: str,
    inset: float = 0.0,
    uvs=None,
) -> None:
    length = rec["L"] - 2.0 * inset
    if length <= 0.02 or z1 - z0 <= 1e-4:
        return
    p1x = rec["p1"][0] + rec["ex"] * inset + rec["nx"] * offset
    p1y = rec["p1"][1] + rec["ey"] * inset + rec["ny"] * offset
    p2x = rec["p2"][0] - rec["ex"] * inset + rec["nx"] * offset
    p2y = rec["p2"][1] - rec["ey"] * inset + rec["ny"] * offset
    bl = (p1x, p1y, z0)
    br = (p2x, p2y, z0)
    tr = (p2x, p2y, z1)
    tl = (p1x, p1y, z1)
    # CCW exterior / CW holes: bl->br times up points outwards.
    builder.add_quad(bl, br, tr, tl, colour, tile, uvs=uvs)


def _edge_quad(
    builder: MeshBuilder,
    rec: dict,
    d0: float,
    d1: float,
    z0: float,
    z1: float,
    offset: float,
    colour,
    tile: str,
) -> None:
    """Add a quad spanning ``d0..d1`` along an edge (for quoins, grooves)."""
    if d1 - d0 <= 0.01 or z1 - z0 <= 1e-4:
        return
    ex, ey = rec["ex"], rec["ey"]
    nx, ny = rec["nx"], rec["ny"]
    p1x, p1y = rec["p1"]
    ax = p1x + ex * d0 + nx * offset
    ay = p1y + ey * d0 + ny * offset
    bx = p1x + ex * d1 + nx * offset
    by = p1y + ey * d1 + ny * offset
    builder.add_quad(
        (ax, ay, z0), (bx, by, z0), (bx, by, z1), (ax, ay, z1), colour, tile
    )


def _add_wall_patch(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    z0: float,
    z1: float,
    colour,
    tile: str,
    offset: float = 0.008,
) -> None:
    """A flat patch on the wall, used for grime bands and balcony shadows."""
    if width <= 0.02 or z1 - z0 <= 1e-4:
        return
    w = width / 2.0

    def pt(s: float, z: float) -> tuple[float, float, float]:
        return (cx + ex * s + nx * offset, cy + ey * s + ny * offset, z)

    builder.add_quad(pt(-w, z0), pt(w, z0), pt(w, z1), pt(-w, z1), colour, tile)


def _bays(length: float, cfg: Config, style=None) -> tuple[int, float, float] | None:
    usable = length - 2.0 * cfg.facade_edge_margin_m
    if usable < 1.7:
        return None
    bay_width = cfg.facade_bay_width_m
    if style is not None:
        bay_width *= {
            "villa": 0.94,
            "villa_large": 1.0,
            "villa_neo_romanian": 0.88,
            "villa_interwar": 0.94,
            "villa_modern": 1.12,
            "walkup": 1.0,
            "panel_block": 1.12,
            "office": 1.2,
            "commercial": 1.15,
            "school": 1.08,
            "hospital": 1.06,
            "historic_block": 1.0,
        }.get(style.style, 1.0)
    count = max(1, int(round(usable / bay_width)))
    bay = usable / count
    if bay < 1.35:
        return None
    return count, bay, cfg.facade_edge_margin_m


def _edge_records(building: Building) -> tuple[list[dict], tuple[int, int, int]]:
    records: list[dict] = []
    door_key = (0, 0, 0)
    best_length = -1.0
    for poly_index, polygon in enumerate(iter_polygons(building.geometry)):
        # ``orient`` with sign=1 gives a CCW exterior and CW holes, so the
        # right-hand side of every ring edge points out of the building.
        polygon = _orient(polygon, sign=1.0)
        rings = [("ext", polygon.exterior)] + [
            ("hole", ring) for ring in polygon.interiors
        ]
        for ring_index, (ring_type, ring) in enumerate(rings):
            coords = list(ring.coords)
            for edge_index, (p1, p2) in enumerate(zip(coords[:-1], coords[1:])):
                dx, dy = p2[0] - p1[0], p2[1] - p1[1]
                length = math.hypot(dx, dy)
                if length < 0.08:
                    continue
                ex, ey = dx / length, dy / length
                key = (poly_index, ring_index, edge_index)
                records.append(
                    {
                        "p1": (p1[0], p1[1]),
                        "p2": (p2[0], p2[1]),
                        "L": length,
                        "ex": ex,
                        "ey": ey,
                        "nx": ey,  # outward normal (right of directed edge)
                        "ny": -ex,
                        "key": key,
                        "ring": ring_type,
                    }
                )
                if ring_type == "ext" and length > best_length:
                    best_length = length
                    door_key = key
    return records, door_key


def _cornice_height(wall_h: float, style, cfg: Config, pitched: bool) -> float:
    if not pitched or wall_h <= 3.0:
        return 0.0
    cornice = min(cfg.cornice_height_m, wall_h * 0.12)
    if style.material == "wood":
        cornice *= 0.6
    return cornice


def _add_window(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    z0: float,
    z1: float,
    glass_colour,
    frame_colour,
    frame_tile: str,
    cfg: Config,
) -> None:
    frame = cfg.window_frame_width_m

    def pt(s: float, z: float, offset: float) -> tuple[float, float, float]:
        return (cx + ex * s + nx * offset, cy + ey * s + ny * offset, z)

    w = width / 2.0 + frame
    off_f = cfg.window_frame_offset_m
    builder.add_quad(
        pt(-w, z0 - frame, off_f),
        pt(w, z0 - frame, off_f),
        pt(w, z1 + frame, off_f),
        pt(-w, z1 + frame, off_f),
        frame_colour,
        frame_tile,
    )
    u0, v0, u1, v1 = tile_rect("glass")
    w = width / 2.0
    off_g = cfg.window_offset_m
    builder.add_quad(
        pt(-w, z0, off_g),
        pt(w, z0, off_g),
        pt(w, z1, off_g),
        pt(-w, z1, off_g),
        glass_colour,
        "glass",
        uvs=[(u0, v0), (u1, v0), (u1, v1), (u0, v1)],
    )


def _add_arch_fan(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    radius: float,
    z_spring: float,
    offset: float,
    colour,
    tile: str,
    segments: int = 7,
) -> None:
    """Filled semicircle above ``z_spring``, in the wall plane."""

    def pt(s: float, z: float) -> tuple[float, float, float]:
        return (cx + ex * s + nx * offset, cy + ey * s + ny * offset, z)

    centre = pt(0.0, z_spring)
    for index in range(segments):
        a0 = math.pi * index / segments
        a1 = math.pi * (index + 1) / segments
        p0 = pt(math.cos(a0) * radius, z_spring + math.sin(a0) * radius)
        p1 = pt(math.cos(a1) * radius, z_spring + math.sin(a1) * radius)
        builder.add_tri(centre, p0, p1, colour, tile)


def _add_arched_window(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    z0: float,
    z1: float,
    glass_colour,
    frame_colour,
    frame_tile: str,
    cfg: Config,
) -> None:
    radius = width / 2.0
    z_spring = z1 - radius
    if z_spring <= z0 + 0.25:
        _add_window(
            builder,
            cx,
            cy,
            ex,
            ey,
            nx,
            ny,
            width,
            z0,
            z1,
            glass_colour,
            frame_colour,
            frame_tile,
            cfg,
        )
        return
    _add_window(
        builder,
        cx,
        cy,
        ex,
        ey,
        nx,
        ny,
        width,
        z0,
        z_spring,
        glass_colour,
        frame_colour,
        frame_tile,
        cfg,
    )
    _add_arch_fan(
        builder,
        cx,
        cy,
        ex,
        ey,
        nx,
        ny,
        radius + cfg.window_frame_width_m,
        z_spring,
        cfg.window_frame_offset_m,
        frame_colour,
        frame_tile,
    )
    _add_arch_fan(
        builder,
        cx,
        cy,
        ex,
        ey,
        nx,
        ny,
        radius,
        z_spring,
        cfg.window_offset_m,
        glass_colour,
        "glass",
    )


def _add_frame_bar(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    s: float,
    width: float,
    z0: float,
    z1: float,
    colour,
    tile: str,
    cfg: Config,
) -> None:
    """Thin vertical mullion inside a window, slightly proud of the glass."""
    offset = cfg.window_offset_m + 0.006
    w = width / 2.0

    def pt(ds: float, z: float) -> tuple[float, float, float]:
        return (
            cx + ex * (s + ds) + nx * offset,
            cy + ey * (s + ds) + ny * offset,
            z,
        )

    builder.add_quad(pt(-w, z0), pt(w, z0), pt(w, z1), pt(-w, z1), colour, tile)


def _add_shutters(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    z0: float,
    z1: float,
    colour,
    cfg: Config,
) -> None:
    height = z1 - z0
    if height < 0.6:
        return
    shutter_w = min(0.55, max(0.30, width * 0.34))
    offset = cfg.window_frame_offset_m + 0.05
    for sign in (-1.0, 1.0):
        s = sign * (width / 2.0 + shutter_w / 2.0 + 0.06)
        px = cx + ex * s + nx * offset
        py = cy + ey * s + ny * offset
        builder.add_box(
            px,
            py,
            z0,
            shutter_w,
            0.05,
            height,
            colour,
            "wood",
            axis=(ex, ey),
            top_colour=_scale(colour, 1.05),
        )


def _add_styled_window(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    z0: float,
    z1: float,
    glass_colour,
    frame_colour,
    frame_tile: str,
    window_style: str,
    cfg: Config,
) -> None:
    if window_style == "paired" and width >= 0.95:
        each = width * 0.38
        gap = width * 0.16
        for sign in (-1.0, 1.0):
            offset = sign * (each + gap) / 2.0
            _add_window(
                builder,
                cx + ex * offset,
                cy + ey * offset,
                ex,
                ey,
                nx,
                ny,
                each,
                z0,
                z1,
                glass_colour,
                frame_colour,
                frame_tile,
                cfg,
            )
        return
    if window_style == "arched" and width >= 0.8:
        _add_arched_window(
            builder,
            cx,
            cy,
            ex,
            ey,
            nx,
            ny,
            width,
            z0,
            z1,
            glass_colour,
            frame_colour,
            frame_tile,
            cfg,
        )
        return
    _add_window(
        builder,
        cx,
        cy,
        ex,
        ey,
        nx,
        ny,
        width,
        z0,
        z1,
        glass_colour,
        frame_colour,
        frame_tile,
        cfg,
    )
    if window_style in ("panel", "curtain") and width >= 1.05:
        count = max(1, int(round(width / 1.1)))
        for index in range(1, count):
            s = -width / 2.0 + width * index / count
            _add_frame_bar(
                builder,
                cx,
                cy,
                ex,
                ey,
                nx,
                ny,
                s,
                0.055,
                z0,
                z1,
                frame_colour,
                frame_tile,
                cfg,
            )


def _add_door(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    height: float,
    colour,
    frame_colour,
    frame_tile: str,
    cfg: Config,
) -> None:
    frame = cfg.window_frame_width_m

    def pt(s: float, z: float, offset: float) -> tuple[float, float, float]:
        return (cx + ex * s + nx * offset, cy + ey * s + ny * offset, z)

    w = width / 2.0 + frame
    off_f = cfg.window_frame_offset_m
    builder.add_quad(
        pt(-w, 0.0, off_f),
        pt(w, 0.0, off_f),
        pt(w, height + frame, off_f),
        pt(-w, height + frame, off_f),
        frame_colour,
        frame_tile,
    )
    w = width / 2.0
    off_d = cfg.window_offset_m
    builder.add_quad(
        pt(-w, 0.012, off_d),
        pt(w, 0.012, off_d),
        pt(w, height, off_d),
        pt(-w, height, off_d),
        colour,
        "wood",
    )


_BALCONY_COLOURS = ("#d8d2c4", "#cfd6d2", "#d9cbbd", "#c8d0c4", "#e0d8c8", "#d2c7b6")
_IRON_COLOUR = "#3f4442"
_GLASS_BALCONY_COLOUR = "#aebfc4"


def _add_awning(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    z_top: float,
    colour,
    tile: str,
    cfg: Config,
) -> None:
    depth = cfg.awning_depth_m
    drop = cfg.awning_drop_m
    half = width / 2.0
    wall_off = 0.05
    inner_l = (cx - ex * half + nx * wall_off, cy - ey * half + ny * wall_off, z_top)
    inner_r = (cx + ex * half + nx * wall_off, cy + ey * half + ny * wall_off, z_top)
    outer_r = (cx + ex * half + nx * depth, cy + ey * half + ny * depth, z_top - drop)
    outer_l = (cx - ex * half + nx * depth, cy - ey * half + ny * depth, z_top - drop)
    builder.add_quad_oriented(
        inner_l, inner_r, outer_r, outer_l, (nx, ny, 0.45), colour, tile
    )
    valance = 0.16
    builder.add_quad_oriented(
        outer_l,
        outer_r,
        (outer_r[0], outer_r[1], outer_r[2] - valance),
        (outer_l[0], outer_l[1], outer_l[2] - valance),
        (nx, ny, 0.0),
        _scale(colour, 0.86),
        tile,
    )


def _add_shopfront(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    width: float,
    floor_h: float,
    style,
    trim_tile: str,
    cfg: Config,
    rng: random.Random,
) -> bool:
    sill = cfg.shopfront_sill_m
    top = min(cfg.shopfront_height_m, floor_h - 0.5)
    if top - sill < 1.0 or width < 1.4:
        return False
    frame_colour = _window_frame_colour(style)
    glass = _scale("#3e5661", rng.uniform(0.9, 1.08))
    _add_window(
        builder,
        cx,
        cy,
        ex,
        ey,
        nx,
        ny,
        width,
        sill,
        top,
        glass,
        frame_colour,
        trim_tile,
        cfg,
    )
    mullions = max(1, int(round(width / 1.35)))
    for index in range(1, mullions):
        s = -width / 2.0 + width * index / mullions
        _add_frame_bar(
            builder,
            cx,
            cy,
            ex,
            ey,
            nx,
            ny,
            s,
            0.06,
            sill,
            top,
            frame_colour,
            trim_tile,
            cfg,
        )
    if style.awning:
        _add_awning(
            builder,
            cx,
            cy,
            ex,
            ey,
            nx,
            ny,
            width + 0.35,
            top + 0.12,
            style.awning_colour,
            trim_tile,
            cfg,
        )
    else:
        band_h = cfg.sign_band_height_m
        band_z = top + 0.14
        if band_z + band_h <= floor_h - 0.08:
            bx = cx + nx * 0.075
            by = cy + ny * 0.075
            building_colour = rng.choice(("#333b3e", "#43352f", "#2f4038", "#3e3a4a"))
            builder.add_box(
                bx,
                by,
                band_z,
                width + 0.28,
                0.1,
                band_h,
                building_colour,
                "panel",
                axis=(ex, ey),
                top_colour=_scale(building_colour, 1.12),
            )
    return True


def _add_entrance_canopy(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    door_w: float,
    door_h: float,
    style,
    trim_tile: str,
    cfg: Config,
) -> None:
    step_depth = 0.72
    builder.add_box(
        cx + nx * (step_depth / 2.0),
        cy + ny * (step_depth / 2.0),
        0.0,
        door_w + 0.55,
        step_depth,
        0.13,
        _scale(style.trim, 0.88),
        trim_tile,
        axis=(ex, ey),
        top_colour=_scale(style.trim, 0.95),
    )
    depth = cfg.canopy_depth_m
    canopy_z = door_h + 0.32
    builder.add_box(
        cx + nx * (depth / 2.0 + 0.02),
        cy + ny * (depth / 2.0 + 0.02),
        canopy_z,
        door_w + 0.75,
        depth,
        cfg.canopy_thickness_m,
        style.trim,
        trim_tile,
        axis=(ex, ey),
        top_colour=_scale(style.trim, 1.05),
    )


def _add_balcony(
    builder: MeshBuilder,
    cx: float,
    cy: float,
    ex: float,
    ey: float,
    nx: float,
    ny: float,
    bay_w: float,
    win_w: float,
    floor: int,
    floor_h: float,
    style,
    trim_tile: str,
    cfg: Config,
    rng: random.Random,
) -> None:
    depth = cfg.balcony_depth_m
    thick = cfg.balcony_slab_thickness_m
    width = min(bay_w * 0.86, win_w + 1.15)
    slab_top = floor * floor_h + 0.18
    panel_style = style.balcony_style
    if panel_style == "none":
        panel_style = "panel" if style.style == "panel_block" else "iron"
    slab_colour = "#cfc9bd" if style.style == "panel_block" else style.trim

    # Soft shadow on the wall under the slab gives the balcony depth without
    # needing a separate shadow pass.
    _add_wall_patch(
        builder,
        cx,
        cy,
        ex,
        ey,
        nx,
        ny,
        width,
        slab_top - thick - 0.26,
        slab_top - thick - 0.02,
        _scale(style.wall, 0.80),
        trim_tile,
        offset=0.01,
    )
    bx = cx + nx * (depth / 2.0 + 0.006)
    by = cy + ny * (depth / 2.0 + 0.006)
    builder.add_box(
        bx,
        by,
        slab_top - thick,
        width,
        depth,
        thick,
        _scale(slab_colour, 0.9),
        trim_tile,
        axis=(ex, ey),
        top_colour=slab_colour,
    )
    rail_h = cfg.railing_height_m
    panel_colour = (
        rng.choice(_BALCONY_COLOURS) if style.style == "panel_block" else style.trim
    )
    panel_thick = cfg.balcony_panel_thickness_m

    def rail_box(offset_out: float, z: float, w: float, thick_y: float, h: float, colour, axis_thick: float = 0.05) -> None:
        px = cx + nx * (depth - offset_out + 0.006)
        py = cy + ny * (depth - offset_out + 0.006)
        builder.add_box(
            px,
            py,
            z,
            w,
            axis_thick,
            h,
            colour,
            trim_tile,
            axis=(ex, ey),
            top_colour=_scale(colour, 1.08),
        )

    if panel_style == "iron":
        # Top and bottom rails plus vertical bars.
        rail_box(0.03, slab_top + rail_h - 0.05, width, 0.06, 0.055, _IRON_COLOUR)
        rail_box(0.03, slab_top + 0.07, width, 0.05, 0.045, _IRON_COLOUR)
        bar_count = max(3, min(11, int(width / cfg.railing_bar_spacing_m)))
        for index in range(bar_count):
            s = -width / 2.0 + 0.09 + (width - 0.18) * index / max(1, bar_count - 1)
            px = cx + ex * s + nx * (depth - 0.03 + 0.006)
            py = cy + ey * s + ny * (depth - 0.03 + 0.006)
            builder.add_box(
                px,
                py,
                slab_top + 0.08,
                0.035,
                0.035,
                rail_h - 0.12,
                _IRON_COLOUR,
                "plain",
                axis=(ex, ey),
            )
    elif panel_style == "glass":
        # Laminated glass balustrade with a slim cap rail.
        glass_colour = "#b7c9cd" if style.style != "panel_block" else rng.choice(_BALCONY_COLOURS)
        rail_box(0.035, slab_top, width, panel_thick, rail_h - 0.08, glass_colour)
        rail_box(0.03, slab_top + rail_h - 0.07, width, 0.06, 0.06, _IRON_COLOUR)
    elif panel_style == "stone":
        # Solid stone parapet with a moulded cap and corner posts.
        rail_box(0.04, slab_top, width, panel_thick + 0.03, rail_h - 0.14, panel_colour)
        rail_box(0.055, slab_top + rail_h - 0.14, width + 0.12, 0.24, 0.09, _scale(panel_colour, 1.04))
        for s in (-width / 2.0 + 0.09, width / 2.0 - 0.09):
            px = cx + ex * s + nx * (depth - 0.04 + 0.006)
            py = cy + ey * s + ny * (depth - 0.04 + 0.006)
            builder.add_box(
                px,
                py,
                slab_top,
                0.16,
                0.16,
                rail_h - 0.2,
                _scale(panel_colour, 1.02),
                trim_tile,
                axis=(ex, ey),
                top_colour=_scale(panel_colour, 1.1),
            )
    else:
        # Solid rendered panel, typical of 1960s-80s apartment blocks.
        rail_box(
            0.035 + panel_thick / 2.0,
            slab_top,
            width,
            panel_thick,
            cfg.balcony_parapet_height_m,
            panel_colour,
        )



def _add_facade_details(
    builder: MeshBuilder,
    building: Building,
    records: list[dict],
    door_key: tuple[int, int, int],
    wall_h: float,
    wall_top: float,
    trim_tile: str,
    cfg: Config,
) -> None:
    style = building.style
    kind = style.style
    floors = max(
        1, min(cfg.max_facade_floors, int(round(wall_h / cfg.meters_per_level)))
    )
    floor_h = wall_h / floors
    rng = random.Random(building.osm_id * 7919 + 17)
    frame_colour = _window_frame_colour(style)
    pitched = building.roof.kind != "flat"
    cornice_h = _cornice_height(wall_h, style, cfg, pitched)
    limit_top = wall_h - cornice_h - 0.14
    balconies = 0
    ws_kind = style.window_style

    # Per-style window proportions: (width factor of bay, height factor of floor)
    proportions = {
        "casement": (0.52, 0.48),
        "tall": (0.44, 0.56),
        "paired": (0.62, 0.50),
        "wide": (0.68, 0.46),
        "panel": (0.62, 0.50),
        "curtain": (0.86, 0.62),
        "shop": (0.66, 0.46),
        "arched": (0.50, 0.58),
    }
    width_factor, height_factor = proportions.get(ws_kind, (0.52, 0.48))
    if kind == "panel_block":
        width_factor, height_factor = 0.62, 0.50

    for record in records:
        record["bays"] = _bays(record["L"], cfg, style)

    for floor in range(floors):
        base_z = floor * floor_h
        z_sill = base_z + floor_h * 0.29
        ribbon = ws_kind == "curtain" or style.material == "glass"
        for record in records:
            bays = record["bays"]
            if bays is None:
                continue
            count, bay, margin = bays
            ex, ey = record["ex"], record["ey"]
            nx, ny = record["nx"], record["ny"]
            p1x, p1y = record["p1"]
            for bay_index in range(count):
                dist = margin + (bay_index + 0.5) * bay
                cx = p1x + ex * dist
                cy = p1y + ey * dist
                is_door_bay = (
                    floor == 0
                    and record["key"] == door_key
                    and bay_index == count // 2
                )
                if is_door_bay:
                    door_w = max(0.85, min(cfg.door_width_m, bay * 0.62))
                    door_h = min(cfg.door_height_m, max(1.7, floor_h * 0.82))
                    _add_door(
                        builder,
                        cx,
                        cy,
                        ex,
                        ey,
                        nx,
                        ny,
                        door_w,
                        door_h,
                        style.door,
                        frame_colour,
                        trim_tile,
                        cfg,
                    )
                    if (
                        style.ground_floor == "entrance"
                        and floor_h >= 2.7
                        and record["L"] > 3.2
                    ):
                        _add_entrance_canopy(
                            builder,
                            cx,
                            cy,
                            ex,
                            ey,
                            nx,
                            ny,
                            door_w,
                            door_h,
                            style,
                            trim_tile,
                            cfg,
                        )
                    continue

                # Ground-floor shopfronts replace ordinary windows.
                if (
                    floor == 0
                    and style.ground_floor == "shopfront"
                    and bay * 0.8 >= 1.1
                ):
                    if _add_shopfront(
                        builder,
                        cx,
                        cy,
                        ex,
                        ey,
                        nx,
                        ny,
                        bay * 0.8,
                        floor_h,
                        style,
                        trim_tile,
                        cfg,
                        rng,
                    ):
                        continue

                if ws_kind in ("panel", "curtain") or ribbon:
                    win_w = min(2.6, bay * width_factor)
                else:
                    win_w = min(cfg.window_max_width_m, bay * width_factor)
                if win_w < 0.55:
                    continue
                # Occasional closed/missing windows on upper floors of
                # older villas only; panel blocks keep a strict rhythm.
                if (
                    kind not in ("panel_block", "office", "commercial")
                    and floor > 0
                    and rng.random() < 0.05
                ):
                    continue

                if ribbon:
                    z0 = base_z + 0.34
                    z1 = min(base_z + floor_h - 0.26, limit_top)
                else:
                    z0 = z_sill
                    max_h = 1.65 if kind == "panel_block" else 1.6
                    if ws_kind == "tall":
                        max_h = 2.05
                    elif ws_kind == "arched":
                        max_h = 1.95
                    win_h = min(max_h, max(0.9, floor_h * height_factor))
                    z1 = min(z0 + win_h, limit_top)
                if z1 - z0 < 0.55:
                    continue

                glass_colour = _scale(style.window, rng.uniform(0.86, 1.12))
                _add_styled_window(
                    builder,
                    cx,
                    cy,
                    ex,
                    ey,
                    nx,
                    ny,
                    win_w,
                    z0,
                    z1,
                    glass_colour,
                    frame_colour,
                    trim_tile,
                    ws_kind if not ribbon else "curtain",
                    cfg,
                )
                if (
                    style.shutters
                    and ws_kind in ("casement", "tall", "arched")
                    and win_w < 1.9
                ):
                    _add_shutters(
                        builder,
                        cx,
                        cy,
                        ex,
                        ey,
                        nx,
                        ny,
                        win_w,
                        z0,
                        z1,
                        style.shutter_colour,
                        cfg,
                    )
                if (
                    style.balcony
                    and style.balcony_style != "none"
                    and floor >= 1
                    and balconies < cfg.max_balconies_per_building
                ):
                    wants_balcony = (
                        bay_index % 2 == 0
                        and (kind == "panel_block" or floor == floors - 1)
                    )
                    if wants_balcony:
                        _add_balcony(
                            builder,
                            cx,
                            cy,
                            ex,
                            ey,
                            nx,
                            ny,
                            bay,
                            win_w,
                            floor,
                            floor_h,
                            style,
                            trim_tile,
                            cfg,
                            rng,
                        )
                        balconies += 1


def _add_flat_roof(
    builder: MeshBuilder,
    building: Building,
    records: list[dict],
    trim_tile: str,
    cfg: Config,
) -> None:
    style = building.style
    roof = building.roof
    wall_h = roof.eave_height
    parapet_top = wall_h + cfg.parapet_height_m
    deck_z = parapet_top
    decks = []
    for polygon in iter_polygons(building.geometry):
        outer = polygonal(
            polygon.buffer(
                cfg.parapet_overhang_m,
                join_style="mitre",
                mitre_limit=2.0,
                quad_segs=2,
            )
        )
        deck = polygonal(
            polygon.buffer(
                -cfg.parapet_inset_m,
                join_style="mitre",
                mitre_limit=2.0,
                quad_segs=2,
            )
        )
        if outer is not None:
            # Build the parapet as a ring: the wall band plus a cap that stops
            # at the roof deck.  A full top cap under the deck would be
            # coplanar with it and z-fight from a distance as the camera turns.
            builder.add_extruded_geometry(
                outer,
                wall_h,
                parapet_top,
                style.trim,
                trim_tile,
                include_top=False,
            )
            ring = polygonal(outer.difference(deck)) if deck is not None else outer
            if ring is not None:
                builder.add_flat_geometry(ring, parapet_top, style.trim, trim_tile)
        if deck is None:
            continue
        decks.append(deck)
        builder.add_flat_geometry(deck, deck_z, style.roof, "roof_flat")

    if not decks:
        return
    deck_union = polygonal(union_all(decks))
    if deck_union is None:
        return
    buildable = polygonal(deck_union.buffer(-1.2, join_style="mitre"))
    if buildable is None or buildable.area < 12.0:
        return
    rng = random.Random(building.osm_id * 104729 + 3)
    if deck_union.area >= cfg.min_rooftop_box_area_m2:
        if deck_union.area > 1000.0 or wall_h > 20.0:
            count = min(cfg.max_rooftop_boxes, 3)
        elif deck_union.area > 400.0:
            count = min(cfg.max_rooftop_boxes, 2)
        else:
            count = 1
    else:
        count = 0
    minx, miny, maxx, maxy = buildable.bounds
    box_colours = ("#9aa0a1", "#b6b3aa", "#c2c0b8", "#7f8486", "#a8a59c")
    placed = 0
    attempts = 0
    while placed < count and attempts < 60:
        attempts += 1
        x = rng.uniform(minx, maxx)
        y = rng.uniform(miny, maxy)
        if not buildable.contains(Point(x, y)):
            continue
        width = rng.uniform(1.5, 3.1)
        depth = rng.uniform(1.3, 2.6)
        height = rng.uniform(1.9, 3.0) if placed == 0 and wall_h > 12 else rng.uniform(1.0, 2.2)
        colour = rng.choice(box_colours)
        builder.add_box(
            x,
            y,
            deck_z + 0.008,
            width,
            depth,
            height,
            colour,
            "panel",
            axis=(roof.axis_x, roof.axis_y),
            top_colour=_scale(colour, 0.82),
        )
        placed += 1


def _add_exact_gable(
    builder: MeshBuilder,
    building: Building,
    roof: RoofSpec,
    roof_colour,
    tile: str,
) -> None:
    style = building.style
    ux, uy = roof.axis_x, roof.axis_y
    vx, vy = -uy, ux
    half_l, half_w = roof.length / 2.0, roof.width / 2.0
    eave, ridge = roof.eave_height, roof.eave_height + roof.roof_height

    def point(du: float, dv: float, z: float) -> tuple[float, float, float]:
        return (
            roof.centre_x + ux * du + vx * dv,
            roof.centre_y + uy * du + vy * dv,
            z,
        )

    a = point(-half_l, -half_w, eave)
    b = point(half_l, -half_w, eave)
    c = point(half_l, half_w, eave)
    d = point(-half_l, half_w, eave)
    r0 = point(-half_l, 0.0, ridge)
    r1 = point(half_l, 0.0, ridge)
    up = (0.0, 0.0, 1.0)
    slope_len = math.hypot(half_w, roof.roof_height)
    u0, v0, u1, v1 = fit_rect_uv(tile, roof.length, slope_len)
    slope_uvs = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    builder.add_quad_oriented(a, b, r1, r0, up, roof_colour, tile, uvs=slope_uvs)
    builder.add_quad_oriented(d, c, r1, r0, up, roof_colour, tile, uvs=slope_uvs)
    # Gable end walls in the facade material.
    wall_tile = _wall_tile(style)
    builder.add_tri(a, r0, d, style.wall, wall_tile)
    builder.add_tri(b, c, r1, style.wall, wall_tile)


def _add_exact_hip(
    builder: MeshBuilder,
    building: Building,
    roof: RoofSpec,
    roof_colour,
    tile: str,
) -> None:
    ux, uy = roof.axis_x, roof.axis_y
    vx, vy = -uy, ux
    half_l, half_w = roof.length / 2.0, roof.width / 2.0
    eave = roof.eave_height
    top = eave + roof.roof_height

    def point(du: float, dv: float, z: float) -> tuple[float, float, float]:
        return (
            roof.centre_x + ux * du + vx * dv,
            roof.centre_y + uy * du + vy * dv,
            z,
        )

    a = point(-half_l, -half_w, eave)
    b = point(half_l, -half_w, eave)
    c = point(half_l, half_w, eave)
    d = point(-half_l, half_w, eave)
    ridge_half = max(0.0, half_l - half_w)
    up = (0.0, 0.0, 1.0)
    slope_len = math.hypot(half_w, roof.roof_height)
    u0, v0, u1, v1 = fit_rect_uv(tile, 2.0 * half_l, slope_len)
    slope_uvs = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    if ridge_half > 0.05:
        r0 = point(-ridge_half, 0.0, top)
        r1 = point(ridge_half, 0.0, top)
        builder.add_quad_oriented(a, b, r1, r0, up, roof_colour, tile, uvs=slope_uvs)
        builder.add_quad_oriented(d, c, r1, r0, up, roof_colour, tile, uvs=slope_uvs)
        builder.add_tri(b, c, r1, roof_colour, tile)
        builder.add_tri(d, a, r0, roof_colour, tile)
    else:
        apex = point(0.0, 0.0, top)
        builder.add_tri(a, b, apex, roof_colour, tile)
        builder.add_tri(b, c, apex, roof_colour, tile)
        builder.add_tri(c, d, apex, roof_colour, tile)
        builder.add_tri(d, a, apex, roof_colour, tile)


def _add_loft_roof(
    builder: MeshBuilder,
    building: Building,
    roof: RoofSpec,
    roof_colour,
    tile: str,
    cfg: Config,
    steps: int | None = None,
) -> None:
    polygons = list(iter_polygons(building.geometry))
    steps = max(2, int(cfg.roof_loft_steps if steps is None else steps))
    eave = roof.eave_height
    height = roof.roof_height
    top_z = eave + height
    for polygon in polygons:
        boundary = polygon.boundary
        radius = roof.inradius if len(polygons) == 1 else _inradius(polygon)
        if radius < 0.35:
            builder.add_flat_geometry(polygon, eave, roof_colour, tile)
            continue
        previous = polygon
        for step in range(1, steps + 1):
            s = radius * step / steps
            try:
                eroded = polygon.buffer(
                    -s, join_style="mitre", mitre_limit=1.6, quad_segs=2
                )
            except Exception:
                eroded = None
            inner = polygonal(eroded)
            try:
                band = previous.difference(inner) if inner is not None else previous
            except Exception:
                band = previous if inner is None else None
            band_poly = polygonal(band)
            if band_poly is not None:
                for triangle in triangulate_geometry(band_poly):
                    lifted = []
                    for index in range(3):
                        x = float(triangle[index, 0])
                        y = float(triangle[index, 1])
                        frac = min(1.0, boundary.distance(Point(x, y)) / radius)
                        lifted.append((x, y, eave + height * frac))
                    builder.add_tri(lifted[0], lifted[1], lifted[2], roof_colour, tile)
            if inner is None:
                previous = None
                break
            previous = inner
        if previous is not None and previous.area > 0.02:
            builder.add_flat_geometry(previous, top_z, roof_colour, tile)


def _roof_surface_z(
    building: Building, roof: RoofSpec, x: float, y: float
) -> float:
    if roof.kind == "gabled":
        dx, dy = x - roof.centre_x, y - roof.centre_y
        dv = -dx * roof.axis_y + dy * roof.axis_x
        half_w = roof.width / 2.0
        frac = max(0.0, 1.0 - abs(dv) / half_w) if half_w > 0 else 0.0
        return roof.eave_height + roof.roof_height * frac
    if roof.kind == "hipped":
        dx, dy = x - roof.centre_x, y - roof.centre_y
        du = dx * roof.axis_x + dy * roof.axis_y
        dv = -dx * roof.axis_y + dy * roof.axis_x
        half_l, half_w = roof.length / 2.0, roof.width / 2.0
        distance = min(half_l - abs(du), half_w - abs(dv))
        frac = max(0.0, min(1.0, distance / half_w)) if half_w > 0 else 0.0
        return roof.eave_height + roof.roof_height * frac
    if roof.kind == "loft":
        boundary = building.geometry.boundary
        radius = roof.inradius
        if radius <= 0:
            return roof.eave_height
        frac = min(1.0, boundary.distance(Point(x, y)) / radius)
        return roof.eave_height + roof.roof_height * frac
    return roof.eave_height


def _add_chimney(
    builder: MeshBuilder, building: Building, rng: random.Random, cfg: Config
) -> None:
    roof = building.roof
    if roof.kind == "flat" or roof.roof_height < 0.5 or building.area_m2 < 55.0:
        return
    if rng.random() >= cfg.chimney_probability:
        return
    polygons = list(iter_polygons(building.geometry))
    if not polygons:
        return
    polygon = max(polygons, key=lambda item: item.area)
    radius = _inradius(polygon) if len(polygons) > 1 else roof.inradius
    if radius <= 0.4:
        return
    inset = max(0.45, radius * 0.42)
    ridge_poly = polygonal(
        polygon.buffer(-inset, join_style="mitre", mitre_limit=1.5, quad_segs=2)
    )
    if ridge_poly is None or ridge_poly.area < 0.05:
        return
    point = None
    minx, miny, maxx, maxy = ridge_poly.bounds
    for _ in range(25):
        x = rng.uniform(minx, maxx)
        y = rng.uniform(miny, maxy)
        if ridge_poly.contains(Point(x, y)):
            point = (x, y)
            break
    if point is None:
        representative = ridge_poly.representative_point()
        point = (representative.x, representative.y)
    x, y = point
    z = _roof_surface_z(building, roof, x, y)
    size = cfg.chimney_size_m
    style = building.style
    if style.material == "brick" or style.style in ("villa", "villa_large", "hospital"):
        body = "#9a5f4a"
    elif style.material == "wood":
        body = "#4a3a30"
    elif style.style == "panel_block":
        body = "#8f9192"
    else:
        body = "#a8755f"
    top = z + cfg.chimney_rise_m
    base = z - cfg.chimney_sink_m
    builder.add_box(
        x, y, base, size, size, top - base, body, "brick", axis=(roof.axis_x, roof.axis_y)
    )
    builder.add_box(
        x,
        y,
        top,
        size + 0.16,
        size + 0.16,
        min(0.14, cfg.chimney_rise_m * 0.2),
        "#5d5550",
        "plain",
        axis=(roof.axis_x, roof.axis_y),
    )


def _add_tri_oriented(
    builder: MeshBuilder,
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
    outward: tuple[float, float, float],
    colour,
    tile: str,
) -> None:
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    normal = (
        ab[1] * ac[2] - ab[2] * ac[1],
        ab[2] * ac[0] - ab[0] * ac[2],
        ab[0] * ac[1] - ab[1] * ac[0],
    )
    if normal[0] * outward[0] + normal[1] * outward[1] + normal[2] * outward[2] < 0:
        b, c = c, b
    builder.add_tri(a, b, c, colour, tile)


def _add_quoins(
    builder: MeshBuilder,
    records: list[dict],
    base_h: float,
    wall_top: float,
    floor_h: float,
    style,
    trim_tile: str,
    cfg: Config,
) -> None:
    """Alternating stone blocks wrapping the exterior corners."""
    step = max(0.55, floor_h * 0.52)
    base_colour = _lerp_colour(style.trim, "#f3ecdd", 0.58)
    for record in records:
        if record["ring"] != "ext" or record["L"] < 2.6:
            continue
        length = record["L"]
        z = base_h
        index = 0
        while z < wall_top - 0.25 and index < 26:
            height = min(step * 0.86, wall_top - z)
            width = min(
                cfg.quoin_width_m * (1.0 if index % 2 == 0 else 0.62),
                length * 0.4,
            )
            colour = base_colour if index % 2 == 0 else _scale(base_colour, 0.9)
            for d0 in (0.0, length - width):
                _edge_quad(
                    builder,
                    record,
                    d0,
                    d0 + width,
                    z,
                    z + height,
                    cfg.quoin_offset_m,
                    colour,
                    trim_tile,
                )
            z += height
            index += 1


def _add_downpipes(
    builder: MeshBuilder,
    records: list[dict],
    wall_h: float,
    style,
    cfg: Config,
) -> None:
    """Eave gutter and two downpipes on the longest facade of pitched roofs."""
    longest = None
    best = 0.0
    for record in records:
        if record["ring"] == "ext" and record["L"] > best:
            best = record["L"]
            longest = record
    if longest is None or longest["L"] < 5.0:
        return
    colour = "#4a3a30" if style.material == "wood" else "#6b665d"
    size = cfg.downpipe_size_m
    ex, ey = longest["ex"], longest["ey"]
    nx, ny = longest["nx"], longest["ny"]
    p1x, p1y = longest["p1"]
    for d in (0.4, longest["L"] - 0.4):
        px = p1x + ex * d + nx * (size * 0.75)
        py = p1y + ey * d + ny * (size * 0.75)
        builder.add_box(
            px, py, 0.06, size, size, wall_h - 0.1, colour, "plain", axis=(ex, ey)
        )
    mid = longest["L"] / 2.0
    gx = p1x + ex * mid + nx * 0.14
    gy = p1y + ey * mid + ny * 0.14
    builder.add_box(
        gx,
        gy,
        wall_h - 0.05,
        longest["L"],
        0.16,
        0.13,
        "#5e5a52",
        "plain",
        axis=(ex, ey),
    )


def _add_skylights(
    builder: MeshBuilder,
    building: Building,
    roof: RoofSpec,
    rng: random.Random,
    cfg: Config,
) -> None:
    if roof.kind == "flat" or roof.roof_height < 1.1 or building.area_m2 < 40.0:
        return
    if rng.random() >= cfg.skylight_probability:
        return
    polygons = list(iter_polygons(building.geometry))
    if not polygons:
        return
    polygon = max(polygons, key=lambda item: item.area)
    minx, miny, maxx, maxy = polygon.bounds
    low = roof.eave_height + roof.roof_height * 0.30
    high = roof.eave_height + roof.roof_height * 0.78
    half_w, half_h = 0.42, 0.34
    placed = 0
    attempts = 0
    while placed < 2 and attempts < 70:
        attempts += 1
        x = rng.uniform(minx, maxx)
        y = rng.uniform(miny, maxy)
        if not polygon.contains(Point(x, y)):
            continue
        z_centre = _roof_surface_z(building, roof, x, y)
        if not (low <= z_centre <= high):
            continue
        corners = [
            (x - half_w, y - half_h),
            (x + half_w, y - half_h),
            (x + half_w, y + half_h),
            (x - half_w, y + half_h),
        ]
        if not all(polygon.contains(Point(px, py)) for px, py in corners):
            continue
        zs = [_roof_surface_z(building, roof, px, py) for px, py in corners]
        if max(zs) - min(zs) > 0.5 or z_centre - min(zs) > 0.65:
            continue
        pts = [
            (px, py, z + 0.035) for (px, py), z in zip(corners, zs)
        ]
        builder.add_quad_oriented(
            pts[0], pts[1], pts[2], pts[3], (0.0, 0.0, 1.0), "#4a5d68", "glass"
        )
        placed += 1


def _add_dormers(
    builder: MeshBuilder,
    building: Building,
    roof: RoofSpec,
    roof_colour,
    tile: str,
    rng: random.Random,
) -> None:
    """Small gabled dormers on exact rectangular roofs."""
    style = building.style
    if roof.kind not in ("gabled", "hipped") or not style.dormers:
        return
    if roof.width < 5.2 or roof.length < 5.0 or roof.roof_height < 1.6:
        return
    ux, uy = roof.axis_x, roof.axis_y
    vx, vy = -uy, ux
    half_w = roof.width / 2.0
    wall_tile = _wall_tile(style)
    frame_colour = _window_frame_colour(style)

    def local(du: float, dv: float) -> tuple[float, float]:
        return (
            roof.centre_x + ux * du + vx * dv,
            roof.centre_y + uy * du + vy * dv,
        )

    def world(du: float, dv: float, z: float) -> tuple[float, float, float]:
        x, y = local(du, dv)
        return (x, y, z)

    # Place dormers on the side that faces the longest building edge.
    side = 1.0
    records, _ = _edge_records(building)
    longest = None
    best = 0.0
    for rec in records:
        if rec["ring"] == "ext" and rec["L"] > best:
            best = rec["L"]
            longest = rec
    if longest is not None:
        facing = longest["nx"] * vx + longest["ny"] * vy
        side = 1.0 if facing >= 0 else -1.0

    positions = [0.0]
    if roof.length >= 9.0:
        positions = [-0.24 * roof.length, 0.24 * roof.length]
    elif roof.length >= 6.0:
        positions = [-0.16 * roof.length]
    width = 1.25 if roof.width >= 6.5 else 1.05
    depth = 1.35
    dv0 = side * half_w * 0.5
    dv_front = dv0 + side * depth / 2.0
    dv_back = dv0 - side * depth / 2.0
    rise = 0.5

    for du in positions:
        x_mid, y_mid = local(du, dv0)
        z_mid = _roof_surface_z(building, roof, x_mid, y_mid)
        x_out, y_out = local(du, dv_front)
        z_out = _roof_surface_z(building, roof, x_out, y_out)
        z_base = z_out - 0.28
        z_top = z_mid + 0.72
        if z_top - z_base < 0.9 or z_top - z_base > 3.0:
            continue
        x_body, y_body = local(du, (dv_front + dv_back) / 2.0)
        builder.add_box(
            x_body,
            y_body,
            z_base,
            width,
            depth + 0.04,
            z_top - z_base,
            style.wall,
            wall_tile,
            axis=(ux, uy),
            bottom=False,
        )
        z_ridge = z_top + rise
        lf = world(du - width / 2.0, dv_front, z_top)
        rf = world(du + width / 2.0, dv_front, z_top)
        lb = world(du - width / 2.0, dv_back, z_top)
        rb = world(du + width / 2.0, dv_back, z_top)
        rgf = world(du, dv_front, z_ridge)
        rgb = world(du, dv_back, z_ridge)
        builder.add_quad_oriented(lb, lf, rgf, rgb, (0.0, 0.0, 1.0), roof_colour, tile)
        builder.add_quad_oriented(rf, rb, rgb, rgf, (0.0, 0.0, 1.0), roof_colour, tile)
        outward = (vx * side, vy * side, 0.0)
        _add_tri_oriented(builder, lf, rf, rgf, outward, style.wall, wall_tile)
        # Dark glazed opening on the dormer front.
        win_w = min(0.62, width - 0.5)
        z_w0 = z_top - 0.80
        z_w1 = z_top - 0.14
        if z_w1 - z_w0 > 0.4:
            _add_wall_patch(
                builder,
                x_out,
                y_out,
                ux,
                uy,
                vx * side,
                vy * side,
                win_w + 0.18,
                z_w0 - 0.1,
                z_w1 + 0.1,
                frame_colour,
                wall_tile,
                offset=0.032,
            )
            _add_wall_patch(
                builder,
                x_out,
                y_out,
                ux,
                uy,
                vx * side,
                vy * side,
                win_w,
                z_w0,
                z_w1,
                style.window,
                "glass",
                offset=0.042,
            )


def add_building(
    builder: MeshBuilder, building: Building, cfg: Config, lod: int = 0
) -> None:
    """Add a building to ``builder`` at detail level ``lod``.

    * 0 - full facade/roof grammar (near chunks);
    * 1 - plain textured walls (plinth, wall field, cornice) and the same
      roof forms without dormers/skylights/chimneys/balconies (mid chunks);
    * 2 - untextured footprint block: wall-coloured extrusion + roof-coloured
      flat cap (far / airplane chunks).
    """
    if lod == 2:
        _add_building_far(builder, building, cfg)
        return
    if lod == 1:
        _add_building_mid(builder, building, cfg)
        return
    style = building.style
    roof = building.roof
    wall_h = building.wall_height_m
    wall_tile = _wall_tile(style)
    trim_tile = _trim_tile(style)
    pitched = roof.kind != "flat"
    cornice_h = _cornice_height(wall_h, style, cfg, pitched)
    wall_top = wall_h - cornice_h
    base_h = min(cfg.wall_plinth_height_m, wall_h * 0.24)
    records, door_key = _edge_records(building)

    floors = max(
        1, min(cfg.max_facade_floors, int(round(wall_h / cfg.meters_per_level)))
    )
    floor_h = wall_h / floors

    # --- walls, plinths, string courses and cornice ------------------------
    for record in records:
        length = record["L"]
        # Plinth
        if base_h > 0.05:
            _wall_quad(
                builder,
                record,
                0.0,
                base_h,
                0.018,
                _scale(style.wall, 0.72),
                wall_tile,
            )
            if style.ground_floor == "rusticated" and base_h >= 0.5:
                # Horizontal rustication grooves cut into the plinth.
                for frac in (0.34, 0.67):
                    z = base_h * frac
                    _edge_quad(
                        builder,
                        record,
                        0.0,
                        length,
                        z - 0.028,
                        z + 0.028,
                        0.026,
                        _scale(style.wall, 0.46),
                        wall_tile,
                    )
                _edge_quad(
                    builder,
                    record,
                    0.0,
                    length,
                    base_h - 0.06,
                    base_h,
                    0.034,
                    style.trim,
                    trim_tile,
                )
        # Wall field
        if wall_top > base_h + 0.04:
            _wall_quad(
                builder, record, base_h, wall_top, 0.0, style.wall, wall_tile
            )
            # Subtle grime above the plinth and a shadow band under the eaves.
            grime_h = min(0.38, (wall_top - base_h) * 0.18)
            if grime_h > 0.06:
                _edge_quad(
                    builder,
                    record,
                    0.0,
                    length,
                    base_h,
                    base_h + grime_h,
                    0.006,
                    _scale(style.wall, 0.92),
                    wall_tile,
                )
            eave_band = min(0.34, (wall_top - base_h) * 0.16)
            if eave_band > 0.05 and wall_top - eave_band > base_h + grime_h:
                _edge_quad(
                    builder,
                    record,
                    0.0,
                    length,
                    wall_top - eave_band,
                    wall_top,
                    0.006,
                    _scale(style.wall, 0.88),
                    wall_tile,
                )
        # Cornice under a pitched roof
        if cornice_h > 0.04:
            _wall_quad(
                builder,
                record,
                wall_top,
                wall_h,
                0.055,
                style.trim,
                trim_tile,
            )
        # String courses at upper floor lines
        if style.string_courses and style.material != "wood" and wall_h > 3.6:
            strip_h = cfg.string_course_height_m
            for floor_index in range(1, floors):
                z_mid = floor_index * floor_h
                z0 = z_mid - strip_h / 2.0
                z1 = z_mid + strip_h / 2.0
                if z1 > wall_top - 0.2 or z0 < base_h + 0.2:
                    continue
                _wall_quad(
                    builder,
                    record,
                    z0,
                    z1,
                    0.028,
                    style.trim,
                    trim_tile,
                )

    if style.quoins and style.material != "wood" and base_h + 0.3 < wall_top:
        _add_quoins(builder, records, base_h, wall_top, floor_h, style, trim_tile, cfg)
    if pitched and not style.quoins:
        _add_downpipes(builder, records, wall_h, style, cfg)

    # --- windows, doors and balconies --------------------------------------
    _add_facade_details(
        builder,
        building,
        records,
        door_key,
        wall_h,
        wall_top,
        trim_tile,
        cfg,
    )

    # --- roof ----------------------------------------------------------------
    rng = random.Random(building.osm_id * 104729 + 7)
    if roof.kind == "flat":
        _add_flat_roof(builder, building, records, trim_tile, cfg)
        return
    roof_colour = style.roof
    roof_tile = style.roof_material
    if roof_tile not in ("roof_tile", "roof_shingle"):
        roof_tile = "roof_tile"
    if roof.kind == "gabled":
        _add_exact_gable(builder, building, roof, roof_colour, roof_tile)
    elif roof.kind == "hipped":
        _add_exact_hip(builder, building, roof, roof_colour, roof_tile)
    else:
        _add_loft_roof(builder, building, roof, roof_colour, roof_tile, cfg)
    _add_dormers(builder, building, roof, roof_colour, roof_tile, rng)
    _add_skylights(builder, building, roof, rng, cfg)
    _add_chimney(builder, building, rng, cfg)


def _mid_roof_tile(style) -> str:
    tile = style.roof_material
    return tile if tile in ("roof_tile", "roof_shingle") else "roof_tile"


def _add_building_mid(builder: MeshBuilder, building: Building, cfg: Config) -> None:
    """Mid LOD: textured wall planes (plinth, field, cornice) + textured roof."""
    style = building.style
    roof = building.roof
    wall_h = building.wall_height_m
    wall_tile = _wall_tile(style)
    trim_tile = _trim_tile(style)
    pitched = roof.kind != "flat"
    records, _ = _edge_records(building)
    base_h = min(cfg.wall_plinth_height_m, wall_h * 0.24)
    cornice_h = _cornice_height(wall_h, style, cfg, pitched)
    wall_top = wall_h - cornice_h

    for record in records:
        if base_h > 0.05:
            _wall_quad(
                builder, record, 0.0, base_h, 0.0,
                _scale(style.wall, 0.72), wall_tile,
            )
        if wall_top > base_h + 0.02:
            _wall_quad(
                builder, record, base_h, wall_top, 0.0, style.wall, wall_tile
            )
        elif not base_h > 0.05:
            _wall_quad(builder, record, 0.0, wall_h, 0.0, style.wall, wall_tile)
        if cornice_h > 0.04:
            _wall_quad(
                builder, record, wall_top, wall_h, 0.0, style.trim, trim_tile
            )

    if roof.kind == "flat":
        deck_z = max(wall_h, roof.eave_height) + 0.05
        for polygon in iter_polygons(building.geometry):
            builder.add_flat_geometry(polygon, deck_z, style.roof, "roof_flat")
        return
    roof_tile = _mid_roof_tile(style)
    if roof.kind == "gabled":
        _add_exact_gable(builder, building, roof, style.roof, roof_tile)
    elif roof.kind == "hipped":
        _add_exact_hip(builder, building, roof, style.roof, roof_tile)
    else:
        _add_loft_roof(
            builder, building, roof, style.roof, roof_tile, cfg, steps=2
        )


def _add_building_far(builder: MeshBuilder, building: Building, cfg: Config) -> None:
    """Far LOD: untextured coloured block (walls) + flat roof-coloured cap."""
    style = building.style
    roof = building.roof
    eave = max(2.5, float(min(roof.eave_height, building.wall_height_m)))
    builder.add_extruded_geometry(
        building.geometry, 0.0, eave, style.wall, "plain", include_top=False
    )
    builder.add_flat_geometry(building.geometry, eave + 0.05, style.roof, "plain")


# ---------------------------------------------------------------------------
# Footpaths, road markings and trees
# ---------------------------------------------------------------------------


def build_footpath_geometry(
    pathways: list[Pathway],
    road_surface,
    clip_box: Polygon,
    cfg: Config,
) -> tuple[dict[str, object], dict[str, int]]:
    groups: dict[str, list] = {}
    counts: dict[str, int] = {}
    for pathway in pathways:
        if pathway.geometry.length <= 0.01 or pathway.width_m <= 0.0:
            continue
        buffer = pathway.geometry.buffer(
            max(0.45, pathway.width_m / 2.0),
            cap_style="round",
            join_style="round",
            quad_segs=4,
        )
        key = "cycleway" if pathway.kind == "cycleway" else "footpath"
        groups.setdefault(key, []).append(buffer)
        counts[key] = counts.get(key, 0) + 1
    result: dict[str, object] = {}
    for key, buffers in groups.items():
        geom = polygonal(union_all(buffers).intersection(clip_box))
        if geom is not None and road_surface is not None:
            geom = polygonal(geom.difference(road_surface))
        if geom is not None:
            result[key] = geom
    return result, counts


def draw_footpath_geometries(
    builder: MeshBuilder,
    geometries: dict[str, object],
    cfg: Config,
):
    """Draw already-built footpath/cycleway polygons; returns their union."""
    combined = None
    for key, geom in geometries.items():
        if key == "cycleway":
            colour = cfg.colors.get("cycleway", "#a05c4d")
            tile = "asphalt"
        else:
            colour = cfg.colors["footpath"]
            tile = "paving"
        builder.add_extruded_geometry(
            geom,
            0.0,
            cfg.footpath_height_m,
            colour,
            tile,
            side_colour=_scale(colour, 0.72),
            side_tile=tile,
        )
        combined = geom if combined is None else union_all([combined, geom])
    return combined


def add_footpaths(
    builder: MeshBuilder,
    pathways: list[Pathway],
    road_surface,
    clip_box: Polygon,
    cfg: Config,
) -> tuple[object | None, dict[str, int]]:
    geometries, counts = build_footpath_geometry(
        pathways, road_surface, clip_box, cfg
    )
    combined = draw_footpath_geometries(builder, geometries, cfg)
    return combined, counts


def _dashes_along(
    builder: MeshBuilder,
    geometry,
    offset: float,
    z: float,
    colour,
    cfg: Config,
    clip_box: Polygon | None,
) -> int:
    length = geometry.length
    dash = cfg.lane_dash_length_m
    gap = cfg.lane_dash_gap_m
    margin = cfg.lane_dash_start_margin_m
    width = cfg.lane_dash_width_m
    half_len, half_w = dash / 2.0, width / 2.0
    count = 0
    s = margin + half_len
    minx, miny, maxx, maxy = clip_box.bounds if clip_box is not None else (-1e9, -1e9, 1e9, 1e9)
    while s + half_len <= length - margin + 1e-6:
        p = geometry.interpolate(s)
        pa = geometry.interpolate(max(0.0, s - half_len))
        pb = geometry.interpolate(min(length, s + half_len))
        tx, ty = pb.x - pa.x, pb.y - pa.y
        norm = math.hypot(tx, ty)
        if norm > 1e-6:
            tx, ty = tx / norm, ty / norm
            nx, ny = -ty, tx
            cx, cy = p.x + nx * offset, p.y + ny * offset
            p0 = (cx - tx * half_len - nx * half_w, cy - ty * half_len - ny * half_w, z)
            p1 = (cx + tx * half_len - nx * half_w, cy + ty * half_len - ny * half_w, z)
            p2 = (cx + tx * half_len + nx * half_w, cy + ty * half_len + ny * half_w, z)
            p3 = (cx - tx * half_len + nx * half_w, cy - ty * half_len + ny * half_w, z)
            xs = (p0[0], p1[0], p2[0], p3[0])
            ys = (p0[1], p1[1], p2[1], p3[1])
            inside = (
                min(xs) >= minx
                and max(xs) <= maxx
                and min(ys) >= miny
                and max(ys) <= maxy
            )
            if inside:
                # t x n = +z, so (p0, p1, p2, p3) faces up.
                builder.add_quad(p0, p1, p2, p3, colour, "plain")
                count += 1
        s += dash + gap
    return count


def add_road_markings(
    builder: MeshBuilder,
    roads: list[Road],
    crossings: list[Crossing],
    clip_box: Polygon,
    cfg: Config,
) -> tuple[int, int, int]:
    colour = cfg.colors["road_marking"]
    z_dash = cfg.road_surface_offset_m + 0.006
    z_zebra = cfg.road_surface_offset_m + 0.011
    dashes = 0
    for road in roads:
        width = road.width
        if width < cfg.lane_dash_min_road_width_m:
            continue
        if road.highway in {
            "service",
            "track",
            "living_street",
            "pedestrian",
            "busway",
            "road",
        }:
            continue
        if road.geometry.length < 2.0 * cfg.lane_dash_start_margin_m + cfg.lane_dash_length_m:
            continue
        offsets = [0.0]
        if width >= cfg.extra_lane_dash_road_width_m:
            offsets = [-width / 4.0, 0.0, width / 4.0]
        for offset in offsets:
            dashes += _dashes_along(
                builder, road.geometry, offset, z_dash, colour, cfg, clip_box
            )

    stripe_len = cfg.crosswalk_stripe_length_m
    stripe_w = cfg.crosswalk_stripe_width_m
    gap = cfg.crosswalk_stripe_gap_m
    period = stripe_w + gap
    stripes = 0
    used_crossings = 0
    for crossing in crossings:
        point = Point(crossing.x, crossing.y)
        nearest = None
        for road in roads:
            distance = road.geometry.distance(point)
            if nearest is None or distance < nearest[0]:
                nearest = (distance, road)
        if nearest is None:
            continue
        distance, road = nearest
        if distance > max(8.0, road.width):
            continue
        usable = road.width - 0.9
        if usable < 1.6:
            continue
        count = int(usable // period)
        if count < 1:
            continue
        s = road.geometry.project(point)
        p = road.geometry.interpolate(s)
        length = road.geometry.length
        pa = road.geometry.interpolate(max(0.0, s - 1.0))
        pb = road.geometry.interpolate(min(length, s + 1.0))
        tx, ty = pb.x - pa.x, pb.y - pa.y
        norm = math.hypot(tx, ty)
        if norm < 1e-6:
            continue
        tx, ty = tx / norm, ty / norm
        nx, ny = -ty, tx  # across the carriageway
        half_len, half_w = stripe_len / 2.0, stripe_w / 2.0
        cb_minx, cb_miny, cb_maxx, cb_maxy = clip_box.bounds
        for index in range(count):
            offset = (index - (count - 1) / 2.0) * period
            cx, cy = p.x + nx * offset, p.y + ny * offset
            p0 = (cx - tx * half_len - nx * half_w, cy - ty * half_len - ny * half_w, z_zebra)
            p1 = (cx + tx * half_len - nx * half_w, cy + ty * half_len - ny * half_w, z_zebra)
            p2 = (cx + tx * half_len + nx * half_w, cy + ty * half_len + ny * half_w, z_zebra)
            p3 = (cx - tx * half_len + nx * half_w, cy - ty * half_len + ny * half_w, z_zebra)
            xs = (p0[0], p1[0], p2[0], p3[0])
            ys = (p0[1], p1[1], p2[1], p3[1])
            if (
                min(xs) < cb_minx
                or max(xs) > cb_maxx
                or min(ys) < cb_miny
                or max(ys) > cb_maxy
            ):
                continue
            builder.add_quad(p0, p1, p2, p3, colour, "plain")
            stripes += 1
        used_crossings += 1
    return dashes, stripes, used_crossings


_PHI = (1.0 + math.sqrt(5.0)) / 2.0
_ICO_VERTS = (
    (-1, _PHI, 0), (1, _PHI, 0), (-1, -_PHI, 0), (1, -_PHI, 0),
    (0, -1, _PHI), (0, 1, _PHI), (0, -1, -_PHI), (0, 1, -_PHI),
    (_PHI, 0, -1), (_PHI, 0, 1), (-_PHI, 0, -1), (-_PHI, 0, 1),
)
_ICO_FACES = (
    (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
    (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
    (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
    (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
)


def _icosahedron_faces() -> list[tuple[tuple[float, float, float], ...]]:
    norm = math.sqrt(1.0 + _PHI * _PHI)
    verts = [(x / norm, y / norm, z / norm) for x, y, z in _ICO_VERTS]
    faces = []
    for a, b, c in _ICO_FACES:
        va, vb, vc = verts[a], verts[b], verts[c]
        faces.append((va, vb, vc))
    return faces


_ICO_FACE_LIST = _icosahedron_faces()


def add_tree_at(
    builder: MeshBuilder,
    x: float,
    y: float,
    rng: random.Random,
    cfg: Config,
    ground_z: float | None = None,
    scale: float = 1.0,
    trunk_height_m: float | None = None,
    canopy_radius_m: float | None = None,
) -> None:
    """Add one low-poly tree centred at local (x, y).

    ``ground_z`` is where the trunk starts (greenery, pavement or bare
    ground); ``scale`` grows the trunk and the canopy together.  Explicit
    ``trunk_height_m`` / ``canopy_radius_m`` override the scaled defaults
    (used for tall, narrow street trees).
    """
    if ground_z is None:
        ground_z = cfg.green_surface_offset_m
    trunk_h = (
        trunk_height_m
        if trunk_height_m is not None
        else rng.uniform(*cfg.tree_trunk_height_m) * scale
    )
    r_bottom = rng.uniform(0.24, 0.34)
    r_top = rng.uniform(0.15, 0.21)
    sides = 5
    angle0 = rng.uniform(0.0, 2.0 * math.pi)
    trunk_colour = cfg.tree_trunk_color
    for side in range(sides):
        a0 = angle0 + 2.0 * math.pi * side / sides
        a1 = angle0 + 2.0 * math.pi * (side + 1) / sides
        b0 = (x + r_bottom * math.cos(a0), y + r_bottom * math.sin(a0), ground_z)
        b1 = (x + r_bottom * math.cos(a1), y + r_bottom * math.sin(a1), ground_z)
        t1 = (x + r_top * math.cos(a1), y + r_top * math.sin(a1), ground_z + trunk_h)
        t0 = (x + r_top * math.cos(a0), y + r_top * math.sin(a0), ground_z + trunk_h)
        builder.add_quad(
            b0, b1, t1, t0, _scale(trunk_colour, rng.uniform(0.85, 1.08)), "wood"
        )

    radius = (
        canopy_radius_m
        if canopy_radius_m is not None
        else rng.uniform(*cfg.tree_canopy_radius_m) * scale
    )
    canopy_colour = rng.choice(cfg.tree_canopy_colors)
    centre_z = ground_z + trunk_h + radius * 0.42
    rotation = rng.uniform(0.0, 2.0 * math.pi)
    cos_r, sin_r = math.cos(rotation), math.sin(rotation)
    squash = rng.uniform(0.82, 0.98)

    def transform(vertex: tuple[float, float, float]) -> tuple[float, float, float]:
        vx, vy, vz = vertex
        # Slight asymmetric bulge so trees do not all read as identical balls.
        rx = radius * (1.0 + 0.08 * math.sin(3.0 * rotation))
        rz = radius * squash
        wx = vx * rx
        wy = vy * rx
        wz = vz * rz
        return (
            x + wx * cos_r - wy * sin_r,
            y + wx * sin_r + wy * cos_r,
            centre_z + wz,
        )

    for face in _ICO_FACE_LIST:
        a, b, c = transform(face[0]), transform(face[1]), transform(face[2])
        # Ensure outward-facing (CCW seen from outside) so normals are right.
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        outward_x = (a[0] + b[0] + c[0]) / 3.0 - x
        outward_y = (a[1] + b[1] + c[1]) / 3.0 - y
        outward_z = (a[2] + b[2] + c[2]) / 3.0 - centre_z
        if nx * outward_x + ny * outward_y + nz * outward_z < 0.0:
            b, c = c, b
        builder.add_tri(
            a,
            b,
            c,
            _scale(canopy_colour, rng.uniform(0.82, 1.10)),
            "plain",
        )


def add_tree_lod(
    builder: MeshBuilder,
    x: float,
    y: float,
    *,
    ground_z: float,
    trunk_height_m: float,
    canopy_radius_m: float,
    canopy_colour,
    seed: int,
    lod: int,
    cfg: Config,
) -> None:
    """Draw one tree at detail level ``lod`` from the same per-tree parameters.

    * 0 - full 5-sided trunk + faceted icosahedron canopy (30 tris);
    * 1 - 3-sided stub trunk + octahedron canopy blob, untextured (14 tris);
    * 2 - octahedron canopy blob only, untextured (8 tris).

    All random variation comes from ``seed`` so every LOD shows the same tree
    at the same place with the same colour.
    """
    rng = random.Random(int(seed) & 0x7FFFFFFF)
    radius = float(canopy_radius_m)
    trunk_h = float(trunk_height_m)
    rotation = rng.uniform(0.0, 2.0 * math.pi)
    squash = rng.uniform(0.82, 0.98)
    centre_z = ground_z + trunk_h + radius * 0.42
    cos_r, sin_r = math.cos(rotation), math.sin(rotation)

    def draw_trunk(sides: int, r_bottom: float, r_top: float, tile: str) -> None:
        angle0 = rng.uniform(0.0, 2.0 * math.pi)
        trunk_colour = cfg.tree_trunk_color
        for side in range(sides):
            a0 = angle0 + 2.0 * math.pi * side / sides
            a1 = angle0 + 2.0 * math.pi * (side + 1) / sides
            b0 = (x + r_bottom * math.cos(a0), y + r_bottom * math.sin(a0), ground_z)
            b1 = (x + r_bottom * math.cos(a1), y + r_bottom * math.sin(a1), ground_z)
            t1 = (x + r_top * math.cos(a1), y + r_top * math.sin(a1), ground_z + trunk_h)
            t0 = (x + r_top * math.cos(a0), y + r_top * math.sin(a0), ground_z + trunk_h)
            builder.add_quad(
                b0, b1, t1, t0,
                _scale(trunk_colour, rng.uniform(0.85, 1.08)), tile,
            )

    if lod <= 0:
        draw_trunk(5, rng.uniform(0.24, 0.34), rng.uniform(0.15, 0.21), "wood")

        def transform(vertex: tuple[float, float, float]) -> tuple[float, float, float]:
            vx, vy, vz = vertex
            rx = radius * (1.0 + 0.08 * math.sin(3.0 * rotation))
            rz = radius * squash
            wx = vx * rx
            wy = vy * rx
            wz = vz * rz
            return (
                x + wx * cos_r - wy * sin_r,
                y + wx * sin_r + wy * cos_r,
                centre_z + wz,
            )

        for face in _ICO_FACE_LIST:
            a, b, c = transform(face[0]), transform(face[1]), transform(face[2])
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            outward_x = (a[0] + b[0] + c[0]) / 3.0 - x
            outward_y = (a[1] + b[1] + c[1]) / 3.0 - y
            outward_z = (a[2] + b[2] + c[2]) / 3.0 - centre_z
            if nx * outward_x + ny * outward_y + nz * outward_z < 0.0:
                b, c = c, b
            builder.add_tri(
                a, b, c, _scale(canopy_colour, rng.uniform(0.82, 1.10)), "plain"
            )
        return

    blob_radius = radius
    if lod == 1:
        draw_trunk(3, 0.25, 0.16, "plain")
    else:
        # Far blob: no trunk, lowered slightly so it still sits on a stub.
        blob_radius = radius * 1.04
        centre_z = ground_z + 0.25 * trunk_h + 0.82 * blob_radius

    def point(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
        wx = lx * blob_radius
        wy = ly * blob_radius
        wz = lz * blob_radius * squash
        return (
            x + wx * cos_r - wy * sin_r,
            y + wx * sin_r + wy * cos_r,
            centre_z + wz,
        )

    top = point(0.0, 0.0, 0.95)
    bottom = point(0.0, 0.0, -0.80)
    ring = [
        point(0.92, 0.0, 0.0),
        point(0.0, 0.92, 0.0),
        point(-0.92, 0.0, 0.0),
        point(0.0, -0.92, 0.0),
    ]
    faces = [
        (ring[0], ring[1], top), (ring[1], ring[2], top),
        (ring[2], ring[3], top), (ring[3], ring[0], top),
        (ring[1], ring[0], bottom), (ring[2], ring[1], bottom),
        (ring[3], ring[2], bottom), (ring[0], ring[3], bottom),
    ]
    for a, b, c in faces:
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        outward_x = (a[0] + b[0] + c[0]) / 3.0 - x
        outward_y = (a[1] + b[1] + c[1]) / 3.0 - y
        outward_z = (a[2] + b[2] + c[2]) / 3.0 - centre_z
        if nx * outward_x + ny * outward_y + nz * outward_z < 0.0:
            b, c = c, b
        builder.add_tri(
            a, b, c, _scale(canopy_colour, rng.uniform(0.84, 1.08)), "plain"
        )


def add_trees(
    builder: MeshBuilder | None,
    greenery_geom,
    avoid_geom,
    cfg: Config,
    emit=None,
) -> int:
    """Scatter park trees in mapped greenery.

    With ``emit`` the placed trees are reported via ``emit(x, y, ground_z,
    scale)`` instead of being drawn into ``builder`` (used by the chunked LOD
    pipeline, which draws each tree at several detail levels).
    """
    rng = random.Random(cfg.tree_seed)
    candidates: list[Point] = []
    spacing = cfg.tree_spacing_m
    for polygon in iter_polygons(greenery_geom):
        inner = polygon.buffer(-cfg.tree_edge_margin_m, join_style="round", quad_segs=3)
        if inner.is_empty:
            continue
        for part in iter_polygons(inner):
            minx, miny, maxx, maxy = part.bounds
            nx = max(1, int((maxx - minx) / spacing) + 1)
            ny = max(1, int((maxy - miny) / spacing) + 1)
            for ix in range(nx):
                for iy in range(ny):
                    px = minx + (ix + 0.5) * spacing + rng.uniform(-cfg.tree_jitter_m, cfg.tree_jitter_m)
                    py = miny + (iy + 0.5) * spacing + rng.uniform(-cfg.tree_jitter_m, cfg.tree_jitter_m)
                    point = Point(px, py)
                    if not part.contains(point):
                        continue
                    if avoid_geom is not None and avoid_geom.distance(point) < cfg.tree_obstacle_margin_m:
                        continue
                    candidates.append(point)
    rng.shuffle(candidates)
    placed: list[Point] = []
    min_distance_sq = cfg.tree_min_distance_m ** 2
    for point in candidates:
        if len(placed) >= cfg.max_tree_count:
            break
        if any((point.x - other.x) ** 2 + (point.y - other.y) ** 2 < min_distance_sq for other in placed):
            continue
        placed.append(point)
        if emit is not None:
            emit(point.x, point.y, cfg.green_surface_offset_m, 1.0)
        else:
            add_tree_at(builder, point.x, point.y, rng, cfg)
    return len(placed)


__all__ = [
    "add_building",
    "add_footpaths",
    "add_road_markings",
    "add_tree_at",
    "add_tree_lod",
    "add_trees",
    "build_footpath_geometry",
    "draw_footpath_geometries",
]
