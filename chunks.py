"""Chunked LOD world: spatial grid, per-cell mesh builders and chunk export.

The heavy layers (buildings, trees, fences and sidewalks) are split into a
regular grid of square cells.  Every non-empty (layer, cell, LOD) combination
is exported as its own small self-contained GLB under ``output/chunks/`` and
listed in ``output/chunks/manifest.json``.  A viewer (or game engine) loads the
high-detail LODs only around the camera and keeps the cheap far LOD for the
rest of the map, which is what makes the whole 2 km map visible from a plane
without drawing millions of triangles.

LOD levels used by the pipeline:

* Buildings: 0 = full facade/roof detail, 1 = plain walls + textured roofs,
  2 = untextured footprint block (wall colour + roof-colour cap).
* Trees: 0 = full low-poly tree, 1 = stub trunk + octahedron canopy (untextured),
  2 = octahedron blob only (untextured).
* Fences: 0 = posts/pickets/pillars, 1 = plain panels + hedge/barrier boxes.
* Sidewalks: 0 = raised strips with kerbs, 1 = flat paving strips.

Textured chunks embed a JPEG atlas (trimesh embeds JPEGs without re-encoding,
so each file carries only ~50 KiB of texture; the 256 px LOD1 atlas for
buildings/trees is ~13 KiB).  Untextured chunks carry no image at all, which
keeps the many far-LOD files small and fast to stream: Buildings LOD2, all
Tree LOD1/LOD2 blobs and the Fences/Sidewalks LOD1 variants are vertex-coloured
only (far away their atlas detail is invisible anyway).
"""

from __future__ import annotations

import io
import json
import math
import shutil
from pathlib import Path

import trimesh
from PIL import Image

from config import Config
from mesh import MeshBuilder
from style import make_atlas_image

# Layer -> LOD configuration.  ``dir`` is the sub-folder under chunks/,
# ``lods`` the LODs that are generated, ``cast_shadow`` whether chunks of the
# layer cast sun shadows in the viewer.
LAYER_INFO: dict[str, dict] = {
    "Buildings": {"dir": "buildings", "lods": (0, 1, 2), "cast_shadow": True},
    "Trees": {"dir": "trees", "lods": (0, 1, 2), "cast_shadow": True},
    "Fences": {"dir": "fences", "lods": (0, 1), "cast_shadow": False},
    "Sidewalks": {"dir": "sidewalks", "lods": (0, 1), "cast_shadow": True},
}

# Which atlas each (layer, lod) embeds: "full" (512 px), "small" (256 px) or
# None (untextured, vertex colours only).
ATLAS_FOR: dict[tuple[str, int], str | None] = {
    ("Buildings", 0): "full",
    ("Buildings", 1): "small",
    ("Buildings", 2): None,
    ("Trees", 0): "small",
    ("Trees", 1): None,
    ("Trees", 2): None,
    ("Fences", 0): "full",
    ("Fences", 1): None,
    ("Sidewalks", 0): "full",
    ("Sidewalks", 1): None,
}


class ChunkGrid:
    """Square grid of ``size_m`` cells covering ``[-radius, radius]^2``."""

    def __init__(self, radius_m: float, size_m: float = 125.0) -> None:
        self.radius = float(radius_m)
        self.size = float(size_m)
        self.n = max(1, int(math.ceil(2.0 * self.radius / self.size - 1e-9)))

    def cell_of(self, x: float, y: float) -> tuple[int, int]:
        ix = int(math.floor((x + self.radius) / self.size))
        iy = int(math.floor((y + self.radius) / self.size))
        ix = min(self.n - 1, max(0, ix))
        iy = min(self.n - 1, max(0, iy))
        return ix, iy

    def bounds(self, ix: int, iy: int) -> tuple[float, float, float, float]:
        x0 = -self.radius + ix * self.size
        y0 = -self.radius + iy * self.size
        x1 = min(self.radius, x0 + self.size)
        y1 = min(self.radius, y0 + self.size)
        return x0, y0, x1, y1

    @staticmethod
    def cell_name(ix: int, iy: int) -> str:
        return f"{ix:02d}_{iy:02d}"


class ChunkBuilders:
    """Lazily created ``MeshBuilder`` per (layer, lod, cell)."""

    def __init__(self, grid: ChunkGrid, cfg: Config) -> None:
        self.grid = grid
        self.cfg = cfg
        self.builders: dict[tuple[str, int, int, int], MeshBuilder] = {}

    def for_cell(self, layer: str, lod: int, ix: int, iy: int) -> MeshBuilder:
        key = (layer, int(lod), int(ix), int(iy))
        builder = self.builders.get(key)
        if builder is None:
            builder = MeshBuilder()
            self.builders[key] = builder
        return builder

    def for_point(self, layer: str, lod: int, x: float, y: float) -> MeshBuilder:
        ix, iy = self.grid.cell_of(x, y)
        return self.for_cell(layer, lod, ix, iy)

    def items(self):
        return self.builders.items()


def _jpeg_atlas(image: Image.Image, quality: int, size: int | None = None) -> Image.Image:
    """Return a JPEG-backed PIL image (trimesh embeds JPEGs without re-encoding)."""
    if size is not None and image.size != (size, size):
        image = image.resize((size, size), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.convert("RGB").save(
        buffer, "JPEG", quality=int(quality), subsampling=0, optimize=True
    )
    buffer.seek(0)
    loaded = Image.open(buffer)
    loaded.load()
    return loaded


def atlas_images(cfg: Config) -> tuple[Image.Image, Image.Image]:
    """Build (full 512 px JPEG atlas, small LOD1 JPEG atlas)."""
    atlas = make_atlas_image()
    quality = max(40, min(95, int(cfg.chunk_atlas_jpeg_quality)))
    full = _jpeg_atlas(atlas, quality)
    small = _jpeg_atlas(atlas, max(40, quality - 4), int(cfg.chunk_lod1_atlas_px))
    return full, small


def export_chunks(
    builders: ChunkBuilders,
    cfg: Config,
    atlas_full: Image.Image | None = None,
    atlas_small: Image.Image | None = None,
) -> dict:
    """Write every non-empty (layer, lod, cell) builder as a GLB + manifest."""
    grid = builders.grid
    out_dir = Path(cfg.chunk_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if atlas_full is None or atlas_small is None:
        atlas_full, atlas_small = atlas_images(cfg)
    atlases = {"full": atlas_full, "small": atlas_small, None: None}

    entries: list[dict] = []
    stats: dict[str, dict] = {
        layer: {"files": 0, "triangles": 0, "bytes": 0, "cells": set()}
        for layer in LAYER_INFO
    }
    for (layer, lod, ix, iy), builder in sorted(builders.items()):
        if not builder.faces:
            continue
        info = LAYER_INFO[layer]
        node_name = f"{layer}_L{lod}_{ChunkGrid.cell_name(ix, iy)}"
        atlas_kind = ATLAS_FOR.get((layer, lod))
        mesh = builder.to_trimesh(
            node_name,
            cfg,
            atlas_image=atlases[atlas_kind],
            textured=atlas_kind is not None,
        )
        if mesh is None:
            continue
        relative = f"{info['dir']}/c{ChunkGrid.cell_name(ix, iy)}_L{lod}.glb"
        path = out_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        scene = trimesh.Scene()
        scene.add_geometry(mesh, node_name=node_name, geom_name=node_name)
        scene.export(path, file_type="glb")
        bounds = mesh.bounds  # glTF axes: x east, y up, z south
        size_bytes = path.stat().st_size
        entries.append(
            {
                "layer": layer,
                "lod": int(lod),
                "ix": int(ix),
                "iy": int(iy),
                "file": relative,
                "triangles": len(builder.faces),
                "bytes": int(size_bytes),
                "bounds": [round(float(value), 3) for value in (*bounds[0], *bounds[1])],
            }
        )
        layer_stats = stats[layer]
        layer_stats["files"] += 1
        layer_stats["triangles"] += len(builder.faces)
        layer_stats["bytes"] += size_bytes
        layer_stats["cells"].add((ix, iy))

    manifest = {
        "version": 1,
        "radius_m": grid.radius,
        "chunk_size_m": grid.size,
        "grid": [grid.n, grid.n],
        "lod_distances_m": {
            "near": float(cfg.chunk_lod_near_m),
            "mid": float(cfg.chunk_lod_mid_m),
        },
        "layers": {
            layer: {
                "lods": list(info["lods"]),
                "cast_shadow": bool(info["cast_shadow"]),
            }
            for layer, info in LAYER_INFO.items()
        },
        "chunks": entries,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=1), encoding="utf-8"
    )
    for layer_stats in stats.values():
        layer_stats["cells"] = len(layer_stats["cells"])
    return {
        "dir": out_dir,
        "files": len(entries),
        "bytes": sum(entry["bytes"] for entry in entries),
        "manifest": manifest,
        "layers": stats,
    }


__all__ = [
    "ATLAS_FOR",
    "ChunkBuilders",
    "ChunkGrid",
    "LAYER_INFO",
    "atlas_images",
    "export_chunks",
]
