#!/usr/bin/env python3
"""Local CLI entry point for the unified geo-tools Studio Hub.

Runs geo-tools natively on the host (with full local filesystem access and
native host QGIS + user plugins) on a single local port (default 127.0.0.1:8760).
If a local `.venv` exists inside `geo-tools/`, transparently re-executes inside
that interpreter so `python3 launch_hub.py` works without manual activation.

Subcommands:
  serve (default)   Launch the unified Studio Hub (loads geotools_config.yaml if present).
  init-config       Generate a clean local geotools_config.yaml.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

GEO_TOOLS_DIR = Path(__file__).resolve().parent


def _maybe_reexec_local_venv() -> None:
  """Transparently delegates to `geo-tools/.venv/bin/python` when available."""
  if os.environ.get("GEOTOOLS_NO_VENV_REEXEC") == "1":
    return
  venv_py = GEO_TOOLS_DIR / ".venv" / "bin" / "python"
  if not venv_py.is_file():
    return
  try:
    cur = Path(sys.executable).resolve()
    target = venv_py.resolve()
  except OSError:
    return
  if cur != target:
    os.execv(str(venv_py), [str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]])


if __name__ == "__main__":
  _maybe_reexec_local_venv()

if str(GEO_TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(GEO_TOOLS_DIR))

from hub.config import StudioConfig  # noqa: E402
from hub.settings import (  # noqa: E402
    DEFAULT_CONFIG_FILENAME,
    GeoToolsConfig,
    QgisRuntimeConfig,
    detect_host_qgis_bin,
    load_geotools_config,
    save_geotools_config,
)


def _add_serve_args(parser: argparse.ArgumentParser) -> None:
  """Registers Studio Hub server CLI arguments."""
  parser.add_argument(
      "--config",
      type=Path,
      default=None,
      help=(
          f"Path to {DEFAULT_CONFIG_FILENAME} "
          f"(auto-loaded from {GEO_TOOLS_DIR / DEFAULT_CONFIG_FILENAME} when present)."
      ),
  )
  parser.add_argument(
      "--workspace",
      type=Path,
      default=None,
      help="Root workspace directory for project state, browsing, and auto-discovery.",
  )
  parser.add_argument(
      "--project-name",
      type=str,
      default=None,
      help="Initial project name shown in the top bar.",
  )
  parser.add_argument(
      "--inventory-config",
      type=Path,
      default=None,
      help="Optional modular inventory_config.yaml to preload.",
  )
  parser.add_argument(
      "--inventory-main",
      type=Path,
      default=None,
      help="Optional inventory_main.json index to preload in Statistics & Metadata.",
  )
  parser.add_argument(
      "--acquisition-config",
      type=Path,
      default=None,
      help="Optional unified acquisition_config.yaml to preload.",
  )
  parser.add_argument(
      "--review-workspace",
      type=Path,
      default=None,
      help="Optional review_workspace directory containing review_app.html.",
  )
  parser.add_argument(
      "--review-config",
      type=Path,
      default=None,
      help="Optional review_config.yaml for QGIS/auxiliary layer settings.",
  )
  parser.add_argument(
      "--consolidation-config",
      type=Path,
      default=None,
      help="Optional consolidation_config.yaml to preload in the Consolidation module.",
  )
  parser.add_argument(
      "--aux-dir",
      type=Path,
      default=None,
      help="Optional auxiliary GIS layers directory for QGIS review.",
  )
  parser.add_argument(
      "--qgis-bin",
      type=str,
      default=None,
      help="Optional explicit path to the host QGIS executable (defaults to auto-detect on PATH).",
  )
  parser.add_argument("--host", type=str, default=None, help="Bind host (default: 127.0.0.1).")
  parser.add_argument("--port", type=int, default=None, help="HTTP port (default: 8760).")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
  """Parses CLI arguments while keeping bare `launch_hub.py --workspace ...` compatible."""
  raw_argv = list(sys.argv[1:] if argv is None else argv)
  if raw_argv and raw_argv[0] in ("init-config", "serve"):
    cmd = raw_argv[0]
    rest = raw_argv[1:]
  else:
    cmd = "serve"
    rest = raw_argv

  if cmd == "init-config":
    parser = argparse.ArgumentParser(
        prog="launch_hub.py init-config",
        description="Initialize a clean local geotools_config.yaml.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=GEO_TOOLS_DIR / DEFAULT_CONFIG_FILENAME,
        help="Destination path for geotools_config.yaml.",
    )
    parser.add_argument(
        "--qgis-bin",
        type=str,
        default=None,
        help="Optional explicit path to QGIS executable (leave unset to auto-detect from PATH).",
    )
    parser.add_argument(
        "--workspace",
        type=str,
        default="../dataset",
        help="Default workspace directory for Studio Hub (default: ../dataset).",
    )
    parser.add_argument(
        "--project-name",
        type=str,
        default="Untitled Project",
        help="Default project name.",
    )
    ns = parser.parse_args(rest)
    ns.command = "init-config"
    return ns

  parser = argparse.ArgumentParser(
      prog="launch_hub.py",
      description="Launch the unified geo-tools Studio Hub locally (Inventory + Acquisition + Review).",
  )
  _add_serve_args(parser)
  ns = parser.parse_args(rest)
  ns.command = "serve"
  return ns


def _resolve_opt_path(
    cli_val: Path | None,
    cfg_val: str | None,
    global_cfg: GeoToolsConfig | None,
) -> Path | None:
  if cli_val is not None:
    return cli_val.expanduser().resolve()
  if cfg_val and global_cfg is not None:
    return global_cfg.resolve_path(cfg_val)
  if cfg_val:
    return Path(cfg_val).expanduser().resolve()
  return None


def main(argv: Sequence[str] | None = None) -> int:
  args = parse_args(argv)

  if args.command == "init-config":
    cfg = GeoToolsConfig(
        project_name=args.project_name,
        workspace_dir=args.workspace,
        qgis=QgisRuntimeConfig(qgis_bin=args.qgis_bin),
    )
    saved_cfg = save_geotools_config(cfg, args.output)
    detected_qgis = args.qgis_bin or detect_host_qgis_bin()
    print(f"[geo-tools] Local config saved: {saved_cfg}")
    print(f"[geo-tools] Host QGIS detected: {detected_qgis or '(not found on PATH)'}")
    return 0

  default_cfg_path = GEO_TOOLS_DIR / DEFAULT_CONFIG_FILENAME
  global_cfg: GeoToolsConfig | None = None
  if args.config is not None:
    global_cfg = load_geotools_config(args.config)
  elif default_cfg_path.is_file():
    global_cfg = load_geotools_config(default_cfg_path)

  if args.workspace is not None:
    workspace = args.workspace.expanduser().resolve()
  elif global_cfg is not None and global_cfg.workspace_dir:
    workspace = global_cfg.resolve_path(global_cfg.workspace_dir) or Path.cwd().resolve()
  else:
    workspace = Path.cwd().resolve()

  project_name = (
      args.project_name
      if args.project_name is not None
      else (global_cfg.project_name if global_cfg else "Untitled Project")
  )
  host = args.host if args.host is not None else (global_cfg.host if global_cfg else "127.0.0.1")
  port = args.port if args.port is not None else (global_cfg.port if global_cfg else 8760)
  qgis_bin = (
      args.qgis_bin
      if args.qgis_bin is not None
      else (global_cfg.qgis.resolved_qgis_bin if global_cfg else None)
  )

  studio_cfg = StudioConfig(
      workspace_dir=workspace,
      project_name=project_name,
      inventory_config_path=_resolve_opt_path(
          args.inventory_config, global_cfg.inventory_config if global_cfg else None, global_cfg
      ),
      inventory_main_path=_resolve_opt_path(
          args.inventory_main, global_cfg.inventory_main if global_cfg else None, global_cfg
      ),
      acquisition_config_path=_resolve_opt_path(
          args.acquisition_config,
          global_cfg.acquisition_config if global_cfg else None,
          global_cfg,
      ),
      review_config_path=_resolve_opt_path(
          args.review_config, global_cfg.review_config if global_cfg else None, global_cfg
      ),
      review_workspace_dir=_resolve_opt_path(
          args.review_workspace, global_cfg.review_workspace if global_cfg else None, global_cfg
      ),
      consolidation_config_path=_resolve_opt_path(
          args.consolidation_config,
          global_cfg.consolidation_config if global_cfg else None,
          global_cfg,
      ),
      aux_dir=_resolve_opt_path(
          args.aux_dir, global_cfg.aux_dir if global_cfg else None, global_cfg
      ),
      qgis_bin=qgis_bin,
      assistant_endpoint=(
          global_cfg.assistant.endpoint if global_cfg else "http://127.0.0.1:8769"
      ),
      host=host,
      port=port,
  )

  from hub.server import serve_unified_hub  # pylint: disable=import-outside-toplevel

  serve_unified_hub(studio_cfg)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
