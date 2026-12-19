"""Road and sidewalk surface generation."""

from __future__ import annotations

from dataclasses import dataclass

from shapely import union_all
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry

from config import Config
from fetch import Road


@dataclass
class RoadNetwork:
    road_surface: Polygon | MultiPolygon | None
    sidewalk_surface: Polygon | MultiPolygon | None
    road_count: int
    road_length_m: float
    road_area_m2: float
    sidewalk_area_m2: float
    min_width_m: float
    max_width_m: float


def _as_polygonal(geom: BaseGeometry | None) -> Polygon | MultiPolygon | None:
    if geom is None or geom.is_empty:
        return None
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    if hasattr(geom, "geoms"):
        polygons = [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
        if not polygons:
            return None
        return MultiPolygon(polygons) if len(polygons) > 1 else polygons[0]
    return None


def _sidewalk_strip(
    road: Road, side: str, width: float, quad_segs: int = 8
) -> BaseGeometry | None:
    if width <= 0:
        return None
    half_width = road.width / 2.0
    offset = half_width + width

    if side == "left":
        outer = road.geometry.buffer(
            offset,
            single_sided=True,
            cap_style="flat",
            join_style="round",
            quad_segs=quad_segs,
        )
    else:
        outer = road.geometry.buffer(
            -offset,
            single_sided=True,
            cap_style="flat",
            join_style="round",
            quad_segs=quad_segs,
        )

    inner = road.geometry.buffer(
        half_width,
        cap_style="round",
        join_style="round",
        quad_segs=quad_segs,
    )
    strip = outer.difference(inner)
    return None if strip.is_empty else strip


def build_road_network(
    roads: list[Road], cfg: Config
) -> RoadNetwork:
    clip_box = box(-cfg.radius_m, -cfg.radius_m, cfg.radius_m, cfg.radius_m)
    road_buffers: list[BaseGeometry] = []
    sidewalk_strips: list[BaseGeometry] = []
    total_length = 0.0
    widths: list[float] = []

    for road in roads:
        if road.width <= 0 or road.geometry.length <= 0:
            continue
        widths.append(road.width)
        total_length += road.geometry.length
        half_width = road.width / 2.0
        road_buffers.append(
            road.geometry.buffer(
                half_width,
                cap_style="round",
                join_style="round",
                quad_segs=8,
            )
        )

        if road.sidewalk_left_width > 0:
            strip = _sidewalk_strip(road, "left", road.sidewalk_left_width)
            if strip is not None:
                sidewalk_strips.append(strip)
        if road.sidewalk_right_width > 0:
            strip = _sidewalk_strip(road, "right", road.sidewalk_right_width)
            if strip is not None:
                sidewalk_strips.append(strip)

    if not road_buffers:
        return RoadNetwork(None, None, 0, 0.0, 0.0, 0.0, 0.0, 0.0)

    road_surface = _as_polygonal(union_all(road_buffers).intersection(clip_box))
    sidewalk_surface: Polygon | MultiPolygon | None = None

    if sidewalk_strips:
        sidewalk_union = union_all(sidewalk_strips)
        # Subtract the whole road network, not only each individual road, so
        # sidewalks never cross an intersection.
        if road_surface is not None:
            sidewalk_union = sidewalk_union.difference(road_surface)
        sidewalk_surface = _as_polygonal(
            sidewalk_union.intersection(clip_box)
        )

    road_area = road_surface.area if road_surface is not None else 0.0
    sidewalk_area = (
        sidewalk_surface.area if sidewalk_surface is not None else 0.0
    )

    overlap = 0.0
    if road_surface is not None and sidewalk_surface is not None:
        overlap = road_surface.intersection(sidewalk_surface).area

    print(
        "Roads: "
        f"{len(widths)} segments, {total_length / 1000.0:.2f} km, "
        f"{road_area:.0f} m2 surface, {sidewalk_area:.0f} m2 sidewalks"
    )
    if widths:
        print(f"  road widths: {min(widths):.1f}-{max(widths):.1f} m")
    print(f"  road/sidewalk overlap: {overlap:.3f} m2")
    if road_surface is not None and not road_surface.is_valid:
        print("  warning: road union is not valid")
    if sidewalk_surface is not None and not sidewalk_surface.is_valid:
        print("  warning: sidewalk union is not valid")

    return RoadNetwork(
        road_surface=road_surface,
        sidewalk_surface=sidewalk_surface,
        road_count=len(widths),
        road_length_m=total_length,
        road_area_m2=road_area,
        sidewalk_area_m2=sidewalk_area,
        min_width_m=min(widths) if widths else 0.0,
        max_width_m=max(widths) if widths else 0.0,
    )
