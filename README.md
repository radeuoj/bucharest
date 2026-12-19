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
viewer is included so you can explore the GLB interactively.

## Quick start

Python 3.10+ is recommended.

```bash
python -m pip install -r requirements.txt
python build_map.py
```

That single command:

1. geocodes the school with Nominatim and verifies the result;
2. downloads the 400 m × 400 m OSM extract from Overpass and caches it;
3. downloads the matching **Esri World Imagery** tiles (only new tiles are
   fetched when the area grows) and warps them onto the local metre grid;
4. detects tree crowns, hedges and lawn/green areas in the imagery, then
   builds roads, sidewalks (with kerbs), buildings (with facade/roof detail),
   footpaths, road markings, green areas, trees, fences/hedges and the school
   marker;
5. writes `output/bucharest_tudor_vianu.glb`;
6. reloads the GLB to sanity-check nodes, textures and vertex colours, then
   renders the two preview PNGs.

Optional flags:

```bash
python build_map.py --radius 300        # override config.radius_m (half-size, metres)
python build_map.py --refresh           # ignore cached geocode / OSM data
python build_map.py --refresh-imagery   # re-download cached imagery tiles
python build_map.py --no-imagery        # procedural trees/hedges (no download)
python preview.py                       # re-render previews from the GLB only
python view_model.py                    # open the interactive 3D viewer in a browser
```

`scipy` is used for the imagery classification (distance transforms and
morphology); it is listed in `requirements.txt`.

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
- **Layers:** show or hide each GLB node — Buildings, Trees, Fences & hedges,
  Greenery, Ground, Roads, Road markings, Footpaths, Sidewalks (with kerbs)
  and School marker. Sun shadows,
  the ground grid, a live north compass and the triangle count are included.
- **Inspect:** click any visible surface to see its category, local
  east/north position and height in metres.
- The viewer fetches `../output/bucharest_tudor_vianu.glb`, so the project
  folder must keep that layout. Opening `viewer/index.html` directly from
  disk shows the same start-up instructions instead of a blank page, because
  browsers block `file://` pages from fetching a local GLB.
- Three.js r170 is vendored under `viewer/vendor/` (MIT licence in
  `viewer/vendor/LICENSE-three.txt`), so the viewer needs no internet
  connection and no CDN.

## Outputs

| File | Description |
| --- | --- |
| `output/bucharest_tudor_vianu.glb` | One GLB, metres, **Y up**, separate named category nodes |
| `output/preview_topdown.png` | Top-down preview (north up) rendered from the GLB |
| `output/preview_angled.png` | Angled preview with soft shading and exaggerated vertical scale for readability |
| `data/geocode.json` | Cached Nominatim response |
| `data/osm.json` | Cached Overpass extract |
| `data/imagery/tiles/` | Cached Esri World Imagery XYZ tiles (local analysis only, not redistributed) |
| `data/imagery/detection_overlay.jpg` | QA overlay: fetched imagery + detected tree crowns (red) and hedges (magenta) |
| `data/imagery/analysis_manifest.json` | Imagery source, attribution, bbox, thresholds and detection counts |
| `data/building_styles.json` | Hand-curated, per-building style overrides with provenance |
| `viewer/index.html` | Browser viewer UI (open through `view_model.py`) |
| `viewer/vendor/` | Vendored Three.js r170 modules and MIT licence |

GLB nodes in the current 400 m × 400 m area, in draw order:

- `Ground` — flat 400 m × 400 m ground at the local datum; 8 × 8 slightly
  varied procedural `ground` cells so it does not read as one flat slab
- `Greenery` — mapped parks / green areas (flat, 1 cm above ground)
- `Roads` — union of road surfaces with real widths (3 cm above ground)
- `RoadMarkings` — 30 lane dashes and 69 zebra-crossing stripes painted just
  above the road surface
- `Footpaths` — 26 footways and 7 cycleways from OSM, raised 5 cm with curbs
- `Greenery` — mapped park/playground plus imagery-detected lawns and grass
  areas (26,687 m² OSM + 5,780 m² imagery = 31,699 m² after merging overlaps)
- `Sidewalks` — separate 0.15 m-high sidewalk strips with curbs, plus a
  0.22 m kerb-stone band along the carriageway edge (1,208 m²)
- `Buildings` — 95 extruded footprints with facades, roofs, chimneys,
  balconies, parapets and rooftop boxes
- `Trees` — 786 low-poly trees at crowns detected in the satellite imagery
  (trunk height and crown radius derived from each crown); OSM-mapped tree
  nodes/rows would be drawn verbatim if any existed in the bbox
- `Fences` — 2 OSM-mapped barriers (114 m), the inferred school perimeter
  fence (348 m: stone plinth, iron panel, stone pillars, gate openings),
  35 hedges detected in the imagery (127 m) and 46 procedural front-yard iron
  fences (444 m) in front of set-back houses without a detected hedge
- `SchoolMarker` — tall red pin/beacon on the main school building (flat PBR
  colour, not textured)

`Water` is added as a node when water polygons exist in the bbox. There are
none in the current 400 m area, so it is omitted rather than exported empty.

### Coordinates

- Origin `(0, 0, 0)` is the geocoded school point on the ground plane at the
  centre of the square map (local ground datum is `Y = 0`).
- GLB axes: **+X = east, +Y = up, +Z = south** (right-handed glTF Y-up).
- Preview top-down axes: X = east, Y = north.
- All geometry is in metres. The local tangent-plane projection is centred on
  the school; over a few hundred metres its error is negligible.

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
  and trunk height from the detected crown. OSM `natural=tree` nodes and
  `natural=tree_row` ways are always drawn verbatim as well (none exist in
  the current bbox). 786 tree crowns, 35 hedges and 5,780 m² of lawn are
  detected in the current area.
- **Fences (`Fences` node, not from imagery):**
  - *OSM barriers* — ways tagged `barrier=fence|wall|hedge|railing|guard_rail|retaining_wall`
    are drawn along their mapped geometry (currently the Russian embassy
    perimeter `way/50760981` and `way/55883974`, 114 m inside the bbox);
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
    hedge already stands within 1.2 m (46 fences, 444 m in the current area).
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
    sidewalks, footpaths and the fence line (36 trees);
  - *front-yard hedges* — about 35 % of the set-back house frontages get a
    0.55 m deep, ~1.25 m tall hedge instead of an iron fence (17 hedges,
    690 m of fence + hedge in total).
  These fallback positions are plausible inferences from the OSM
  street/building layout, not surveyed objects.

## Imagery: automatic download, detection and licensing

- **Source:** Esri World Imagery XYZ tiles at zoom 19 (≈0.21 m/px here; no
  API key). `imagery.py` computes the tile range for the current OSM bbox,
  downloads missing tiles into `data/imagery/tiles/<z>/<x>_<y>.jpg` with a
  retry loop, and stitches them. When the map is extended (`--radius`, new
  area) only the new border tiles are downloaded. `--refresh-imagery`
  re-downloads cached tiles; `--no-imagery` skips the pass entirely.
- **Local grid:** the mosaic is warped onto a north-up 0.21 m/px grid in the
  same local east/north metres as the OSM layers (1,905 × 1,905 px for the
  400 m area), using an affine transform derived from the existing projection.
  A vector overlay check confirms OSM buildings/roads sit on the imagery.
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
- **Area:** 400 m × 400 m, derived from `config.radius_m = 200.0`. Overpass
  returns ways/relations intersecting the bbox; polygons and roads are clipped
  to the box. The download query includes OSM street detail (`natural=tree`,
  `tree_row`, `barrier=*`), and the cache in `data/osm.json` is refreshed
  automatically when the query changes.
- **Imagery pass (fetched 2026-12-19):** 72 Esri World Imagery tiles at
  zoom 19 (2,304 × 2,048 px mosaic, ≈0.21 m/px at this latitude) cover the
  bbox. On the 0.21 m local grid the detector finds **786 tree crowns**,
  **35 hedges** (127 m) and **5,780 m² of lawn/green areas**; the trees
  replace the procedural street/schoolyard/park scatter. The QA overlay is in
  `data/imagery/detection_overlay.jpg`.
- **Streetscape (procedural parts):** `streetscape.py` still builds the
  kerbs, the school perimeter fence, the OSM-mapped barriers and the
  front-yard iron fences from OSM road/sidewalk/building geometry; hedges and
  trees come from the imagery pass (see *Imagery* above). OSM itself has no
  trees and only two fence ways in this bbox.
- **Elevation:** no DEM is used. The ground is a flat plane at the local datum
  (`config.ground_elevation_m = 0.0`).
- **Roads:** a road's width comes from `width`, else `lanes × 3.0 m`, else a
  per-highway-type default. Overlapping road buffers are unioned, so
  intersections have no overlapping surfaces. None of the 51 current segments
  has an explicit `width` tag; 33 have `lanes` tags and the remaining 18 use
  highway-type defaults (mostly `service` ways). Widths range 3–12 m.
- **Sidewalks:** separate strips on both sides by default, 1.5 m wide.
  `sidewalk=no/left/right`, `sidewalk:width` and side-specific widths are
  honoured. Sidewalk strips are unioned and the entire road union is
  subtracted, so they never cross an intersection (measured overlap 0.000 m²).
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
  Current split: 31 flat, 33 hipped, 9 gabled, 22 loft.
- **Building styles and provenance:** each building gets a deterministic style
  from `style.py` (rule families: school, hospital, church, palace,
  historic_block, villa_large, villa_interwar, villa_neo_romanian,
  villa_modern, villa, walkup, panel_block, office, commercial, market).
  Current counts: 19 panel_block, 26 villa_interwar, 13 villa_neo_romanian,
  10 villa_modern, 7 villa, 6 villa_large, 6 walkup, 2 school, 1 each
  hospital, church, palace, historic_block, market and commercial.
  Thirteen OSM ways have hand-curated overrides in
  `data/building_styles.json`; the other 82 use the deterministic inferred
  palette. Confidence: 4 high, 8 medium, 83 inferred. Inferred does not mean
  measured — it is a plausible palette, not a survey of real facades.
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
  palette, and 82 buildings have no override at all.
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

- **No water** polygon intersects the current 400 m bbox; the park east of the
  school is present, but no lake/pond.
- **Heights are mostly defaulted:** 75 of 95 buildings have neither `height`
  nor `building:levels` and use the requested default of 3 levels (9 m). Of
  the other 20, 19 use `building:levels` and 1 uses a `height` tag (25 m).
  Current modelled range: 3–33 m, median 9 m.
- **Colours are almost entirely inferred:** OSM has no `building:colour` or
  `building:material` tags in this extract, only one `roof:colour` (orange on
  Palatul Kiseleff) and three `roof:shape` tags. Window counts and styles,
  shutters, quoins, balconies, awnings, shopfronts, dormers, skylights,
  chimneys, rooftop boxes, doors, road dashes and the fallback tree scatter
  are plausible procedural detail, not mapped data. Tree/hedge/lawn positions
  come from the satellite imagery pass instead (see *Imagery*).
- **Questionable OSM footprint:** `way/803252339` is tagged
  `building=apartments` + `building:levels=9` but has only a ~1.0 m² footprint
  at the western edge (`east ≈ -200 m, north ≈ 4 m`). Following the tags it
  is modelled as a 27 m high sliver; the pipeline prints a warning for it. It
  is kept rather than silently deleted — edit the OSM data or add a style
  override to tone it down.
- **Boundary clipping:** buildings crossing the boundary are clipped to the
  bbox (parts under 1 m² are dropped). Their cut sides still receive
  procedural facade/roof detail, and a balcony on a clipped edge can project
  ~0.9 m past the 400 m box (scene extents are 400.9 m × 401.7 m). Loft roofs
  avoid the rotated-rectangle overhang on clipped houses.
- **Roof forms are inferred:** only 3 buildings carry `roof:shape`; the other
  roof forms follow the style rules above. Twenty-two irregular/clipped
  footprints use faceted loft roofs, which read as low-poly hipped roofs
  rather than surveyed roof geometry.
- **Sidewalks:** 13 road segments have `sidewalk=no` (5) or only one side
  (8, all `right`) and are left without a sidewalk on the disabled side as OSM
  specifies. `sidewalk=separate` still gets generated strips because separate
  sidewalk geometry is not imported.
- **Footpaths:** 4 crossing footway ways are skipped and replaced by zebra
  markings generated from the 16 `highway=crossing` nodes. Path types inside
  the bbox are 26 `footway` + 7 `cycleway`; no steps or unpaved paths.
- **OSM has no trees and only two fences:** **0** `natural=tree` nodes, **0**
  tree rows and **2** `barrier=fence` ways exist in this bbox. Trees, hedges
  and lawns therefore come from the imagery detector; the school perimeter
  fence, the front-yard iron fences and the kerbs remain procedural
  inferences from the OSM street/building layout (no imagery is used for
  fences).
- **Imagery-derived detail is only as good as the imagery:** tree positions
  are crown centres visible in one leaf-on snapshot (capture date is not
  published in the tile service), not surveyed trunk positions. Crown radius
  is the distance-transform radius of the detected canopy, trunk height is a
  heuristic, and species, exact height, young/leafless trees, trees hidden
  under deep shadow or by buildings, and trees whose crowns merge into a
  continuous canopy are not resolved one-to-one (the park canopy is tiled
  with trees every ~4 m instead). Hedges are only those visible as narrow
  textured strips (35, 127 m) — low or smooth hedges are missed. Lawns are
  polygons traced from a 0.21 m classification raster. `--no-imagery` gives
  the purely procedural fallback (556 trees, 17 hedges, no lawn polygons).
- **Fence/carriageway check:** in the built map no fence run lies on a road
  surface, a footpath or inside a building footprint (0.0 m overlap); tree
  centres are rejected inside building footprints and on carriageways, but
  crowns may overhang facades and roads as real trees do.
- **OSM snapshot:** fetched `2026-12-19T20:10:04Z` from the Overpass France
  instance (216 elements); Nominatim returned the English name/address for
  the same verified object.

OpenStreetMap data © OpenStreetMap contributors, available under the Open
Database License (ODbL 1.0). Imagery © Esri, Maxar, Earthstar Geographics,
and the GIS User Community (cached locally under `data/imagery/` for
analysis only). Reference photo credits as listed above and in
`data/building_styles.json`.

## Configuration

Edit `config.py` or override the radius on the command line. Main knobs:

| Setting | Default | Purpose |
| --- | --- | --- |
| `radius_m` | `200.0` | Half-size of square map (m); 200 → 400 × 400 m |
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
downloaded again for the new bbox.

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
export.py                  scene assembly and GLB export
preview.py                 top-down and angled PNG rendering from the exported GLB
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
