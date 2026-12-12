"""CLI entry point for the pilot acquisition & preprocessing pipeline (P01–P08).

Subcommands:
  plan-pilot       Run P01 only: select 26 AOIs / 32 images and save config snapshot.
  run-pilot        Run P01–P08 for the pilot under `pilot/runs/<run_id>/`.
  export-manifest  Export & validate a `dual-stem-model` manifest.csv (post-approval).
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Sequence

import pandas as pd

from acquisition.config import load_pilot_config
from acquisition.manifest_export import export_dualstem_manifest
from acquisition.pipeline import run_pilot_pipeline


def _default_output_base(config_path: Path, cfg_output_dir: str) -> Path:
  """Resolves `pilot/runs` under `/dataset` (Docker) or sibling `../dataset`."""
  candidate = Path(cfg_output_dir)
  if candidate.is_absolute():
    return candidate
  docker_ds = Path("/dataset")
  if docker_ds.is_dir():
    return docker_ds / candidate
  sibling_ds = config_path.expanduser().resolve().parent.parent / "dataset"
  return sibling_ds / candidate


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
  parser = argparse.ArgumentParser(
      description="geo-tools pilot acquisition, preprocessing, and reporting CLI (P01–P08)."
  )
  parser.add_argument(
      "--config",
      type=Path,
      required=True,
      help="Path to inventory/config.yaml (read-only).",
  )
  parser.add_argument(
      "--pilot-config",
      type=Path,
      default=None,
      help="Optional YAML overriding pilot/preprocessing parameters.",
  )
  parser.add_argument(
      "--output-dir",
      type=Path,
      default=None,
      help="Base directory for pilot runs (defaults to <dataset>/pilot/runs).",
  )
  parser.add_argument(
      "--log-level",
      type=str,
      default="INFO",
      choices=["DEBUG", "INFO", "WARNING", "ERROR"],
  )

  sub = parser.add_subparsers(dest="command", required=True)

  p_plan = sub.add_parser(
      "plan-pilot",
      help="P01 only: generate reproducible 26 AOI / 32 image pilot plan without downloads.",
  )
  p_plan.add_argument("--run-id", type=str, default=None)

  p_run = sub.add_parser(
      "run-pilot",
      help="Run full P01–P08 pilot pipeline into <output-dir>/<run_id>/.",
  )
  p_run.add_argument("--run-id", type=str, default=None)
  p_run.add_argument(
      "--order",
      type=str,
      default=None,
      help=(
          "Download/processing order preset (sentinel-train-first, cbers-train-first, "
          "sentinel-first, cbers-first, manifest) or comma-separated 'sensor:split' rules "
          "(e.g. 'sentinel:train,cbers:train,sentinel:*,cbers:*')."
      ),
  )
  p_run.add_argument(
      "--workers",
      type=int,
      default=None,
      help="Number of simultaneous image acquisitions (default: 1).",
  )
  p_run.add_argument(
      "--resume",
      action="store_true",
      help=(
          "Resume an interrupted run (specified by --run-id or the latest existing "
          "run), preserving completed images and reusing valid raw cutouts."
      ),
  )
  p_run.add_argument(
      "--retry-wait",
      type=float,
      default=None,
      help="Seconds to wait before retrying after a connection error (default: 60).",
  )
  p_run.add_argument(
      "--limit",
      type=int,
      default=None,
      help="Optional limit on number of pilot rows processed (smoke test).",
  )

  p_exp = sub.add_parser(
      "export-manifest",
      help="Export and validate dataset/manifest.csv compatible with dual-stem-model.",
  )
  p_exp.add_argument("--manifest", type=Path, required=True)
  p_exp.add_argument("--dataset-root", type=Path, required=True)
  p_exp.add_argument("--output-csv", type=Path, default=None)
  p_exp.add_argument("--only-accepted", action="store_true")
  p_exp.add_argument("--check-files", action="store_true")

  return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
  args = parse_args(argv)
  logging.basicConfig(
      level=getattr(logging, args.log_level),
      format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
  )

  cfg = load_pilot_config(args.config, args.pilot_config)
  out_base = (
      args.output_dir.expanduser().resolve()
      if args.output_dir is not None
      else _default_output_base(args.config, str(cfg.pilot["output_dir"]))
  )

  if args.command == "plan-pilot":
    summary = run_pilot_pipeline(
        cfg, output_base_dir=out_base, run_id=args.run_id, plan_only=True
    )
    print(
        f"[plan-pilot] OK | run_id={summary.run_id}, planned={summary.planned_images}, "
        f"gate={summary.automatic_gate} -> {summary.run_dir}"
    )
    return 0

  if args.command == "run-pilot":
    if args.retry_wait is not None:
      if args.retry_wait < 0:
        raise ValueError(f"--retry-wait must be >= 0, got {args.retry_wait}.")
      cfg.pilot["http_retry_wait_s"] = float(args.retry_wait)
    summary = run_pilot_pipeline(
        cfg,
        output_base_dir=out_base,
        run_id=args.run_id,
        plan_only=False,
        limit=args.limit,
        acquisition_order=args.order,
        workers=args.workers,
        resume=args.resume,
    )
    print(
        f"[run-pilot] DONE | run_id={summary.run_id}, gate={summary.automatic_gate}, "
        f"review_pending={summary.review_pending}, rejected={summary.rejected}, "
        f"failed={summary.failed} -> {summary.report_md_path}"
    )
    return 0 if summary.automatic_gate != "BLOCKED" else 1

  if args.command == "export-manifest":
    df = (
        pd.read_csv(args.manifest)
        if args.manifest.suffix.lower() == ".csv"
        else pd.read_parquet(args.manifest)
    )
    csv_path, rows = export_dualstem_manifest(
        df,
        dataset_root=args.dataset_root,
        output_csv=args.output_csv,
        only_accepted=args.only_accepted,
        check_files=args.check_files,
    )
    print(f"[export-manifest] OK | rows={len(rows)} -> {csv_path}")
    return 0

  raise ValueError(f"Unknown command: {args.command}")


if __name__ == "__main__":
  raise SystemExit(main())
