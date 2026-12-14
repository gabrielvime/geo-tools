# geo-tools

**Modular geospatial pipelines for geographic inventory construction, spatial sampling, and pilot cross-sensor satellite imagery acquisition (`CBERS-4A/WPM` and `Sentinel-2/MSI L2A`).**

## Package Architecture

```text
geo-tools/
├── inventory/          # Geographic inventory & virtual quadtree grid (EPSG:10857)
├── sampling/           # Spatial grouping, MILP partitioning, STAC availability (M01–M08)
├── acquisition/        # Acquisition, preprocessing, quality & reporting (P01–P08)
├── webtiles/           # Configurable XYZ/Quadkey dataset builder (Google, Bing, OSM, custom)
├── review/             # Centralized multi-sensor visual review UI, server & PyQGIS launcher
├── raster/             # Gram-Schmidt Mode 1 (float64), IDW interpolation, spectral indexes
├── imagery/            # Legacy STAC & web-tile compatibility wrappers
├── shape/              # Vector geometry helpers
├── build_inventory.py  # CLI for inventory construction
├── acquire_dataset.py  # CLI for CBERS/Sentinel dataset acquisition and reporting
├── acquire_webtiles.py # CLI for Google/Bing/OSM web-tile dataset acquisition
├── review_dataset.py   # CLI for centralized review hub (init-config, build, serve, apply)
├── main.py             # Unified dispatcher (--source inventory|pilot|pilot-plan|webtiles|webtiles-plan)
└── tests/              # Automated unit and integration tests (pytest)
```

## Key Capabilities

- **Geographic Inventory (`inventory/`):** Builds `inventory.gpkg` on a non-overlapping `3,840 × 3,840 m` virtual quadtree grid in `EPSG:10857` (SIRGAS 2000 / Brazil Albers).
- **Spatial Sampling (`sampling/`):** Forms indivisible L3 geographic groups via Union-Find, partitions splits via MILP (SciPy/HiGHS), checks STAC orbital availability, and exports `acquisition_manifest.parquet`.
- **Pilot Acquisition & Preprocessing (`acquisition/`, P01–P08):**
  - **P01 (`pilot.py`):** Reproducible 26 AOI / 32 image pilot selection (seed 42, 6 strata, case-coverage tags).
  - **P02–P03 (`stac_client.py`):** Full STAC Item JSON archiving, cloud-metadata audit (never fabricating 100% when absent), and unmodified partial COG window downloads with a 4-pixel native halo.
  - **P04 (`geometry.py`):** Exact `EPSG:10857` target grids (`1920×1920` @ 2 m CBERS; `384×384` @ 10 m Sentinel), direct bicubic/nearest warp in `float64`, and conservative 4×4 bicubic support masks.
  - **P05–P06 (`radiometry.py`):** Verified Sentinel-2 C1 L2A `scale/offset` decoding with 5-pixel spot checks, CBERS 10-bit coding verification + classical Float64 Gram-Schmidt Mode 1 fusion (inverse + gain equivalence checks + 8 m SAM/ERGAS), exact integer 1% NoData limit, deterministic closed-disk IDW (`<= 10 m`, common donors across all bands), fixed scaling, and `[0, 1]` clipping.
  - **P07–P08 (`export.py`, `report.py`):** Separate `nodata_mask.tif`, `quality_flags.tif`, and `validity_mask.tif`, atomic GeoTIFF verification, pair geometry diagnostics, compact Markdown/JSON/CSV reports, visual review PDF plates, and a human-review gate (`READY_FOR_REVIEW` / `BLOCKED`).
- **Centralized Visual Review & QGIS Annotation (`review/`, `review_dataset.py`):**
  - Unifies multiple sensor runs (`Sentinel-2` + `CBERS-4A`) into a single configurable review hub via `hardlink` / `symlink` / `copy` (zero disk duplication).
  - Configurable `aux_dir` and auxiliary reference layers (e.g. MapBiomas Mining 2025 single-color orange @ 50% opacity), XYZ basemap (Google Satellite Hybrid), and False Color (`R: NIR, G: Red, B: Green`) + exact `Min / max` PyQGIS auto-launcher.
  - Dark-theme English web UI (`review_app.html`) with 12× interactive zoom/pan lightbox, exclusive mandatory pills (`cloud_status`, `candidate_class_review`, `review_confidence`), decision gating, and runtime settings panel.

- **Web-Tile Datasets (`webtiles/`, `acquire_webtiles.py`):**
  - Built-in XYZ and Quadkey providers for **Google** (`satellite`, `hybrid`, `roadmap`, `terrain`), **Bing** (`aerial`, `aerial_labels`, `road`), **OpenStreetMap** (`standard`, `hot`, `opentopomap`), plus arbitrary custom `url_template` providers.
  - Inventory-driven planning from `sampling_plan.gpkg`, `inventory.gpkg`, or custom shapefiles/GeoPackages with leak-free group-exclusive `train/val/test` splits.
  - Per-provider rate limiting, HTTP 429 retry/backoff, disk tile caching, exact target CRS warping (`EPSG:10857` / `EPSG:3857`), atomic GeoTIFF + quality mask export, `--resume`, and native `geo-tools/review` integration.

## Web-Tile Datasets (`acquire_webtiles.py`)

```bash
# List built-in Google, Bing, and OSM providers/styles
python3 acquire_webtiles.py list-providers

# Generate a configurable webtiles_config.yaml template
python3 acquire_webtiles.py init-config --output ../dataset/webtiles_config.yaml

# Plan or run acquisition inside Docker (supports --providers, --zoom, --workers, --resume)
docker compose run --rm geotools \
  python /app/acquire_webtiles.py run --config /dataset/webtiles_config.yaml \
  --providers google bing osm --workers 4 --resume
```

## Centralized Review Hub (`review_dataset.py`)

```bash
# 1. Build / refresh the unified multi-sensor review hub (hardlinks, inside Docker)
docker compose run --rm geotools \
  python /app/review_dataset.py build --config /dataset/review_config.yaml

# 2. Launch the local host server (pure stdlib Python 3, launches host QGIS directly)
python3 review_dataset.py serve --config ../dataset/review_config.yaml

# 3. Apply human reviews and QGIS masks back into every source run
docker compose run --rm geotools \
  python /app/review_dataset.py apply --config /dataset/review_config.yaml
```

## Running with Docker Compose

From `geo-tools/` (mounts `../inventory:/inventory` and `../dataset:/dataset`):

```bash
# Build container image
docker compose build

# Run full test suite
docker compose run --rm geotools pytest -v tests/

# P01 only: plan 26 AOI / 32 image pilot without downloading rasters
docker compose run --rm geotools \
  python /inventory/scripts/acquire_dataset.py plan-pilot

# Run full P01–P08 pilot into /dataset/pilot/runs/<run_id>/
# (default order: sentinel:train -> cbers:train -> sentinel:* -> cbers:*, workers=1, retry_wait=60s)
docker compose run --rm geotools \
  python /inventory/scripts/acquire_dataset.py run-pilot

# Run with 10 simultaneous image acquisitions
docker compose run --rm geotools \
  python /inventory/scripts/acquire_dataset.py run-pilot --workers 10

# Resume the latest interrupted run (or pass --run-id <run_id>), preserving completed images
docker compose run --rm geotools \
  python /inventory/scripts/acquire_dataset.py run-pilot --resume --workers 10
```

## License

The `geo-tools` source code is distributed under the **MIT License**. Imagery and external geospatial products remain subject to their respective provider licenses (INPE/BDC CC-BY-4.0, Copernicus/ESA Sentinel Data Legal Notice, MapBiomas, IBGE).
