"""Inferred street-level detail: kerbs, street trees, yard trees and fences.

Only a handful of trees and fences are mapped in OSM around the school, so
this module derives the rest procedurally from real OSM geometry:

* kerbs      - a stone band along the carriageway edge of every sidewalk;
* trees      - street trees planted in the sidewalk strip (set back from the
               kerb, clear of junctions, crossings, footpaths and buildings),
               yard trees inside the school grounds, OSM tree nodes/rows and
               the decorative scatter inside mapped greenery (``details``);
* fences     - OSM ``barrier`` ways, an inferred perimeter fence around the
               school grounds (opened at road/path crossings and at the main
               gate), and low front-yard fences or hedges along the outer
               sidewalk edge in front of set-back houses.

Everything is seeded and deterministic: rebuilding the map gives the same
trees and fences.
"""

from __future__ import annotations

import math
import random

from shapely import clip_by_rect, union_all
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points
from shapely.strtree import STRtree

from config import Config
from details import _scale, add_tree_at, add_tree_lod, add_trees
from fetch import OSMData
from mesh import MeshBuilder, iter_polygons, polygonal
from roads import RoadNetwork

# Building styles that do not get an inferred front-yard fence: blocks and
# institutions stand in open grounds, and the school gets its own perimeter.
_YARD_FENCE_EXCLUDED_STYLES = {
    "panel_block",
    "school",
    "church",
    "commercial",
    "hospital",
    "market",
    "palace",
    "historic_block",
}

_ATOM_M = 0.6  # sampling step along sidewalk edges for yard fences


# ---------------------------------------------------------------------------
# Small geometry helpers
# ---------------------------------------------------------------------------


def _line_parts(geom) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > 0.01 else []
    if hasattr(geom, "geoms"):
        parts: list[LineString] = []
        for child in geom.geoms:
            parts.extend(_line_parts(child))
        return parts
    return []


def _segment_box(
    builder: MeshBuilder,
    a: tuple[float, float],
    b: tuple[float, float],
    base_z: float,
    height: float,
    depth: float,
    colour,
    tile: str = "plain",
    top_colour=None,
    extend: float = 0.0,
) -> None:
    """Box running from ``a`` to ``b`` (plan coordinates) with a flat top."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length < 1e-3 or height <= 1e-4:
        return
    ux, uy = dx / length, dy / length
    builder.add_box(
        (a[0] + b[0]) / 2.0,
        (a[1] + b[1]) / 2.0,
        base_z,
        length + extend,
        depth,
        height,
        colour,
        tile,
        axis=(ux, uy),
        top_colour=colour if top_colour is None else top_colour,
        bottom=False,
    )


def _posts_along(
    builder: MeshBuilder,
    line: LineString,
    base_z: float,
    height: float,
    size: float,
    spacing: float,
    colour,
    tile: str = "plain",
    top_colour=None,
    cap: float = 0.0,
) -> int:
    """Square posts at even spacing along a polyline (ends included)."""
    length = line.length
    if length < 1e-3 or spacing <= 0:
        return 0
    count = max(1, int(round(length / spacing)))
    step = length / count
    for index in range(count + 1):
        s = min(length, index * step)
        p = line.interpolate(s)
        pa = line.interpolate(max(0.0, s - 0.4))
        pb = line.interpolate(min(length, s + 0.4))
        tx, ty = pb.x - pa.x, pb.y - pa.y
        norm = math.hypot(tx, ty) or 1.0
        builder.add_box(
            p.x,
            p.y,
            base_z,
            size,
            size,
            height,
            colour,
            tile,
            axis=(tx / norm, ty / norm),
            top_colour=colour if top_colour is None else top_colour,
            bottom=False,
        )
        if cap > 0.0:
            builder.add_box(
                p.x,
                p.y,
                base_z + height,
                size + 0.09,
                size + 0.09,
                cap,
                colour,
                tile,
                axis=(tx / norm, ty / norm),
                top_colour=_scale(top_colour if top_colour is not None else colour, 1.05),
                bottom=False,
            )
    return count + 1


# ---------------------------------------------------------------------------
# Kerbs
# ---------------------------------------------------------------------------


def build_kerb_geometry(
    sidewalk_surface, road_surface, cfg: Config
):
    """Band of sidewalk next to the carriageway, drawn as kerb stones."""
    if sidewalk_surface is None or road_surface is None:
        return None
    band = road_surface.buffer(cfg.kerb_width_m, quad_segs=2, join_style="round")
    return polygonal(sidewalk_surface.intersection(band))


def add_kerbs(
    builder: MeshBuilder,
    road_network: RoadNetwork,
    cfg: Config,
) -> float:
    """Add the raised kerb band on top of the sidewalk mesh."""
    kerb = build_kerb_geometry(
        road_network.sidewalk_surface, road_network.road_surface, cfg
    )
    if kerb is None:
        return 0.0
    builder.add_flat_geometry(
        kerb,
        cfg.sidewalk_height_m + cfg.kerb_raise_m,
        cfg.colors["kerb"],
        "stone",
    )
    return float(kerb.area)


# ---------------------------------------------------------------------------
# Fence drawing
# ---------------------------------------------------------------------------


def _add_iron_fence(
    builder: MeshBuilder,
    line: LineString,
    cfg: Config,
    base_z: float,
    height: float,
    colour=None,
    post_colour=None,
    panel_depth: float = 0.05,
    post_size: float = 0.11,
    post_spacing: float | None = None,
    plinth_h: float = 0.0,
    plinth_depth: float = 0.24,
    plinth_colour=None,
    pillars: bool = False,
    pillar_spacing: float | None = None,
    pillar_size: float = 0.36,
    pillar_rise: float = 0.22,
    pillar_cap: float = 0.07,
) -> None:
    """Wrought-iron style fence: panel with a lighter top edge, posts/pillars.

    With ``plinth_h > 0`` the panel sits on a low masonry base, and ``pillars``
    swaps the thin posts for square masonry pillars with caps (school fence).
    """
    colour = cfg.colors["fence_iron"] if colour is None else colour
    post_colour = cfg.colors["fence_iron_light"] if post_colour is None else post_colour
    coords = list(line.coords)
    for a, b in zip(coords[:-1], coords[1:]):
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.04:
            continue
        if plinth_h > 0.0:
            base_colour = cfg.colors["fence_plinth"] if plinth_colour is None else plinth_colour
            _segment_box(
                builder, a, b, base_z, plinth_h, plinth_depth, base_colour,
                "stone", top_colour=_scale(base_colour, 1.12), extend=0.03,
            )
        _segment_box(
            builder, a, b, base_z + plinth_h, height - plinth_h, panel_depth,
            colour, "plain", top_colour=_scale(colour, 1.7), extend=0.02,
        )
    if pillars:
        stone = cfg.colors["fence_stone"]
        _posts_along(
            builder, line, base_z, height + pillar_rise, pillar_size,
            pillar_spacing or cfg.school_fence_pillar_spacing_m, stone, "stone",
            top_colour=_scale(stone, 1.1), cap=pillar_cap,
        )
    else:
        _posts_along(
            builder, line, base_z, height + 0.04, post_size,
            post_spacing or cfg.yard_fence_post_spacing_m, post_colour, "plain",
            top_colour=_scale(post_colour, 1.45),
        )


def _add_hedge(
    builder: MeshBuilder,
    line: LineString,
    base_z: float,
    height: float,
    width: float,
    colour,
) -> None:
    coords = list(line.coords)
    for a, b in zip(coords[:-1], coords[1:]):
        _segment_box(
            builder, a, b, base_z, height, width, colour, "grass",
            top_colour=_scale(colour, 1.1), extend=0.05,
        )


def _add_wall(
    builder: MeshBuilder,
    line: LineString,
    base_z: float,
    height: float,
    cfg: Config,
) -> None:
    colour = cfg.colors["fence_wall"]
    coords = list(line.coords)
    for a, b in zip(coords[:-1], coords[1:]):
        _segment_box(
            builder, a, b, base_z, height, 0.32, colour, "stone",
            top_colour=_scale(colour, 1.18), extend=0.03,
        )


# ---------------------------------------------------------------------------
# Trees
# ---------------------------------------------------------------------------


def _ground_z_at(point: Point, sidewalk_surface, greenery_geom, cfg: Config) -> float:
    if greenery_geom is not None and greenery_geom.contains(point):
        return cfg.green_surface_offset_m
    if sidewalk_surface is not None and sidewalk_surface.contains(point):
        return cfg.sidewalk_height_m
    return cfg.ground_elevation_m


def _street_tree_points(
    data: OSMData,
    road_network: RoadNetwork,
    building_union,
    footpath_geom,
    sidewalk_ok,
    crossings: list[Point],
    cfg: Config,
    rng: random.Random,
) -> list[tuple[float, float, float]]:
    """Street trees in the sidewalk strip, clear of kerbs and junctions."""
    sidewalk_surface = road_network.sidewalk_surface
    if sidewalk_surface is None:
        return []
    allowed = set(cfg.street_tree_highways)
    radius = cfg.radius_m
    spacing = cfg.street_tree_spacing_m
    roads = data.roads
    placed: list[tuple[float, float, float]] = []
    for road in sorted(data.roads, key=lambda r: (r.osm_id, -r.geometry.length)):
        if road.highway not in allowed or road.geometry.length < spacing:
            continue
        for side in ("left", "right"):
            width = road.sidewalk_left_width if side == "left" else road.sidewalk_right_width
            if width < 0.9:
                continue
            offset = road.width / 2.0 + min(cfg.street_tree_kerb_setback_m, width * 0.5)
            try:
                offset_line = road.geometry.parallel_offset(
                    offset, side, join_style="round"
                )
            except Exception:
                continue
            for line in _line_parts(offset_line):
                length = line.length
                if length < 4.0:
                    continue
                s = rng.uniform(2.0, spacing)
                while s < length:
                    p = line.interpolate(s)
                    s += spacing * rng.uniform(0.9, 1.1)
                    # Small sideways jitter keeps the row from looking ruled.
                    if rng.random() < cfg.street_tree_skip_probability:
                        continue
                    if abs(p.x) > radius - 1.0 or abs(p.y) > radius - 1.0:
                        continue
                    jx = p.x + rng.uniform(-0.18, 0.18)
                    jy = p.y + rng.uniform(-0.18, 0.18)
                    point = Point(jx, jy)
                    if not sidewalk_ok.contains(point):
                        continue
                    # Stay clear of every *other* carriageway (junctions,
                    # side streets and parallel service roads).
                    if any(
                        other is not road
                        and other.geometry.distance(point) - other.width / 2.0
                        < cfg.street_tree_road_clearance_m
                        for other in roads
                    ):
                        continue
                    if (
                        footpath_geom is not None
                        and footpath_geom.distance(point) < cfg.street_tree_path_clearance_m
                    ):
                        continue
                    if building_union is not None and building_union.distance(point) < cfg.street_tree_building_clearance_m:
                        continue
                    if any(
                        c.distance(point) < cfg.street_tree_crossing_clearance_m
                        for c in crossings
                    ):
                        continue
                    if len(placed) >= cfg.max_street_tree_count:
                        return placed
                    if any(
                        (jx - qx) ** 2 + (jy - qy) ** 2 < cfg.street_tree_min_distance_m ** 2
                        for qx, qy, _ in placed
                    ):
                        continue
                    placed.append((jx, jy, cfg.sidewalk_height_m))
    return placed


def _yard_tree_points(
    school_grounds,
    cutters: list,
    cfg: Config,
    rng: random.Random,
) -> list[tuple[float, float, float, float]]:
    """Scatter trees inside the school grounds, clear of buildings and paths."""
    if school_grounds is None:
        return []
    inner = school_grounds.buffer(-cfg.yard_tree_edge_margin_m, join_style="round", quad_segs=3)
    if inner.is_empty:
        return []
    usable = inner
    if cutters:
        usable = usable.difference(union_all(cutters))
    usable = polygonal(usable)
    if usable is None:
        return []
    spacing = cfg.yard_tree_spacing_m
    candidates: list[tuple[float, float]] = []
    for polygon in iter_polygons(usable):
        minx, miny, maxx, maxy = polygon.bounds
        nx = max(1, int((maxx - minx) / spacing) + 1)
        ny = max(1, int((maxy - miny) / spacing) + 1)
        for ix in range(nx):
            for iy in range(ny):
                px = minx + (ix + 0.5) * spacing + rng.uniform(-cfg.yard_tree_jitter_m, cfg.yard_tree_jitter_m)
                py = miny + (iy + 0.5) * spacing + rng.uniform(-cfg.yard_tree_jitter_m, cfg.yard_tree_jitter_m)
                point = Point(px, py)
                if polygon.contains(point):
                    candidates.append((px, py))
    rng.shuffle(candidates)
    placed: list[tuple[float, float, float, float]] = []
    min_sq = cfg.yard_tree_min_distance_m ** 2
    for px, py in candidates:
        if len(placed) >= cfg.max_yard_tree_count:
            break
        if any((px - qx) ** 2 + (py - qy) ** 2 < min_sq for qx, qy, _, _ in placed):
            continue
        scale = rng.uniform(0.95, 1.25)
        placed.append((px, py, cfg.green_surface_offset_m, scale))
    return placed


def _add_mapped_trees(
    builder: MeshBuilder,
    data: OSMData,
    rng: random.Random,
    cfg: Config,
    sidewalk_surface,
    greenery_geom,
    road_surface,
    building_union,
    counts: dict[str, int],
) -> None:
    """Draw OSM-mapped tree nodes and tree rows (authoritative positions)."""
    for tree in data.mapped_trees:
        point = Point(tree.x, tree.y)
        z = _ground_z_at(point, sidewalk_surface, greenery_geom, cfg)
        add_tree_at(
            builder, tree.x, tree.y, rng, cfg, ground_z=z,
            scale=rng.uniform(0.95, 1.2),
        )
        counts["mapped"] += 1
    for row in data.tree_rows:
        for line in _line_parts(row.geometry):
            length = line.length
            if length < 1.0:
                continue
            spacing = max(4.0, cfg.tree_spacing_m * 0.8)
            count = max(1, int(length / spacing))
            for index in range(count):
                s = (index + 0.5) * length / count
                p = line.interpolate(s)
                point = Point(p.x, p.y)
                if road_surface is not None and road_surface.buffer(0.2).contains(point):
                    continue
                if building_union is not None and building_union.distance(point) < 1.2:
                    continue
                z = _ground_z_at(point, sidewalk_surface, greenery_geom, cfg)
                add_tree_at(
                    builder, p.x, p.y, rng, cfg, ground_z=z,
                    scale=rng.uniform(0.95, 1.2),
                )
                counts["tree_row"] += 1


def add_all_trees(
    builder: MeshBuilder,
    data: OSMData,
    road_network: RoadNetwork,
    buildings: list,
    footpath_geom,
    greenery_geom,
    clip_box,
    cfg: Config,
    imagery=None,
) -> dict[str, int]:
    """Add every tree layer to ``builder`` and return per-layer counts.

    When an imagery analysis is available, its detected tree crowns replace
    the procedural street/schoolyard/park scatter; OSM-mapped trees always
    remain authoritative and are drawn as well.
    """
    rng = random.Random(cfg.tree_seed + 101)
    counts = {
        "park": 0,
        "mapped": 0,
        "tree_row": 0,
        "street": 0,
        "yard": 0,
        "detected": 0,
    }
    sidewalk_surface = road_network.sidewalk_surface
    road_surface = road_network.road_surface

    building_union = None
    if buildings:
        building_union = union_all([b.geometry for b in buildings])
    building_union_buffered = None
    if buildings:
        building_union_buffered = union_all([b.geometry.buffer(0.6) for b in buildings])

    # OSM-mapped trees are always drawn verbatim.
    _add_mapped_trees(
        builder, data, rng, cfg, sidewalk_surface, greenery_geom,
        road_surface, building_union, counts,
    )

    # Imagery pass: detected crowns replace the procedural tree layers.
    if imagery is not None and imagery.trees:
        for tree in imagery.trees:
            point = Point(tree.east, tree.north)
            z = _ground_z_at(point, sidewalk_surface, greenery_geom, cfg)
            radius = max(1.2, min(5.0, tree.crown_radius_m))
            trunk = max(1.6, min(5.6, 0.9 + 0.9 * radius))
            trunk *= rng.uniform(0.92, 1.08)
            radius *= rng.uniform(0.95, 1.05)
            add_tree_at(
                builder, tree.east, tree.north, rng, cfg,
                ground_z=z,
                trunk_height_m=trunk,
                canopy_radius_m=radius,
            )
        counts["detected"] = len(imagery.trees)
        return counts

    # Fallback: decorative park scatter (also used when imagery is disabled).
    if greenery_geom is not None:
        avoid_parts = []
        for geom in (road_surface, sidewalk_surface, footpath_geom):
            if geom is not None:
                avoid_parts.append(geom)
        if building_union_buffered is not None:
            avoid_parts.append(building_union_buffered)
        avoid_geom = polygonal(union_all(avoid_parts)) if avoid_parts else None
        counts["park"] = add_trees(builder, greenery_geom, avoid_geom, cfg)

    # 3. Street trees in the sidewalk strip.
    sidewalk_ok = sidewalk_surface.buffer(0.05) if sidewalk_surface is not None else None
    if sidewalk_ok is not None:
        crossings = [Point(c.x, c.y) for c in data.crossings]
        street_points = _street_tree_points(
            data, road_network, building_union, footpath_geom, sidewalk_ok,
            crossings, cfg, rng,
        )
        for x, y, z in street_points:
            add_tree_at(
                builder, x, y, rng, cfg,
                ground_z=z,
                trunk_height_m=rng.uniform(*cfg.street_tree_trunk_height_m),
                canopy_radius_m=rng.uniform(*cfg.street_tree_canopy_radius_m),
            )
        counts["street"] = len(street_points)

    # 4. Yard trees inside the school grounds.
    if data.school_grounds is not None:
        cutters = []
        if buildings:
            cutters.extend(
                b.geometry.buffer(cfg.yard_tree_building_clearance_m) for b in buildings
            )
        if footpath_geom is not None:
            cutters.append(footpath_geom.buffer(1.3))
        if road_surface is not None:
            cutters.append(road_surface.buffer(2.0))
        if sidewalk_surface is not None:
            cutters.append(sidewalk_surface.buffer(1.5))
        if greenery_geom is not None:
            cutters.append(greenery_geom.buffer(0.5))
        cutters.append(data.school_grounds.boundary.buffer(cfg.yard_tree_edge_margin_m + 0.2))
        yard_points = _yard_tree_points(data.school_grounds, cutters, cfg, rng)
        for x, y, z, scale in yard_points:
            add_tree_at(builder, x, y, rng, cfg, ground_z=z, scale=scale)
        counts["yard"] = len(yard_points)

    return counts


# ---------------------------------------------------------------------------
# Fences
# ---------------------------------------------------------------------------


def _school_fence_runs(
    data: OSMData,
    road_network: RoadNetwork,
    buildings: list,
    school_building,
    footpath_geom,
    clip_box,
    cfg: Config,
) -> list[LineString]:
    """Perimeter fence line around the school grounds, with gate openings."""
    grounds = data.school_grounds
    if grounds is None:
        return []
    inner = polygonal(grounds.buffer(-cfg.school_fence_inset_m, join_style="round", quad_segs=4))
    if inner is None:
        return []
    fence_line = inner.boundary
    cutters = []

    # Openings where a road or footpath crosses the fence line.
    gate_half = cfg.school_fence_gate_half_width_m
    for geom in (road_network.road_surface, footpath_geom):
        if geom is None:
            continue
        crossing = fence_line.intersection(geom.buffer(0.6))
        if not crossing.is_empty:
            cutters.append(crossing.buffer(gate_half))
    # Main pedestrian gate opposite the school building.
    if school_building is not None:
        gate_point = nearest_points(school_building.geometry, fence_line)[1]
        cutters.append(gate_point.buffer(gate_half * 0.62))
    # Do not run the fence through a building.
    if buildings:
        cutters.append(union_all([b.geometry.buffer(0.45) for b in buildings]))
    if cutters:
        fence_line = fence_line.difference(union_all(cutters))
    remaining = fence_line.intersection(clip_box)
    return [part for part in _line_parts(remaining) if part.length >= 0.8]


def _mapped_barriers(
    builder: MeshBuilder,
    data: OSMData,
    cfg: Config,
) -> tuple[int, float]:
    count = 0
    total_length = 0.0
    for barrier in data.barriers:
        parts = _line_parts(barrier.geometry)
        if not parts:
            continue
        count += 1
        total_length += sum(part.length for part in parts)
        for part in parts:
            if barrier.kind in {"hedge"}:
                _add_hedge(
                    builder, part, 0.0, cfg.hedge_height_m, 0.8, cfg.colors["hedge"]
                )
            elif barrier.kind in {"wall", "retaining_wall"}:
                _add_wall(builder, part, 0.0, 2.0, cfg)
            else:  # fence, railing, guard_rail
                _add_iron_fence(
                    builder, part, cfg, 0.0, cfg.fence_height_m,
                    post_spacing=cfg.yard_fence_post_spacing_m,
                )
    return count, total_length


def _yard_fence_runs(
    data: OSMData,
    road_network: RoadNetwork,
    buildings: list,
    footpath_geom,
    greenery_geom,
    cfg: Config,
) -> list[tuple[LineString, str, float]]:
    """Front-yard fences along the outer sidewalk edge of set-back houses.

    Returns ``(line, kind, colour_factor)`` tuples where ``kind`` is ``iron``
    or ``hedge``.  The fence follows the sidewalk's outer boundary, spans the
    building frontage (projected on the boundary), and leaves a gate gap in
    front of each house.
    """
    sidewalk = road_network.sidewalk_surface
    road_surface = road_network.road_surface
    if sidewalk is None or road_surface is None or not buildings:
        return []

    outer = sidewalk.boundary.difference(road_surface.buffer(0.30))
    parts = [part for part in _line_parts(outer) if part.length >= 1.2]
    if not parts:
        return []

    eligible = [
        b
        for b in buildings
        if b.style.style not in _YARD_FENCE_EXCLUDED_STYLES and b.geometry.area >= 20.0
    ]
    if not eligible:
        return []
    b_geoms = [b.geometry for b in eligible]
    b_centroids = [g.centroid for g in b_geoms]
    b_hulls = []
    for g in b_geoms:
        hull = g.convex_hull
        b_hulls.append(list(hull.exterior.coords) if hull.geom_type == "Polygon" else [])
    b_tree = STRtree(b_geoms)
    road_geoms = [r.geometry for r in data.roads]
    road_tree = STRtree(road_geoms)

    outer_union = union_all(parts)
    gate_points = [nearest_points(g, outer_union)[1] for g in b_geoms]
    greenery_buffered = (
        greenery_geom.buffer(0.2) if greenery_geom is not None else None
    )

    max_setback = cfg.yard_fence_max_setback_m
    min_setback = cfg.yard_fence_min_setback_m
    margin = cfg.yard_fence_frontage_margin_m
    gate_half = cfg.yard_fence_gate_width_m / 2.0

    runs: list[tuple[LineString, str, float]] = []
    for part in parts:
        length = part.length
        count = max(1, int(math.ceil(length / _ATOM_M)))
        step = length / count
        current_building: int | None = None
        current_points: list[tuple[float, float]] = []
        previous_end: tuple[float, float] | None = None

        def flush() -> None:
            nonlocal current_building, current_points
            if current_building is not None and len(current_points) >= 2:
                line = LineString(current_points).simplify(0.03)
                if line.length >= 1.2:
                    style_rng = random.Random(cfg.tree_seed + 7919 * (current_building + 1))
                    kind = "hedge" if style_rng.random() < cfg.yard_fence_hedge_probability else "iron"
                    factor = style_rng.uniform(0.88, 1.08)
                    runs.append((line, kind, factor))
            current_building = None
            current_points = []

        for index in range(count):
            s0 = index * step
            s1 = min(length, (index + 1) * step)
            a = part.interpolate(s0)
            b = part.interpolate(s1)
            a_xy, b_xy = (a.x, a.y), (b.x, b.y)
            if math.hypot(b_xy[0] - a_xy[0], b_xy[1] - a_xy[1]) < 0.05:
                continue
            mid = Point((a_xy[0] + b_xy[0]) / 2.0, (a_xy[1] + b_xy[1]) / 2.0)
            atom = LineString([a_xy, b_xy])

            chosen: int | None = None
            normal = None
            candidates = b_tree.query(mid.buffer(max_setback))
            if len(candidates):
                best_index = -1
                best_distance = 1e9
                for candidate in candidates:
                    candidate = int(candidate)
                    distance = b_geoms[candidate].distance(mid)
                    if distance < best_distance:
                        best_distance = distance
                        best_index = candidate
                if min_setback <= best_distance <= max_setback:
                    # Outward direction: away from the nearest road centreline.
                    road_candidates = road_tree.query(mid.buffer(80.0))
                    if len(road_candidates):
                        nearest_road = min(
                            (road_geoms[int(i)] for i in road_candidates),
                            key=lambda g: g.distance(mid),
                        )
                        road_point = nearest_points(nearest_road, mid)[0]
                        nx, ny = mid.x - road_point.x, mid.y - road_point.y
                        norm = math.hypot(nx, ny)
                        if norm > 1e-6:
                            nx, ny = nx / norm, ny / norm
                            cx, cy = b_centroids[best_index].x, b_centroids[best_index].y
                            vx, vy = cx - mid.x, cy - mid.y
                            vn = math.hypot(vx, vy) or 1.0
                            if vx * nx + vy * ny >= 0.35 * vn:
                                tx, ty = (b_xy[0] - a_xy[0]) / step, (b_xy[1] - a_xy[1]) / step
                                tn = math.hypot(tx, ty) or 1.0
                                tx, ty = tx / tn, ty / tn
                                projections = [
                                    (px - mid.x) * tx + (py - mid.y) * ty
                                    for px, py in b_hulls[best_index]
                                ]
                                if projections and not (
                                    max(projections) < -margin or min(projections) > margin
                                ):
                                    chosen = best_index
                                    normal = (nx, ny)

            keep = chosen is not None
            if keep:
                if footpath_geom is not None and footpath_geom.distance(mid) < 1.2:
                    keep = False
                if keep and greenery_buffered is not None:
                    behind = Point(
                        mid.x + normal[0] * 1.2, mid.y + normal[1] * 1.2
                    )
                    if greenery_buffered.contains(behind):
                        keep = False
                if keep and atom.distance(gate_points[chosen]) < gate_half:
                    keep = False

            if keep:
                if (
                    current_building == chosen
                    and previous_end is not None
                    and math.hypot(a_xy[0] - previous_end[0], a_xy[1] - previous_end[1]) < 0.05
                ):
                    current_points.append(b_xy)
                else:
                    flush()
                    current_building = chosen
                    current_points = [a_xy, b_xy]
                previous_end = b_xy
            else:
                flush()
                previous_end = None
        flush()
    return runs


def add_fences(
    builder: MeshBuilder,
    data: OSMData,
    road_network: RoadNetwork,
    buildings: list,
    school_building,
    footpath_geom,
    greenery_geom,
    clip_box,
    cfg: Config,
    imagery=None,
) -> dict[str, float]:
    """Add OSM barriers, the school perimeter fence and front-yard fences.

    When imagery is available its detected hedges replace the procedural
    hedge runs, and iron fences are suppressed where a real hedge stands.
    """
    stats = {
        "mapped": 0,
        "mapped_m": 0.0,
        "school_runs": 0,
        "school_m": 0.0,
        "yard_iron": 0,
        "yard_hedge": 0,
        "yard_m": 0.0,
        "detected_hedges": 0,
        "detected_hedge_m": 0.0,
    }

    # 1. Barriers mapped in OSM.
    mapped, mapped_m = _mapped_barriers(builder, data, cfg)
    stats["mapped"] = mapped
    stats["mapped_m"] = mapped_m

    # 2. School perimeter fence: masonry plinth + iron panel + stone pillars.
    school_runs = _school_fence_runs(
        data, road_network, buildings, school_building, footpath_geom, clip_box, cfg
    )
    for line in school_runs:
        _add_iron_fence(
            builder, line, cfg, 0.0, cfg.school_fence_height_m,
            plinth_h=cfg.school_fence_plinth_height_m,
            plinth_depth=0.24,
            pillars=True,
            pillar_spacing=cfg.school_fence_pillar_spacing_m,
        )
    stats["school_runs"] = len(school_runs)
    stats["school_m"] = sum(line.length for line in school_runs)

    # 3. Hedges detected in the imagery (real positions and shapes).
    hedge_geoms = []
    if imagery is not None and imagery.hedges:
        for index, hedge in enumerate(imagery.hedges):
            half = hedge.length_m / 2.0
            dx = math.cos(hedge.angle_rad) * half
            dy = math.sin(hedge.angle_rad) * half
            line = LineString(
                [
                    (hedge.east - dx, hedge.north - dy),
                    (hedge.east + dx, hedge.north + dy),
                ]
            )
            width = max(0.45, min(1.6, hedge.width_m))
            colour = cfg.colors["hedge"] if index % 3 else cfg.colors["hedge_alt"]
            _add_hedge(
                builder, line, 0.0,
                min(1.6, max(0.9, 0.75 + 0.35 * width)), width, colour,
            )
            hedge_geoms.append(Point(hedge.east, hedge.north).buffer(max(half, 0.5)))
            stats["detected_hedges"] += 1
            stats["detected_hedge_m"] += hedge.length_m

    # 4. Front-yard fences and hedges in front of set-back houses.
    yard_runs = _yard_fence_runs(
        data, road_network, buildings, footpath_geom, greenery_geom, cfg
    )
    for line, kind, factor in yard_runs:
        if kind == "hedge":
            # Detected hedges already cover the real hedge locations.
            if imagery is not None and imagery.hedges:
                continue
            colour = _scale(cfg.colors["hedge"] if factor < 1.0 else cfg.colors["hedge_alt"], factor)
            _add_hedge(
                builder, line, 0.0, cfg.hedge_height_m * (0.92 + 0.12 * (factor - 0.88) / 0.2),
                cfg.hedge_width_m, colour,
            )
            stats["yard_hedge"] += 1
        else:
            if hedge_geoms and any(geom.distance(line) < 1.2 for geom in hedge_geoms):
                continue
            colour = _scale(cfg.colors["fence_iron"], factor)
            post_colour = _scale(cfg.colors["fence_iron_light"], factor)
            _add_iron_fence(
                builder, line, cfg, 0.0, cfg.yard_fence_height_m,
                colour=colour, post_colour=post_colour,
            )
            stats["yard_iron"] += 1
        stats["yard_m"] += line.length
    return stats


# ---------------------------------------------------------------------------
# Chunked LOD emitters: the same trees, fences and sidewalks, written into
# per-cell builders for LOD 0/1/2 instead of one global mesh.
# ---------------------------------------------------------------------------


def _emit_tree(
    chunks,
    x: float,
    y: float,
    z: float,
    trunk_h: float,
    radius: float,
    canopy_colour,
    seed: int,
    cfg: Config,
) -> None:
    for lod in (0, 1, 2):
        builder = chunks.for_point("Trees", lod, x, y)
        add_tree_lod(
            builder,
            x,
            y,
            ground_z=z,
            trunk_height_m=trunk_h,
            canopy_radius_m=radius,
            canopy_colour=canopy_colour,
            seed=seed,
            lod=lod,
            cfg=cfg,
        )


def _tree_params(rng: random.Random, cfg):
    return rng.choice(cfg.tree_canopy_colors), rng.randrange(1 << 30)


def add_all_trees_chunked(
    chunks,
    data: OSMData,
    road_network: RoadNetwork,
    buildings: list,
    footpath_geom,
    greenery_geom,
    clip_box,
    cfg: Config,
    imagery=None,
) -> dict[str, int]:
    """Chunked counterpart of :func:`add_all_trees` (emits LOD 0, 1 and 2)."""
    rng = random.Random(cfg.tree_seed + 101)
    counts = {
        "park": 0, "mapped": 0, "tree_row": 0,
        "street": 0, "yard": 0, "detected": 0,
    }
    sidewalk_surface = road_network.sidewalk_surface
    road_surface = road_network.road_surface
    building_union = None
    if buildings:
        building_union = union_all([b.geometry for b in buildings])
    building_union_buffered = None
    if buildings:
        building_union_buffered = union_all(
            [b.geometry.buffer(0.6) for b in buildings]
        )

    def emit_standard(x, y, z, scale):
        trunk = rng.uniform(*cfg.tree_trunk_height_m) * scale
        radius = rng.uniform(*cfg.tree_canopy_radius_m) * scale
        colour, seed = _tree_params(rng, cfg)
        _emit_tree(chunks, x, y, z, trunk, radius, colour, seed, cfg)

    # 1. OSM-mapped tree nodes (authoritative positions).
    for tree in data.mapped_trees:
        point = Point(tree.x, tree.y)
        z = _ground_z_at(point, sidewalk_surface, greenery_geom, cfg)
        emit_standard(tree.x, tree.y, z, rng.uniform(0.95, 1.2))
        counts["mapped"] += 1
    # 2. OSM tree rows: evenly spaced trees, clear of roads and buildings.
    road_buffer = road_surface.buffer(0.2) if road_surface is not None else None
    for row in data.tree_rows:
        for line in _line_parts(row.geometry):
            length = line.length
            if length < 1.0:
                continue
            spacing = max(4.0, cfg.tree_spacing_m * 0.8)
            count = max(1, int(length / spacing))
            for index in range(count):
                s = (index + 0.5) * length / count
                p = line.interpolate(s)
                point = Point(p.x, p.y)
                if road_buffer is not None and road_buffer.contains(point):
                    continue
                if building_union is not None and building_union.distance(point) < 1.2:
                    continue
                z = _ground_z_at(point, sidewalk_surface, greenery_geom, cfg)
                emit_standard(p.x, p.y, z, rng.uniform(0.95, 1.2))
                counts["tree_row"] += 1

    # 3. Imagery-detected crowns replace the procedural scatter.
    if imagery is not None and imagery.trees:
        for tree in imagery.trees:
            point = Point(tree.east, tree.north)
            z = _ground_z_at(point, sidewalk_surface, greenery_geom, cfg)
            radius = max(1.2, min(5.0, tree.crown_radius_m))
            trunk = max(1.6, min(5.6, 0.9 + 0.9 * radius))
            trunk *= rng.uniform(0.92, 1.08)
            radius *= rng.uniform(0.95, 1.05)
            colour, seed = _tree_params(rng, cfg)
            _emit_tree(chunks, tree.east, tree.north, z, trunk, radius, colour, seed, cfg)
        counts["detected"] = len(imagery.trees)
        return counts

    # 4. Fallback: park scatter, street trees and schoolyard trees.
    if greenery_geom is not None:
        avoid_parts = []
        for geom in (road_surface, sidewalk_surface, footpath_geom):
            if geom is not None:
                avoid_parts.append(geom)
        if building_union_buffered is not None:
            avoid_parts.append(building_union_buffered)
        avoid_geom = polygonal(union_all(avoid_parts)) if avoid_parts else None
        counts["park"] = add_trees(None, greenery_geom, avoid_geom, cfg, emit=emit_standard)

    sidewalk_ok = sidewalk_surface.buffer(0.05) if sidewalk_surface is not None else None
    if sidewalk_ok is not None:
        crossings = [Point(c.x, c.y) for c in data.crossings]
        street_points = _street_tree_points(
            data, road_network, building_union, footpath_geom, sidewalk_ok,
            crossings, cfg, rng,
        )
        for x, y, z in street_points:
            trunk = rng.uniform(*cfg.street_tree_trunk_height_m)
            radius = rng.uniform(*cfg.street_tree_canopy_radius_m)
            colour, seed = _tree_params(rng, cfg)
            _emit_tree(chunks, x, y, z, trunk, radius, colour, seed, cfg)
        counts["street"] = len(street_points)

    if data.school_grounds is not None:
        cutters = []
        if buildings:
            cutters.extend(
                b.geometry.buffer(cfg.yard_tree_building_clearance_m) for b in buildings
            )
        if footpath_geom is not None:
            cutters.append(footpath_geom.buffer(1.3))
        if road_surface is not None:
            cutters.append(road_surface.buffer(2.0))
        if sidewalk_surface is not None:
            cutters.append(sidewalk_surface.buffer(1.5))
        if greenery_geom is not None:
            cutters.append(greenery_geom.buffer(0.5))
        cutters.append(
            data.school_grounds.boundary.buffer(cfg.yard_tree_edge_margin_m + 0.2)
        )
        yard_points = _yard_tree_points(data.school_grounds, cutters, cfg, rng)
        for x, y, z, scale in yard_points:
            emit_standard(x, y, z, scale)
        counts["yard"] = len(yard_points)

    return counts


def _add_simple_fence(
    builder: MeshBuilder,
    line: LineString,
    base_z: float,
    height: float,
    panel_depth: float,
    colour,
    plinth_h: float = 0.0,
    plinth_depth: float = 0.0,
    plinth_colour=None,
) -> None:
    """Far-LOD fence: plain panel boxes (plus optional plinth), no posts."""
    for a, b in zip(line.coords[:-1], line.coords[1:]):
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.04:
            continue
        if plinth_h > 0.0:
            base_colour = plinth_colour if plinth_colour is not None else colour
            _segment_box(
                builder, a, b, base_z, plinth_h, plinth_depth, base_colour,
                "stone", top_colour=_scale(base_colour, 1.12), extend=0.03,
            )
        _segment_box(
            builder, a, b, base_z + plinth_h, height - plinth_h, panel_depth,
            colour, "plain", top_colour=_scale(colour, 1.7), extend=0.02,
        )


def _fence_builders(chunks, line: LineString):
    p = line.interpolate(0.5, normalized=True)
    return (
        chunks.for_point("Fences", 0, p.x, p.y),
        chunks.for_point("Fences", 1, p.x, p.y),
    )


def add_fences_chunked(
    chunks,
    data: OSMData,
    road_network: RoadNetwork,
    buildings: list,
    school_building,
    footpath_geom,
    greenery_geom,
    clip_box,
    cfg: Config,
    imagery=None,
) -> dict[str, float]:
    """Chunked counterpart of :func:`add_fences` (emits LOD 0 and LOD 1)."""
    stats = {
        "mapped": 0, "mapped_m": 0.0,
        "school_runs": 0, "school_m": 0.0,
        "yard_iron": 0, "yard_hedge": 0, "yard_m": 0.0,
        "detected_hedges": 0, "detected_hedge_m": 0.0,
    }

    # 1. OSM-mapped barriers.
    for barrier in data.barriers:
        parts = _line_parts(barrier.geometry)
        if not parts:
            continue
        stats["mapped"] += 1
        for part in parts:
            stats["mapped_m"] += part.length
            b0, b1 = _fence_builders(chunks, part)
            if barrier.kind in {"hedge"}:
                _add_hedge(b0, part, 0.0, cfg.hedge_height_m, 0.8, cfg.colors["hedge"])
                _add_hedge(b1, part, 0.0, cfg.hedge_height_m, 0.8, cfg.colors["hedge"])
            elif barrier.kind in {"wall", "retaining_wall"}:
                _add_wall(b0, part, 0.0, 2.0, cfg)
                _add_wall(b1, part, 0.0, 2.0, cfg)
            else:
                _add_iron_fence(
                    b0, part, cfg, 0.0, cfg.fence_height_m,
                    post_spacing=cfg.yard_fence_post_spacing_m,
                )
                _add_simple_fence(
                    b1, part, 0.0, cfg.fence_height_m, 0.06, cfg.colors["fence_iron"]
                )

    # 2. School perimeter fence.
    school_runs = _school_fence_runs(
        data, road_network, buildings, school_building, footpath_geom, clip_box, cfg
    )
    for line in school_runs:
        b0, b1 = _fence_builders(chunks, line)
        _add_iron_fence(
            b0, line, cfg, 0.0, cfg.school_fence_height_m,
            plinth_h=cfg.school_fence_plinth_height_m,
            plinth_depth=0.24,
            pillars=True,
            pillar_spacing=cfg.school_fence_pillar_spacing_m,
        )
        _add_simple_fence(
            b1, line, 0.0, cfg.school_fence_height_m, 0.10,
            cfg.colors["fence_iron"],
            plinth_h=cfg.school_fence_plinth_height_m,
            plinth_depth=0.24,
            plinth_colour=cfg.colors["fence_plinth"],
        )
    stats["school_runs"] = len(school_runs)
    stats["school_m"] = sum(line.length for line in school_runs)

    # 3. Hedges detected in the imagery (real positions and shapes).
    hedge_geoms = []
    if imagery is not None and imagery.hedges:
        for index, hedge in enumerate(imagery.hedges):
            half = hedge.length_m / 2.0
            dx = math.cos(hedge.angle_rad) * half
            dy = math.sin(hedge.angle_rad) * half
            line = LineString(
                [
                    (hedge.east - dx, hedge.north - dy),
                    (hedge.east + dx, hedge.north + dy),
                ]
            )
            width = max(0.45, min(1.6, hedge.width_m))
            colour = cfg.colors["hedge"] if index % 3 else cfg.colors["hedge_alt"]
            height = min(1.6, max(0.9, 0.75 + 0.35 * width))
            for lod in (0, 1):
                builder = chunks.for_point("Fences", lod, hedge.east, hedge.north)
                _add_hedge(builder, line, 0.0, height, width, colour)
            hedge_geoms.append(Point(hedge.east, hedge.north).buffer(max(half, 0.5)))
            stats["detected_hedges"] += 1
            stats["detected_hedge_m"] += hedge.length_m

    # 4. Front-yard fences and hedges in front of set-back houses.
    yard_runs = _yard_fence_runs(
        data, road_network, buildings, footpath_geom, greenery_geom, cfg
    )
    for line, kind, factor in yard_runs:
        if kind == "hedge":
            if imagery is not None and imagery.hedges:
                continue
            colour = _scale(
                cfg.colors["hedge"] if factor < 1.0 else cfg.colors["hedge_alt"], factor
            )
            height = cfg.hedge_height_m * (0.92 + 0.12 * (factor - 0.88) / 0.2)
            mid = line.interpolate(0.5, normalized=True)
            for lod in (0, 1):
                builder = chunks.for_point("Fences", lod, mid.x, mid.y)
                _add_hedge(builder, line, 0.0, height, cfg.hedge_width_m, colour)
            stats["yard_hedge"] += 1
        else:
            if hedge_geoms and any(geom.distance(line) < 1.2 for geom in hedge_geoms):
                continue
            colour = _scale(cfg.colors["fence_iron"], factor)
            post_colour = _scale(cfg.colors["fence_iron_light"], factor)
            b0, b1 = _fence_builders(chunks, line)
            _add_iron_fence(
                b0, line, cfg, 0.0, cfg.yard_fence_height_m,
                colour=colour, post_colour=post_colour,
            )
            _add_simple_fence(b1, line, 0.0, cfg.yard_fence_height_m, 0.06, colour)
            stats["yard_iron"] += 1
        stats["yard_m"] += line.length
    return stats


def add_sidewalks_chunked(chunks, road_network: RoadNetwork, cfg: Config) -> dict[str, float]:
    """Sidewalk strips per cell: LOD0 raised with kerbs, LOD1 flat paving."""
    sidewalk = road_network.sidewalk_surface
    result = {"area_m2": 0.0, "kerb_area_m2": 0.0}
    if sidewalk is None:
        return result
    kerb = build_kerb_geometry(sidewalk, road_network.road_surface, cfg)
    grid = chunks.grid
    height = cfg.sidewalk_height_m
    side_colour = _scale(cfg.colors["sidewalk"], 0.72)
    for ix in range(grid.n):
        for iy in range(grid.n):
            x0, y0, x1, y1 = grid.bounds(ix, iy)
            strip = polygonal(clip_by_rect(sidewalk, x0, y0, x1, y1))
            if strip is None or strip.is_empty:
                continue
            b0 = chunks.for_cell("Sidewalks", 0, ix, iy)
            b0.add_extruded_geometry(
                strip, 0.0, height, cfg.colors["sidewalk"], "paving",
                side_colour=side_colour, side_tile="paving",
            )
            if kerb is not None and not kerb.is_empty:
                k = polygonal(clip_by_rect(kerb, x0, y0, x1, y1))
                if k is not None and not k.is_empty:
                    b0.add_flat_geometry(
                        k, height + cfg.kerb_raise_m, cfg.colors["kerb"], "stone"
                    )
                    result["kerb_area_m2"] += float(k.area)
            b1 = chunks.for_cell("Sidewalks", 1, ix, iy)
            b1.add_flat_geometry(strip, height, cfg.colors["sidewalk"], "paving")
            result["area_m2"] += float(strip.area)
    return result


__all__ = [
    "add_all_trees",
    "add_all_trees_chunked",
    "add_fences",
    "add_fences_chunked",
    "add_kerbs",
    "add_sidewalks_chunked",
    "build_kerb_geometry",
]
