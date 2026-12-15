# geo-tools

**Modular geospatial pipelines for geographic inventory construction, spatial sampling, and pilot cross-sensor satellite imagery acquisition (`CBERS-4A/WPM` and `Sentinel-2/MSI L2A`).**

## Package Architecture

```text
geo-tools/
├── hub/                # Unified geo-tools Studio Hub (Inventory + Acquisition + Review + Assistant sidebar)
├── inventory/          # Configurable, satellite-agnostic inventory builder, MapBiomas connectors & Hub UI
├── sampling/           # Spatial grouping, MILP partitioning, STAC availability (M01–M08)
├── acquisition/        # Unified STAC + XYZ acquisition, preprocessing, quality, reporting & Hub UI
├── webtiles/           # Configurable XYZ/Quadkey dataset builder (Google, Bing, OSM, Esri, CARTO)
├── review/             # Centralized multi-sensor visual review UI, server & PyQGIS launcher
├── raster/             # Gram-Schmidt Mode 1 (float64), IDW interpolation, spectral indexes
├── launch_hub.py       # CLI for the unified single-port geo-tools Studio Hub
├── build_inventory.py  # CLI for inventory hub, MapBiomas connectors, inspection & builds
├── acquire_dataset.py  # CLI for unified STAC/XYZ acquisition, hub, pilot & reporting
├── acquire_webtiles.py # CLI for Google/Bing/OSM web-tile dataset acquisition
├── review_dataset.py   # CLI for centralized review hub (init-config, build, serve, apply)
├── main.py             # Unified dispatcher (--source hub|inventory|inventory-hub|acquisition-hub|acquire|pilot|webtiles)
└── tests/              # Automated unit and integration tests (pytest)
```

## Key Capabilities

- **Configurable & Satellite-Agnostic Inventory (`inventory/`, `build_inventory.py`):**
  - Supports arbitrary multi-file vector (`.shp`, `.zip`, `.gpkg`, `.geojson`, `.csv`) and raster (`.tif`) sources with polygons, points, lines, or boundaries — completely decoupled from MapBiomas while preserving 100% backward compatibility with the original MapBiomas/IBGE `EPSG:10857` quadtree pipeline.
  - Configurable target projection (CRS presets or custom EPSG/WKT), AOI spatialization mode (`grid`, `direct_geometry`, `bounding_box`), attribute filtering (`drop` or `tag_excluded`, including external `.txt` ID lists), optional feature dissolve, metadata column selection/renaming, and automatic metadata autofill (IDs, area, WGS 84 centroids, bounds, timestamps, constants, templates).
  - Flexible organization: unified (`single`), selectable `train`/`val`/`test`, or custom splits (ratio-based or by metadata column) with spatial anti-leakage grouping and optional satellite-agnostic sensor allocation (predefined `cbers`, `sentinel`, `landsat`, `planet`, `google`, `bing`, `osm`, plus custom sensors; proportional, paired test, or all-sensors strategies).
  - Interactive **Inventory Hub** (`build_inventory.py serve`): local web UI with file browser, metadata/sample inspector, live WGS 84 spatial map preview, YAML config load/save, and one-click export to GeoPackage, Parquet, CSV, and GeoJSON.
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

## Unified geo-tools Studio Hub (`launch_hub.py`)

`geo-tools` runs natively on the host machine (via `./.venv`, with direct access to all local files and native host QGIS + installed plugins). `docker-compose.yml` is reserved exclusively for the future isolated AI Assistant service.

```bash
# Launch all modules (Inventory, Acquisition, Review with native QGIS, Consolidation + AI Assistant sidebar)
python3 launch_hub.py

# Or with explicit workspace / project name
python3 launch_hub.py --workspace ../dataset --project-name "Amazon Mining" --host 127.0.0.1 --port 8760

# Regenerate a clean local geotools_config.yaml if needed
python3 launch_hub.py init-config
```

## Inventory Hub (`build_inventory.py`)

```bash
# Launch the standalone Inventory Hub web UI (default http://127.0.0.1:8766/)
.venv/bin/python build_inventory.py serve --workspace ../inventory --host 127.0.0.1 --port 8766

# Generate a starter modular YAML config or inspect any shapefile/GeoPackage/GeoTIFF
.venv/bin/python build_inventory.py init-config --output ../inventory/inventory_config.yaml
.venv/bin/python build_inventory.py inspect ../inventory/sources/my_polygons.shp

# Build from either modular inventory_config.yaml or legacy MapBiomas config.yaml
.venv/bin/python build_inventory.py build --config ../inventory/inventory_config.yaml

# MapBiomas deterministic connectors (Monitor da Mineração WFS/REST + MapBiomas Brasil REST/GCS)
.venv/bin/python build_inventory.py mapbiomas list-layers
.venv/bin/python build_inventory.py mapbiomas monitor-download --layer garimpo_alerts --uf PA --output ../inventory/sag_pa.geojson
.venv/bin/python build_inventory.py mapbiomas monitor-stats --kind processes --metric summary --output-dir ../inventory/stats
.venv/bin/python build_inventory.py mapbiomas brasil-download --kind layer --id processos-minerais --output ../inventory/processos.zip
```

## Acquisition Hub (`acquire_dataset.py`)

```bash
# List built-in STAC (CBERS INPE/AWS, Sentinel-2, Landsat 8/9, Sentinel-1, NAIP, DEM) & XYZ presets (Google, Bing, OSM, Esri, CARTO)
.venv/bin/python acquire_dataset.py list-presets

# Launch the standalone Acquisition Hub web UI (default http://127.0.0.1:8767/)
.venv/bin/python acquire_dataset.py serve --workspace ../dataset --host 127.0.0.1 --port 8767

# Generate a starter acquisition_config.yaml, run a pilot, then run full concurrent acquisition
.venv/bin/python acquire_dataset.py init-config --output ../dataset/acquisition_config.yaml
.venv/bin/python acquire_dataset.py run --config ../dataset/acquisition_config.yaml --pilot --workers 4
.venv/bin/python acquire_dataset.py run --config ../dataset/acquisition_config.yaml --full --workers 8 --resume
```

## Web-Tile Datasets (`acquire_webtiles.py`)

```bash
# List built-in Google, Bing, and OSM providers/styles
.venv/bin/python acquire_webtiles.py list-providers

# Generate a configurable webtiles_config.yaml template
.venv/bin/python acquire_webtiles.py init-config --output ../dataset/webtiles_config.yaml

# Plan or run acquisition locally (supports --providers, --zoom, --workers, --resume)
.venv/bin/python acquire_webtiles.py run --config ../dataset/webtiles_config.yaml \
  --providers google bing osm --workers 4 --resume
```

## Centralized Review Hub (`review_dataset.py`)

```bash
# 1. Build / refresh the unified multi-sensor review hub (hardlinks, zero duplication)
.venv/bin/python review_dataset.py build --config ../dataset/review_config.yaml

# 2. Launch the local host server (launches host QGIS natively with all user plugins)
.venv/bin/python review_dataset.py serve --config ../dataset/review_config.yaml

# 3. Apply human reviews and QGIS masks back into every source run
.venv/bin/python review_dataset.py apply --config ../dataset/review_config.yaml
```

## Local Environment & Tests

`geo-tools` uses a self-contained Python 3.12 virtual environment in `geo-tools/.venv` (ignored by Git). Running `python3 launch_hub.py` or `python3 main.py ...` automatically delegates to `.venv/bin/python`.

```bash
# Run full automated test suite locally (no Docker required)
.venv/bin/pytest -v tests/

# Run legacy P01–P08 pilot pipeline locally
.venv/bin/python acquire_dataset.py plan-pilot
.venv/bin/python acquire_dataset.py run-pilot --workers 10 --resume
```

> **AI Assistant Docker Sidecar:** `docker-compose.yml` runs the isolated multi-provider AI Assistant (`assistant/`, supporting Gemini, OpenAI, Claude, DeepSeek, Perplexity, OpenRouter, Groq, and Custom OpenAI-compatible APIs with live login auditing and full cross-module geo-tools tool-calling):
> ```bash
> docker compose up -d --build assistant
> ```

## License

The `geo-tools` source code is distributed under the **MIT License**. Imagery and external geospatial products remain subject to their respective provider licenses (INPE/BDC CC-BY-4.0, Copernicus/ESA Sentinel Data Legal Notice, MapBiomas, IBGE).
