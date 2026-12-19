"""Build the static Tudor Vianu school-area map (base GLB + chunked LOD world).

Usage:
    python build_map.py
    python build_map.py --radius 500
    python build_map.py --refresh
    python build_map.py --previews      # also render the two preview PNGs

Preview PNGs are NOT rendered by default (they are slow on large maps).
Run `python preview.py` afterwards, or pass `--previews`, to render them.
"""

from __future__ import annotations

import argparse

import trimesh

from buildings import build_buildings, find_school_marker
from config import Config
from export import build_world
from fetch import load_area_data
from roads import build_road_network


def run(cfg: Config, refresh: bool = False, previews: bool = False) -> None:
    cfg.ensure_dirs()
    print("=" * 72)
    print("Bucharest static map - Tudor Vianu school area")
    print(f"Area: {2 * cfg.radius_m:.0f} m x {2 * cfg.radius_m:.0f} m")
    print("=" * 72)

    # 1. Geocode + OSM download and parsing.
    data = load_area_data(cfg, refresh=refresh)
    south, west, north, east = data.bbox
    print(
        f"BBox: S {south:.6f}, W {west:.6f}, N {north:.6f}, E {east:.6f}"
    )

    # 2. Flat road network, sidewalks and buildings.
    road_network = build_road_network(data.roads, cfg)
    buildings = build_buildings(data.buildings, cfg)

    # 3. Marker placed on the school building inside the geocoded grounds.
    marker = find_school_marker(
        buildings, data.school_grounds, data.school, cfg
    )
    print(
        f"  marker local position: east {marker.x:.1f} m, "
        f"north {marker.y:.1f} m"
    )

    # 4. Export the base GLB (flat always-visible layers) plus the chunked LOD
    #    world (buildings, trees, fences, sidewalks per 125 m cell and LOD).
    chunk_summary = build_world(data, road_network, buildings, marker, cfg)

    # Reload the base GLB to make sure the exported nodes are usable.
    loaded = trimesh.load(cfg.glb_path, force="scene")
    if not isinstance(loaded, trimesh.Scene):
        raise RuntimeError("Exported GLB did not reload as a scene")
    print(f"Reload check: nodes = {', '.join(loaded.graph.nodes_geometry)}")
    textured_nodes = []
    for node_name in loaded.graph.nodes_geometry:
        _, geom_name = loaded.graph.get(node_name)
        mesh = loaded.geometry[geom_name]
        visual = mesh.visual
        material = getattr(visual, "material", None)
        try:
            attributes = dict(visual.vertex_attributes)
        except Exception:
            attributes = {}
        if (
            getattr(material, "baseColorTexture", None) is not None
            and "uv" in attributes
            and "color" in attributes
        ):
            textured_nodes.append(node_name)
    print(
        "  embedded atlas + UV + COLOR_0 on "
        f"{len(textured_nodes)} nodes: {', '.join(textured_nodes)}"
    )
    bounds = loaded.bounds
    print(
        "Reload extents (X,Y,Z metres): "
        f"{bounds[1][0] - bounds[0][0]:.1f} x "
        f"{bounds[1][1] - bounds[0][1]:.1f} x "
        f"{bounds[1][2] - bounds[0][2]:.1f}"
    )

    # 5. Optional preview PNGs rendered from the exported GLB.  Off by default:
    #    on a 2 km map this is the slowest stage and the GLB is the deliverable.
    if previews:
        from preview import render_previews

        render_previews(cfg.glb_path, cfg.output_dir, cfg)

    print("=" * 72)
    print(
        f"Done: {len(buildings)} buildings, {road_network.road_count} road "
        f"segments, {len(data.pathways)} foot/cycle ways, "
        f"{len(data.crossings)} crossings, {len(data.areas)} green/water areas"
    )
    print(
        f"GLB (base world): {cfg.glb_path}  +  {chunk_summary['files']} chunk "
        f"files in {chunk_summary['dir']}"
    )
    if previews:
        print(f"Previews: {cfg.output_dir / 'preview_topdown.png'}, "
              f"{cfg.output_dir / 'preview_angled.png'}")
    else:
        print("Previews: skipped (pass --previews or run `python preview.py` "
              "to render preview PNGs)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--radius",
        type=float,
        default=None,
        help="Half-size of the square map in metres (default: config.radius_m = 1000, i.e. 2 km x 2 km)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore cached geocode/OSM data and download fresh data",
    )
    parser.add_argument(
        "--no-imagery",
        action="store_true",
        help="Skip the satellite-imagery pass and use procedural trees/hedges",
    )
    parser.add_argument(
        "--refresh-imagery",
        action="store_true",
        help="Re-download satellite tiles even if they are cached",
    )
    parser.add_argument(
        "--previews",
        action="store_true",
        help="Also render preview_topdown.png and preview_angled.png from the GLB "
        "(slow on large maps; skipped by default)",
    )
    args = parser.parse_args()

    cfg = Config()
    if args.radius is not None:
        if args.radius <= 0:
            parser.error("--radius must be positive")
        cfg.radius_m = args.radius
    if args.no_imagery:
        cfg.imagery_enabled = False
    if args.refresh_imagery:
        cfg.imagery_refresh = True
    run(cfg, refresh=args.refresh, previews=args.previews)


if __name__ == "__main__":
    main()
