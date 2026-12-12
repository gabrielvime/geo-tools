"""CLI entry point for building the consolidated geographic inventory."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Sequence

from inventory.config import load_inventory_config
from inventory.pipeline import build_inventory


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
  """Parses command-line arguments for the inventory builder."""
  parser = argparse.ArgumentParser(
      description=(
          "Build and validate the consolidated geographic inventory "
          "(processos_candidatos and aoi_candidates) in GeoPackage format."
      )
  )
  parser.add_argument(
      "--config",
      type=Path,
      required=True,
      help="Path to the global inventory config.yaml file.",
  )
  parser.add_argument(
      "--processes-shapefile",
      type=Path,
      default=None,
      help="Optional override path to the MapBiomas Monitor processes zip/shp.",
  )
  parser.add_argument(
      "--fluvial-list",
      type=Path,
      default=None,
      help="Optional override path to processos_fluviais.txt.",
  )
  parser.add_argument(
      "--mining-raster",
      type=Path,
      default=None,
      help="Optional override path to the 2023 mining surface GeoTIFF.",
  )
  parser.add_argument(
      "--biome-vector",
      type=Path,
      default=None,
      help="Optional override path to the IBGE Amazon boundary vector file.",
  )
  parser.add_argument(
      "--negative-points",
      type=Path,
      default=None,
      help="Optional override path to manually annotated negative points shapefile.",
  )
  parser.add_argument(
      "--output-gpkg",
      type=Path,
      default=None,
      help="Optional override path for the output inventory GeoPackage.",
  )
  parser.add_argument(
      "--log-level",
      type=str,
      default="INFO",
      choices=["DEBUG", "INFO", "WARNING", "ERROR"],
      help="Logging verbosity level (default: INFO).",
  )
  return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
  """Runs the geographic inventory build pipeline from CLI arguments."""
  args = parse_args(argv)
  logging.basicConfig(
      level=getattr(logging, args.log_level),
      format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
  )

  config = load_inventory_config(
      args.config,
      processes_shapefile=args.processes_shapefile,
      fluvial_list=args.fluvial_list,
      mining_raster=args.mining_raster,
      biome_vector=args.biome_vector,
      negative_points=args.negative_points,
      output_gpkg=args.output_gpkg,
  )
  report = build_inventory(config)
  print(report.summary_text())
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
