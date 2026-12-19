# Tudor Vianu school area — static 3D map (Bucharest)

A small, static, real-world-scale 3D map of the streets and buildings around
Colegiul Național de Informatică „Tudor Vianu” in Bucharest, generated from
OpenStreetMap data with tree, hedge and lawn placement detected from freely
downloadable aerial imagery. It has a low-poly **GTA San Andreas–style look
pass**: procedural textures, per-face colours, plastered/brick/stone facades
with a varied facade grammar (shutters, quoins, shopfronts, awnings, several
window and balcony types), tiled roofs with dormers and skylights, rooftop
clutter, painted road markings, raised footpaths with kerbs, fences/hedges
and trees placed on their real crowns. The generated map asset is static — no
traffic, no pedestrians, no gameplay and no AI — but an optional local browser
viewer is included so you can explore it interactively.

The map is organised as a **chunked LOD world** for GTA-style use: the cheap
always-visible layers (ground, roads, greenery, water, markings, footpaths,
school marker) live in one small base GLB, while buildings, trees, fences and
sidewalks are split into 125 m grid cells and exported as separate GLB files at
2–3 detail levels under `output/chunks/`. The viewer streams high detail only
around the camera and keeps a cheap far LOD for the rest of the map, so the
whole 2 km map stays visible from a plane without drawing millions of
triangles.

## Quick start

Python 3.10+ is recommended.

```bash
python -m pip install -r requirements.txt
python build_map.py
```

That single command:

1. geocodes the school with Nominatim and verifies the result;
2. downloads the **2 km × 2 km** OSM extract from Overpass and caches it
   (the default `config.radius_m = 1000` is the half-size of the square map);
3. downloads the matching **Esri World Imagery** tiles (only new tiles are
   fetched when the area grows; downloads run 6 at a time) and warps them onto
   the local metre grid;
4. detects tree crowns, hedges and lawn/green areas in the imagery, then
   builds roads, sidewalks (with kerbs), buildings (with facade/roof detail),
   footpaths, road markings, water, green areas, trees, fences/hedges and the
   school marker;
5. writes the **base GLB** `output/bucharest_tudor_vianu.glb` (flat layers +
   school marker) and the **chunked LOD world** `output/chunks/` (buildings,
   trees, fences and sidewalks per 125 m cell and LOD, plus `manifest.json`);
6. reloads the base GLB to sanity-check nodes, textures and vertex colours.

The build stops there — the GLB + chunks are the deliverable. Preview PNGs are
**not** rendered by default because they are the slowest stage on a large map.
Render them only when you want them, either with `--previews` or with
`python preview.py`. Previews are rendered from the base GLB only, so they show
the flat layers (ground, roads, greenery, footpaths, water, marker) without the
chunked buildings/trees.

Optional flags:

```bash
python build_map.py --radius 500         # override config.radius_m (half-size, metres)
python build_map.py --radius 200         # the original 400 m × 400 m map
python build_map.py --previews           # also render the two preview PNGs (slow)
python build_map.py --refresh            # ignore cached geocode / OSM data
python build_map.py --refresh-imagery    # re-download cached imagery tiles
python build_map.py --no-imagery         # procedural trees/hedges (no download)
python preview.py                        # render previews from the existing GLB only
python view_model.py                     # open the interactive 3D viewer in a browser
```

`scipy` is used for the imagery classification (distance transforms and
morphology); it is listed in `requirements.txt`.

**Time and size at the 2 km default (chunked LOD world):** the cached build
takes about **2 min** on the development machine (imagery detection ≈ 36 s,
geometry ≈ 35 s, chunk + base GLB export ≈ 40 s; measured 1 min 51 s). The
first build of a new area adds the tile download (1,334 tiles, ≈ 25 s with 6
parallel requests). Output: base GLB **5.7 MiB** (68,533 triangles, 7 nodes;
SHA-256 `900C18C4…4657C6`) plus **2,517 chunk GLBs in 494 MiB**
(`output/chunks/`, manifest SHA-256 `DC77AA99…3B00EF`). The viewer loads the
base GLB + manifest + 1,007 far-LOD chunks in about **2 s** locally, and draws
≈ **338k triangles** from the air (vs 5.15 M for the old monolithic model).
The optional `--previews` pass adds ≈ 50 s on an idle machine. The tile cache
is ≈ 57 MiB and the QA overlay ≈ 29 MiB. The original 400 m map
(`--radius 200`) builds in a few seconds. The old monolithic single-GLB build
(`367B8530…6E05FB`, 413 MiB) is replaced by this output.

## Interactive viewer

To orbit around the finished model, inspect it from any angle and toggle
categories:

```bash
python view_model.py
```

This starts a small read-only server on `127.0.0.1:8765` (loopback only, and
it picks a free port if 8765 is busy) and opens
`http://127.0.0.1:8765/viewer/` in your default browser. Press `Ctrl+C` in the
terminal to stop it.

- `python view_model.py --port 9000` chooses a port;
  `python view_model.py --no-browser` prints the URL without opening a browser.
- **Camera:** drag to orbit, scroll to zoom, right-drag to pan. Buttons (or
  keys `1`, `2`, `3`) fly to **Overview**, **Top** (north up) and **School**.
- **Layers:** show or hide each layer — Buildings, Trees, Fences & hedges,
  Greenery, Water, Ground, Roads, Road markings, Footpaths, Sidewalks (with
  kerbs) and School marker. Hiding a chunked layer (Buildings, Trees, Fences,
  Sidewalks) also cancels its pending chunk loads and stops its triangles from
  being drawn. Sun shadows (a static shadow map, refreshed only when a
  casting layer/LOD changes), the ground grid, a live north compass and the
  **triangles drawn** counter are included.
- **Chunked LOD streaming:** the viewer loads `output/bucharest_tudor_vianu.glb`
  (base layers) and `output/chunks/manifest.json`, then shows every chunk at
  its far LOD first (whole map visible from a plane). As you zoom or fly in,
  chunks within `160 m` of the camera switch to LOD0, chunks within `520 m` to
  LOD1, and farther chunks stay at the far LOD. Upgrades arrive in the
  background while the lower LOD stays on screen (no holes), and old LODs are
  disposed once replaced. Hysteresis (0.85× / 1.15× of the thresholds) prevents
  flicker at the boundaries. The stats line reports the triangles actually
  selected for the current view: ≈ **338k** from the air / overview and
  ≈ **450k** at the School view, versus 5.15 M for the full-detail model.
- **Inspect:** click any visible surface to see its category, local
  east/north position and height in metres.
- The viewer fetches `../output/bucharest_tudor_vianu.glb` and
  `../output/chunks/` (manifest + chunk GLBs), so the project folder must keep
  that layout and both must be built. Opening `viewer/index.html` directly
  from disk shows the same start-up instructions instead of a blank page,
  because browsers block `file://` pages from fetching local files.
- Three.js r170 is vendored under `viewer/vendor/` (MIT licence in
  `viewer/vendor/LICENSE-three.txt`), so the viewer needs no internet
  connection and no CDN.

## Outputs

| File | Description |
| --- | --- |
| `output/bucharest_tudor_vianu.glb` | Base world GLB: metres, **Y up**, the always-visible flat layers + school marker |
| `output/chunks/manifest.json` | Chunk index: grid, LOD distances, layers and per-chunk file/triangle count/bounds |
| `output/chunks/buildings/c{ix}_{iy}_L{0,1,2}.glb` | Per-cell building chunks (247 cells × 3 LODs) |
| `output/chunks/trees/c{ix}_{iy}_L{0,1,2}.glb` | Per-cell tree chunks (256 cells × 3 LODs) |
| `output/chunks/fences/c{ix}_{iy}_L{0,1}.glb` | Per-cell fence/hedge chunks (250 cells × 2 LODs) |
| `output/chunks/sidewalks/c{ix}_{iy}_L{0,1}.glb` | Per-cell sidewalk chunks (254 cells × 2 LODs) |
| `output/preview_topdown.png` | Optional top-down preview (north up) of the base layers; only written by `--previews` or `python preview.py` |
| `output/preview_angled.png` | Optional angled preview with soft shading and exaggerated vertical scale; only written by `--previews` or `python preview.py` |
| `data/geocode.json` | Cached Nominatim response |
| `data/osm.json` | Cached Overpass extract |
| `data/imagery/tiles/` | Cached Esri World Imagery XYZ tiles (local analysis only, not redistributed) |
| `data/imagery/detection_overlay.jpg` | QA overlay: fetched imagery + detected tree crowns (red) and hedges (magenta) |
| `data/imagery/analysis_manifest.json` | Imagery source, attribution, bbox, thresholds and detection counts |
| `data/building_styles.json` | Hand-curated, per-building style overrides with provenance |
| `viewer/index.html` | Browser viewer UI (open through `view_model.py`) |
| `viewer/vendor/` | Vendored Three.js r170 modules and MIT licence |

### Base GLB nodes (`output/bucharest_tudor_vianu.glb`, 5.7 MiB, 68,533 tris)

The base GLB holds the cheap layers that are always visible (from the ground
and from a plane), in draw order:

- `Ground` — flat 2,000 m × 2,000 m ground at the local datum; 8 × 8 slightly
  varied procedural `ground` cells so it does not read as one flat slab
  (128 tris)
- `Greenery` — mapped parks/grass plus imagery-detected lawns and grass areas
  (333,004 m² OSM + 107,805 m² imagery = 429,005 m² after merging overlaps;
  28,973 tris, flat 1 cm above ground)
- `Water` — 3 OSM `natural=water` polygons (877 m²: a pond and two small
  water polygons, 59 tris, 2 cm above ground). Only added when water polygons
  exist in the bbox; the 400 m map has none and omits it.
- `Roads` — union of 963 road segments with real widths, 97.13 km and
  568,388 m² of carriageway (16,634 tris, 3 cm above ground)
- `RoadMarkings` — 3,000 lane dashes and 1,756 zebra-crossing stripes painted
  at 358/358 OSM crossing nodes just above the road surface (9,512 tris)
- `Footpaths` — 225 footways/paths + 20 cycleways from OSM (245 ways total),
  raised 5 cm with curbs (12,843 tris)
- `SchoolMarker` — tall red pin/beacon on the main school building (flat PBR
  colour, not textured; 384 tris)

Base scene extents: 2,000.0 × 30.2 × 2,000.0 m. Six of the seven nodes are
textured (atlas + UV + `COLOR_0`); `SchoolMarker` is flat PBR colour.

### Chunk layers (`output/chunks/`, 2,517 GLBs, 494 MiB)

The heavy layers are split into four layers × 125 m grid cells × LODs
(individual mode per (layer, cell, LOD) in `manifest.json`):

| Layer | Cells | LOD0 (near, < 160 m) | LOD1 (mid, < 520 m) | LOD2 (far / airplane) |
| --- | --- | --- | --- | --- |
| `Buildings` | 247 | 4,292,578 tris — full facade/roof grammar, 351.5 MiB | 174,623 tris — plain textured walls + textured roof, 16.6 MiB | 65,214 tris — untextured coloured block (wall colour + roof-colour cap), 5.5 MiB |
| `Trees` | 256 | 525,420 tris — 17,514 full low-poly trees (30 tris each), 44.8 MiB | 245,196 tris — stub trunk + octahedron canopy (14 tris each), untextured, 20.0 MiB | 140,112 tris — octahedron blob only (8 tris each), 11.6 MiB |
| `Fences` | 250 | 157,050 tris — posts, pickets, pillars, hedge boxes, 20.3 MiB | 36,040 tris — plain panels + hedge/barrier boxes, untextured, 3.2 MiB | — (not generated) |
| `Sidewalks` | 254 | 127,902 tris — raised strips with kerbs, 18.1 MiB | 27,855 tris — flat paving strips, untextured, 2.5 MiB | — (not generated) |

All LODs together contain 5.86 M triangles. The heavy layers are the same
content as before: 3,797 buildings; 17,514 trees (17,323 imagery-detected
crowns, 52 OSM nodes, 139 along 5 OSM tree rows); 28 OSM barriers (6,011 m),
the school perimeter fence (348 m, 5 runs), 782 imagery hedges (2,799 m) and
2,101 front-yard iron fences (20,317 m); sidewalks cover 237,703 m² with
35,591 m² of kerb band. LOD1 fences/sidewalks and all LOD2 chunks are
untextured (vertex colours only), which keeps the ~1,000 initial far-chunk
files tiny and fast to load; LOD0 chunks embed the full JPEG atlas (≈ 50 KiB)
and buildings/trees LOD1 embed a 256 px JPEG atlas (≈ 13 KiB).

### Chunked LOD world

- **Grid:** 125 m cells (`config.chunk_size_m`), 16 × 16 = 256 on the 2 km
  map, 4 × 4 on the 400 m map; file names `c{ix:02d}_{iy:02d}_L{lod}.glb` with
  `ix` increasing east and `iy` increasing north from `-radius`.
- **Assignment:** a whole building/tree/fence run goes to the cell containing
  its anchor point (building representative point, tree position, fence run
  midpoint); sidewalks are clipped to each cell. Manifest `bounds` are the
  actual mesh AABBs (some objects cross a cell edge slightly), used for the
  camera-distance tests. Empty cells produce no file.
- **LOD selection (viewer):** distance from the camera to the chunk AABB;
  `< 160 m` → LOD0, `< 520 m` → LOD1, otherwise the layer's far LOD
  (`chunk_lod_near_m` / `chunk_lod_mid_m` in `config.py`, written into the
  manifest). Hysteresis: upgrades only below 0.85× the threshold, downgrades
  only above 1.15×, so chunks do not flicker at the boundary.
- **Streaming (viewer):** loads the base GLB and manifest, then requests all
  1,007 far-LOD chunks (priority: nearest first, 8 concurrent requests, HTTP/1.1
  keep-alive via `view_model.py`); the loader closes when they are all in
  (~2 s locally). As the camera moves, chunks needing a different LOD are
  queued; the current LOD stays visible until the new file has loaded (no
  holes), then the old mesh, geometry, material and texture are disposed.
  Stale coarser loads are discarded if a closer LOD is already pending.
  Hidden layers are skipped and their pending loads cancelled.
- **Shadows:** only LOD0/LOD1 chunk meshes of Buildings, Trees and Sidewalks
  cast into the static shadow map; it is refreshed only when a casting chunk
  swaps LOD (not on camera rotation) or a casting layer is toggled.
- **Drawn triangles:** with the current camera, the stats line shows
  337.8k triangles from the overview (base 68.5k + far LODs), 448.3k at the
  School preset and 308.2k with Buildings hidden — versus 5.15 M before.
- **Determinism:** chunk builders are seeded and exported in sorted order;
  `output/chunks/` is wiped on every build so stale cells from a larger radius
  never remain.
- The optional previews (`--previews` / `python preview.py`) render the base
  GLB only, so they show the flat layers without chunked buildings/trees.

### Coordinates

- Origin `(0, 0, 0)` is the geocoded school point on the ground plane at the
  centre of the square map (local ground datum is `Y = 0`).
- GLB axes: **+X = east, +Y = up, +Z = south** (right-handed glTF Y-up).
- Preview top-down axes: X = east, Y = north.
- All geometry is in metres. The local tangent-plane projection is centred on
  the school; over a few kilometres its error is negligible.

## Procedural look (what is generated, not photographed)

No photo pixels or downloaded textures are embedded. Every surface is
coloured from a deterministic, code-generated texture atlas plus linear-RGBA
vertex colours:

- **Atlas:** a 512 × 512 PNG with a 4 × 4 grid of 16 tiles — `plain`,
  `plaster`, `brick`, `stone`, `panel`, `wood`, `glass`, `roof_tile`,
  `roof_shingle`, `roof_flat`, `asphalt`, `paving`, `grass`, `ground`,
  `gravel`, `water` — built with fixed seeds in `style.py`. Each face's UVs
  sit inside a single cell (padded, aspect-fitted), so no texture wrapping or
  cross-cell bleeding is needed. Tile patterns are near-white and multiplied
  by per-vertex linear colours stored in glTF `COLOR_0`; materials are
  non-metallic, roughness 0.9.
- **Facades:** darker proud plinth, main wall field with a subtle grime band
  above the plinth and a shadow band under the eaves, slim string courses at
  upper floor lines (only on styles that call for them), and a projecting
  cornice under pitched roofs. Each style picks a **facade grammar** rather
  than one repeated window:
  - window types: *casement*, *tall*, *paired* (two sashes per bay), *wide*,
    *panel* (ribbon glazing with mullions), *curtain* (glass office bands),
    *shop* and *arched* (framed semicircular fan head);
  - optional **shutters** (louvred wood boxes flanking the window), light
    stone **quoins** wrapping exterior corners, and a rusticated plinth with
    horizontal grooves;
  - ground floors: *entrance* (door plus stone steps and a canopy),
    *rusticated*, *plain*, or *shopfront* (large mullioned glazing with a
    sign band or a sloped fabric awning);
  - a few upper-floor windows are deliberately omitted on older non-panel
    buildings. Current distribution: 30 tall, 28 paired, 19 panel, 10 wide,
    4 casement, 3 arched, 1 shop; 26 buildings with shutters, 24 with quoins,
    10 with a rusticated base, 2 with shopfronts/awnings.
- **Balconies:** each style picks a railing type — *panel* (solid rendered
  parapet, typical of panel blocks on every second bay above ground),
  *iron* (top/bottom rails with vertical bars), *glass* (pale balustrade
  with a dark cap rail) or *stone* (solid parapet with cap and corner
  posts). Balconies cast a soft painted shadow on the wall beneath the slab;
  the count is capped at 120 per building. Current distribution among
  balcony owners: 19 panel, 12 iron, 6 glass, 5 stone (53 without balconies).
- **Roofs:** flat roofs get a trim-coloured parapet ring, an inset textured
  deck and up to three deterministic rooftop boxes on larger decks. Pitched
  roofs are hipped, gabled or lofted (see below), with roof-tile/shingle
  texture, an occasional chimney (68 % chance, area ≥ 55 m²), eave gutters
  and downpipes on the longest facade, small gabled **dormers** on 19
  rectangular roofs, and procedural **skylights** on some roof slopes.
- **Road markings:** centre lane dashes on drivable roads at least 6.8 m wide
  (plus extra dashes at ±¼ width when at least 10.5 m wide), skipped near
  segment ends and at service/track/living-street/pedestrian ways. Zebra
  crossings are generated at all 16 OSM crossing nodes, centred on the nearest
  road and clipped to the bbox. Stop lines, arrows, parking bays and painted
  text are not generated, and these markings are a plausible inference — OSM
  has no actual lane-paint layer.
- **Footpaths:** OSM `footway`/`cycleway`/`pedestrian`/`steps`/`path` ways
  become buffered, raised strips (per-type default widths, e.g. 1.8 m for
  footway, 2.2 m for cycleway), clipped to the bbox and with road surfaces
  cut out. Cycleways use reddish asphalt. Footways that overlap generated
  0.15 m sidewalks are lower (0.05 m) and are hidden there.
- **Kerbs:** a 0.22 m stone band (atlas `stone`, colour `kerb`) is painted on
  the sidewalk mesh along the carriageway edge, raised 1.2 cm above the
  sidewalk top so it reads as a kerbstone row without a visible step.
- **Trees, hedges and lawns from imagery (default):** the `Trees`, `Fences`
  and `Greenery` layers are filled from the satellite imagery pass described
  in the next section. Trees still use a 5-sided trunk prism and a faceted
  icosahedron canopy in six greens; each tree gets its position, crown radius
  and trunk height from the detected crown. OSM `natural=tree` nodes (52)
  and `natural=tree_row` ways (5 rows, trees spaced along them and kept off
  roads and 1.2 m clear of buildings) are always drawn verbatim as well.
  In the current 2 km area 17,323 tree crowns, 782 hedges and 107,805 m² of
  lawn are detected.
- **Fences (`Fences` node, not from imagery):**
  - *OSM barriers* — ways tagged `barrier=fence|wall|hedge|railing|guard_rail|retaining_wall`
    are drawn along their mapped geometry (28 ways, 6,011 m in the 2 km area:
    12 fences, 12 walls, 2 hedges, 1 retaining wall, 1 guard rail; this
    includes the Russian embassy perimeter);
  - *school perimeter fence* — the school grounds polygon inset by 0.55 m,
    built as a 0.24 m stone plinth, dark iron panel up to 1.75 m and square
    stone pillars with caps every 3.4 m. Openings (2.4 m half-width) are cut
    wherever a road or footpath crosses the fence line, a pedestrian gate is
    opened opposite the school building, and the fence stops at buildings;
  - *front-yard iron fences* — for house-style buildings (not panel blocks or
    institutions) set back 1.2–13 m from the sidewalk, an iron fence follows
    the outer sidewalk edge across the building frontage: 1.15 m tall with a
    post every 2.4 m and a 1.5 m gate gap at the boundary point nearest the
    building. Runs are skipped where a footpath crosses the sidewalk edge,
    where the space behind is mapped greenery, or where an imagery-detected
    hedge already stands within 1.2 m (2,101 fences, 20,317 m in the current
    area).
- **Procedural fallback (`--no-imagery`, or when imagery cannot be
  fetched):** the previous purely procedural street furniture returns, so the
  map still builds offline. Tree layers:
  - *park scatter* — a deterministic jittered grid inside mapped green areas,
    keeping clear of roads, sidewalks, footpaths and buildings (240 trees, the
    configured cap);
  - *street trees* — rows planted in the sidewalk strip, 0.72 m from the kerb
    of every primary/secondary/tertiary/residential/unclassified/living-street
    road with a sidewalk, spaced 8.5 m (±10 %, 12 % skipped) with small
    sideways jitter. A tree is only kept if it is on the sidewalk, at least
    1.5 m from any other carriageway (this clears junctions and side streets),
    3.2 m from a crossing node, 1.6 m from a footpath and 2.2 m from a
    building, and at least 5.4 m from the previous street tree. Street trees
    have a taller, narrower crown (trunk 3.2–4.2 m, radius 1.7–2.4 m) so they
    clear the pavement and facades; 280 are placed (the configured cap);
  - *schoolyard trees* — a jittered grid inside the geocoded school grounds
    (OSM `way/27621229`, 8,917 m²), clear of buildings (2.8 m), roads,
    sidewalks, footpaths and the fence line;
  - *front-yard hedges* — about 35 % of the set-back house frontages get a
    0.55 m deep, ~1.25 m tall hedge instead of an iron fence.
  These fallback positions are plausible inferences from the OSM
  street/building layout, not surveyed objects. The per-layer caps in
  `config.py` are fixed numbers, so on the 2 km map they are reached quickly
  (the fallback is much sparser than the imagery-derived trees).

## Imagery: automatic download, detection and licensing

- **Source:** Esri World Imagery XYZ tiles at zoom 19 (≈0.21 m/px here; no
  API key). `imagery.py` computes the tile range for the current OSM bbox,
  downloads missing tiles into `data/imagery/tiles/<z>/<x>_<y>.jpg` (6
  parallel requests, `config.imagery_workers`; each tile has a retry loop),
  and stitches them. When the map is extended (`--radius`, new area) only the
  new border tiles are downloaded. At 2 km the mosaic uses 1,406 tiles
  (1,334 newly downloaded + the 72 already cached from the 400 m area).
  `--refresh-imagery` re-downloads cached tiles; `--no-imagery` skips the pass
  entirely.
- **Local grid:** the mosaic is warped onto a north-up 0.21 m/px grid in the
  same local east/north metres as the OSM layers (9,524 × 9,524 px for the
  2 km area; 1,905 × 1,905 px for 400 m), using an affine transform derived
  from the existing projection. A vector overlay check confirms OSM
  buildings/roads sit on the imagery. Detection takes ≈ 36–47 s on the
  9,524² grid (fully cached tiles, 0.21 m resolution, depending on machine
  load).
- **Caching note:** cached tiles are re-encoded JPEGs (quality 90), so the
  very first build that downloads a tile and a later build reading it from
  the cache can differ by a handful of borderline pixels (current run:
  17,323 crowns / 782 hedges / 107,805 m² lawns vs 17,448 / 738 / 108,564
  on the download run). Once tiles are cached, detection is deterministic
  (identical GLB hashes on repeated builds).
- **Detection pipeline (all on that grid, deterministic):**
  1. *Vegetation mask* — Excess Green (`2G − R − B > 0.045`), green-dominant
     (`G > 1.03 R`), saturation > 0.16 and value > 0.05.
  2. *Hedges* — narrow, elongated textured-vegetation components (length ≥
     2.6 m, width ≤ 1.5 m, rectangular fill ≥ 0.5) become oriented hedge
     boxes; they are removed from the tree mask.
  3. *Tree crowns* — vegetation whose local luminance contrast (std in a
     1.5 m window) exceeds 0.022 is "textured" (leaves) rather than smooth
     (lawn, road, roof). Small gaps are closed (0.6 m), speckle is opened
     away (0.15 m), blobs under 2 m² are dropped and pinholes are filled.
     The Euclidean distance transform of the canopy mask gives a crown radius
     at each peak; peaks are taken greedily from the largest radius down with
     an exclusion radius of `max(2.4 m, 1.08 × radius)`, which splits touching
     crowns in the park. Crown radii are clamped to 1.35–4.3 m. Centres on a
     road surface or inside a building footprint are rejected using vector
     masks rasterised from OSM.
  4. *Lawns / green areas* — smooth vegetation outside the canopy, hedge,
     road, building and footpath masks, opened/closed and filtered to
     components ≥ 8 m², traced (marching squares via matplotlib) into
     polygons simplified to 0.5 m. They are unioned with the OSM greenery
     into the `Greenery` node.
  5. *Trees in 3D* — each detected crown becomes one low-poly tree at its
     centre, canopy radius from the detection (±5 % seeded jitter) and trunk
     height `0.9 + 0.9 × radius` (±8 %, clamped 1.6–5.6 m).
- **Outputs:** only derived geometry is exported — tree points/radii, hedge
  boxes and lawn polygons. No imagery pixels are embedded in the GLB or copied
  into `output/`. The QA overlay `data/imagery/detection_overlay.jpg` (fetched
  imagery with red circles for trees and magenta lines for hedges) and
  `data/imagery/analysis_manifest.json` are written next to the tile cache.
- **Fallback:** if tiles cannot be fetched and none are cached, or imagery is
  disabled, the build prints a warning and uses the procedural trees/hedges.
- **Attribution and use:** imagery © Esri, Maxar, Earthstar Geographics, and
  the GIS User Community (as recorded in the manifest). Tiles are cached
  locally only for this analysis; keep the cache and the QA overlay out of any
  redistribution of the map. Any public or commercial use of the imagery must
  follow Esri's terms.

## How the current map was built

- **School location:** Nominatim query
  `Colegiul National de Informatica Tudor Vianu, Bucuresti`.
  The result is checked for `amenity=school`, the name `Tudor Vianu`, and
  Bucharest. Current result: OSM `way/27621229` at
  `44.4578714, 26.0797783` (Strada Arhitect Ion Mincu 10).
- **Area:** 2 km × 2 km, derived from `config.radius_m = 1000.0` (half-size).
  Bbox: S 44.448888, W 26.067193, N 44.466855, E 26.092364. Overpass returned
  5,799 elements, and ways/relations intersecting the bbox are clipped to the
  box. The download query includes OSM street detail (`natural=tree`,
  `tree_row`, `barrier=*`), and the cache in `data/osm.json` is refreshed
  automatically when the area or the query changes. Parsed: 963 road
  segments, 245 foot/cycle ways, 358 crossings, 3,797 buildings, 68 green/water
  areas, 52 mapped trees, 5 tree rows and 28 mapped barriers; 3
  `highway=* area=yes` features and 55 crossing footway lines are skipped.
- **Imagery pass (2026-12-19):** 1,406 Esri World Imagery tiles at zoom 19
  (37 × 38 tiles = 9,472 × 9,728 px mosaic, ≈0.21 m/px at this latitude)
  cover the bbox. On the 0.21 m local grid the detector finds **17,323 tree
  crowns**, **782 hedges** (2,799 m) and **107,805 m² of lawn/green areas**;
  the trees replace the procedural street/schoolyard/park scatter. The QA
  overlay is in `data/imagery/detection_overlay.jpg` (29 MiB).
- **Water:** 3 OSM `natural=water` polygons (877 m² total; way/1092796819 is
  tagged `water=pond`) lie in the 2 km bbox and are drawn as the `Water` node.
- **Streetscape (procedural parts):** `streetscape.py` still builds the
  kerbs, the school perimeter fence and the front-yard iron fences from OSM
  road/sidewalk/building geometry; the OSM barriers, hedges and trees are
  drawn from OSM / the imagery pass (see *Imagery* above). OSM here maps 52
  tree nodes, 5 tree rows and 28 barrier ways (12 fences, 12 walls, 2 hedges,
  1 retaining wall, 1 guard rail) in the 2 km bbox.
- **Chunked export:** buildings, trees, fences and sidewalks are routed into
  125 m grid cells while they are generated (`chunks.py::ChunkBuilders`), at
  LOD0/1/2 (buildings, trees) or LOD0/1 (fences, sidewalks). `export.py`
  writes the base GLB (Ground, Greenery, Water, Roads, RoadMarkings,
  Footpaths, SchoolMarker; 5.7 MiB, extents 2,000.0 × 30.2 × 2,000.0 m), then
  wipes and rewrites `output/chunks/` (2,517 GLBs + `manifest.json`, 494 MiB;
  full scene extents with chunks 2,001.8 × 73.4 × 2,001.8 m).
- **Elevation:** no DEM is used. The ground is a flat plane at the local datum
  (`config.ground_elevation_m = 0.0`).
- **Roads:** a road's width comes from `width`, else `lanes × 3.0 m`, else a
  per-highway-type default. Overlapping road buffers are unioned, so
  intersections have no overlapping surfaces. Of the 963 current road
  segments, 47 have an explicit `width` tag, 489 use `lanes` and 427 use
  highway-type defaults. Widths range 3–18 m. Highway types: 352 residential,
  258 service, 208 primary, 75 tertiary, 40 secondary, 6 tertiary_link,
  8 primary_link, 4 secondary_link, 5 busway, 4 living_street, 3 pedestrian.
- **Sidewalks:** separate strips on both sides by default, 1.5 m wide.
  `sidewalk=no/left/right`, `sidewalk:width` and side-specific widths are
  honoured. Sidewalk strips are unioned and the entire road union is
  subtracted, so they never cross an intersection (measured overlap 0.000 m²).
  237,703 m² of sidewalks and 35,591 m² of kerb band are generated.
- **Buildings — heights:** `height`, else
  `(building:levels + roof:levels) × 3.0 m`, else the default of 3 levels
  (9 m). Values are clamped to 2.5–120 m. Footprints are extruded with
  courtyards/holes handled, including multipolygon relations.
- **Roofs:** the selected style proposes `flat`, `hipped` or `gabled`. A
  gabled roof needs one hole-free, near-rectangular footprint (rectangularity
  ≥ 0.92, sides ≥ 2.5 m, not cut by the map edge); a hipped roof uses the
  footprint's minimum rotated rectangle when rectangularity ≥ 0.82 and the
  footprint is not clipped. Everything else pitched gets a **loft roof**:
  inset `buffer(-s)` bands are triangulated and lifted toward the roof
  height by each vertex's distance to the footprint boundary, so concave
  wings, courtyards and boundary-clipped houses still get a pitched roof
  that follows their real outline. Roof height is
  `roof_height_m` clamped so at least 2.5 m (max 55 %) of wall remains.
  Current split: 715 flat, 1,760 hipped, 515 gabled, 807 loft.
- **Building styles and provenance:** each building gets a deterministic style
  from `style.py` (rule families: school, hospital, church, palace,
  historic_block, villa_large, villa_interwar, villa_neo_romanian,
  villa_modern, villa, walkup, panel_block, office, commercial, market).
  Current counts (3,797 buildings): 1,553 villa_interwar, 958
  villa_neo_romanian, 398 villa_modern, 265 panel_block, 249 villa_large,
  127 building, 98 walkup, 44 historic_block, 36 office, 23 hospital, 15
  school, 14 commercial, 8 church, 7 villa, 1 each market and palace.
  Thirteen OSM ways have hand-curated overrides in
  `data/building_styles.json`; the other 3,784 use the deterministic inferred
  palette. Confidence: 4 high, 8 medium, 3,785 inferred. Inferred does not
  mean measured — it is a plausible palette, not a survey of real facades.
- **School marker:** placed automatically at an interior point (centroid when
  inside, otherwise representative point) of the largest `building=school`
  polygon inside the geocoded school grounds — currently OSM
  `way/515129829` (the main school building, 12 m tall, 2,291 m²). It sits at
  local east 28.4 m, north 3.7 m. Use
  `config.school_marker_offset_m = (east_m, north_m)` to nudge it by hand.

## Reference photos and attribution

Style overrides are visual approximations informed by freely licensed
reference photographs and OSM tags:

- **Photographs:** eleven overrides were informed by photographs by
  **Joe Mabel** on **Wikimedia Commons**, licensed
  **[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)**. The
  exact file titles are recorded in the `source` field of each entry in
  `data/building_styles.json`. Photos were consulted only to choose
  approximate wall/trim/roof/window colours and basic feature choices
  (e.g. tiled hipped roof, wooden church); no photo files, crops, or
  photo-derived textures are included in the repository or the GLB, and only
  hand-entered colours and rules are applied.
- **OSM tags:** Palatul Kiseleff (`way/281696716`) takes its colours/roof
  intent from `name`, `roof:colour=orange`, `roof:shape=hipped`.
- **Unreferenced:** the school sports hall override
  (`way/515129829`'s neighbour `way/515129828`) uses an inferred campus
  palette, and the other 3,784 buildings have no override at all.
- **Imagery:** tree, hedge and lawn positions were derived from **Esri World
  Imagery** tiles (zoom 19; attribution *Esri, Maxar, Earthstar Geographics,
  and the GIS User Community*, recorded in `data/imagery/analysis_manifest.json`).
  Tiles are cached under `data/imagery/` for local analysis only; no imagery
  pixels are included in the GLB, and the tile cache and QA overlay are not
  meant for redistribution. Use of the imagery is subject to Esri's terms.
- Mapillary was not used (no token). No Google Street View or other
  restricted imagery was downloaded. Some reference photo addresses were
  ambiguous or showed neighbouring villas; those overrides are marked
  `medium` confidence and are described in the JSON `source` text.

## Data quality notes (important)

These are real gaps in the OSM data/snapshot or limits of the look pass, not
silently invented facts:

- **Water is minimal:** only 3 small OSM `natural=water` polygons (877 m²
  total, including an 836 m² pond in the park east of the school) lie in the
  2 km bbox. Larger lakes north of the bbox (Herăstrău) are outside the map.
- **Heights are mostly defaulted:** 3,281 of 3,797 buildings have neither
  `height` nor `building:levels` and use the requested default of 3 levels
  (9 m). Of the other 516, 425 use `building:levels` and 91 use a `height`
  tag. Current modelled range: 3–70 m, median 9 m.
- **Colours are almost entirely inferred:** OSM has only 3 `building:colour`,
  1 `building:material` and 2 `roof:colour` tags in this extract. Window
  counts and styles, shutters, quoins, balconies, awnings, shopfronts,
  dormers, skylights, chimneys, rooftop boxes, doors, road dashes and the
  fallback tree scatter are plausible procedural detail, not mapped data.
  Tree/hedge/lawn positions come from the satellite imagery pass instead (see
  *Imagery*).
- **Questionable OSM footprint:** `way/803252339` is tagged
  `building=apartments` + `building:levels=9` + `substation=heat-exchanger`
  but has only a ~1.0 m² footprint (`east ≈ -200 m, north ≈ 4 m`, now well
  inside the 2 km map). Following the tags it is modelled as a 27 m high
  sliver. It is kept rather than silently deleted — edit the OSM data or add
  a style override to tone it down.
- **Boundary clipping:** buildings crossing the boundary are clipped to the
  bbox (parts under 1 m² are dropped). Their cut sides still receive
  procedural facade/roof detail, and balconies on a clipped edge can project
  slightly past the 2 km box (scene extents 2,001.8 m × 2,001.8 m). Loft
  roofs avoid the rotated-rectangle overhang on clipped houses.
- **Roof forms are inferred:** 89 buildings carry a `roof:shape` tag (24 flat,
  16 gabled, 34 hipped, 5 mansard and 10 other forms); the rest follow the
  style rules above. 807 irregular/clipped footprints use faceted loft roofs,
  which read as low-poly hipped roofs rather than surveyed roof geometry.
- **Sidewalks:** 49 road segments have `sidewalk=no` and 79 have only one side
  (`right`); they are left without a sidewalk on the disabled side as OSM
  specifies. `sidewalk=separate` still gets generated strips because separate
  sidewalk geometry is not imported.
- **Footpaths:** 55 crossing footway lines are skipped and replaced by zebra
  markings generated from the 358 `highway=crossing` nodes. Path types inside
  the bbox are 197 `footway`, 21 `steps`, 20 `cycleway`, 4 `path` and 3
  `pedestrian` ways.
- **OSM detail is sparse:** the 2 km bbox has 52 `natural=tree` nodes, 5
  `natural=tree_row` ways and 28 barrier ways (12 fences, 12 walls, 2 hedges,
  1 retaining wall, 1 guard rail). The other trees, hedges and lawns come from
  the imagery detector; the school perimeter fence, the 2,101 front-yard iron
  fences and the kerbs remain procedural inferences from the OSM
  street/building layout (no imagery is used for fences).
- **Imagery-derived detail is only as good as the imagery:** tree positions
  are crown centres visible in one leaf-on snapshot (capture date is not
  published in the tile service), not surveyed trunk positions. Crown radius
  is the distance-transform radius of the detected canopy, trunk height is a
  heuristic, and species, exact height, young/leafless trees, trees hidden
  under deep shadow or by buildings, and trees whose crowns merge into a
  continuous canopy are not resolved one-to-one (dense park canopy is tiled
  with trees every ~4 m instead). Hedges are only those visible as narrow
  textured strips (782, 2,799 m) — low or smooth hedges are missed. Lawns are
  polygons traced from a 0.21 m classification raster. `--no-imagery` gives
  the purely procedural fallback (no lawn polygons; tree/hedge caps in
  `config.py` apply).
- **Fence/carriageway check:** fence runs are generated only along the outer
  sidewalk edge / OSM barrier geometry and skip footpath crossings; tree
  centres are rejected inside building footprints and on carriageways, but
  crowns may overhang facades and roads as real trees do. The 2 km fence
  layer is much denser than before (2,101 front-yard fences, 20.3 km).
- **OSM snapshot:** fetched `2026-12-19T20:50:48Z` from the Overpass France
  instance (5,799 elements); Nominatim returned the English name/address for
  the same verified object.
- **Size warning:** the 2 km output is now a base GLB (5.7 MiB) plus 2,517
  chunk files (494 MiB on disk, 5.86 M triangles across all LODs). The viewer
  loads the base GLB + 1,007 far-LOD chunks (~338k triangles drawn from the
  air) in about 2 s locally, and full-detail LOD0 chunks only for cells near
  the camera; an idle view renders nothing (on-demand rendering). For a
  lighter disk footprint use `--radius 500` (1 km × 1 km) or `--radius 200`.
- **Chunk count:** every layer/cell/LOD is a separate HTTP request when it is
  first needed. Most chunks (every non-empty cell) are kept at their far LOD
  once loaded, while LOD0/LOD1 meshes are loaded and disposed as the camera
  moves; on a slow disk or single-threaded server the first load takes longer
  (the bundled `view_model.py` uses a threading server with HTTP/1.1
  keep-alive).

OpenStreetMap data © OpenStreetMap contributors, available under the Open
Database License (ODbL 1.0). Imagery © Esri, Maxar, Earthstar Geographics,
and the GIS User Community (cached locally under `data/imagery/` for
analysis only). Reference photo credits as listed above and in
`data/building_styles.json`.

## Configuration

Edit `config.py` or override the radius on the command line. Main knobs:

| Setting | Default | Purpose |
| --- | --- | --- |
| `radius_m` | `1000.0` | Half-size of the square map (m); 1000 → 2,000 × 2,000 m (use 200 for the old 400 m map) |
| `chunk_dir`, `chunk_size_m` | `output/chunks`, `125.0` | Chunked LOD output folder and grid cell size (16 × 16 cells at 2 km) |
| `chunk_lod_near_m`, `chunk_lod_mid_m` | `160.0`, `520.0` | Viewer LOD switch distances (LOD0 inside near, LOD1 inside mid, far LOD beyond) |
| `chunk_atlas_jpeg_quality`, `chunk_lod1_atlas_px` | `88`, `256` | Embedded JPEG atlas quality for chunks and pixel size of the LOD1 atlas |
| `meters_per_level` | `3.0` | Metres per building level |
| `default_building_levels` | `3.0` | Fallback when height tags are absent |
| `default_sidewalk_width_m` | `1.5` | Default sidewalk strip width |
| `gable_roof_height_m`, `hipped_roof_height_m` | `3.0` | Fallback roof heights |
| `roof_overhang_m` | `0.25` | Hipped-roof eave overhang |
| `roof_loft_steps` | `4` | Bands used by loft roofs on irregular footprints |
| `parapet_height_m`, `parapet_inset_m` | `0.45`, `0.32` | Flat-roof parapet and deck inset |
| `chimney_probability` | `0.68` | Deterministic chance of a chimney on pitched roofs |
| `max_balconies_per_building` | `120` | Cap on balconies per building |
| `shopfront_height_m`, `shopfront_sill_m` | `2.65`, `0.35` | Ground-floor shop glazing height and sill |
| `sign_band_height_m`, `awning_depth_m`, `awning_drop_m` | `0.42`, `0.85`, `0.30` | Shop sign band and sloped fabric awning |
| `canopy_depth_m`, `canopy_thickness_m` | `0.85`, `0.12` | Entrance door canopy |
| `quoin_width_m`, `quoin_offset_m` | `0.45`, `0.028` | Corner quoin blocks |
| `railing_height_m`, `railing_bar_spacing_m` | `0.92`, `0.28` | Iron/glass balcony railings |
| `downpipe_size_m`, `skylight_probability` | `0.10`, `0.45` | Downpipes and roof-slope skylights |
| `lane_dash_min_road_width_m`, `crosswalk_stripe_length_m` | `6.8`, `2.4` | Marking rules |
| `imagery_enabled`, `imagery_zoom`, `imagery_resolution_m` | `True`, `19`, `0.21` | Automatic Esri World Imagery pass and local grid resolution |
| `imagery_tile_url`, `imagery_attribution`, `imagery_cache_dir` | Esri URL / attribution / `data/imagery` | Tile source, required attribution and tile cache |
| `imagery_workers`, `imagery_timeout_s`, `imagery_retries` | `6`, `25`, `3` | Parallel tile downloads and per-tile network retry |
| `overpass_timeout_s`, `request_timeout_s` | `300`, `300` | Overpass query timeout and HTTP request timeout (raised for the 2 km extract) |
| `veg_exg_min`, `veg_green_ratio_min`, `veg_saturation_min` | `0.045`, `1.03`, `0.16` | Vegetation colour thresholds (0–1 RGB) |
| `canopy_texture_window_m`, `canopy_texture_min` | `1.5`, `0.022` | Leaf-texture contrast that separates tree crowns from smooth lawns |
| `canopy_close_m`, `canopy_open_m`, `canopy_peak_window_m` | `0.6`, `0.15`, `2.0` | Canopy clean-up and peak-finding window |
| `tree_min_crown_radius_m`, `tree_max_crown_radius_m` | `1.35`, `4.3` | Accepted crown radius range (clamped when rendered) |
| `tree_min_spacing_m`, `tree_spacing_factor` | `2.4`, `1.08` | Minimum tree spacing and exclusion per metre of crown radius |
| `hedge_min_length_m`, `hedge_max_width_m`, `hedge_min_rectangularity` | `2.6`, `1.5`, `0.5` | Hedge detection shape limits |
| `green_min_area_m2`, `green_simplify_m` | `8.0`, `0.5` | Lawn/green-area detection and outline simplification |
| `imagery_debug_overlay` | `True` | Write `data/imagery/detection_overlay.jpg` for visual QA |
| `tree_seed`, `max_tree_count` | `20261219`, `240` | Deterministic park tree scatter (fallback only) |
| `kerb_width_m`, `kerb_raise_m` | `0.22`, `0.012` | Sidewalk kerb band width and height above the sidewalk |
| `street_tree_spacing_m`, `max_street_tree_count` | `8.5`, `280` | Procedural fallback street-tree row spacing and cap |
| `street_tree_trunk_height_m`, `street_tree_canopy_radius_m` | `(3.2, 4.2)`, `(1.7, 2.4)` | Street-tree crown size |
| `street_tree_kerb_setback_m`, `street_tree_skip_probability` | `0.72`, `0.12` | Planting offset from the kerb and random gaps |
| `street_tree_road_clearance_m`, `street_tree_crossing_clearance_m`, `street_tree_building_clearance_m` | `1.5`, `3.2`, `2.2` | Junction, crossing and facade clearances |
| `max_yard_tree_count`, `yard_tree_spacing_m` | `36`, `8.5` | Schoolyard tree scatter |
| `school_fence_inset_m`, `school_fence_height_m`, `school_fence_plinth_height_m` | `0.55`, `1.75`, `0.55` | School perimeter fence position and proportions |
| `school_fence_pillar_spacing_m`, `school_fence_gate_half_width_m` | `3.4`, `2.4` | School fence pillars and gate width |
| `yard_fence_height_m`, `yard_fence_min_setback_m`, `yard_fence_max_setback_m` | `1.15`, `1.2`, `13.0` | Front-yard iron fence height and which houses get one |
| `yard_fence_gate_width_m`, `yard_fence_hedge_probability` | `1.5`, `0.35` | Gate gap and share of hedges vs iron fences |
| `hedge_width_m`, `hedge_height_m` | `0.55`, `1.25` | Front-yard hedge size |
| `style_overrides_path` | `data/building_styles.json` | Curated per-building overrides |
| `school_marker_offset_m` | `(0.0, 0.0)` | Manual marker nudge in local east/north metres |
| `school_marker_height_m` | `28.0` | Height of the red marker pin |
| `colors` | palette | Base tones multiplied by the procedural atlas |
| `overpass_endpoints` | list | Tried in order until one returns the school data |

If you change `--radius`, the cached OSM extract is automatically ignored and
downloaded again for the new bbox. Imagery tiles are cached per tile, so the
existing tiles are reused and only the new border tiles are fetched.
`radius_m` is the **half-size**: the map is `2 × radius_m` wide (the 2 km map
has `radius_m = 1000`).

## Project layout

```
config.py                  configuration, palette and detail settings
fetch.py                   Nominatim geocoding, Overpass download, OSM parsing/projection
imagery.py                 Esri tile download/cache, local metric grid, tree/hedge/lawn detection
roads.py                   road width rules, road/sidewalk buffers and unions
style.py                   building style rules, curated overrides loader, procedural atlas
mesh.py                    textured/vertex-coloured mesh builder and polygon triangulation
buildings.py               heights, RoofSpec selection, building styles, school-marker placement
details.py                 facades, roofs, balconies, chimneys, parapets, markings, paths, trees
streetscape.py             inferred kerbs, street/schoolyard trees, fences and hedges
chunks.py                  chunked LOD world: 125 m grid, per-cell builders, chunk GLBs + manifest
export.py                  base scene assembly, base GLB export and chunk export orchestration
preview.py                 optional top-down and angled PNG rendering (python preview.py / --previews)
view_model.py              loopback-only server that opens the interactive viewer
viewer/index.html          Three.js viewer (orbit/pan/zoom, layers, inspect, presets)
viewer/vendor/             vendored Three.js r170 modules and licence
build_map.py               single-command pipeline
data/building_styles.json  curated per-building styles with source and confidence
```

Scope is intentionally limited to this static map: no DEM, traffic,
pedestrians, gameplay or AI, and only procedural textures plus hand-curated
style overrides — no photos or third-party textures are embedded. The
optional viewer is an inspection tool for the GLB, not a game or editor.
