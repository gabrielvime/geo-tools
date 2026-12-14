#!/usr/bin/env python3
"""CLI entry point for the centralized `geo-tools/review` module.

Subcommands:
  init-config  Generate a portable `review_config.yaml` template.
  build        Organize/hardlink one or more runs into a unified review hub.
  serve        Start the local host server (stdlib-only; launches QGIS directly).
  apply        Ingest human reviews & QGIS masks from the hub back into runs.
  open-qgis    Launch QGIS directly for a specific sample_id from CLI.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

GEO_TOOLS_DIR = Path(__file__).resolve().parent
if str(GEO_TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(GEO_TOOLS_DIR))

from review.config import (  # noqa: E402
    AuxiliaryLayerConfig,
    ReviewConfig,
    load_review_config,
    save_default_review_config,
)
from review.qgis_launcher import launch_aoi_in_qgis  # noqa: E402
from review.server import load_config_for_workspace, serve_review_workspace  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
  parser = argparse.ArgumentParser(
      prog="review_dataset.py",
      description="geo-tools centralized visual review & QGIS annotation module.",
  )
  sub = parser.add_subparsers(dest="command", required=True)

  p_init = sub.add_parser("init-config", help="Generate a portable review_config.yaml template.")
  p_init.add_argument("--output", type=Path, required=True, help="Destination YAML file path.")
  p_init.add_argument("--workspace-dir", type=str, default="review_hub")
  p_init.add_argument("--runs", nargs="+", default=None)
  p_init.add_argument("--aux-dir", type=str, default="../inventory/sources/mapbiomas/monitor_v2")
  p_init.add_argument(
      "--sampling-plan",
      type=str,
      default="../inventory/metadata/sampling/sampling_plan.gpkg",
  )

  p_build = sub.add_parser(
      "build",
      help="Organize and hardlink one or more acquisition runs into a unified review workspace.",
  )
  p_build.add_argument("--config", type=Path, default=None, help="Path to review_config.yaml.")
  p_build.add_argument("--workspace", type=Path, default=None, help="Central workspace directory.")
  p_build.add_argument("--runs", type=Path, nargs="+", default=None, help="Run directories to include.")
  p_build.add_argument("--aux-dir", type=Path, default=None, help="Directory with auxiliary GIS layers.")
  p_build.add_argument("--sampling-plan", type=Path, default=None, help="Optional sampling_plan.gpkg.")
  p_build.add_argument(
      "--link-mode",
      choices=["hardlink", "symlink", "copy"],
      default=None,
      help="File organization mode (default: hardlink).",
  )
  p_build.add_argument(
      "--organization",
      choices=["sensor_class_aoi", "flat"],
      default=None,
      help="Folder layout under qgis_aois/ (default: sensor_class_aoi).",
  )

  p_serve = sub.add_parser(
      "serve",
      help="Run local review server on host (pure stdlib + QGIS integration).",
  )
  p_serve.add_argument("--config", type=Path, default=None, help="Path to review_config.yaml.")
  p_serve.add_argument("--workspace", type=Path, default=None, help="Central workspace directory.")
  p_serve.add_argument("--aux-dir", type=Path, default=None, help="Override auxiliary layers directory.")
  p_serve.add_argument("--host", type=str, default=None, help="Bind host (default: 127.0.0.1).")
  p_serve.add_argument("--port", type=int, default=None, help="HTTP port (default: 8765).")

  p_apply = sub.add_parser(
      "apply",
      help="Apply human_review.json & QGIS masks from the centralized hub back into every run.",
  )
  p_apply.add_argument("--config", type=Path, default=None, help="Path to review_config.yaml.")
  p_apply.add_argument("--workspace", type=Path, default=None, help="Central workspace directory.")
  p_apply.add_argument("--review-json", type=Path, default=None, help="Optional explicit review JSON.")

  p_qgis = sub.add_parser("open-qgis", help="Launch QGIS directly for a specific sample_id.")
  p_qgis.add_argument("--config", type=Path, default=None)
  p_qgis.add_argument("--workspace", type=Path, default=None)
  p_qgis.add_argument("--aux-dir", type=Path, default=None)
  p_qgis.add_argument("--sample-id", type=str, required=True)
  p_qgis.add_argument("--aoi-folder", type=str, required=True)
  p_qgis.add_argument("--attempt-id", type=str, default="")

  return parser


def _resolve_build_config(args: argparse.Namespace) -> ReviewConfig:
  if args.config is not None:
    cfg = load_review_config(args.config)
  else:
    if args.workspace is None or not args.runs:
      raise ValueError("Provide either --config OR both --workspace and --runs.")
    cfg = ReviewConfig(
        workspace_dir=args.workspace.expanduser().resolve(),
        workspace_id=args.workspace.expanduser().resolve().name,
        runs=[r.expanduser().resolve() for r in args.runs],
    )
  if args.workspace is not None:
    cfg.workspace_dir = args.workspace.expanduser().resolve()
    cfg.workspace_id = cfg.workspace_dir.name
  if args.runs:
    cfg.runs = [r.expanduser().resolve() for r in args.runs]
  if args.aux_dir is not None:
    cfg.aux_dir = args.aux_dir.expanduser().resolve()
    if not cfg.auxiliary_layers:
      cand = cfg.aux_dir / "mining_mined-substance_2025.tif"
      if cand.is_file():
        cfg.auxiliary_layers.append(
            AuxiliaryLayerConfig(name="MapBiomas Mining 2025", path=cand)
        )
  if args.sampling_plan is not None:
    cfg.sampling_plan_gpkg = args.sampling_plan.expanduser().resolve()
  if args.link_mode is not None:
    cfg.link_mode = args.link_mode
  if args.organization is not None:
    cfg.organization = args.organization
  cfg.validate()
  return cfg


def main(argv: Sequence[str] | None = None) -> int:
  args = _build_parser().parse_args(argv)

  if args.command == "init-config":
    out = save_default_review_config(
        args.output,
        workspace_dir=args.workspace_dir,
        runs=args.runs,
        aux_dir=args.aux_dir,
        sampling_plan_gpkg=args.sampling_plan,
    )
    print(f"[review init-config] Created {out}")
    return 0

  if args.command == "build":
    from review.workspace import build_central_review_workspace  # pylint: disable=import-outside-toplevel

    cfg = _resolve_build_config(args)
    ws_dir = build_central_review_workspace(cfg)
    print(
        f"[review build] DONE | workspace={ws_dir}, runs={len(cfg.runs)}, "
        f"link_mode={cfg.link_mode}, organization={cfg.organization}"
    )
    return 0

  if args.command == "serve":
    cfg = load_config_for_workspace(
        config_path=args.config,
        workspace_dir=args.workspace,
        aux_dir_override=args.aux_dir,
    )
    serve_review_workspace(cfg, host=args.host, port=args.port)
    return 0

  if args.command == "apply":
    from review.ingest import apply_central_review  # pylint: disable=import-outside-toplevel

    cfg = load_config_for_workspace(config_path=args.config, workspace_dir=args.workspace)
    results = apply_central_review(cfg, review_json_path=args.review_json)
    for res in results:
      print(
          f"[review apply] DONE | run={res['run_dir']}, masks={res['masks_applied']}, "
          f"mining_masks={res['mining_masks_applied']}, reviews={res['reviews_applied']}, "
          f"gate={res['automatic_gate']}"
      )
    return 0

  if args.command == "open-qgis":
    cfg = load_config_for_workspace(
        config_path=args.config,
        workspace_dir=args.workspace,
        aux_dir_override=args.aux_dir,
    )
    res = launch_aoi_in_qgis(
        cfg=cfg,
        sample_id=args.sample_id,
        aoi_folder=args.aoi_folder,
        attempt_id=args.attempt_id,
    )
    if not res.get("ok"):
      print(f"[review open-qgis] ERROR: {res.get('error')}", file=sys.stderr)
      return 1
    print(f"[review open-qgis] Launched: {', '.join(res.get('files') or [])}")
    return 0

  raise ValueError(f"Unknown command: {args.command}")


if __name__ == "__main__":
  raise SystemExit(main())
