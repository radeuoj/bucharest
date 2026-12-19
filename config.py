"""Project configuration.

All distances are in metres.  The pipeline uses a local tangent-plane
projection centred on the geocoded school, so the exported model is in
real-world metres with the school at the origin.
"""

from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent


@dataclass
class Config:
    # --- Geocoding ---------------------------------------------------------
    nominatim_query: str = (
        "Colegiul National de Informatica Tudor Vianu, Bucuresti"
    )
    user_agent: str = "bucharest-static-map/0.1 (local OSM map generator)"

    # Half-size (radius) of the square map in metres.  The map covers
    # 2 * radius_m on each side (2 km x 2 km here).  Change this or pass
    # --radius on the command line to enlarge/shrink it.
    radius_m: float = 1000.0

    # --- Files -------------------------------------------------------------
    data_dir: Path = ROOT / "data"
    output_dir: Path = ROOT / "output"
    glb_name: str = "bucharest_tudor_vianu.glb"
    # Chunked LOD world: the heavy layers (buildings, trees, fences and
    # sidewalks) are written as separate per-cell GLB files at several detail
    # levels under output/chunks/, plus a manifest.json the viewer streams.
    # The base GLB keeps the cheap always-visible layers (ground, roads,
    # greenery, water, markings, footpaths, school marker).
    chunk_dir: Path = ROOT / "output" / "chunks"
    chunk_size_m: float = 125.0
    chunk_lod_near_m: float = 160.0
    chunk_lod_mid_m: float = 520.0
    chunk_atlas_jpeg_quality: int = 88
    chunk_lod1_atlas_px: int = 256
    # Curated, per-building style overrides keyed by OSM type/id (optional).
    style_overrides_path: Path = ROOT / "data" / "building_styles.json"

    # --- Network -----------------------------------------------------------
    overpass_endpoints: tuple[str, ...] = (
        "https://overpass.openstreetmap.fr/api/interpreter",
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    )
    overpass_timeout_s: int = 300
    request_timeout_s: int = 300

    # --- Ground / elevation ------------------------------------------------
    # No DEM is used yet.  Bucharest is nearly flat; this is the local datum.
    ground_elevation_m: float = 0.0

    # --- Buildings ---------------------------------------------------------
    meters_per_level: float = 3.0
    default_building_levels: float = 3.0
    min_building_height_m: float = 2.5
    max_building_height_m: float = 120.0
    min_wall_height_m: float = 2.5
    gable_roof_height_m: float = 3.0
    hipped_roof_height_m: float = 3.0
    # Near-rectangular, hole-free footprints get crisp rectangular roofs;
    # everything else uses a lofted hipped roof (unless flat was chosen).
    gable_min_rectangularity: float = 0.92
    hipped_min_rectangularity: float = 0.82
    min_roof_side_m: float = 2.5
    roof_overhang_m: float = 0.25
    roof_loft_steps: int = 4
    # Facade, parapet and rooftop details.
    max_facade_floors: int = 60
    facade_bay_width_m: float = 3.2
    facade_edge_margin_m: float = 0.6
    window_max_width_m: float = 1.6
    window_frame_width_m: float = 0.11
    window_offset_m: float = 0.044
    window_frame_offset_m: float = 0.03
    wall_plinth_height_m: float = 0.75
    cornice_height_m: float = 0.32
    string_course_height_m: float = 0.10
    parapet_height_m: float = 0.45
    parapet_overhang_m: float = 0.0
    parapet_inset_m: float = 0.32
    min_rooftop_box_area_m2: float = 90.0
    max_rooftop_boxes: int = 3
    chimney_probability: float = 0.68
    chimney_size_m: float = 0.55
    chimney_rise_m: float = 1.05
    chimney_sink_m: float = 0.55
    balcony_depth_m: float = 0.85
    balcony_slab_thickness_m: float = 0.14
    balcony_parapet_height_m: float = 0.85
    balcony_panel_thickness_m: float = 0.07
    max_balconies_per_building: int = 120
    door_width_m: float = 1.25
    door_height_m: float = 2.2
    # Richer facade grammar: shopfronts, awnings, quoins, railings and pipes.
    shopfront_height_m: float = 2.65
    shopfront_sill_m: float = 0.35
    sign_band_height_m: float = 0.42
    awning_depth_m: float = 0.85
    awning_drop_m: float = 0.30
    canopy_depth_m: float = 0.85
    canopy_thickness_m: float = 0.12
    quoin_width_m: float = 0.45
    quoin_offset_m: float = 0.028
    railing_height_m: float = 0.92
    railing_bar_spacing_m: float = 0.28
    downpipe_size_m: float = 0.10
    skylight_probability: float = 0.45

    # --- Roads / sidewalks -------------------------------------------------
    lane_width_m: float = 3.0
    default_road_widths_m: dict[str, float] = field(
        default_factory=lambda: {
            "motorway": 14.0,
            "motorway_link": 7.0,
            "trunk": 14.0,
            "trunk_link": 7.0,
            "primary": 12.0,
            "primary_link": 6.0,
            "secondary": 10.0,
            "secondary_link": 5.5,
            "tertiary": 9.0,
            "tertiary_link": 5.0,
            "unclassified": 6.5,
            "residential": 6.5,
            "living_street": 5.5,
            "service": 4.5,
            "road": 6.0,
            "pedestrian": 4.5,
            "track": 4.0,
            "busway": 7.0,
        }
    )
    default_sidewalk_width_m: float = 1.5
    min_sidewalk_width_m: float = 0.6
    max_sidewalk_width_m: float = 4.0
    # Roads sit above water/greenery so an unbridged at-grade crossing still
    # shows the road surface; sidewalks sit higher still to give a small curb.
    green_surface_offset_m: float = 0.01
    water_surface_offset_m: float = 0.02
    road_surface_offset_m: float = 0.03
    road_marking_offset_m: float = 0.008
    footpath_height_m: float = 0.05
    sidewalk_height_m: float = 0.15
    footpath_default_widths_m: dict[str, float] = field(
        default_factory=lambda: {
            "footway": 1.8,
            "cycleway": 2.2,
            "pedestrian": 3.5,
            "steps": 2.0,
            "path": 1.6,
            "bridleway": 1.8,
        }
    )
    crosswalk_stripe_length_m: float = 2.4
    crosswalk_stripe_width_m: float = 0.45
    crosswalk_stripe_gap_m: float = 0.55
    lane_dash_length_m: float = 2.4
    lane_dash_gap_m: float = 5.4
    lane_dash_width_m: float = 0.13
    lane_dash_start_margin_m: float = 4.0
    lane_dash_min_road_width_m: float = 6.8
    extra_lane_dash_road_width_m: float = 10.5

    # --- Vegetation (decorative, inferred inside mapped green areas) ------
    tree_seed: int = 20261219
    tree_spacing_m: float = 7.5
    tree_jitter_m: float = 2.4
    tree_min_distance_m: float = 5.2
    tree_edge_margin_m: float = 2.2
    tree_obstacle_margin_m: float = 1.6
    tree_trunk_height_m: tuple[float, float] = (2.6, 3.8)
    tree_canopy_radius_m: tuple[float, float] = (2.1, 3.2)
    max_tree_count: int = 240
    tree_trunk_color: str = "#574434"
    tree_canopy_colors: tuple[str, ...] = (
        "#4f7a3d",
        "#5c8a45",
        "#3f6b35",
        "#6b984b",
        "#7f8f45",
        "#4a6f3e",
    )

    # --- Streetscape (inferred: street trees, kerbs, fences) --------------
    # Sidewalk kerb band (painted along the carriageway edge of each sidewalk).
    kerb_width_m: float = 0.22
    kerb_raise_m: float = 0.012
    # Street trees planted in the sidewalk strip, set back from the kerb.
    street_tree_highways: tuple[str, ...] = (
        "primary",
        "secondary",
        "tertiary",
        "residential",
        "unclassified",
        "living_street",
    )
    street_tree_spacing_m: float = 8.5
    street_tree_jitter_m: float = 1.2
    street_tree_kerb_setback_m: float = 0.72
    # Gap to the carriageway of any *other* road, which clears junctions.
    street_tree_road_clearance_m: float = 1.5
    street_tree_crossing_clearance_m: float = 3.2
    street_tree_path_clearance_m: float = 1.6
    street_tree_building_clearance_m: float = 2.2
    street_tree_min_distance_m: float = 5.4
    street_tree_skip_probability: float = 0.12
    # Street trees have a taller, narrower crown than park trees so they clear
    # the kerb, pedestrians and nearby facades.
    street_tree_trunk_height_m: tuple[float, float] = (3.2, 4.2)
    street_tree_canopy_radius_m: tuple[float, float] = (1.7, 2.4)
    max_street_tree_count: int = 280
    # Yard trees scattered inside the school grounds (not mapped in OSM).
    yard_tree_spacing_m: float = 8.5
    yard_tree_jitter_m: float = 2.6
    yard_tree_building_clearance_m: float = 2.8
    yard_tree_edge_margin_m: float = 2.2
    yard_tree_min_distance_m: float = 5.5
    max_yard_tree_count: int = 36
    # Fences: mapped OSM barriers, the school perimeter and front-yard fences.
    fence_height_m: float = 1.55
    school_fence_inset_m: float = 0.55
    school_fence_height_m: float = 1.75
    school_fence_plinth_height_m: float = 0.55
    school_fence_pillar_spacing_m: float = 3.4
    school_fence_gate_half_width_m: float = 2.4
    school_fence_road_gate_radius_m: float = 3.0
    yard_fence_height_m: float = 1.15
    yard_fence_min_setback_m: float = 1.2
    yard_fence_max_setback_m: float = 13.0
    yard_fence_frontage_margin_m: float = 0.7
    yard_fence_gate_width_m: float = 1.5
    yard_fence_post_spacing_m: float = 2.4
    yard_fence_hedge_probability: float = 0.35
    hedge_width_m: float = 0.55
    hedge_height_m: float = 1.25

    # --- Imagery (Esri World Imagery) and imagery-based street detail ------
    # Tiles are fetched automatically for the current bbox and cached under
    # data/imagery/; only derived geometry (trees, hedges, lawns) is exported.
    imagery_enabled: bool = True
    imagery_source_name: str = "Esri World Imagery"
    imagery_tile_url: str = (
        "https://server.arcgisonline.com/ArcGIS/rest/services/"
        "World_Imagery/MapServer/tile/{z}/{y}/{x}"
    )
    imagery_attribution: str = (
        "Esri, Maxar, Earthstar Geographics, and the GIS User Community"
    )
    imagery_zoom: int = 19
    imagery_cache_dir: Path = ROOT / "data" / "imagery"
    imagery_resolution_m: float = 0.21
    imagery_timeout_s: int = 25
    imagery_retries: int = 3
    # Parallel tile downloads (kept modest to be polite to the tile server).
    imagery_workers: int = 6
    imagery_refresh: bool = False
    # Vegetation classification (RGB channels scaled to 0..1).
    veg_exg_min: float = 0.045
    veg_green_ratio_min: float = 1.03
    veg_saturation_min: float = 0.16
    veg_value_min: float = 0.05
    # Tree crowns: textured vegetation; lawns are green but smooth.
    canopy_texture_window_m: float = 1.5
    canopy_texture_min: float = 0.022
    canopy_close_m: float = 0.6
    canopy_open_m: float = 0.15
    canopy_peak_window_m: float = 2.0
    tree_min_crown_radius_m: float = 1.35
    tree_max_crown_radius_m: float = 4.3
    tree_min_spacing_m: float = 2.4
    tree_spacing_factor: float = 1.08
    tree_min_blob_area_m2: float = 2.0
    # Hedges: narrow, elongated textured vegetation.
    hedge_min_length_m: float = 2.6
    hedge_max_width_m: float = 1.5
    hedge_min_rectangularity: float = 0.5
    # Lawns / green areas: smooth vegetation patches.
    green_min_area_m2: float = 8.0
    green_simplify_m: float = 0.5
    imagery_debug_overlay: bool = True

    # --- School marker -----------------------------------------------------
    # The marker is auto-placed on the largest school-tagged building inside
    # the geocoded school grounds.  Nudge it here if the OSM mapping changes.
    school_marker_offset_m: tuple[float, float] = (0.0, 0.0)
    school_marker_height_m: float = 28.0
    school_marker_radius_m: float = 0.55
    school_marker_head_radius_m: float = 2.2

    # --- Base colours ------------------------------------------------------
    # Surfaces and buildings use a small procedural texture atlas multiplied
    # by per-face vertex colours; these are the base tones.
    colors: dict[str, str] = field(
        default_factory=lambda: {
            "ground": "#979b89",
            "road": "#4a4e54",
            "road_marking": "#e9e3d1",
            "sidewalk": "#c9c1b1",
            "footpath": "#b7ad9a",
            "cycleway": "#a05c4d",
            "building": "#c9a97e",
            "greenery": "#6f9b53",
            "water": "#5b8fb5",
            "kerb": "#ded8ca",
            "fence_iron": "#2e3833",
            "fence_iron_light": "#3d4a43",
            "fence_stone": "#a39d90",
            "fence_plinth": "#948e81",
            "hedge": "#4f6f3d",
            "hedge_alt": "#5c7a42",
            "fence_wall": "#b7a58f",
            "school_marker": "#e63946",
        }
    )
    ground_tile_count: int = 8

    preview_dpi: int = 150
    preview_size_inches: tuple[float, float] = (10.0, 10.0)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    @property
    def glb_path(self) -> Path:
        return self.output_dir / self.glb_name
