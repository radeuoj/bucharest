"""Render quick top-down and angled previews from the exported base GLB.

The chunked LOD world (buildings, trees, fences, sidewalks) lives in separate
chunk files and is not merged here, so previews show the base layers only.

The previews are deliberately simple rasterised imitations of the GLB: each
triangle is coloured by sampling the embedded procedural atlas at the face's
UVs and multiplying by its linear vertex colour, so roofs, windows, markings,
ballast and trees show up without needing a full PBR renderer.

Run directly to refresh previews without rebuilding the map:

    python preview.py
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import trimesh
from matplotlib.collections import PolyCollection
from matplotlib.patches import Patch
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

from config import Config
from style import hex_to_rgb

DRAW_ORDER = [
    "Ground",
    "Greenery",
    "Water",
    "Roads",
    "RoadMarkings",
    "Footpaths",
    "Sidewalks",
    "Trees",
    "Fences",
    "Buildings",
    "SchoolMarker",
]
LABELS = {
    "Ground": "Ground",
    "Greenery": "Greenery",
    "Water": "Water",
    "Roads": "Roads",
    "RoadMarkings": "Road markings",
    "Footpaths": "Footpaths",
    "Sidewalks": "Sidewalks",
    "Trees": "Trees",
    "Fences": "Fences & hedges",
    "Buildings": "Buildings",
    "SchoolMarker": "School marker",
}


def _srgb_to_linear(values: np.ndarray) -> np.ndarray:
    values = np.clip(values, 0.0, None)
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(values: np.ndarray) -> np.ndarray:
    values = np.clip(values, 0.0, None)
    return np.where(
        values <= 0.0031308,
        values * 12.92,
        1.055 * np.power(values, 1.0 / 2.4) - 0.055,
    )


def _node_meshes(scene: trimesh.Scene) -> dict[str, trimesh.Trimesh]:
    meshes: dict[str, trimesh.Trimesh] = {}
    for node_name in scene.graph.nodes_geometry:
        transform, geom_name = scene.graph.get(node_name)
        source = scene.geometry[geom_name]
        # trimesh 5.2's TextureVisuals.copy() drops the extra COLOR_0 stream
        # on reloaded GLBs, so keep a copy of it and re-attach after copying.
        vertex_colours = None
        try:
            attributes = dict(source.visual.vertex_attributes)
            if "color" in attributes:
                vertex_colours = np.array(attributes["color"], copy=True)
        except Exception:
            vertex_colours = None
        mesh = source.copy()
        if vertex_colours is not None and len(vertex_colours) == len(mesh.vertices):
            mesh.visual.vertex_attributes["color"] = vertex_colours
        mesh.apply_transform(transform)
        meshes[node_name] = mesh
    return meshes


def _fallback_colour(name: str, mesh: trimesh.Trimesh, cfg: Config) -> np.ndarray:
    try:
        material = mesh.visual.material
        factor = np.asarray(material.baseColorFactor, dtype=float)
        if factor.size >= 3:
            if factor.max() > 1.0:
                rgb = factor[:3] / 255.0
                # Hex-derived factors were authored as sRGB bytes.
                return np.clip(rgb, 0.0, 1.0)
            return np.clip(_linear_to_srgb(factor[:3]), 0.0, 1.0)
    except Exception:
        pass
    key = {
        "Sidewalks": "sidewalk",
        "Footpaths": "footpath",
        "RoadMarkings": "road_marking",
        "SchoolMarker": "school_marker",
    }.get(name, name.lower())
    text = cfg.colors.get(key, "#ff00ff").lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    return np.array(
        [int(text[i : i + 2], 16) for i in (0, 2, 4)], dtype=float
    ) / 255.0


def _face_colours(name: str, mesh: trimesh.Trimesh, cfg: Config) -> np.ndarray:
    """Return an (F, 3) array of sRGB display colours, one per triangle."""
    faces = np.asarray(mesh.faces)
    count = len(faces)
    fallback = _fallback_colour(name, mesh, cfg)
    if count == 0:
        return np.zeros((0, 3), dtype=float)
    visual = mesh.visual
    material = getattr(visual, "material", None)
    uv = getattr(visual, "uv", None)
    texture = getattr(material, "baseColorTexture", None)
    vertex_colours = None
    try:
        attributes = dict(visual.vertex_attributes)
        if "color" in attributes:
            vertex_colours = np.asarray(attributes["color"])
    except Exception:
        vertex_colours = None
    if (
        uv is None
        or texture is None
        or vertex_colours is None
        or len(uv) != len(mesh.vertices)
        or len(vertex_colours) != len(mesh.vertices)
    ):
        return np.tile(fallback, (count, 1))

    atlas = np.asarray(texture.convert("RGB"), dtype=np.float32) / 255.0
    height, width = atlas.shape[:2]
    face_uv = np.asarray(uv, dtype=np.float64)[faces]  # (F, 3, 2)
    u_min, u_max = face_uv[:, :, 0].min(axis=1), face_uv[:, :, 0].max(axis=1)
    v_min, v_max = face_uv[:, :, 1].min(axis=1), face_uv[:, :, 1].max(axis=1)
    texture_samples = []
    for fu in (0.2, 0.5, 0.8):
        for fv in (0.2, 0.5, 0.8):
            u = u_min + (u_max - u_min) * fu
            v = v_min + (v_max - v_min) * fv
            ix = np.clip((u * width).astype(int), 0, width - 1)
            iy = np.clip(((1.0 - v) * height).astype(int), 0, height - 1)
            texture_samples.append(atlas[iy, ix])
    texture_srgb = np.mean(texture_samples, axis=0)  # (F, 3)
    texture_linear = _srgb_to_linear(texture_srgb)

    colours = np.asarray(vertex_colours)[faces]  # (F, 3, 3or4)
    rgb = colours[:, :, :3]
    if rgb.dtype == np.uint8 or float(np.max(rgb)) > 1.5:
        colour_linear = rgb.astype(np.float32).mean(axis=1) / 255.0
    else:
        colour_linear = rgb.astype(np.float32).mean(axis=1)
    linear = np.clip(texture_linear * colour_linear, 0.0, 1.0)
    return np.clip(_linear_to_srgb(linear), 0.0, 1.0)


def _triangles_3d(mesh: trimesh.Trimesh) -> np.ndarray:
    if mesh.faces is None or len(mesh.faces) == 0:
        return np.empty((0, 3, 3), dtype=float)
    return mesh.vertices[mesh.faces].astype(float)


def _plot_radius(meshes: dict[str, trimesh.Trimesh]) -> float:
    if "Ground" in meshes:
        bounds = meshes["Ground"].bounds
        return float(
            max(
                abs(bounds[0][0]),
                abs(bounds[1][0]),
                abs(bounds[0][2]),
                abs(bounds[1][2]),
            )
        )
    bounds = np.vstack([m.bounds for m in meshes.values()])
    return float(max(np.abs(bounds).max(), 1.0))


def _marker_xy(
    meshes: dict[str, trimesh.Trimesh], radius: float
) -> tuple[float, float]:
    if "SchoolMarker" in meshes:
        bounds = meshes["SchoolMarker"].bounds
        x = float((bounds[0][0] + bounds[1][0]) / 2.0)
        y = float(-(bounds[0][2] + bounds[1][2]) / 2.0)
        return x, y
    return 0.0, 0.0


def _legend_colour(name: str, cfg: Config) -> str:
    return {
        "Ground": cfg.colors["ground"],
        "Greenery": cfg.colors["greenery"],
        "Water": cfg.colors["water"],
        "Roads": cfg.colors["road"],
        "RoadMarkings": cfg.colors["road_marking"],
        "Footpaths": cfg.colors["footpath"],
        "Sidewalks": cfg.colors["sidewalk"],
        "Trees": cfg.tree_canopy_colors[0],
        "Fences": cfg.colors["fence_iron"],
        "Buildings": cfg.colors["building"],
        "SchoolMarker": cfg.colors["school_marker"],
    }.get(name, "#ff00ff")


def render_topdown(
    meshes: dict[str, trimesh.Trimesh], cfg: Config, output_path: Path
) -> None:
    radius = _plot_radius(meshes)
    marker_x, marker_y = _marker_xy(meshes, radius)
    fig, ax = plt.subplots(
        figsize=cfg.preview_size_inches, dpi=cfg.preview_dpi
    )

    names = [name for name in DRAW_ORDER if name in meshes]
    names += sorted(name for name in meshes if name not in DRAW_ORDER)

    for name in names:
        mesh = meshes[name]
        triangles = _triangles_3d(mesh)
        if len(triangles) == 0 or name == "SchoolMarker":
            continue
        # GLB: X=east, Y=up, Z=south -> preview: east, north.
        flat = np.stack(
            [triangles[:, :, 0], -triangles[:, :, 2]], axis=-1
        )
        colours = _face_colours(name, mesh, cfg)
        collection = PolyCollection(
            flat,
            facecolors=colours,
            edgecolors="none",
            antialiased=False,
        )
        ax.add_collection(collection)

    if "SchoolMarker" in meshes:
        ax.plot(
            marker_x,
            marker_y,
            marker="*",
            markersize=16,
            color=cfg.colors["school_marker"],
            markeredgecolor="white",
            markeredgewidth=1.2,
            linestyle="none",
            zorder=20,
        )
        ax.annotate(
            "Tudor Vianu\nschool building",
            xy=(marker_x, marker_y),
            xytext=(14, 12),
            textcoords="offset points",
            fontsize=9,
            fontweight="bold",
            color="#8b1e28",
            bbox={
                "boxstyle": "round,pad=0.3",
                "facecolor": "white",
                "alpha": 0.88,
                "edgecolor": cfg.colors["school_marker"],
            },
            arrowprops={"arrowstyle": "-", "color": cfg.colors["school_marker"], "lw": 1.0},
            zorder=21,
        )

    ax.set_xlim(-radius, radius)
    ax.set_ylim(-radius, radius)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("East (m)")
    ax.set_ylabel("North (m)")
    ax.set_title(
        "Bucharest - Tudor Vianu school area (top-down)\n"
        f"{2 * radius:.0f} m x {2 * radius:.0f} m, OSM footprints, heights in metres, procedural low-poly look",
        fontsize=11,
    )
    ax.grid(True, color="white", linewidth=0.6, alpha=0.35)

    # Scale bar (100 m, or 50 m for tiny test maps).
    scale = (
        100.0
        if radius >= 150.0
        else max(10.0, round(radius / 2.0 / 10.0) * 10.0)
    )
    bar_x = -radius * 0.90
    bar_y = -radius * 0.92
    ax.plot(
        [bar_x, bar_x + scale],
        [bar_y, bar_y],
        color="black",
        linewidth=3,
        solid_capstyle="butt",
        zorder=25,
    )
    ax.text(
        bar_x + scale / 2.0,
        bar_y + radius * 0.025,
        f"{scale:.0f} m",
        ha="center",
        va="bottom",
        fontsize=8,
        zorder=25,
    )

    # North arrow.
    arrow_x = radius * 0.88
    arrow_y = radius * 0.87
    ax.annotate(
        "N",
        xy=(arrow_x, arrow_y),
        xytext=(arrow_x, arrow_y - radius * 0.12),
        ha="center",
        va="center",
        fontsize=11,
        fontweight="bold",
        arrowprops={"arrowstyle": "-|>", "color": "black", "lw": 1.5},
        zorder=25,
    )

    legend_handles = [
        Patch(
            facecolor=_legend_colour(name, cfg),
            edgecolor="none",
            label=LABELS.get(name, name),
        )
        for name in names
    ]
    if legend_handles:
        ax.legend(
            handles=legend_handles,
            loc="upper center",
            bbox_to_anchor=(0.5, -0.085),
            ncol=min(5, len(legend_handles)),
            fontsize=8,
            frameon=False,
        )

    fig.tight_layout()
    fig.savefig(output_path, dpi=cfg.preview_dpi, bbox_inches="tight")
    plt.close(fig)
    print(f"Wrote {output_path}")


def render_angled(
    meshes: dict[str, trimesh.Trimesh], cfg: Config, output_path: Path
) -> None:
    radius = _plot_radius(meshes)
    marker_x, marker_y = _marker_xy(meshes, radius)
    names = [name for name in DRAW_ORDER if name in meshes]
    names += sorted(name for name in meshes if name not in DRAW_ORDER)

    light = np.asarray([-0.45, -0.65, 0.80], dtype=float)
    light /= np.linalg.norm(light)

    fig = plt.figure(figsize=(12, 9), dpi=cfg.preview_dpi)
    ax = fig.add_subplot(111, projection="3d")
    # Poly3DCollection depth-sorts faces inside one collection, but separate
    # collections are not intersected; explicit layer order (ground first,
    # buildings/trees last) keeps the preview readable.
    ax.computed_zorder = False

    max_height = 1.0
    for layer, name in enumerate(names):
        mesh = meshes[name]
        triangles = _triangles_3d(mesh)
        if len(triangles) == 0:
            continue
        # Preview coordinates: X=east, Y=north, Z=up.
        preview = np.stack(
            [triangles[:, :, 0], -triangles[:, :, 2], triangles[:, :, 1]],
            axis=-1,
        )
        e1 = preview[:, 1] - preview[:, 0]
        e2 = preview[:, 2] - preview[:, 0]
        normals = np.cross(e1, e2)
        lengths = np.linalg.norm(normals, axis=1)
        keep = lengths > 1e-9
        if not np.any(keep):
            continue
        preview = preview[keep]
        normals = normals[keep] / lengths[keep, None]
        base = _face_colours(name, mesh, cfg)[keep]
        max_height = max(max_height, float(preview[:, :, 2].max()))

        # Soft two-sided shading so the static model reads from this angle.
        intensity = 0.55 + 0.45 * np.clip(np.abs(normals @ light), 0.0, 1.0)
        colours = np.clip(intensity[:, None] * base, 0.0, 1.0)
        collection = Poly3DCollection(
            preview,
            facecolors=colours,
            edgecolors="none",
            linewidths=0.0,
        )
        collection.set_zorder(10 + layer)
        ax.add_collection3d(collection)

    ax.set_xlim(-radius, radius)
    ax.set_ylim(-radius, radius)
    ax.set_zlim(0, max_height * 1.15)
    ax.set_box_aspect((1.0, 1.0, 0.32))
    ax.view_init(elev=34, azim=-58)
    ax.set_xlabel("East (m)", labelpad=8)
    ax.set_ylabel("North (m)", labelpad=8)
    ax.set_zlabel("Height (m)", labelpad=6)
    ax.set_title(
        "Bucharest - Tudor Vianu school area (angled view, vertical scale exaggerated)\n"
        "Y-up GLB, real-world metres; procedural textures and inferred details",
        fontsize=11,
    )
    if "SchoolMarker" in meshes:
        label = ax.text(
            marker_x,
            marker_y,
            meshes["SchoolMarker"].bounds[1][1] + max_height * 0.08,
            "Tudor Vianu\nschool",
            color="#b3202c",
            fontsize=8,
            fontweight="bold",
            ha="center",
            zorder=100,
        )
        label.set_zorder(100)
    ax.grid(True)
    fig.tight_layout()
    fig.savefig(output_path, dpi=cfg.preview_dpi, bbox_inches="tight")
    plt.close(fig)
    print(f"Wrote {output_path}")


def render_previews(glb_path: Path, output_dir: Path, cfg: Config) -> None:
    if not glb_path.exists():
        raise FileNotFoundError(f"GLB not found: {glb_path}")
    scene = trimesh.load(glb_path, force="scene")
    if not isinstance(scene, trimesh.Scene):
        raise RuntimeError("Preview expects a GLB containing a scene")
    meshes = _node_meshes(scene)
    print(f"Previewing {glb_path.name}: nodes = {', '.join(meshes)}")
    output_dir.mkdir(parents=True, exist_ok=True)
    render_topdown(meshes, cfg, output_dir / "preview_topdown.png")
    render_angled(meshes, cfg, output_dir / "preview_angled.png")


def main() -> None:
    cfg = Config()
    parser = argparse.ArgumentParser(
        description="Render preview PNGs from the exported GLB"
    )
    parser.add_argument(
        "--glb",
        type=Path,
        default=cfg.glb_path,
        help=f"GLB file to preview (default: {cfg.glb_path})",
    )
    args = parser.parse_args()
    render_previews(args.glb, args.glb.parent, cfg)


if __name__ == "__main__":
    main()
