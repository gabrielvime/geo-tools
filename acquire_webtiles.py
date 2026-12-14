#!/usr/bin/env python3
"""CLI entry point for configurable web-tile datasets (Google, Bing, OSM, custom).

Subcommands:
  list-providers  Show built-in XYZ/Quadkey providers and styles.
  init-config     Generate a documented `webtiles_config.yaml` template.
  plan            Build acquisition manifest & spatial splits without downloading tiles.
  run             Download, mosaic, warp, export GeoTIFFs/masks, and build review UI.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Sequence

GEO_TOOLS_DIR = Path(__file__).resolve().parent
if str(GEO_TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(GEO_TOOLS_DIR))

from webtiles.config import (  # noqa: E402
    load_webtiles_config,
    save_default_webtiles_config,
)
from webtiles.providers import list_builtin_providers  # noqa: E402


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
  parser = argparse.ArgumentParser(
      prog="acquire_webtiles.py",
      description="geo-tools configurable web-tile dataset acquisition CLI (Google, Bing, OSM).",
  )
  parser.add_argument(
      "--log-level",
      type=str,
      default="INFO",
      choices=["DEBUG", "INFO", "WARNING", "ERROR"],
  )
  sub = parser.add_subparsers(dest="command", required=True)

  sub.add_parser("list-providers", help="List built-in web-tile providers and styles.")

  p_init = sub.add_parser("init-config", help="Create a documented webtiles_config.yaml template.")
  p_init.add_argument("--output", type=Path, required=True)
  p_init.add_argument("--inventory-gpkg", type=str, default="../inventory/metadata/inventory.gpkg")
  p_init.add_argument(
      "--sampling-plan-gpkg",
      type=str,
      default="../inventory/metadata/sampling/sampling_plan.gpkg",
  )
  p_init.add_argument("--output-dir", type=str, default="webtiles/runs")
  p_init.add_argument("--tile-cache-dir", type=str, default="webtiles/tile_cache")

  for cmd_name, help_txt in (
      ("plan", "Generate acquisition manifest & splits without downloading tiles."),
      ("run", "Download tiles, export GeoTIFFs + masks, and build review workspace."),
  ):
    p = sub.add_parser(cmd_name, help=help_txt)
    p.add_argument("--config", type=Path, required=True, help="Path to webtiles_config.yaml.")
    p.add_argument("--run-id", type=str, default=None)
    p.add_argument("--output-dir", type=Path, default=None)
    p.add_argument(
        "--providers",
        nargs="+",
        default=None,
        help="Optional subset of providers to run (e.g. google bing osm).",
    )
    p.add_argument("--zoom", type=str, default=None, help="Override zoom for all providers (int or 'auto').")
    p.add_argument("--workers", type=int, default=None, help="Concurrent AOI acquisitions.")
    p.add_argument("--limit", type=int, default=None, help="Optional cap on images (smoke test).")
    p.add_argument("--resume", action="store_true", help="Resume an existing run cleanly.")
    p.add_argument("--no-review", action="store_true", help="Skip automatic review_workspace build.")

  return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
  args = parse_args(argv)
  logging.basicConfig(
      level=getattr(logging, args.log_level),
      format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
  )

  if args.command == "list-providers":
    print(f"{'PROVIDER':10s} {'STYLE':15s} {'MAX_Z':>5s} {'DEF_Z':>5s} {'RPS':>5s}  URL_TEMPLATE")
    for spec in list_builtin_providers():
      print(
          f"{spec.provider_id:10s} {spec.style:15s} {spec.max_zoom:5d} "
          f"{spec.default_zoom:5d} {spec.default_rps:5.1f}  {spec.url_template}"
      )
    return 0

  if args.command == "init-config":
    out = save_default_webtiles_config(
        args.output,
        inventory_gpkg=args.inventory_gpkg,
        sampling_plan_gpkg=args.sampling_plan_gpkg,
        output_dir=args.output_dir,
        tile_cache_dir=args.tile_cache_dir,
    )
    print(f"[webtiles init-config] Created {out}")
    return 0

  from webtiles.pipeline import run_webtiles_pipeline  # pylint: disable=import-outside-toplevel

  cfg = load_webtiles_config(args.config)
  if args.output_dir is not None:
    cfg.output_dir = args.output_dir.expanduser().resolve()
  if args.zoom is not None:
    z_val: int | str = "auto" if args.zoom.strip().lower() == "auto" else int(args.zoom)
    for p in cfg.providers:
      p.zoom = z_val
  if args.no_review:
    cfg.export.build_review_workspace = False

  summary = run_webtiles_pipeline(
      cfg,
      run_id=args.run_id,
      provider_filter=args.providers,
      plan_only=(args.command == "plan"),
      limit=args.limit,
      workers=args.workers,
      resume=True if args.resume else None,
  )
  print(
      f"[webtiles {args.command}] DONE | run_id={summary.run_id}, planned={summary.planned_images}, "
      f"review_pending={summary.review_pending}, rejected={summary.rejected}, "
      f"failed={summary.failed} -> {summary.run_dir}"
  )
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
