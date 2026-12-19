"""Textured, vertex-coloured mesh builder and triangulation helpers.

Every face references one cell of the small procedural atlas in ``style.py``
and carries a linear-RGBA vertex colour.  The exported glTF material therefore
only needs one embedded texture, shared by every node.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np
import trimesh
from shapely import constrained_delaunay_triangles, prepare
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient

from style import linear_rgba, make_atlas_image, tile_rect

Point3 = tuple[float, float, float]
UV = tuple[float, float]
Colour = str | tuple[int, int, int, int]


# ---------------------------------------------------------------------------
# UV fitting (keeps each face inside a single atlas cell)
# ---------------------------------------------------------------------------


def fit_rect_uv(tile: str, width: float, height: float) -> tuple[float, float, float, float]:
    """Fit a ``width`` x ``height`` rectangle inside one atlas cell.

    The aspect ratio is preserved (down to a minimum fill so very thin bands
    still show some texture variety) and the result never leaves the padded
    cell, so no texture wrapping is needed and atlas bleeding is impossible.
    """
    u0, v0, u1, v1 = tile_rect(tile)
    w = max(float(width), 1e-6)
    h = max(float(height), 1e-6)
    if w >= h:
        frac = max(h / w, 0.18)
        centre = 0.5 * (v0 + v1)
        half = 0.5 * (v1 - v0) * frac
        return u0, centre - half, u1, centre + half
    frac = max(w / h, 0.18)
    centre = 0.5 * (u0 + u1)
    half = 0.5 * (u1 - u0) * frac
    return centre - half, v0, centre + half, v1


def _distance(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


def _tri_default_uv(tile: str, p0: Point3, p1: Point3, p2: Point3) -> list[UV]:
    """Map a triangle into the cell using its longest edge as the base."""
    points = (p0, p1, p2)
    edges = (
        (_distance(p0, p1), 0, 1, 2),
        (_distance(p1, p2), 1, 2, 0),
        (_distance(p2, p0), 2, 0, 1),
    )
    base, ia, ib, ic = max(edges, key=lambda item: item[0])
    if base < 1e-9:
        return [(0.5, 0.5), (0.5, 0.5), (0.5, 0.5)]
    a, b, c = points[ia], points[ib], points[ic]
    ab = [b[i] - a[i] for i in range(3)]
    ac = [c[i] - a[i] for i in range(3)]
    cross = (
        ab[1] * ac[2] - ab[2] * ac[1],
        ab[2] * ac[0] - ab[0] * ac[2],
        ab[0] * ac[1] - ab[1] * ac[0],
    )
    area2 = math.sqrt(sum(value * value for value in cross))
    height = area2 / base if area2 > 1e-12 else 1.0
    u0, v0, u1, v1 = fit_rect_uv(tile, base, height)
    t = sum(ac[i] * ab[i] for i in range(3)) / (base * base)
    t = min(1.0, max(0.0, t))
    mapping = {
        ia: (u0, v0),
        ib: (u1, v0),
        ic: (u0 + (u1 - u0) * t, v1),
    }
    return [mapping[0], mapping[1], mapping[2]]


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def iter_polygons(geom: BaseGeometry | None):
    if geom is None or geom.is_empty:
        return
    if isinstance(geom, Polygon):
        if geom.area > 0:
            yield geom
        return
    if isinstance(geom, MultiPolygon):
        for polygon in geom.geoms:
            if polygon.area > 0:
                yield polygon
        return
    if hasattr(geom, "geoms"):
        for child in geom.geoms:
            yield from iter_polygons(child)


def _signed_area(triangle: np.ndarray) -> float:
    return 0.5 * (
        triangle[0, 0] * (triangle[1, 1] - triangle[2, 1])
        + triangle[1, 0] * (triangle[2, 1] - triangle[0, 1])
        + triangle[2, 0] * (triangle[0, 1] - triangle[1, 1])
    )


def triangulate_geometry(geom: BaseGeometry) -> list[np.ndarray]:
    """Triangulate polygons while respecting holes.

    Shapely's constrained Delaunay triangulation handles concave footprints
    and interior rings.  Triangles are returned counter-clockwise (seen from
    above) as (3, 2) arrays in local east/north coordinates.
    """
    triangles: list[np.ndarray] = []
    for polygon in iter_polygons(geom):
        polygon = orient(polygon, sign=1.0)
        # Prepared geometry makes the per-triangle containment check fast;
        # an unprepared covers()/buffer() per triangle is O(n^2) on large
        # polygons and grid unions with thousands of vertices.
        prepare(polygon)
        try:
            result = constrained_delaunay_triangles(polygon)
        except Exception:
            continue
        if result.is_empty:
            continue
        candidates = list(result.geoms) if hasattr(result, "geoms") else [result]
        for candidate in candidates:
            if not isinstance(candidate, Polygon) or candidate.is_empty:
                continue
            coords = list(candidate.exterior.coords)
            if len(coords) < 4:
                continue
            triangle = np.asarray(coords[:3], dtype=np.float64)
            if _signed_area(triangle) < 0:
                triangle = triangle[[0, 2, 1]]
            centroid = Point(float(triangle[:, 0].mean()), float(triangle[:, 1].mean()))
            if polygon.covers(centroid):
                triangles.append(triangle)
    return triangles


def polygonal(geom: BaseGeometry | None) -> Polygon | MultiPolygon | None:
    polygons = list(iter_polygons(geom))
    if not polygons:
        return None
    return MultiPolygon(polygons) if len(polygons) > 1 else polygons[0]


# ---------------------------------------------------------------------------
# Mesh builder
# ---------------------------------------------------------------------------


class MeshBuilder:
    """Collect triangles with atlas UVs and per-vertex linear RGBA colours."""

    def __init__(self) -> None:
        self.vertices: list[Point3] = []
        self.faces: list[tuple[int, int, int]] = []
        self.uvs: list[UV] = []
        self.colors: list[tuple[int, int, int, int]] = []

    @staticmethod
    def _linear(colour: Colour) -> tuple[int, int, int, int]:
        if isinstance(colour, str):
            return linear_rgba(colour)
        if len(colour) == 3:
            return colour[0], colour[1], colour[2], 255
        return colour

    def _vertex(self, point: Point3, uv: UV, rgba: tuple[int, int, int, int]) -> int:
        self.vertices.append(point)
        self.uvs.append(uv)
        self.colors.append(rgba)
        return len(self.vertices) - 1

    # -- primitives ---------------------------------------------------------

    def add_tri(
        self,
        p0: Point3,
        p1: Point3,
        p2: Point3,
        colour: Colour,
        tile: str = "plain",
        uvs: Sequence[UV] | None = None,
        skip_degenerate: bool = True,
    ) -> None:
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        cx = uy * vz - uz * vy
        cy = uz * vx - ux * vz
        cz = ux * vy - uy * vx
        if skip_degenerate and cx * cx + cy * cy + cz * cz < 1e-12:
            return
        if uvs is None:
            uvs = _tri_default_uv(tile, p0, p1, p2)
        rgba = self._linear(colour)
        i0 = self._vertex(p0, (float(uvs[0][0]), float(uvs[0][1])), rgba)
        i1 = self._vertex(p1, (float(uvs[1][0]), float(uvs[1][1])), rgba)
        i2 = self._vertex(p2, (float(uvs[2][0]), float(uvs[2][1])), rgba)
        self.faces.append((i0, i1, i2))

    def add_quad(
        self,
        p0: Point3,
        p1: Point3,
        p2: Point3,
        p3: Point3,
        colour: Colour,
        tile: str = "plain",
        uvs: Sequence[UV] | None = None,
    ) -> None:
        if uvs is None:
            width = max(_distance(p0, p1), _distance(p3, p2))
            height = max(_distance(p0, p3), _distance(p1, p2))
            u0, v0, u1, v1 = fit_rect_uv(tile, width, height)
            uvs = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        self.add_tri(p0, p1, p2, colour, tile, (uvs[0], uvs[1], uvs[2]))
        self.add_tri(p0, p2, p3, colour, tile, (uvs[0], uvs[2], uvs[3]))

    def add_quad_oriented(
        self,
        p0: Point3,
        p1: Point3,
        p2: Point3,
        p3: Point3,
        desired_normal: Sequence[float],
        colour: Colour,
        tile: str = "plain",
        uvs: Sequence[UV] | None = None,
    ) -> None:
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        flip = nx * desired_normal[0] + ny * desired_normal[1] + nz * desired_normal[2] < 0
        uv_list = list(uvs) if uvs is not None else None
        if flip:
            p1, p3 = p3, p1
            if uv_list is not None:
                uv_list[1], uv_list[3] = uv_list[3], uv_list[1]
        self.add_quad(p0, p1, p2, p3, colour, tile, uv_list)

    # -- surfaces -----------------------------------------------------------

    def add_flat_geometry(
        self, geom: BaseGeometry, z: float, colour: Colour, tile: str = "plain"
    ) -> None:
        for triangle in triangulate_geometry(geom):
            p0 = (float(triangle[0, 0]), float(triangle[0, 1]), z)
            p1 = (float(triangle[1, 0]), float(triangle[1, 1]), z)
            p2 = (float(triangle[2, 0]), float(triangle[2, 1]), z)
            self.add_tri(p0, p1, p2, colour, tile)

    def add_extruded_geometry(
        self,
        geom: BaseGeometry,
        bottom: float,
        top: float,
        colour: Colour,
        tile: str = "plain",
        side_colour: Colour | None = None,
        side_tile: str | None = None,
        include_top: bool = True,
    ) -> None:
        side_colour = colour if side_colour is None else side_colour
        side_tile = tile if side_tile is None else side_tile
        for polygon in iter_polygons(geom):
            polygon = orient(polygon, sign=1.0)
            if include_top:
                self.add_flat_geometry(polygon, top, colour, tile)
            rings = [polygon.exterior, *polygon.interiors]
            for ring in rings:
                coords = list(ring.coords)
                for p1, p2 in zip(coords[:-1], coords[1:]):
                    if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) < 1e-4:
                        continue
                    b1 = (p1[0], p1[1], bottom)
                    b2 = (p2[0], p2[1], bottom)
                    t2 = (p2[0], p2[1], top)
                    t1 = (p1[0], p1[1], top)
                    # Exterior CCW / holes CW: with this winding the face
                    # points away from the building material for both.
                    self.add_quad(b1, b2, t2, t1, side_colour, side_tile)

    def add_box(
        self,
        centre_x: float,
        centre_y: float,
        base_z: float,
        width: float,
        depth: float,
        height: float,
        colour: Colour,
        tile: str = "plain",
        axis: tuple[float, float] = (1.0, 0.0),
        top_colour: Colour | None = None,
        bottom: bool = True,
    ) -> None:
        """Add a box. ``width`` runs along ``axis`` and ``depth`` across it."""
        ux, uy = axis
        norm = math.hypot(ux, uy)
        if norm < 1e-9:
            ux, uy = 1.0, 0.0
        else:
            ux, uy = ux / norm, uy / norm
        vx, vy = -uy, ux
        hw, hd = width / 2.0, depth / 2.0
        top_z = base_z + height

        def corner(su: float, sv: float, z: float) -> Point3:
            return (
                centre_x + ux * hw * su + vx * hd * sv,
                centre_y + uy * hw * su + vy * hd * sv,
                z,
            )

        b00, b10, b11, b01 = (
            corner(-1, -1, base_z),
            corner(1, -1, base_z),
            corner(1, 1, base_z),
            corner(-1, 1, base_z),
        )
        t00, t10, t11, t01 = (
            corner(-1, -1, top_z),
            corner(1, -1, top_z),
            corner(1, 1, top_z),
            corner(-1, 1, top_z),
        )
        top_colour = colour if top_colour is None else top_colour
        self.add_quad_oriented(t00, t10, t11, t01, (0, 0, 1), top_colour, tile)
        if bottom:
            self.add_quad_oriented(b00, b01, b11, b10, (0, 0, -1), colour, tile)
        self.add_quad_oriented(b00, b10, t10, t00, (-vx, -vy, 0), colour, tile)
        self.add_quad_oriented(b10, b11, t11, t10, (ux, uy, 0), colour, tile)
        self.add_quad_oriented(b11, b01, t01, t11, (vx, vy, 0), colour, tile)
        self.add_quad_oriented(b01, b00, t00, t01, (-ux, -uy, 0), colour, tile)

    # -- export -------------------------------------------------------------

    def to_trimesh(
        self,
        name: str,
        cfg,
        atlas_image=None,
        textured: bool = True,
    ) -> trimesh.Trimesh | None:
        if not self.faces:
            return None
        # Local coordinates are (east, north, up).  glTF is Y-up, so map
        # (x, y, z) -> (x, z, -y).  This is a rotation, so winding is preserved.
        vertices = np.asarray(
            [(x, z, -y) for (x, y, z) in self.vertices], dtype=np.float64
        )
        faces = np.asarray(self.faces, dtype=np.int64)
        mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
        mesh.metadata["name"] = name
        if textured:
            texture = atlas_image if atlas_image is not None else make_atlas_image()
            material = trimesh.visual.material.PBRMaterial(
                name=f"{name}Material",
                baseColorTexture=texture,
                metallicFactor=0.0,
                roughnessFactor=0.9,
                doubleSided=False,
            )
        else:
            # Far-LOD chunks are plain vertex-coloured geometry: no atlas, so
            # the files stay tiny and need no texture download.
            material = trimesh.visual.material.PBRMaterial(
                name=f"{name}Material",
                baseColorFactor=[1.0, 1.0, 1.0, 1.0],
                metallicFactor=0.0,
                roughnessFactor=0.9,
                doubleSided=False,
            )
        visual = trimesh.visual.TextureVisuals(
            uv=np.asarray(self.uvs, dtype=np.float64), material=material
        )
        # COLOR_0 multiplies the atlas texture (linear colour, glTF spec).
        visual.vertex_attributes["color"] = np.asarray(
            self.colors, dtype=np.uint8
        )
        mesh.visual = visual
        return mesh


__all__ = [
    "Colour",
    "MeshBuilder",
    "fit_rect_uv",
    "iter_polygons",
    "polygonal",
    "triangulate_geometry",
]
