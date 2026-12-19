"""Geocoding, OSM download and OSM element parsing.

The pipeline deliberately uses only standard OSM tags.  Nothing here invents
buildings or roads that are not in OSM; malformed/missing elements are reported
to the console instead.
"""

from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.validation import make_valid

from config import Config

EARTH_RADIUS_M = 6_378_137.0
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

DRIVABLE_HIGHWAYS = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
    "unclassified",
    "residential",
    "living_street",
    "service",
    "road",
    "pedestrian",
    "track",
    "busway",
}

WATER_NATURAL = {"water", "bay", "strait"}
GREEN_NATURAL = {"wood", "scrub", "grassland", "heath"}
GREEN_LANDUSE = {
    "grass",
    "forest",
    "meadow",
    "recreation_ground",
    "village_green",
    "cemetery",
    "orchard",
    "vineyard",
}
GREEN_LEISURE = {
    "park",
    "garden",
    "playground",
    "pitch",
    "recreation_ground",
    "nature_reserve",
}

# Linear barriers mapped in OSM.  Closed ways carrying one of these tags are
# linear barriers (not filled areas), so they are exported as fence lines.
BARRIER_KINDS = {
    "fence",
    "wall",
    "hedge",
    "retaining_wall",
    "guard_rail",
    "railing",
}
# Overpass expression for the extra street-level detail layers.  Kept in one
# place so the cache can detect when the download query has changed.
_DETAIL_QUERY = """
  nwr["natural"~"^(tree|tree_row|shrubbery|hedge)$"]({bbox});
  nwr["barrier"~"^(fence|wall|hedge|railing|guard_rail|retaining_wall)$"]({bbox});
""".strip()


@dataclass
class MappedTree:
    osm_type: str
    osm_id: int
    x: float
    y: float
    tags: dict[str, str]


@dataclass
class MappedTreeRow:
    osm_id: int
    geometry: LineString
    tags: dict[str, str]


@dataclass
class Barrier:
    osm_type: str
    osm_id: int
    kind: str  # fence, wall, hedge, railing, guard_rail, retaining_wall
    geometry: LineString | MultiLineString
    tags: dict[str, str]


@dataclass
class School:
    lat: float
    lon: float
    display_name: str
    osm_type: str
    osm_id: int
    raw: dict[str, Any]


@dataclass
class Projection:
    """Local east/north tangent-plane projection in metres."""

    lat0: float
    lon0: float

    def to_xy(self, lat: float, lon: float) -> tuple[float, float]:
        x = math.radians(lon - self.lon0) * EARTH_RADIUS_M * math.cos(
            math.radians(self.lat0)
        )
        y = math.radians(lat - self.lat0) * EARTH_RADIUS_M
        return x, y

    def to_latlon(self, x: float, y: float) -> tuple[float, float]:
        lat = self.lat0 + math.degrees(y / EARTH_RADIUS_M)
        lon = self.lon0 + math.degrees(
            x / (EARTH_RADIUS_M * math.cos(math.radians(self.lat0)))
        )
        return lat, lon


@dataclass
class Road:
    osm_type: str
    osm_id: int
    highway: str
    tags: dict[str, str]
    geometry: LineString
    width: float
    sidewalk_left_width: float
    sidewalk_right_width: float


@dataclass
class Pathway:
    osm_type: str
    osm_id: int
    kind: str  # footway, cycleway, pedestrian, steps, path, bridleway
    tags: dict[str, str]
    geometry: LineString
    width_m: float


@dataclass
class Crossing:
    osm_id: int
    x: float
    y: float
    tags: dict[str, str]


@dataclass
class BuildingFootprint:
    osm_type: str
    osm_id: int
    tags: dict[str, str]
    geometry: Polygon | MultiPolygon


@dataclass
class Area:
    osm_type: str
    osm_id: int
    category: str  # "greenery" or "water"
    tags: dict[str, str]
    geometry: Polygon | MultiPolygon


@dataclass
class OSMData:
    school: School
    projection: Projection
    bbox: tuple[float, float, float, float]  # south, west, north, east
    radius_m: float
    roads: list[Road]
    pathways: list[Pathway]
    crossings: list[Crossing]
    buildings: list[BuildingFootprint]
    areas: list[Area]
    school_grounds: Polygon | MultiPolygon | None
    elements: list[dict[str, Any]]
    mapped_trees: list[MappedTree] = field(default_factory=list)
    tree_rows: list[MappedTreeRow] = field(default_factory=list)
    barriers: list[Barrier] = field(default_factory=list)


def _normalise(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _json_load(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _json_dump(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


def _select_school(results: list[dict[str, Any]], query: str) -> dict[str, Any]:
    wanted_name = "tudor vianu"
    # Nominatim may answer in English or Romanian depending on its data and
    # language negotiation, so accept either spelling of the city.
    wanted_cities = ("bucuresti", "bucharest")

    candidates: list[dict[str, Any]] = []
    for item in results:
        display_name = item.get("display_name", "")
        name = item.get("name") or display_name
        category = item.get("category", "")
        place_type = item.get("type", "")
        address = item.get("address") or {}
        city_check = " ".join(
            [display_name, str(address.get("city", "")), str(address.get("state", ""))]
        )
        if category != "amenity" or place_type not in {"school", "college", "university"}:
            continue
        country_code = str(address.get("country_code", "")).lower()
        if country_code and country_code != "ro":
            continue
        if wanted_name not in _normalise(name) and wanted_name not in _normalise(
            display_name
        ):
            continue
        if not any(city in _normalise(city_check) for city in wanted_cities):
            continue
        candidates.append(item)

    if not candidates:
        summary = [
            {
                "name": r.get("name"),
                "display_name": r.get("display_name"),
                "category": r.get("category"),
                "type": r.get("type"),
            }
            for r in results
        ]
        raise RuntimeError(
            "Nominatim did not return a verified Tudor Vianu school result. "
            f"Query was {query!r}. Candidates: {summary}"
        )

    # Prefer an actual school object.  Nominatim normally returns one result.
    candidates.sort(key=lambda r: (r.get("type") != "school", r.get("place_rank", 99)))
    chosen = candidates[0]
    chosen_name = chosen.get("name") or chosen.get("display_name", "")
    if "tudor vianu" not in _normalise(chosen_name):
        raise RuntimeError(f"Unexpected Nominatim result: {chosen}")
    chosen_display = _normalise(chosen.get("display_name", ""))
    if not any(city in chosen_display for city in wanted_cities):
        raise RuntimeError(f"Geocoded school is not in Bucharest: {chosen}")
    if not (44.30 <= float(chosen["lat"]) <= 44.60):
        raise RuntimeError(f"Geocoded school latitude is outside Bucharest: {chosen}")
    if not (25.90 <= float(chosen["lon"]) <= 26.30):
        raise RuntimeError(f"Geocoded school longitude is outside Bucharest: {chosen}")
    return chosen


def geocode_school(cfg: Config, refresh: bool = False) -> School:
    cache_path = cfg.data_dir / "geocode.json"
    results: list[dict[str, Any]] | None = None

    if cache_path.exists() and not refresh:
        cached = _json_load(cache_path)
        if cached.get("query") == cfg.nominatim_query:
            results = cached.get("results", [])
            print(f"Using cached Nominatim result: {cache_path}")

    if results is None:
        params = {
            "q": cfg.nominatim_query,
            "format": "jsonv2",
            "addressdetails": 1,
            "extratags": 1,
            "namedetails": 1,
            "limit": 10,
        }
        headers = {"User-Agent": cfg.user_agent, "Accept-Language": "en"}
        print(f"Geocoding with Nominatim: {cfg.nominatim_query}")
        response = requests.get(
            NOMINATIM_URL, params=params, headers=headers, timeout=(10, 30)
        )
        response.raise_for_status()
        results = response.json()
        _json_dump(
            cache_path,
            {
                "query": cfg.nominatim_query,
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "results": results,
            },
        )

    chosen = _select_school(results, cfg.nominatim_query)
    school = School(
        lat=float(chosen["lat"]),
        lon=float(chosen["lon"]),
        display_name=chosen["display_name"],
        osm_type=chosen["osm_type"],
        osm_id=int(chosen["osm_id"]),
        raw=chosen,
    )
    print(f"Verified school: {school.display_name}")
    print(
        f"  OSM {school.osm_type}/{school.osm_id}, "
        f"lat={school.lat:.7f}, lon={school.lon:.7f}"
    )
    return school


def bbox_from_center(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    dlat = radius_m / 111_320.0
    dlon = radius_m / (111_320.0 * math.cos(math.radians(lat)))
    return (lat - dlat, lon - dlon, lat + dlat, lon + dlon)


def _overpass_query(bbox: tuple[float, float, float, float], timeout_s: int) -> str:
    south, west, north, east = bbox
    bbox_text = f"{south:.7f},{west:.7f},{north:.7f},{east:.7f}"
    detail = _DETAIL_QUERY.format(bbox=bbox_text)
    return f"""
[out:json][timeout:{timeout_s}];
(
  nwr["building"]({bbox_text});
  nwr["highway"]({bbox_text});
  nwr["amenity"="school"]({bbox_text});
  nwr["natural"="water"]({bbox_text});
  nwr["waterway"="riverbank"]({bbox_text});
  nwr["landuse"="reservoir"]({bbox_text});
  nwr["leisure"~"^(park|garden|playground|pitch|recreation_ground|nature_reserve)$"]({bbox_text});
  nwr["landuse"~"^(grass|forest|meadow|recreation_ground|village_green|cemetery|orchard|vineyard)$"]({bbox_text});
  nwr["natural"~"^(wood|scrub|grassland|heath)$"]({bbox_text});
  {detail}
);
out body geom;
""".strip()


def fetch_osm(
    cfg: Config,
    school: School,
    bbox: tuple[float, float, float, float],
    refresh: bool = False,
) -> list[dict[str, Any]]:
    cache_path = cfg.data_dir / "osm.json"

    if cache_path.exists() and not refresh:
        cached = _json_load(cache_path)
        cached_bbox = cached.get("bbox") or []
        same_bbox = len(cached_bbox) == 4 and all(
            abs(float(a) - float(b)) < 1e-9 for a, b in zip(cached_bbox, bbox)
        )
        same_area = (
            abs(float(cached.get("radius_m", -1)) - cfg.radius_m) < 0.01
            and cached.get("school_osm") == f"{school.osm_type}/{school.osm_id}"
            and same_bbox
        )
        query = _overpass_query(bbox, cfg.overpass_timeout_s)
        # Re-download automatically when the set of requested OSM tags grows
        # (for example when new detail layers such as trees or fences are
        # added), so an old cache never silently misses the new elements.
        same_query = str(cached.get("query", "")).strip() == query.strip()
        if same_area and same_query and cached.get("elements"):
            print(f"Using cached OSM data: {cache_path}")
            return cached["elements"]
        if same_area and not same_query:
            print("Cached OSM data predates the current detail query; downloading again.")
        else:
            print("Cached OSM data does not match this area; downloading again.")

    query = _overpass_query(bbox, cfg.overpass_timeout_s)
    headers = {"User-Agent": cfg.user_agent}
    last_error: Exception | None = None

    for endpoint in cfg.overpass_endpoints:
        print(f"Downloading OSM data from {endpoint}")
        try:
            response = requests.post(
                endpoint,
                data={"data": query},
                headers=headers,
                timeout=(15, cfg.request_timeout_s),
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:  # network, JSON, or HTTP error
            last_error = exc
            print(f"  failed: {exc}")
            time.sleep(1.0)
            continue

        remark = str(payload.get("remark", ""))
        if remark and ("error" in remark.lower() or "timed out" in remark.lower()):
            last_error = RuntimeError(f"Overpass remark: {remark}")
            print(f"  failed: {remark}")
            continue

        elements = payload.get("elements")
        if not isinstance(elements, list) or not elements:
            last_error = RuntimeError("Overpass returned no elements")
            print("  failed: empty Overpass response")
            continue

        found_school = any(
            e.get("type") == school.osm_type and int(e.get("id", -1)) == school.osm_id
            for e in elements
        )
        if not found_school:
            last_error = RuntimeError(
                "Overpass response does not contain the geocoded school object"
            )
            print("  failed: geocoded school object missing from response")
            continue

        _json_dump(
            cache_path,
            {
                "radius_m": cfg.radius_m,
                "school_osm": f"{school.osm_type}/{school.osm_id}",
                "bbox": list(bbox),
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "endpoint": endpoint,
                "query": query,
                "elements": elements,
            },
        )
        print(f"  received {len(elements)} OSM elements")
        return elements

    raise RuntimeError(f"All Overpass endpoints failed. Last error: {last_error}")


def _project_coords(
    coords: list[dict[str, Any]], projection: Projection
) -> list[tuple[float, float]]:
    return [(projection.to_xy(float(p["lat"]), float(p["lon"]))) for p in coords]


def _way_geometry(
    element: dict[str, Any], projection: Projection
) -> LineString | None:
    coords = element.get("geometry") or []
    if len(coords) < 2:
        return None
    points = _project_coords(coords, projection)
    if len(points) < 2:
        return None
    return LineString(points)


def _polygonal_parts(geom: BaseGeometry | None) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area > 0 else []
    if isinstance(geom, MultiPolygon):
        return [p for p in geom.geoms if p.area > 0]
    if hasattr(geom, "geoms"):
        parts: list[Polygon] = []
        for child in geom.geoms:
            parts.extend(_polygonal_parts(child))
        return parts
    return []


def _clean_polygon(geom: BaseGeometry) -> list[Polygon]:
    if geom.is_empty:
        return []
    if not geom.is_valid:
        geom = make_valid(geom)
    return [p for p in _polygonal_parts(geom) if p.area >= 1.0]


def _close_enough(a: tuple[float, float], b: tuple[float, float], tol: float = 0.05) -> bool:
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def _stitch_rings(
    segments: list[list[tuple[float, float]]], osm_id: int
) -> list[list[tuple[float, float]]]:
    """Join multipolygon member ways into closed rings."""
    pending = [list(seg) for seg in segments if len(seg) >= 2]
    rings: list[list[tuple[float, float]]] = []

    while pending:
        ring = pending.pop(0)
        if _close_enough(ring[0], ring[-1]):
            rings.append(ring)
            continue

        while not _close_enough(ring[0], ring[-1]):
            endpoint = ring[-1]
            match_index: int | None = None
            reverse = False
            for index, segment in enumerate(pending):
                if _close_enough(endpoint, segment[0]):
                    match_index = index
                    break
                if _close_enough(endpoint, segment[-1]):
                    match_index = index
                    reverse = True
                    break
            if match_index is None:
                break
            segment = pending.pop(match_index)
            if reverse:
                segment = list(reversed(segment))
            ring.extend(segment[1:])

        if _close_enough(ring[0], ring[-1]) and len(ring) >= 4:
            rings.append(ring)
        else:
            print(
                f"  warning: relation {osm_id} has an open ring; "
                "that part will be skipped"
            )
    return rings


def _relation_polygons(
    element: dict[str, Any], projection: Projection
) -> list[Polygon]:
    outer_segments: list[list[tuple[float, float]]] = []
    inner_segments: list[list[tuple[float, float]]] = []

    for member in element.get("members", []):
        if member.get("type") != "way":
            continue
        geometry = member.get("geometry") or []
        if len(geometry) < 2:
            continue
        points = _project_coords(geometry, projection)
        role = (member.get("role") or "outer").lower()
        if role == "inner":
            inner_segments.append(points)
        elif role == "outer":
            outer_segments.append(points)

    if not outer_segments:
        return []

    osm_id = int(element.get("id", -1))
    shells = _stitch_rings(outer_segments, osm_id)
    holes = _stitch_rings(inner_segments, osm_id)
    if not shells:
        return []

    shell_polygons = [Polygon(shell) for shell in shells]
    holes_by_shell: list[list[list[tuple[float, float]]]] = [
        [] for _ in shell_polygons
    ]
    for hole in holes:
        hole_poly = Polygon(hole)
        point = hole_poly.representative_point()
        for index, shell_poly in enumerate(shell_polygons):
            if shell_poly.covers(point):
                holes_by_shell[index].append(hole)
                break
        else:
            print(f"  warning: relation {osm_id} has a hole outside its shell")

    result: list[Polygon] = []
    for shell, shell_holes in zip(shells, holes_by_shell):
        polygon = Polygon(shell, shell_holes)
        result.extend(_clean_polygon(polygon))
    return result


def _element_polygons(
    element: dict[str, Any], projection: Projection
) -> list[Polygon]:
    element_type = element.get("type")
    if element_type == "way":
        geometry = _way_geometry(element, projection)
        if geometry is None or not geometry.is_closed:
            return []
        return _clean_polygon(Polygon(geometry.coords))
    if element_type == "relation":
        return _relation_polygons(element, projection)
    return []


def _clip_polygons(
    polygons: list[Polygon], clip_box: Polygon
) -> list[Polygon]:
    clipped: list[Polygon] = []
    for polygon in polygons:
        if polygon.intersects(clip_box):
            clipped.extend(_clean_polygon(polygon.intersection(clip_box)))
    return clipped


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


def _road_width(tags: dict[str, str], highway: str, cfg: Config) -> float:
    width = _parse_number(tags.get("width"))
    if width is None:
        lanes = _parse_number(tags.get("lanes"))
        if lanes is not None and 0 < lanes <= 16:
            width = lanes * cfg.lane_width_m
        else:
            width = cfg.default_road_widths_m.get(highway, 6.0)
    return max(2.5, min(float(width), 30.0))


def _sidewalk_settings(
    tags: dict[str, str], cfg: Config
) -> tuple[float, float]:
    value = tags.get("sidewalk", "").strip().lower()

    if value in {"no", "none"}:
        left = right = False
    elif value == "left":
        left, right = True, False
    elif value == "right":
        left, right = False, True
    elif value in {"both", "yes", "separate"}:
        left = right = True
    elif value:
        left = right = True
    else:
        left = tags.get("sidewalk:left", "yes").strip().lower() not in {"no", "none"}
        right = tags.get("sidewalk:right", "yes").strip().lower() not in {"no", "none"}

    common_width = _parse_number(tags.get("sidewalk:width"))
    left_width = _parse_number(tags.get("sidewalk:left:width")) or common_width
    right_width = _parse_number(tags.get("sidewalk:right:width")) or common_width

    def clamp_width(width: float | None) -> float:
        if width is None:
            width = cfg.default_sidewalk_width_m
        return max(
            cfg.min_sidewalk_width_m,
            min(float(width), cfg.max_sidewalk_width_m),
        )

    return (
        clamp_width(left_width) if left else 0.0,
        clamp_width(right_width) if right else 0.0,
    )


def _extract_roads(
    elements: list[dict[str, Any]],
    projection: Projection,
    clip_box: Polygon,
    cfg: Config,
) -> list[Road]:
    roads: list[Road] = []
    skipped_areas = 0

    for element in elements:
        if element.get("type") != "way":
            continue
        tags = element.get("tags") or {}
        highway = tags.get("highway", "").strip().lower()
        if highway not in DRIVABLE_HIGHWAYS:
            continue
        if tags.get("area", "").strip().lower() == "yes":
            skipped_areas += 1
            continue
        geometry = _way_geometry(element, projection)
        if geometry is None:
            continue
        clipped = geometry.intersection(clip_box)
        if clipped.is_empty:
            continue

        pieces: list[LineString] = []
        if isinstance(clipped, LineString):
            pieces = [clipped]
        elif isinstance(clipped, MultiLineString):
            pieces = [line for line in clipped.geoms if line.length > 0.1]

        left_width, right_width = _sidewalk_settings(tags, cfg)
        for piece in pieces:
            if piece.length < 0.1:
                continue
            roads.append(
                Road(
                    osm_type="way",
                    osm_id=int(element["id"]),
                    highway=highway,
                    tags=tags,
                    geometry=piece,
                    width=_road_width(tags, highway, cfg),
                    sidewalk_left_width=left_width,
                    sidewalk_right_width=right_width,
                )
            )

    if skipped_areas:
        print(f"  skipped {skipped_areas} highway area features (area=yes)")
    return roads


PATHWAY_HIGHWAYS = {"footway", "cycleway", "pedestrian", "steps", "path", "bridleway"}


def _pathway_width(tags: dict[str, str], kind: str, cfg: Config) -> float:
    width = _parse_number(tags.get("width"))
    if width is None:
        width = cfg.footpath_default_widths_m.get(kind, 1.8)
    return max(0.8, min(float(width), 8.0))


def _extract_pathways(
    elements: list[dict[str, Any]],
    projection: Projection,
    clip_box: Polygon,
    cfg: Config,
) -> list[Pathway]:
    pathways: list[Pathway] = []
    skipped_crossings = 0
    for element in elements:
        if element.get("type") != "way":
            continue
        tags = element.get("tags") or {}
        kind = tags.get("highway", "").strip().lower()
        if kind not in PATHWAY_HIGHWAYS:
            continue
        if tags.get("area", "").strip().lower() == "yes":
            continue
        # Crossing ways are replaced by painted zebra crossings at crossing
        # nodes, so they are not imported as raised paths.
        if tags.get("footway", "").strip().lower() == "crossing":
            skipped_crossings += 1
            continue
        geometry = _way_geometry(element, projection)
        if geometry is None:
            continue
        clipped = geometry.intersection(clip_box)
        if clipped.is_empty:
            continue
        pieces: list[LineString] = []
        if isinstance(clipped, LineString):
            pieces = [clipped]
        elif isinstance(clipped, MultiLineString):
            pieces = [line for line in clipped.geoms if line.length >= 0.5]
        width = _pathway_width(tags, kind, cfg)
        for piece in pieces:
            if piece.length < 0.5:
                continue
            pathways.append(
                Pathway(
                    osm_type="way",
                    osm_id=int(element["id"]),
                    kind=kind,
                    tags=tags,
                    geometry=piece,
                    width_m=width,
                )
            )
    if skipped_crossings:
        print(f"  skipped {skipped_crossings} crossing footway lines (zebra markings used)")
    return pathways


def _extract_crossings(
    elements: list[dict[str, Any]],
    projection: Projection,
    clip_box: Polygon,
) -> list[Crossing]:
    crossings: list[Crossing] = []
    for element in elements:
        if element.get("type") != "node":
            continue
        tags = element.get("tags") or {}
        if tags.get("highway", "").strip().lower() != "crossing":
            continue
        lat = element.get("lat")
        lon = element.get("lon")
        if lat is None or lon is None:
            continue
        x, y = projection.to_xy(float(lat), float(lon))
        if not clip_box.covers(Point(x, y)):
            continue
        crossings.append(
            Crossing(osm_id=int(element["id"]), x=x, y=y, tags=tags)
        )
    return crossings


def _area_category(tags: dict[str, str]) -> str | None:
    natural = tags.get("natural", "").strip().lower()
    waterway = tags.get("waterway", "").strip().lower()
    landuse = tags.get("landuse", "").strip().lower()
    leisure = tags.get("leisure", "").strip().lower()

    if natural in WATER_NATURAL or waterway == "riverbank" or landuse == "reservoir":
        return "water"
    if natural in GREEN_NATURAL or landuse in GREEN_LANDUSE or leisure in GREEN_LEISURE:
        return "greenery"
    return None


def _extract_areas(
    elements: list[dict[str, Any]],
    projection: Projection,
    clip_box: Polygon,
) -> list[Area]:
    areas: list[Area] = []
    relation_member_ids: set[int] = set()

    for element in elements:
        if element.get("type") != "relation":
            continue
        tags = element.get("tags") or {}
        category = _area_category(tags)
        if category is None:
            continue
        polygons = _relation_polygons(element, projection)
        clipped = _clip_polygons(polygons, clip_box)
        if not clipped:
            continue
        for member in element.get("members", []):
            if member.get("type") == "way":
                relation_member_ids.add(int(member.get("ref", -1)))
        areas.append(
            Area(
                osm_type="relation",
                osm_id=int(element["id"]),
                category=category,
                tags=tags,
                geometry=MultiPolygon(clipped) if len(clipped) > 1 else clipped[0],
            )
        )

    for element in elements:
        if element.get("type") != "way":
            continue
        osm_id = int(element["id"])
        if osm_id in relation_member_ids:
            continue
        tags = element.get("tags") or {}
        category = _area_category(tags)
        if category is None:
            continue
        polygons = _element_polygons(element, projection)
        clipped = _clip_polygons(polygons, clip_box)
        if not clipped:
            continue
        areas.append(
            Area(
                osm_type="way",
                osm_id=osm_id,
                category=category,
                tags=tags,
                geometry=MultiPolygon(clipped) if len(clipped) > 1 else clipped[0],
            )
        )

    return areas


def _extract_buildings(
    elements: list[dict[str, Any]],
    projection: Projection,
    clip_box: Polygon,
) -> list[BuildingFootprint]:
    buildings: list[BuildingFootprint] = []
    relation_member_ids: set[int] = set()

    for element in elements:
        if element.get("type") != "relation":
            continue
        tags = element.get("tags") or {}
        if not tags.get("building"):
            continue
        polygons = _relation_polygons(element, projection)
        clipped = _clip_polygons(polygons, clip_box)
        if not clipped:
            continue
        for member in element.get("members", []):
            if member.get("type") == "way":
                relation_member_ids.add(int(member.get("ref", -1)))
        buildings.append(
            BuildingFootprint(
                osm_type="relation",
                osm_id=int(element["id"]),
                tags=tags,
                geometry=MultiPolygon(clipped) if len(clipped) > 1 else clipped[0],
            )
        )

    for element in elements:
        if element.get("type") != "way":
            continue
        osm_id = int(element["id"])
        if osm_id in relation_member_ids:
            continue
        tags = element.get("tags") or {}
        if not tags.get("building"):
            continue
        if tags.get("building", "").strip().lower() in {"no", "construction"}:
            continue
        polygons = _element_polygons(element, projection)
        clipped = _clip_polygons(polygons, clip_box)
        if not clipped:
            continue
        buildings.append(
            BuildingFootprint(
                osm_type="way",
                osm_id=osm_id,
                tags=tags,
                geometry=MultiPolygon(clipped) if len(clipped) > 1 else clipped[0],
            )
        )

    return buildings


def _school_grounds(
    elements: list[dict[str, Any]],
    school: School,
    projection: Projection,
    clip_box: Polygon,
) -> Polygon | MultiPolygon | None:
    for element in elements:
        if (
            element.get("type") == school.osm_type
            and int(element.get("id", -1)) == school.osm_id
        ):
            polygons = _element_polygons(element, projection)
            clipped = _clip_polygons(polygons, clip_box)
            if clipped:
                return MultiPolygon(clipped) if len(clipped) > 1 else clipped[0]
    return None


def _line_parts(geom: BaseGeometry | None) -> list[LineString]:
    """Return the LineString parts of any geometry (recursively)."""
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom] if geom.length > 0.05 else []
    if hasattr(geom, "geoms"):
        parts: list[LineString] = []
        for child in geom.geoms:
            parts.extend(_line_parts(child))
        return parts
    return []


def _extract_mapped_detail(
    elements: list[dict[str, Any]],
    projection: Projection,
    clip_box: Polygon,
) -> tuple[list[MappedTree], list[MappedTreeRow], list[Barrier]]:
    """Extract individual trees, tree rows and linear barriers from OSM.

    These are the only street-level details that are taken verbatim from OSM
    geometry; anything not mapped is inferred procedurally later.
    """
    trees: list[MappedTree] = []
    tree_rows: list[MappedTreeRow] = []
    barriers: list[Barrier] = []

    for element in elements:
        element_type = element.get("type")
        tags = element.get("tags") or {}
        natural = tags.get("natural", "").strip().lower()
        barrier = tags.get("barrier", "").strip().lower()
        osm_id = int(element.get("id", -1))

        if element_type == "node" and natural == "tree":
            lat = element.get("lat")
            lon = element.get("lon")
            if lat is None or lon is None:
                continue
            x, y = projection.to_xy(float(lat), float(lon))
            if clip_box.covers(Point(x, y)):
                trees.append(MappedTree("node", osm_id, x, y, tags))
            continue

        if element_type != "way":
            continue
        line = _way_geometry(element, projection)
        if line is None:
            continue
        clipped = [part for part in _line_parts(line.intersection(clip_box)) if part.length >= 0.5]

        if natural == "tree_row" and clipped:
            tree_rows.append(
                MappedTreeRow(
                    osm_id=osm_id,
                    geometry=MultiLineString(clipped) if len(clipped) > 1 else clipped[0],
                    tags=tags,
                )
            )
            continue

        kind = barrier or ("hedge" if natural == "hedge" else "")
        if kind in BARRIER_KINDS and not tags.get("building") and clipped:
            barriers.append(
                Barrier(
                    osm_type="way",
                    osm_id=osm_id,
                    kind=kind,
                    geometry=MultiLineString(clipped) if len(clipped) > 1 else clipped[0],
                    tags=tags,
                )
            )

    return trees, tree_rows, barriers


def load_area_data(cfg: Config, refresh: bool = False) -> OSMData:
    cfg.ensure_dirs()
    school = geocode_school(cfg, refresh=refresh)
    bbox = bbox_from_center(school.lat, school.lon, cfg.radius_m)
    elements = fetch_osm(cfg, school, bbox, refresh=refresh)
    projection = Projection(school.lat, school.lon)
    clip_box = box(-cfg.radius_m, -cfg.radius_m, cfg.radius_m, cfg.radius_m)

    roads = _extract_roads(elements, projection, clip_box, cfg)
    pathways = _extract_pathways(elements, projection, clip_box, cfg)
    crossings = _extract_crossings(elements, projection, clip_box)
    buildings = _extract_buildings(elements, projection, clip_box)
    areas = _extract_areas(elements, projection, clip_box)
    grounds = _school_grounds(elements, school, projection, clip_box)
    mapped_trees, tree_rows, barriers = _extract_mapped_detail(
        elements, projection, clip_box
    )

    print(
        f"Parsed OSM: {len(roads)} road segments, {len(pathways)} foot/cycle ways, "
        f"{len(crossings)} crossings, {len(buildings)} buildings, "
        f"{len(areas)} green/water areas, {len(mapped_trees)} mapped trees, "
        f"{len(tree_rows)} tree rows, {len(barriers)} mapped barriers"
    )
    if grounds is None:
        print("  warning: school grounds polygon could not be reconstructed")

    return OSMData(
        school=school,
        projection=projection,
        bbox=bbox,
        radius_m=cfg.radius_m,
        roads=roads,
        pathways=pathways,
        crossings=crossings,
        buildings=buildings,
        areas=areas,
        school_grounds=grounds,
        elements=elements,
        mapped_trees=mapped_trees,
        tree_rows=tree_rows,
        barriers=barriers,
    )
