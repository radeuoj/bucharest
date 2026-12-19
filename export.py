"""Scene assembly and GLB export."""

from __future__ import annotations

import math
import random

import numpy as np
import trimesh
from shapely import union_all
from shapely.geometry import Polygon, box

from buildings import Building, SchoolMarker
from config import Config
from details import (
    add_building,
    add_road_markings,
    build_footpath_geometry,
    draw_footpath_geometries,
)
from chunks import ChunkBuilders, ChunkGrid, atlas_images, export_chunks
from fetch import Area, OSMData
from imagery import analyse_imagery
from mesh import MeshBuilder, iter_polygons, polygonal
from roads import RoadNetwork
from streetscape import (
    add_all_trees_chunked,
    add_fences_chunked,
    add_sidewalks_chunked,
)
from style import linear_rgba, make_atlas_image, shade


def _combine_areas(areas: list[Area], category: str):
    geometries = [area.geometry for area in areas if area.category == category]
    if not geometries:
        return None
    merged = union_all(geometries)
    return None if merged.is_empty else merged


def _add_builder(
    scene: trimesh.Scene, builder: MeshBuilder, name: str, cfg: Config, atlas
) -> trimesh.Trimesh | None:
    mesh = builder.to_trimesh(name, cfg, atlas)
    if mesh is not None:
        scene.add_geometry(mesh, node_name=name, geom_name=name)
    return mesh


def _marker_mesh(marker: SchoolMarker, cfg: Config) -> trimesh.Trimesh:
    height = cfg.school_marker_height_m
    radius = cfg.school_marker_radius_m
    sections = 16
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []

    def ring(z: float) -> list[int]:
        indices = []
        for i in range(sections):
            angle = 2.0 * math.pi * i / sections
            x = marker.x + radius * math.cos(angle)
            z_gltf = -marker.y + radius * math.sin(angle)
            indices.append(len(vertices))
            vertices.append((x, z, z_gltf))
        return indices

    bottom = ring(0.0)
    top = ring(height)
    for i in range(sections):
        j = (i + 1) % sections
        b0, b1 = bottom[i], bottom[j]
        t0, t1 = top[i], top[j]
        faces.append((b0, t0, t1))
        faces.append((b0, t1, b1))

    bottom_center = len(vertices)
    vertices.append((marker.x, 0.0, -marker.y))
    top_center = len(vertices)
    vertices.append((marker.x, height, -marker.y))
    for i in range(sections):
        j = (i + 1) % sections
        faces.append((bottom_center, bottom[i], bottom[j]))
        faces.append((top_center, top[j], top[i]))

    pole = trimesh.Trimesh(
        vertices=np.asarray(vertices, dtype=np.float64),
        faces=np.asarray(faces, dtype=np.int64),
        process=False,
    )
    head = trimesh.creation.icosphere(
        subdivisions=2, radius=cfg.school_marker_head_radius_m
    )
    head.apply_translation((marker.x, height, -marker.y))
    marker_mesh = trimesh.util.concatenate([pole, head])
    marker_mesh.metadata["name"] = "SchoolMarker"
    marker_mesh.visual = trimesh.visual.TextureVisuals(
        material=trimesh.visual.material.PBRMaterial(
            name="SchoolMarkerMaterial",
            baseColorFactor=list(linear_rgba(cfg.colors["school_marker"])),
            metallicFactor=0.0,
            roughnessFactor=0.7,
            doubleSided=False,
        )
    )
    return marker_mesh


def _add_ground(
    scene: trimesh.Scene, cfg: Config, atlas: trimesh.visual.material.PBRMaterial | None
) -> None:
    radius = cfg.radius_m
    tiles = max(1, int(cfg.ground_tile_count))
    step = 2.0 * radius / tiles
    rng = random.Random(4242)
    builder = MeshBuilder()
    for ix in range(tiles):
        x0 = -radius + ix * step
        for iy in range(tiles):
            y0 = -radius + iy * step
            cell = box(x0, y0, x0 + step, y0 + step)
            # Very subtle large-scale patchiness keeps the ground from
            # looking like one flat slab.
            colour = shade(cfg.colors["ground"], rng.uniform(0.955, 1.045))
            builder.add_flat_geometry(cell, cfg.ground_elevation_m, colour, "ground")
    _add_builder(scene, builder, "Ground", cfg, atlas)
    print(
        f"Ground: {2 * radius:.0f} x {2 * radius:.0f} m plain at z="
        f"{cfg.ground_elevation_m:.2f} m, procedural ground tile ({tiles}x{tiles} cells)"
    )


def build_scene(
    data: OSMData,
    road_network: RoadNetwork,
    buildings: list[Building],
    marker: SchoolMarker,
    cfg: Config,
) -> tuple[trimesh.Scene, ChunkBuilders]:
    """Build the base GLB scene and the chunked-LOD builders.

    The base scene keeps the cheap, always-visible layers (Ground, Greenery,
    Water, Roads, RoadMarkings, Footpaths and the SchoolMarker).  Buildings,
    Trees, Fences and Sidewalks go into ``ChunkBuilders`` as per-cell meshes at
    several LODs; ``export_chunks`` writes them as separate GLBs + manifest.
    """
    scene = trimesh.Scene()
    atlas = make_atlas_image()
    radius = cfg.radius_m
    clip_box = box(-radius, -radius, radius, radius)
    grid = ChunkGrid(radius, cfg.chunk_size_m)
    chunks = ChunkBuilders(grid, cfg)

    # 1. Ground -----------------------------------------------------------------
    _add_ground(scene, cfg, atlas)

    # Footpath / cycleway polygons are built once: the imagery classifier uses
    # them as masks and the Footpaths node is drawn from the same geometry.
    footpath_geometries, path_counts = build_footpath_geometry(
        data.pathways, road_network.road_surface, clip_box, cfg
    )
    footpath_geom = None
    for geom in footpath_geometries.values():
        footpath_geom = geom if footpath_geom is None else union_all([footpath_geom, geom])

    # 2. Imagery: fetch Esri tiles for the bbox, then detect trees, hedges and
    #    green areas on the local grid.  Falls back to procedural trees when
    #    imagery is disabled or unavailable.
    imagery = None
    if cfg.imagery_enabled:
        try:
            imagery = analyse_imagery(
                data, road_network, buildings, footpath_geom, cfg
            )
        except Exception as exc:  # network, tile or processing failure
            print(f"Imagery: unavailable ({exc}); using procedural trees instead")
            imagery = None
    if imagery is not None:
        provenance = imagery.provenance
        counts = provenance["counts"]
        print(
            f"Imagery: {provenance['source']} z{provenance['zoom']} at "
            f"{provenance['resolution_m']:.2f} m/px, {provenance['tiles_used']} tiles "
            f"({provenance['tiles_downloaded']} downloaded, {provenance['tiles_cached']} cached), "
            f"{provenance['seconds']:.1f} s"
        )
        print(
            f"  detected: {counts['trees']} tree crowns, {counts['hedges']} hedges, "
            f"{counts['green_area_m2']:.0f} m2 lawns/green areas "
            "(attribution: " + provenance["attribution"] + ")"
        )
    elif not cfg.imagery_enabled:
        print("Imagery: disabled; using procedural street/schoolyard/park trees")

    # 3. Greenery and water -----------------------------------------------------
    osm_greenery = _combine_areas(data.areas, "greenery")
    greenery_geom = osm_greenery
    if imagery is not None and imagery.green_areas is not None:
        parts = [g for g in (osm_greenery, imagery.green_areas) if g is not None]
        greenery_geom = polygonal(union_all(parts)) if parts else None
        print(
            f"Greenery: OSM areas {osm_greenery.area if osm_greenery is not None else 0.0:.0f} m2 "
            f"+ imagery lawns {imagery.green_areas.area:.0f} m2 = "
            f"{greenery_geom.area if greenery_geom is not None else 0.0:.0f} m2 "
            "(overlaps merged)"
        )
    if greenery_geom is not None:
        greenery = MeshBuilder()
        greenery.add_flat_geometry(
            greenery_geom, cfg.green_surface_offset_m, cfg.colors["greenery"], "grass"
        )
        _add_builder(scene, greenery, "Greenery", cfg, atlas)

    water_geom = _combine_areas(data.areas, "water")
    if water_geom is not None:
        water = MeshBuilder()
        water.add_flat_geometry(
            water_geom, cfg.water_surface_offset_m, cfg.colors["water"], "water"
        )
        _add_builder(scene, water, "Water", cfg, atlas)
    else:
        print("Water: no water polygons in this bbox (no Water node exported)")

    # 3. Roads ------------------------------------------------------------------
    road_builder = MeshBuilder()
    if road_network.road_surface is not None:
        road_builder.add_flat_geometry(
            road_network.road_surface,
            cfg.road_surface_offset_m,
            cfg.colors["road"],
            "asphalt",
        )
        _add_builder(scene, road_builder, "Roads", cfg, atlas)

    # 4. Painted road markings ----------------------------------------------------
    markings = MeshBuilder()
    dashes, stripes, used_crossings = add_road_markings(
        markings, data.roads, data.crossings, clip_box, cfg
    )
    if markings.faces:
        _add_builder(scene, markings, "RoadMarkings", cfg, atlas)
    print(
        f"Road markings: {dashes} lane dashes, {stripes} zebra stripes at "
        f"{used_crossings}/{len(data.crossings)} OSM crossing nodes "
        "(painted from OSM nodes/lanes, text is not mapped)"
    )

    # 5. Footpaths / cycle ways ---------------------------------------------------
    footpath_builder = MeshBuilder()
    draw_footpath_geometries(footpath_builder, footpath_geometries, cfg)
    if footpath_builder.faces:
        _add_builder(scene, footpath_builder, "Footpaths", cfg, atlas)
        summary = ", ".join(f"{count} {kind}" for kind, count in sorted(path_counts.items()))
        print(f"Footpaths: {summary} OSM ways raised {cfg.footpath_height_m:.2f} m")
    else:
        print("Footpaths: no foot/cycle ways in this bbox (no Footpaths node exported)")

    # 6. Sidewalks -> chunks (LOD0 raised strips with kerbs, LOD1 flat paving).
    sidewalk_stats = add_sidewalks_chunked(chunks, road_network, cfg)
    if road_network.sidewalk_surface is not None:
        print(
            f"Sidewalks: {sidewalk_stats['area_m2']:.0f} m2, "
            f"{sidewalk_stats['kerb_area_m2']:.0f} m2 kerb band along carriageway "
            "edges (chunked, LOD0 + LOD1)"
        )

    # 7. Buildings -> chunks (LOD0 full, LOD1 mid, LOD2 far block).
    for building in buildings:
        anchor = building.geometry.representative_point()
        for lod in (0, 1, 2):
            add_building(
                chunks.for_point("Buildings", lod, anchor.x, anchor.y),
                building,
                cfg,
                lod=lod,
            )
    print(
        f"Buildings: {len(buildings)} chunked (LOD0 full detail, LOD1 mid, "
        "LOD2 far block)"
    )

    # 8. Trees -> chunks (LOD0 full, LOD1 stub + blob, LOD2 blob only).
    tree_counts = add_all_trees_chunked(
        chunks,
        data,
        road_network,
        buildings,
        footpath_geom,
        greenery_geom,
        clip_box,
        cfg,
        imagery=imagery,
    )
    tree_count = sum(tree_counts.values())
    if tree_counts["detected"]:
        print(
            "Trees: "
            f"{tree_count} low-poly trees ({tree_counts['detected']} crowns detected "
            "in the imagery with trunk height and crown radius from the imagery; "
            f"{tree_counts['mapped']} mapped OSM nodes, "
            f"{tree_counts['tree_row']} from OSM tree rows; chunked, LOD0-2)"
        )
    else:
        print(
            "Trees: "
            f"{tree_count} low-poly trees ({tree_counts['street']} street trees in "
            f"sidewalk strips, {tree_counts['yard']} inferred schoolyard trees, "
            f"{tree_counts['park']} scattered in mapped greenery, "
            f"{tree_counts['mapped']} mapped OSM nodes, "
            f"{tree_counts['tree_row']} from OSM tree rows; chunked, LOD0-2)"
        )

    # 9. Fences: OSM barriers, school perimeter, front-yard fences and hedges -> chunks.
    fence_stats = add_fences_chunked(
        chunks,
        data,
        road_network,
        buildings,
        marker.building,
        footpath_geom,
        greenery_geom,
        clip_box,
        cfg,
        imagery=imagery,
    )
    print(
        "Fences: "
        f"{fence_stats['mapped']} mapped OSM barriers ({fence_stats['mapped_m']:.0f} m), "
        f"school perimeter {fence_stats['school_m']:.0f} m in "
        f"{fence_stats['school_runs']} runs, "
        f"{fence_stats['detected_hedges']} imagery-detected hedges "
        f"({fence_stats['detected_hedge_m']:.0f} m), "
        f"{fence_stats['yard_iron']} procedural front-yard iron fences ({fence_stats['yard_m']:.0f} m) and "
        f"{fence_stats['yard_hedge']} procedural hedges (chunked, LOD0 + LOD1)"
    )

    # 10. School marker (stays in the always-visible base scene) ------------------
    marker_mesh = _marker_mesh(marker, cfg)
    scene.add_geometry(
        marker_mesh, node_name="SchoolMarker", geom_name="SchoolMarker"
    )

    return scene, chunks


def build_world(data, road_network, buildings, marker, cfg: Config) -> dict:
    """Build and export the base GLB plus the chunked LOD world."""
    scene, chunks = build_scene(data, road_network, buildings, marker, cfg)
    export_glb(scene, cfg)
    atlas_full, atlas_small = atlas_images(cfg)
    chunk_summary = export_chunks(chunks, cfg, atlas_full, atlas_small)
    print(
        f"Chunks: {chunk_summary['files']} GLB files in {chunk_summary['dir']} "
        f"({chunk_summary['bytes'] / (1024 * 1024):.1f} MiB)"
    )
    for layer, layer_stats in chunk_summary["layers"].items():
        print(
            f"  {layer:<10} cells={layer_stats['cells']:>3} files={layer_stats['files']:>4} "
            f"triangles={layer_stats['triangles']:>8} "
            f"size={layer_stats['bytes'] / (1024 * 1024):>6.1f} MiB"
        )
    print(f"  manifest: {chunk_summary['dir'] / 'manifest.json'}")
    return chunk_summary


def export_glb(scene: trimesh.Scene, cfg: Config) -> None:
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    scene.export(cfg.glb_path, file_type="glb")
    bounds = scene.bounds
    extents = bounds[1] - bounds[0]
    print(
        f"Exported {cfg.glb_path} "
        f"({cfg.glb_path.stat().st_size / 1024.0:.0f} KiB)"
    )
    print(
        "  scene extents (X,Y,Z metres): "
        f"{extents[0]:.1f} x {extents[1]:.1f} x {extents[2]:.1f}"
    )
    print(f"  nodes: {', '.join(scene.graph.nodes_geometry)}")
