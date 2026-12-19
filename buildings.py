"""Building footprint interpretation: heights, styles, roofs and the marker."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry

from config import Config
from fetch import BuildingFootprint, School
from mesh import iter_polygons, polygonal
from style import BuildingStyle, choose_style, is_inferred, load_overrides


@dataclass
class RoofSpec:
    """Roof description.

    kind:
      * ``flat``   - parapet and flat deck at the wall top.
      * ``gabled`` - exact two-plane gable over a near-rectangular footprint.
      * ``hipped`` - exact four-plane hip over a near-rectangular footprint.
      * ``loft``   - hipped/tent roof lofted from inset contours of any
                     footprint (concave wings, L-shapes, clipped buildings).
    """

    kind: str
    eave_height: float
    roof_height: float
    centre_x: float = 0.0
    centre_y: float = 0.0
    axis_x: float = 1.0
    axis_y: float = 0.0
    length: float = 0.0  # along the axis (roof rectangle, incl. overhang)
    width: float = 0.0  # across the axis
    overhang: float = 0.0
    inradius: float = 0.0  # loft distance at which full roof height is reached


@dataclass
class Building:
    osm_type: str
    osm_id: int
    tags: dict[str, str]
    geometry: Polygon | MultiPolygon
    area_m2: float
    levels: float
    height_m: float
    wall_height_m: float
    roof_height_m: float
    roof_shape: str
    roof: RoofSpec
    style: BuildingStyle
    height_source: str

    @property
    def key(self) -> str:
        return f"{self.osm_type}/{self.osm_id}"


@dataclass
class SchoolMarker:
    x: float
    y: float
    building: Building | None
    source: str


def _parse_number(value: str | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _obb(polygon: Polygon) -> dict[str, float] | None:
    """Minimum rotated rectangle of a polygon with its long-axis frame."""
    rectangle = polygon.minimum_rotated_rectangle
    if rectangle.is_empty:
        return None
    coords = list(rectangle.exterior.coords)
    unique = coords[:-1]
    if len(unique) != 4:
        return None
    edges: list[tuple[float, tuple[float, float], tuple[float, float]]] = []
    for index in range(4):
        p0 = unique[index]
        p1 = unique[(index + 1) % 4]
        edges.append((math.hypot(p1[0] - p0[0], p1[1] - p0[1]), p0, p1))
    edges.sort(key=lambda item: item[0], reverse=True)
    long_length, long_start, long_end = edges[0]
    short_length = edges[-1][0]
    if long_length <= 0 or short_length <= 0:
        return None
    centre = rectangle.centroid
    return {
        "centre_x": centre.x,
        "centre_y": centre.y,
        "axis_x": (long_end[0] - long_start[0]) / long_length,
        "axis_y": (long_end[1] - long_start[1]) / long_length,
        "length": long_length,
        "width": short_length,
        "ratio": polygon.area / (long_length * short_length),
    }


def _inradius(geom: BaseGeometry) -> float:
    """Approximate largest distance from the boundary (erosion radius)."""
    area = geom.area
    if area <= 0:
        return 0.0
    low, high = 0.0, math.sqrt(area) + 0.5
    for _ in range(22):
        mid = 0.5 * (low + high)
        try:
            eroded = geom.buffer(
                -mid, join_style="mitre", mitre_limit=2.0, quad_segs=2
            )
        except Exception:
            high = mid
            continue
        inside = polygonal(eroded)
        if inside is not None and inside.area > 0.05:
            low = mid
        else:
            high = mid
    return max(low, 0.0)


def _build_roof(
    style: BuildingStyle,
    geometry: Polygon | MultiPolygon,
    total_height: float,
    cfg: Config,
) -> tuple[RoofSpec, float, float, str]:
    polygons = list(iter_polygons(geometry))
    single = len(polygons) == 1
    main = polygons[0] if polygons else None
    obb = _obb(main) if single and main is not None else None
    if obb is not None:
        centre_x, centre_y = obb["centre_x"], obb["centre_y"]
        axis_x, axis_y = obb["axis_x"], obb["axis_y"]
    else:
        centroid = geometry.centroid if not geometry.is_empty else Point(0.0, 0.0)
        centre_x, centre_y, axis_x, axis_y = centroid.x, centroid.y, 1.0, 0.0

    desired = style.roof_shape
    if desired not in {"flat", "gabled", "hipped"}:
        desired = "hipped"

    def flat() -> tuple[RoofSpec, float, float, str]:
        return (
            RoofSpec(
                "flat", total_height, 0.0, centre_x, centre_y, axis_x, axis_y
            ),
            total_height,
            0.0,
            "flat",
        )

    if desired == "flat":
        return flat()

    style_roof_h = style.roof_height_m
    if style_roof_h is None:
        style_roof_h = (
            cfg.gabled_roof_height_m if desired == "gabled" else cfg.hipped_roof_height_m
        )
    # Keep a sensible wall below the roof even for low default heights.
    min_wall = min(cfg.min_wall_height_m, total_height * 0.55)
    max_roof_h = total_height - min_wall
    if max_roof_h < 0.6:
        return flat()
    roof_h = max(0.6, min(float(style_roof_h), max_roof_h))
    wall_h = total_height - roof_h

    sides_ok = obb is not None and min(obb["length"], obb["width"]) >= cfg.min_roof_side_m
    hole_free = single and main is not None and not main.interiors
    # Footprints cut by the map edge must not get a rotated-rectangle roof:
    # the OBB would spill well outside the clipped footprint.  They use the
    # loft roof instead, which strictly follows the clipped outline.
    edge = cfg.radius_m - 0.02
    minx, miny, maxx, maxy = geometry.bounds
    touches_edge = minx <= -edge or miny <= -edge or maxx >= edge or maxy >= edge

    if (
        desired == "gabled"
        and sides_ok
        and hole_free
        and not touches_edge
        and obb is not None
        and obb["ratio"] >= cfg.gable_min_rectangularity
    ):
        roof = RoofSpec(
            "gabled",
            wall_h,
            roof_h,
            centre_x,
            centre_y,
            axis_x,
            axis_y,
            obb["length"],
            obb["width"],
            0.0,
            0.0,
        )
        return roof, wall_h, roof_h, "gabled"

    if (
        desired == "hipped"
        and sides_ok
        and hole_free
        and not touches_edge
        and obb is not None
        and obb["ratio"] >= cfg.hipped_min_rectangularity
    ):
        overhang = cfg.roof_overhang_m
        roof = RoofSpec(
            "hipped",
            wall_h,
            roof_h,
            centre_x,
            centre_y,
            axis_x,
            axis_y,
            obb["length"] + 2.0 * overhang,
            obb["width"] + 2.0 * overhang,
            overhang,
            0.5 * obb["width"],
        )
        return roof, wall_h, roof_h, "hipped"

    # General footprint: lofted hipped roof following the real outline.
    inradius = _inradius(geometry)
    if inradius < 0.35:
        return flat()
    roof = RoofSpec(
        "loft",
        wall_h,
        roof_h,
        centre_x,
        centre_y,
        axis_x,
        axis_y,
        0.0,
        0.0,
        0.0,
        inradius,
    )
    return roof, wall_h, roof_h, "loft"


def _building_from_footprint(footprint: BuildingFootprint, cfg: Config) -> Building:
    tags = footprint.tags
    levels_value = _parse_number(tags.get("building:levels"))
    height_value = _parse_number(tags.get("height"))
    roof_levels = _parse_number(tags.get("roof:levels")) or 0.0

    if levels_value is None:
        levels = cfg.default_building_levels + max(0.0, roof_levels)
        levels_source = "default"
    else:
        levels = max(0.0, levels_value) + max(0.0, roof_levels)
        levels_source = "tag"

    if height_value is not None and height_value > 0:
        total_height = height_value
        height_source = "height tag"
    else:
        total_height = levels * cfg.meters_per_level
        height_source = "levels" if levels_source == "tag" else "default"

    total_height = max(
        cfg.min_building_height_m,
        min(total_height, cfg.max_building_height_m),
    )

    building_key = f"{footprint.osm_type}/{footprint.osm_id}"
    style = choose_style(
        building_key, tags, footprint.geometry.area, levels, cfg
    )
    roof, wall_height, roof_height, roof_kind = _build_roof(
        style, footprint.geometry, total_height, cfg
    )

    return Building(
        osm_type=footprint.osm_type,
        osm_id=footprint.osm_id,
        tags=tags,
        geometry=footprint.geometry,
        area_m2=footprint.geometry.area,
        levels=levels,
        height_m=total_height,
        wall_height_m=wall_height,
        roof_height_m=roof_height,
        roof_shape=roof_kind,
        roof=roof,
        style=style,
        height_source=height_source,
    )


def build_buildings(
    footprints: list[BuildingFootprint], cfg: Config
) -> list[Building]:
    buildings = [_building_from_footprint(f, cfg) for f in footprints]
    if not buildings:
        print("Buildings: none found")
        return buildings

    heights = [b.height_m for b in buildings]
    sources = Counter(b.height_source for b in buildings)
    roofs = Counter(b.roof.kind for b in buildings)
    styles = Counter(b.style.style for b in buildings)
    confidence = Counter(b.style.confidence for b in buildings)
    overrides = load_overrides(cfg)
    curated = sum(1 for b in buildings if b.key in overrides)
    inferred = sum(1 for b in buildings if is_inferred(b.style) and b.key not in overrides)

    print(
        f"Buildings: {len(buildings)}, heights {min(heights):.1f}-"
        f"{max(heights):.1f} m (median {sorted(heights)[len(heights) // 2]:.1f} m)"
    )
    print(f"  height sources: {dict(sources)}")
    print(f"  roofs: {dict(roofs)}")
    print(
        f"  styles: {curated} curated overrides + {inferred} rule-inferred "
        f"({dict(sorted(styles.items()))})"
    )
    print(f"  style confidence: {dict(confidence)}")
    default_count = sources.get("default", 0)
    if default_count:
        print(
            f"  note: {default_count} buildings have neither height nor "
            f"building:levels and use the default "
            f"{cfg.default_building_levels:g} levels "
            f"({cfg.default_building_levels * cfg.meters_per_level:g} m)"
        )
    # Flag potentially questionable OSM data instead of silently hiding it.
    for building in buildings:
        if building.area_m2 < 4.0 and building.height_m > 12.0:
            print(
                f"  warning: {building.key} has a {building.area_m2:.1f} m2 "
                f"footprint but is modelled {building.height_m:.0f} m tall "
                "(levels/height tags look questionable in OSM)"
            )
    return buildings


def find_school_marker(
    buildings: list[Building],
    school_grounds: Polygon | MultiPolygon | None,
    school: School,
    cfg: Config,
) -> SchoolMarker:
    candidates: list[Building] = []
    grounds_buffer: BaseGeometry | None = None
    if school_grounds is not None:
        grounds_buffer = school_grounds.buffer(5.0)

    for building in buildings:
        building_type = building.tags.get("building", "").lower()
        is_school = (
            building_type in {"school", "college", "university", "faculty"}
            or building.tags.get("amenity", "").lower() == "school"
        )
        if not is_school:
            continue
        if grounds_buffer is not None and not grounds_buffer.intersects(
            building.geometry
        ):
            continue
        candidates.append(building)

    chosen: Building | None = None
    source = "school building"
    if candidates:
        chosen = max(candidates, key=lambda b: b.area_m2)
    else:
        # Last-resort fallback: nearest building to the geocoded point, but
        # clearly tell the user rather than pretending it is certain.
        if buildings:
            chosen = min(
                buildings,
                key=lambda b: b.geometry.centroid.distance(Point(0.0, 0.0)),
            )
            source = "nearest building (no school-tagged building found)"
            print(
                f"  warning: no school-tagged building found near "
                f"{school.display_name}; marker is on the nearest building to "
                "the geocoded point"
            )
        else:
            source = "geocoded point (no buildings found)"
            print("  warning: no buildings found; marker is at the geocoded point")

    if chosen is not None:
        point = chosen.geometry.centroid
        if not chosen.geometry.covers(point):
            # A concave/multi-part footprint can have its centroid outside.
            point = chosen.geometry.representative_point()
        print(
            f"School marker: OSM {chosen.osm_type}/{chosen.osm_id}, "
            f"{chosen.height_m:.1f} m tall, area {chosen.area_m2:.0f} m2 "
            f"({source})"
        )
    else:
        point = Point(0.0, 0.0)
        print(f"School marker: geocoded point ({source})")

    offset_x, offset_y = cfg.school_marker_offset_m
    return SchoolMarker(
        x=point.x + offset_x,
        y=point.y + offset_y,
        building=chosen,
        source=source,
    )
