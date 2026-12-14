#!/usr/bin/env python3
"""CLI entry point for building, inspecting, and serving geographic inventories.

Supports both subcommands and backward-compatible direct `--config` invocation:
  build_inventory.py init-config --output inventory_config.yaml
  build_inventory.py inspect path/to/source.shp
  build_inventory.py build --config inventory_config.yaml
  build_inventory.py serve [--workspace .] [--config inventory_config.yaml]
  build_inventory.py --config legacy_or_modular_config.yaml
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Sequence

import yaml

from inventory.builder import build_modular_inventory
from inventory.config import load_inventory_config
from inventory.hub_server import serve_inventory_hub
from inventory.inspect import inspect_source_file
from inventory.pipeline import build_inventory
from inventory.schema import (
    create_default_modular_config,
    is_modular_config_dict,
    load_modular_config,
    save_modular_config,
)

SUBCOMMANDS = ("init-config", "inspect", "build", "serve")


def _add_build_arguments(parser: argparse.ArgumentParser) -> None:
  """Registers shared inventory build CLI flags."""
  parser.add_argument(
      "--config",
      type=Path,
      required=True,
      help="Path to a modular inventory_config.yaml or MapBiomas config.yaml.",
  )
  parser.add_argument("--processes-shapefile", type=Path, default=None)
  parser.add_argument("--fluvial-list", type=Path, default=None)
  parser.add_argument("--mining-raster", type=Path, default=None)
  parser.add_argument("--biome-vector", type=Path, default=None)
  parser.add_argument("--negative-points", type=Path, default=None)
  parser.add_argument("--output-gpkg", type=Path, default=None)
  parser.add_argument("--output-dir", type=Path, default=None)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
  """Parses CLI arguments, preserving backward-compatible `--config` usage."""
  raw_argv = list(sys.argv[1:] if argv is None else argv)

  # Backward compatibility: `build_inventory.py --config config.yaml ...`
  if not raw_argv or raw_argv[0] not in SUBCOMMANDS:
    if raw_argv and raw_argv[0] not in ("-h", "--help"):
      raw_argv = ["build", *raw_argv]

  parser = argparse.ArgumentParser(
      prog="build_inventory.py",
      description=(
          "Modular, satellite-agnostic geographic inventory CLI and interactive Hub."
      ),
  )
  parser.add_argument(
      "--log-level",
      type=str,
      default="INFO",
      choices=["DEBUG", "INFO", "WARNING", "ERROR"],
      help="Logging verbosity level (default: INFO).",
  )
  sub = parser.add_subparsers(dest="command", required=True)

  p_init = sub.add_parser(
      "init-config",
      help="Generate a portable modular inventory_config.yaml template.",
  )
  p_init.add_argument("--output", type=Path, required=True, help="Output YAML path.")
  p_init.add_argument(
      "--output-dir",
      type=str,
      default="inventory_output",
      help="Default output directory for built inventory artifacts.",
  )

  p_inspect = sub.add_parser(
      "inspect",
      help="Inspect CRS, geometry types, metadata columns, and sample rows of a source file.",
  )
  p_inspect.add_argument("path", type=Path, help="Path to vector or raster file.")
  p_inspect.add_argument("--layer", type=str, default=None, help="Optional GPKG layer name.")
  p_inspect.add_argument("--encoding", type=str, default=None, help="Optional text encoding.")
  p_inspect.add_argument("--sample-limit", type=int, default=5, help="Sample rows to show.")

  p_build = sub.add_parser(
      "build",
      help="Build and export a geographic inventory from YAML configuration.",
  )
  _add_build_arguments(p_build)

  p_serve = sub.add_parser(
      "serve",
      help="Launch the local interactive Inventory Hub web UI.",
  )
  p_serve.add_argument(
      "--workspace",
      type=Path,
      default=None,
      help="Base workspace directory for browsing files and resolving relative paths.",
  )
  p_serve.add_argument(
      "--config",
      type=Path,
      default=None,
      help="Optional existing modular inventory_config.yaml to preload in the Hub.",
  )
  p_serve.add_argument("--host", type=str, default="127.0.0.1", help="Bind host.")
  p_serve.add_argument("--port", type=int, default=8766, help="HTTP port (default: 8766).")

  return parser.parse_args(raw_argv)


def _run_build(args: argparse.Namespace) -> int:
  """Executes either the modular or legacy inventory build based on YAML schema."""
  cfg_path = args.config.expanduser().resolve()
  if not cfg_path.is_file():
    raise FileNotFoundError(f"Configuration file not found: {cfg_path}")

  raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
  if is_modular_config_dict(raw):
    cfg = load_modular_config(cfg_path)
    if args.output_dir is not None:
      cfg.output_dir = args.output_dir.expanduser().resolve()
    if args.output_gpkg is not None:
      cfg.output_dir = args.output_gpkg.expanduser().resolve().parent
      cfg.output_gpkg_name = args.output_gpkg.name
    report = build_modular_inventory(cfg)
    print(report.summary_text())
    return 0

  legacy_cfg = load_inventory_config(
      cfg_path,
      processes_shapefile=args.processes_shapefile,
      fluvial_list=args.fluvial_list,
      mining_raster=args.mining_raster,
      biome_vector=args.biome_vector,
      negative_points=args.negative_points,
      output_gpkg=args.output_gpkg,
  )
  report = build_inventory(legacy_cfg)
  print(report.summary_text())
  return 0


def main(argv: Sequence[str] | None = None) -> int:
  """Dispatches inventory CLI commands."""
  args = parse_args(argv)
  logging.basicConfig(
      level=getattr(logging, args.log_level),
      format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
  )

  if args.command == "init-config":
    out_path = args.output.expanduser().resolve()
    cfg = create_default_modular_config(
        output_dir=args.output_dir,
        base_dir=out_path.parent,
    )
    saved = save_modular_config(cfg, out_path)
    print(f"[inventory init-config] Created {saved}")
    return 0

  if args.command == "inspect":
    info = inspect_source_file(
        args.path,
        layer=args.layer,
        encoding=args.encoding,
        sample_limit=args.sample_limit,
    )
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0

  if args.command == "serve":
    serve_inventory_hub(
        workspace_dir=args.workspace,
        config_path=args.config,
        host=args.host,
        port=args.port,
    )
    return 0

  if args.command == "build":
    return _run_build(args)

  raise ValueError(f"Unknown command: {args.command}")


if __name__ == "__main__":
  raise SystemExit(main())
