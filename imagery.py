"""Satellite/aerial imagery: automatic download, local grid and detection.

The pipeline fetches Esri World Imagery XYZ tiles for the current map bbox
(no API key needed), caches them under ``data/imagery/`` and warps the
mosaic onto a north-up local metric grid (east/north metres, the same frame
as the OSM layers).  Vegetation in that grid is then classified into tree
crowns, hedges and lawn/green areas.

Only derived geometry leaves this module: tree positions, hedge boxes and
green-area polygons, with their provenance.  Imagery pixels are never
embedded in the GLB or copied into ``output/``; the tile cache is local
analysis data and is attributed to Esri and its imagery providers.
"""

from __future__ import annotations

import io
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw
from scipy import ndimage
from shapely import union_all
from shapely.geometry import MultiPolygon, Polygon, box

from config import Config
from fetch import OSMData, Projection
from mesh import iter_polygons, polygonal

Image.MAX_IMAGE_PIXELS = None

TILE_PX = 256


# ---------------------------------------------------------------------------
# Web Mercator tile helpers
# ---------------------------------------------------------------------------


def lonlat_to_world_px(lon: float, lat: float, zoom: int) -> tuple[float, float]:
    """Global Web-Mercator pixel coordinates (origin top-left, 256*z^2 px)."""
    scale = TILE_PX * (2 ** zoom)
    x = (lon + 180.0) / 360.0 * scale
    lat_rad = math.radians(lat)
    y = (
        1.0
        - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi
    ) / 2.0 * scale
    return x, y


@dataclass
class Mosaic:
    """Stitched tile mosaic plus where it sits in global pixel space."""

    image: Image.Image
    zoom: int
    origin_x: float  # global px of the mosaic's top-left corner
    origin_y: float
    tiles_used: int
    tiles_downloaded: int
    tiles_cached: int


def _tile_path(cache_dir: Path, zoom: int, x: int, y: int) -> Path:
    return cache_dir / "tiles" / str(zoom) / f"{x}_{y}.jpg"


def _download_tile(
    session: requests.Session,
    url_template: str,
    zoom: int,
    x: int,
    y: int,
    cfg: Config,
) -> Image.Image:
    url = url_template.format(z=zoom, x=x, y=y)
    last_error: Exception | None = None
    for attempt in range(max(1, cfg.imagery_retries)):
        try:
            response = session.get(url, timeout=cfg.imagery_timeout_s)
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if not content_type.startswith("image/"):
                raise RuntimeError(f"unexpected content type {content_type!r}")
            image = Image.open(io.BytesIO(response.content))
            image.load()
            image = image.convert("RGB")
            if image.size != (TILE_PX, TILE_PX):
                raise RuntimeError(f"unexpected tile size {image.size}")
            return image
        except Exception as exc:  # network, HTTP or decode error
            last_error = exc
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"Could not download imagery tile {zoom}/{x}/{y}: {last_error}")


def fetch_mosaic(
    bbox: tuple[float, float, float, float],
    cfg: Config,
    refresh: bool = False,
) -> Mosaic:
    """Download (or reuse cached) Esri World Imagery tiles covering ``bbox``."""
    south, west, north, east = bbox
    zoom = int(cfg.imagery_zoom)
    cache_dir = Path(cfg.imagery_cache_dir)
    west_px, north_px = lonlat_to_world_px(west, north, zoom)
    east_px, south_px = lonlat_to_world_px(east, south, zoom)
    tx0, ty0 = int(west_px // TILE_PX), int(north_px // TILE_PX)
    tx1, ty1 = int(east_px // TILE_PX), int(south_px // TILE_PX)
    cols, rows = tx1 - tx0 + 1, ty1 - ty0 + 1
    mosaic = Image.new("RGB", (cols * TILE_PX, rows * TILE_PX))
    cached = 0
    missing: list[tuple[int, int]] = []
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            path = _tile_path(cache_dir, zoom, tx, ty)
            image: Image.Image | None = None
            if path.exists() and not refresh:
                try:
                    with Image.open(path) as cached_image:
                        candidate = cached_image.convert("RGB")
                    if candidate.size == (TILE_PX, TILE_PX):
                        image = candidate
                        cached += 1
                except Exception:
                    image = None
            if image is None:
                missing.append((tx, ty))
            else:
                mosaic.paste(image, ((tx - tx0) * TILE_PX, (ty - ty0) * TILE_PX))

    downloaded = 0
    if missing:
        workers = max(1, int(getattr(cfg, "imagery_workers", 1)))
        workers = min(workers, len(missing))
        print(
            f"Downloading {len(missing)} imagery tiles "
            f"({cached} cached, {workers} parallel requests)..."
        )
        thread_state = threading.local()

        def _fetch(tile: tuple[int, int]) -> tuple[int, int, Image.Image]:
            tx, ty = tile
            session = getattr(thread_state, "session", None)
            if session is None:
                session = requests.Session()
                session.headers["User-Agent"] = cfg.user_agent
                thread_state.session = session
            image = _download_tile(
                session, cfg.imagery_tile_url, zoom, tx, ty, cfg
            )
            path = _tile_path(cache_dir, zoom, tx, ty)
            path.parent.mkdir(parents=True, exist_ok=True)
            image.save(path, "JPEG", quality=90)
            return tx, ty, image

        progress_every = max(1, len(missing) // 10)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_fetch, tile) for tile in missing]
            try:
                for future in as_completed(futures):
                    tx, ty, image = future.result()
                    mosaic.paste(
                        image, ((tx - tx0) * TILE_PX, (ty - ty0) * TILE_PX)
                    )
                    downloaded += 1
                    if downloaded % progress_every == 0 or downloaded == len(missing):
                        print(f"  imagery tiles: {downloaded}/{len(missing)}")
            except BaseException:
                for future in futures:
                    future.cancel()
                raise

    manifest_path = cache_dir / "manifest.json"
    manifest = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
    manifest[str(zoom)] = {
        "source": cfg.imagery_source_name,
        "url_template": cfg.imagery_tile_url,
        "attribution": cfg.imagery_attribution,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "tile_range": [tx0, ty0, tx1, ty1],
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return Mosaic(
        image=mosaic,
        zoom=zoom,
        origin_x=float(tx0 * TILE_PX),
        origin_y=float(ty0 * TILE_PX),
        tiles_used=cols * rows,
        tiles_downloaded=downloaded,
        tiles_cached=cached,
    )


# ---------------------------------------------------------------------------
# Local metric grid
# ---------------------------------------------------------------------------


@dataclass
class LocalGrid:
    """North-up raster grid in local map metres (east/north)."""

    extent_m: float
    res_m: float
    width: int
    height: int

    @classmethod
    def for_extent(cls, extent_m: float, res_m: float) -> "LocalGrid":
        size = int(math.ceil(2.0 * extent_m / res_m))
        return cls(extent_m=extent_m, res_m=res_m, width=size, height=size)

    def col_of(self, east: float) -> float:
        return (east + self.extent_m) / self.res_m

    def row_of(self, north: float) -> float:
        return (self.extent_m - north) / self.res_m

    def east_of(self, col: float) -> float:
        return -self.extent_m + col * self.res_m

    def north_of(self, row: float) -> float:
        return self.extent_m - row * self.res_m

    def cell_centre(self, col: int, row: int) -> tuple[float, float]:
        return self.east_of(col + 0.5), self.north_of(row + 0.5)


def warp_to_local_grid(
    mosaic: Mosaic,
    grid: LocalGrid,
    projection: Projection,
    resample: int = Image.Resampling.BICUBIC,
) -> np.ndarray:
    """Resample the mosaic onto ``grid`` (returns uint8 RGB, rows = north→south)."""
    corners = [(0.0, 0.0), (float(grid.width), 0.0), (0.0, float(grid.height))]
    sources = []
    for col, row in corners:
        east = grid.east_of(col)
        north = grid.north_of(row)
        lat, lon = projection.to_latlon(east, north)
        px, py = lonlat_to_world_px(lon, lat, mosaic.zoom)
        sources.append((px - mosaic.origin_x, py - mosaic.origin_y))
    (sx0, sy0), (sx1, sy1), (sx2, sy2) = sources
    a = (sx1 - sx0) / grid.width
    b = (sx2 - sx0) / grid.height
    c = sx0
    d = (sy1 - sy0) / grid.width
    e = (sy2 - sy0) / grid.height
    f = sy0
    warped = mosaic.image.transform(
        (grid.width, grid.height), Image.Transform.AFFINE, (a, b, c, d, e, f), resample=resample
    )
    return np.asarray(warped.convert("RGB"), dtype=np.uint8)


# ---------------------------------------------------------------------------
# Vector masks on the local grid
# ---------------------------------------------------------------------------


def rasterize(geom, grid: LocalGrid) -> np.ndarray:
    """Rasterize polygons (holes preserved) into a boolean grid mask."""
    if geom is None or geom.is_empty:
        return np.zeros((grid.height, grid.width), dtype=bool)
    image = Image.new("L", (grid.width, grid.height), 0)
    draw = ImageDraw.Draw(image)
    for polygon in iter_polygons(geom):
        exterior = [(grid.col_of(x), grid.row_of(y)) for x, y in polygon.exterior.coords]
        if len(exterior) >= 3:
            draw.polygon(exterior, fill=255)
        for ring in polygon.interiors:
            hole = [(grid.col_of(x), grid.row_of(y)) for x, y in ring.coords]
            if len(hole) >= 3:
                draw.polygon(hole, fill=0)
    return np.asarray(image) > 0


def _disk(radius_px: float) -> np.ndarray:
    radius = max(0.5, float(radius_px))
    size = int(math.ceil(radius))
    yy, xx = np.mgrid[-size : size + 1, -size : size + 1]
    return (xx * xx + yy * yy) <= radius * radius


# ---------------------------------------------------------------------------
# Detection results
# ---------------------------------------------------------------------------


@dataclass
class DetectedTree:
    east: float
    north: float
    crown_radius_m: float
    confidence: float


@dataclass
class DetectedHedge:
    east: float
    north: float
    length_m: float
    width_m: float
    angle_rad: float


@dataclass
class ImageryAnalysis:
    trees: list[DetectedTree]
    hedges: list[DetectedHedge]
    green_areas: Polygon | MultiPolygon | None
    grid: LocalGrid
    provenance: dict


# ---------------------------------------------------------------------------
# Image classification
# ---------------------------------------------------------------------------


def _vegetation_masks(
    rgb: np.ndarray, grid: LocalGrid, cfg: Config
) -> tuple[np.ndarray, np.ndarray]:
    """Return (vegetation mask, textured-vegetation mask)."""
    rgb_f = rgb.astype(np.float32) / 255.0
    r, g, b = rgb_f[..., 0], rgb_f[..., 1], rgb_f[..., 2]
    value = rgb_f.max(axis=2)
    minimum = rgb_f.min(axis=2)
    saturation = (value - minimum) / np.maximum(value, 1e-3)
    exg = 2.0 * g - r - b
    veg = (
        (exg > cfg.veg_exg_min)
        & (g > r * cfg.veg_green_ratio_min)
        & (saturation > cfg.veg_saturation_min)
        & (value > cfg.veg_value_min)
    )
    # Local contrast (std of luminance) separates leaf texture from smooth
    # asphalt, roofs and mown lawns.
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    window = max(3, int(round(cfg.canopy_texture_window_m / grid.res_m)) | 1)
    mean = ndimage.uniform_filter(luminance, window, mode="nearest")
    mean_sq = ndimage.uniform_filter(luminance * luminance, window, mode="nearest")
    texture = np.sqrt(np.maximum(mean_sq - mean * mean, 0.0))
    textured = veg & (texture > cfg.canopy_texture_min)
    return veg, textured


def _detect_hedges(
    textured: np.ndarray,
    grid: LocalGrid,
    blocked: np.ndarray,
    cfg: Config,
) -> tuple[list[DetectedHedge], np.ndarray]:
    """Elongated narrow textured-vegetation strips become hedge boxes."""
    opened = ndimage.binary_opening(
        textured, structure=_disk(cfg.canopy_open_m / grid.res_m)
    )
    labels, count = ndimage.label(opened)
    hedge_mask = np.zeros_like(opened)
    hedges: list[DetectedHedge] = []
    if count == 0:
        return hedges, hedge_mask
    slices = ndimage.find_objects(labels)
    min_px = max(8, int(cfg.hedge_min_length_m * 0.4 / (grid.res_m ** 2)))
    for index, section in enumerate(slices, start=1):
        if section is None:
            continue
        component = labels[section] == index
        area_px = int(component.sum())
        if area_px < min_px:
            continue
        ys, xs = np.nonzero(component)
        xs = xs.astype(np.float64) + section[1].start
        ys = ys.astype(np.float64) + section[0].start
        mx, my = xs.mean(), ys.mean()
        cov = np.cov(np.vstack([xs - mx, ys - my]))
        if not np.all(np.isfinite(cov)):
            continue
        evals, evecs = np.linalg.eigh(cov)
        major = evecs[:, 1]
        u = (xs - mx) * major[0] + (ys - my) * major[1]
        v = -(xs - mx) * major[1] + (ys - my) * major[0]
        length = (u.max() - u.min() + 1.0) * grid.res_m
        width = (v.max() - v.min() + 1.0) * grid.res_m
        if length < cfg.hedge_min_length_m or width > cfg.hedge_max_width_m:
            continue
        fill = (area_px * grid.res_m ** 2) / max(length * width, 1e-6)
        if fill < cfg.hedge_min_rectangularity:
            continue
        col = int(round(mx))
        row = int(round(my))
        if 0 <= row < grid.height and 0 <= col < grid.width and blocked[row, col]:
            continue
        east, north = grid.cell_centre(col, row)
        hedges.append(
            DetectedHedge(
                east=east,
                north=north,
                length_m=length,
                width_m=width,
                angle_rad=float(math.atan2(major[1], major[0])),
            )
        )
        hedge_mask[section][component] = True
    return hedges, hedge_mask


def _detect_trees(
    textured: np.ndarray,
    grid: LocalGrid,
    hedge_mask: np.ndarray,
    blocked: np.ndarray,
    cfg: Config,
) -> tuple[list[DetectedTree], np.ndarray]:
    """Split tree canopy into individual crowns via distance-transform peaks."""
    canopy = textured & ~hedge_mask
    canopy = ndimage.binary_closing(
        canopy, structure=_disk(cfg.canopy_close_m / grid.res_m)
    )
    canopy = ndimage.binary_opening(
        canopy, structure=_disk(cfg.canopy_open_m / grid.res_m)
    )
    min_area_px = cfg.tree_min_blob_area_m2 / (grid.res_m ** 2)
    labels, count = ndimage.label(canopy)
    if count:
        areas = ndimage.sum(canopy, labels, index=np.arange(1, count + 1))
        keep = np.zeros(count + 1, dtype=bool)
        keep[1:][areas >= min_area_px] = True
        canopy = keep[labels]
        # Fill pinholes (shadow specks) so the distance transform is smooth.
        labels, count = ndimage.label(~canopy)
        if count:
            areas = ndimage.sum(~canopy, labels, index=np.arange(1, count + 1))
            fill = np.zeros(count + 1, dtype=bool)
            fill[1:][areas < 2.0 / (grid.res_m ** 2)] = True
            canopy = canopy | fill[labels]

    edt = ndimage.distance_transform_edt(canopy)
    min_radius_px = cfg.tree_min_crown_radius_m / grid.res_m
    max_radius_px = cfg.tree_max_crown_radius_m / grid.res_m
    peak_window = max(3, int(round(cfg.canopy_peak_window_m / grid.res_m)) | 1)
    peaks = ndimage.maximum_filter(edt, size=peak_window, mode="constant")
    candidates = np.flatnonzero(
        (edt.ravel() >= min_radius_px) & (edt.ravel() >= peaks.ravel() - 1e-6)
    )
    candidates = candidates[np.argsort(-edt.ravel()[candidates])]
    suppressed = np.zeros(grid.height * grid.width, dtype=bool)
    suppressed_2d = suppressed.reshape(grid.height, grid.width)
    spacing_px = cfg.tree_min_spacing_m / grid.res_m
    trees: list[DetectedTree] = []
    for flat_index in candidates:
        row, col = divmod(int(flat_index), grid.width)
        if suppressed_2d[row, col] or blocked[row, col]:
            continue
        radius_px = min(float(edt[row, col]), max_radius_px)
        exclusion = max(spacing_px, cfg.tree_spacing_factor * radius_px)
        row0, row1 = max(0, int(row - exclusion)), min(grid.height, int(row + exclusion) + 1)
        col0, col1 = max(0, int(col - exclusion)), min(grid.width, int(col + exclusion) + 1)
        yy, xx = np.ogrid[row0:row1, col0:col1]
        disk = (yy - row) ** 2 + (xx - col) ** 2 <= exclusion * exclusion
        suppressed_2d[row0:row1, col0:col1][disk] = True
        east, north = grid.cell_centre(col, row)
        trees.append(
            DetectedTree(
                east=east,
                north=north,
                crown_radius_m=float(radius_px * grid.res_m),
                confidence=min(1.0, float(radius_px * grid.res_m) / 2.5),
            )
        )
    return trees, canopy


def _mask_to_polygons(
    mask: np.ndarray, grid: LocalGrid, min_area_m2: float, simplify_m: float
):
    """Trace a boolean raster into simplified polygons in local metres."""
    if not mask.any():
        return None
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    padded = np.pad(mask.astype(np.uint8), 1, mode="constant")
    figure, axis = plt.subplots()
    try:
        contour = axis.contour(padded, levels=[0.5])
        segments = list(contour.allsegs[0]) if contour.allsegs else []
    finally:
        plt.close(figure)
    polygons = []
    for segment in segments:
        if len(segment) < 4:
            continue
        east = -grid.extent_m + (segment[:, 0] - 1.0 + 0.5) * grid.res_m
        north = grid.extent_m - (segment[:, 1] - 1.0 + 0.5) * grid.res_m
        ring = list(zip(east.tolist(), north.tolist()))
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        candidate = Polygon(ring)
        if not candidate.is_valid:
            candidate = candidate.buffer(0)
        for part in iter_polygons(candidate):
            if part.area >= min_area_m2:
                simplified = part.simplify(simplify_m, preserve_topology=True)
                if simplified.area >= min_area_m2:
                    polygons.append(simplified)
    if not polygons:
        return None
    return polygonal(union_all(polygons))


# ---------------------------------------------------------------------------
# End-to-end analysis
# ---------------------------------------------------------------------------


def analyse_imagery(
    data: OSMData,
    road_network,
    buildings: list,
    footpath_geom,
    cfg: Config,
) -> ImageryAnalysis | None:
    """Fetch imagery, detect trees/hedges/lawns and return derived geometry.

    Returns ``None`` when imagery is disabled or cannot be fetched/cached;
    callers then fall back to the procedural tree scatter.
    """
    started = time.time()
    mosaic = fetch_mosaic(data.bbox, cfg, refresh=cfg.imagery_refresh)
    grid = LocalGrid.for_extent(cfg.radius_m, cfg.imagery_resolution_m)
    rgb = warp_to_local_grid(mosaic, grid, data.projection)

    building_mask = rasterize(
        union_all([b.geometry for b in buildings]) if buildings else None, grid
    )
    road_mask = rasterize(road_network.road_surface, grid)
    footpath_mask = rasterize(footpath_geom, grid)
    blocked = building_mask | road_mask

    vegetation, textured = _vegetation_masks(rgb, grid, cfg)
    hedges, hedge_mask = _detect_hedges(textured, grid, blocked, cfg)
    trees, canopy = _detect_trees(textured, grid, hedge_mask, blocked, cfg)

    # Lawns and green areas: smooth green vegetation, clear of carriageway,
    # buildings and footpaths.  Tree crowns keep their own solid geometry, so
    # the grass underneath them is allowed to stay (holes are filled when the
    # raster is traced back to polygons).
    smooth = vegetation & ~canopy & ~hedge_mask
    smooth = ndimage.binary_opening(smooth, structure=_disk(1.2))
    smooth = ndimage.binary_closing(smooth, structure=_disk(1.8))
    smooth &= ~(blocked | footpath_mask)
    labels, count = ndimage.label(smooth)
    if count:
        areas = ndimage.sum(smooth, labels, index=np.arange(1, count + 1))
        keep = np.zeros(count + 1, dtype=bool)
        keep[1:][areas >= cfg.green_min_area_m2 / (grid.res_m ** 2)] = True
        smooth = keep[labels]
    green_areas = _mask_to_polygons(
        smooth, grid, cfg.green_min_area_m2, cfg.green_simplify_m
    )
    if green_areas is not None:
        green_areas = polygonal(green_areas.intersection(box(-cfg.radius_m, -cfg.radius_m, cfg.radius_m, cfg.radius_m)))

    provenance = {
        "source": cfg.imagery_source_name,
        "attribution": cfg.imagery_attribution,
        "zoom": mosaic.zoom,
        "resolution_m": cfg.imagery_resolution_m,
        "tiles_used": mosaic.tiles_used,
        "tiles_downloaded": mosaic.tiles_downloaded,
        "tiles_cached": mosaic.tiles_cached,
        "bbox": list(data.bbox),
        "radius_m": cfg.radius_m,
        "analysed_at": datetime.now(timezone.utc).isoformat(),
        "seconds": round(time.time() - started, 2),
        "counts": {
            "trees": len(trees),
            "hedges": len(hedges),
            "green_area_m2": round(green_areas.area, 1) if green_areas is not None else 0.0,
        },
        "thresholds": {
            "exg_min": cfg.veg_exg_min,
            "texture_min": cfg.canopy_texture_min,
            "crown_radius_m": [cfg.tree_min_crown_radius_m, cfg.tree_max_crown_radius_m],
            "hedge_width_max_m": cfg.hedge_max_width_m,
            "green_min_area_m2": cfg.green_min_area_m2,
        },
    }

    cache_dir = Path(cfg.imagery_cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "analysis_manifest.json").write_text(
        json.dumps(provenance, indent=2), encoding="utf-8"
    )
    if cfg.imagery_debug_overlay:
        _write_debug_overlay(rgb, grid, trees, hedges, cache_dir / "detection_overlay.jpg")

    return ImageryAnalysis(
        trees=trees,
        hedges=hedges,
        green_areas=green_areas,
        grid=grid,
        provenance=provenance,
    )


def _write_debug_overlay(
    rgb: np.ndarray,
    grid: LocalGrid,
    trees: list[DetectedTree],
    hedges: list[DetectedHedge],
    path: Path,
) -> None:
    image = Image.fromarray(rgb)
    draw = ImageDraw.Draw(image)
    scale = image.width / (2.0 * grid.extent_m)
    for tree in trees:
        col = (tree.east + grid.extent_m) * scale
        row = (grid.extent_m - tree.north) * scale
        radius = tree.crown_radius_m * scale
        draw.ellipse(
            [col - radius, row - radius, col + radius, row + radius],
            outline=(255, 40, 40),
            width=2,
        )
        draw.ellipse([col - 2, row - 2, col + 2, row + 2], fill=(255, 0, 0))
    for hedge in hedges:
        col = (hedge.east + grid.extent_m) * scale
        row = (grid.extent_m - hedge.north) * scale
        half = hedge.length_m / 2.0 * scale
        dx = math.cos(hedge.angle_rad) * half
        dy = -math.sin(hedge.angle_rad) * half
        draw.line([col - dx, row - dy, col + dx, row + dy], fill=(255, 0, 255), width=3)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=86)


__all__ = [
    "DetectedHedge",
    "DetectedTree",
    "ImageryAnalysis",
    "LocalGrid",
    "Mosaic",
    "analyse_imagery",
    "fetch_mosaic",
    "lonlat_to_world_px",
    "rasterize",
    "warp_to_local_grid",
]
