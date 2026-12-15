"""CLI entry point for the pilot acquisition & preprocessing pipeline (P01–P08).

Subcommands:
  plan-pilot       Run P01 only: select 26 AOIs / 32 images and save config snapshot.
  run-pilot        Run P01–P08 for the pilot under `pilot/runs/<run_id>/`.
  export-manifest  Export & validate a `dual-stem-model` manifest.csv (post-approval).
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Sequence

import pandas as pd

from acquisition.config import load_pilot_config
from acquisition.finalize import finalize_dataset_from_run
from acquisition.hub_server import serve_acquisition_hub
from acquisition.manifest_export import export_dualstem_manifest
from acquisition.pipeline import run_pilot_pipeline
from acquisition.presets import list_acquisition_presets
from acquisition.review_workspace import apply_human_review_and_masks, build_review_workspace
from acquisition.test_runner import run_pytest_and_export
from acquisition.unified_config import (
    create_default_unified_config,
    load_unified_config,
    save_unified_config,
)
from acquisition.unified_engine import run_unified_acquisition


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
      default=None,
      help="Path to inventory/config.yaml (for P01-P08 commands) or acquisition_config.yaml.",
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
  p_full = sub.add_parser(
      "run-dataset",
      help="Run full-dataset acquisition (all 1,600 images or filtered by --sensor) into /dataset/runs/<run_id>/.",
  )
  for p_acq in (p_run, p_full):
    p_acq.add_argument("--run-id", type=str, default=None)
    p_acq.add_argument(
        "--sensor",
        type=str,
        default=None,
        choices=["sentinel", "cbers"],
        help="Optional sensor filter so Sentinel and CBERS can run in separate terminals.",
    )
    p_acq.add_argument(
        "--order",
        type=str,
        default=None,
        help=(
            "Download/processing order preset (sentinel-train-first, cbers-train-first, "
            "sentinel-first, cbers-first, manifest) or comma-separated 'sensor:split' rules "
            "(e.g. 'sentinel:train,sentinel:*' or 'cbers:train,cbers:*')."
        ),
    )
    p_acq.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Number of simultaneous image acquisitions (default: 1).",
    )
    p_acq.add_argument(
        "--resume",
        action="store_true",
        help=(
            "Resume an interrupted run (specified by --run-id or the latest existing "
            "run), preserving completed images and reusing valid raw cutouts."
        ),
    )
    p_acq.add_argument(
        "--retry-wait",
        type=float,
        default=None,
        help="Seconds to wait before retrying after a connection error (default: 60).",
    )
    p_acq.add_argument(
        "--reuse-raw-from",
        type=Path,
        default=None,
        help="Prior run directory whose STAC cache and raw cutouts will be reused.",
    )
    p_acq.add_argument(
        "--manual-masks-dir",
        type=Path,
        default=None,
        help="Optional directory with QGIS manual cloud/shadow masks (.gpkg/.tif).",
    )
    p_acq.add_argument(
        "--no-screen",
        action="store_true",
        help="Disable RGB preview screening prior to full band download.",
    )
    p_acq.add_argument(
        "--no-substitute",
        action="store_true",
        help="Disable automatic STAC alternative scene substitution on NoData/cloud flags.",
    )
    p_acq.add_argument(
        "--run-tests",
        action="store_true",
        help="Run automated pytest suite and export test results into the report.",
    )
    p_acq.add_argument(
        "--tests-report",
        type=Path,
        default=None,
        help="Optional pre-exported pytest results JSON to embed in the report.",
    )
    p_acq.add_argument(
        "--scene-cache",
        action="store_true",
        help=(
            "Download full CBERS scenes (~2.7 GB each) into temporary cache before cropping. "
            "Disabled by default because partial 16 MB /vsicurl/ window reads (~100 MB/AOI) "
            "are ~5x faster on INPE when <25 AOIs share a scene."
        ),
    )
    p_acq.add_argument(
        "--scene-download-workers",
        type=int,
        default=2,
        help="Concurrent band downloads per staged CBERS scene when --scene-cache is set (default: 2).",
    )
    p_acq.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on number of rows processed (smoke test).",
    )

  p_rev = sub.add_parser(
      "apply-review",
      help="Ingest manual QGIS cloud/shadow masks & human_review.json into pilot metadata.",
  )
  p_rev.add_argument("--run-dir", type=Path, required=True)
  p_rev.add_argument("--review-json", type=Path, default=None)
  p_rev.add_argument("--masks-dir", type=Path, default=None)

  p_reb = sub.add_parser(
      "rebuild-review",
      help="Rebuild review_workspace UI/templates from an existing run without overwriting user edits.",
  )
  p_reb.add_argument("--run-dir", type=Path, required=True)

  p_fin = sub.add_parser(
      "finalize-dataset",
      help="Apply review/masks (repair, clip, dissolve, relabel) and organize final dataset.",
  )
  p_fin.add_argument("--run-dir", type=Path, required=True)
  p_fin.add_argument("--output-dir", type=Path, required=True)
  p_fin.add_argument("--review-json", type=Path, default=None)
  p_fin.add_argument("--masks-dir", type=Path, default=None)
  p_fin.add_argument("--skip-apply-review", action="store_true")
  p_fin.add_argument("--copy-files", action="store_true")

  p_exp = sub.add_parser(
      "export-manifest",
      help="Export and validate dataset/manifest.csv compatible with dual-stem-model.",
  )
  p_exp.add_argument("--manifest", type=Path, required=True)
  p_exp.add_argument("--dataset-root", type=Path, required=True)
  p_exp.add_argument("--output-csv", type=Path, default=None)
  p_exp.add_argument("--only-accepted", action="store_true")
  p_exp.add_argument("--check-files", action="store_true")

  # Unified configurable STAC + XYZ acquisition subcommands & Hub
  sub.add_parser(
      "list-presets",
      help="List built-in STAC and XYZ/Quadkey satellite & tile presets.",
  )

  p_uinit = sub.add_parser(
      "init-config",
      help="Generate a portable unified STAC + XYZ acquisition_config.yaml template.",
  )
  p_uinit.add_argument("--output", type=Path, required=True)
  p_uinit.add_argument("--output-dir", type=str, default="acquisition_runs")

  for u_cmd, u_help in (
      ("plan", "Dry-run unified STAC + XYZ acquisition plan (pilot or full)."),
      ("run", "Run unified STAC + XYZ acquisition with concurrency, previews, and reports."),
  ):
    p_u = sub.add_parser(u_cmd, help=u_help)
    p_u.add_argument("--config", dest="sub_config", type=Path, default=None)
    p_u.add_argument("--run-id", type=str, default=None)
    p_u.add_argument("--pilot", action="store_true", help="Force pilot subset mode.")
    p_u.add_argument("--full", action="store_true", help="Force full dataset mode.")
    p_u.add_argument("--workers", type=int, default=None)
    p_u.add_argument("--resume", action="store_true")
    p_u.add_argument("--limit", type=int, default=None)

  p_serve = sub.add_parser(
      "serve",
      help="Launch the local interactive Acquisition Hub web UI (STAC + XYZ).",
  )
  p_serve.add_argument("--workspace", type=Path, default=None)
  p_serve.add_argument("--config", dest="sub_config", type=Path, default=None)
  p_serve.add_argument("--host", type=str, default="127.0.0.1")
  p_serve.add_argument("--port", type=int, default=8767)

  return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
  args = parse_args(argv)
  logging.basicConfig(
      level=getattr(logging, args.log_level),
      format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
  )
  logging.getLogger("rasterio.session").setLevel(logging.WARNING)
  logging.getLogger("pyogrio._io").setLevel(logging.WARNING)

  if args.command == "list-presets":
    print(f"{'PRESET_ID':20s} {'PROTO':6s} {'SENSOR':10s} {'GSD_M':>6s}  DISPLAY_NAME")
    for preset in list_acquisition_presets():
      print(
          f"{preset.preset_id:20s} {preset.protocol:6s} {preset.sensor_id:10s} "
          f"{preset.default_gsd_m:6.1f}  {preset.display_name}"
      )
    return 0

  if args.command == "init-config":
    out_p = args.output.expanduser().resolve()
    u_cfg = create_default_unified_config(output_dir=args.output_dir, base_dir=out_p.parent)
    saved = save_unified_config(u_cfg, out_p)
    print(f"[acquisition init-config] Created {saved}")
    return 0

  if args.command == "serve":
    cfg_p = getattr(args, "sub_config", None) or args.config
    serve_acquisition_hub(
        workspace_dir=args.workspace,
        config_path=cfg_p,
        host=args.host,
        port=args.port,
    )
    return 0

  if args.command in ("plan", "run"):
    cfg_p = getattr(args, "sub_config", None) or args.config
    if cfg_p is None:
      raise ValueError("--config is required for unified plan/run.")
    u_cfg = load_unified_config(cfg_p)
    if args.output_dir is not None:
      u_cfg.output_dir = args.output_dir.expanduser().resolve()
    pilot_ovr = True if args.pilot else (False if args.full else None)
    summary = run_unified_acquisition(
        u_cfg,
        run_id=args.run_id,
        plan_only=(args.command == "plan"),
        pilot_override=pilot_ovr,
        workers_override=args.workers,
        resume_override=True if args.resume else None,
        limit=args.limit,
    )
    print(
        f"[acquisition {args.command}] {summary.status.upper()} | run_id={summary.run_id}, "
        f"planned={summary.planned_images}, ok={summary.succeeded}, rejected={summary.rejected}, "
        f"failed={summary.failed} -> {summary.run_dir}"
    )
    return 0

  if args.config is None:
    raise ValueError(f"--config is required for command {args.command!r}.")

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

  if args.command in ("run-pilot", "run-dataset"):
    is_full = args.command == "run-dataset"
    if args.retry_wait is not None:
      if args.retry_wait < 0:
        raise ValueError(f"--retry-wait must be >= 0, got {args.retry_wait}.")
      cfg.pilot["http_retry_wait_s"] = float(args.retry_wait)

    tests_results = None
    if args.tests_report is not None and args.tests_report.is_file():
      raw_t = json.loads(args.tests_report.read_text(encoding="utf-8"))
      tests_results = raw_t.get("tests", raw_t) if isinstance(raw_t, dict) else raw_t
    elif args.run_tests:
      tests_dir = Path(__file__).resolve().parent / "tests"
      tests_results = run_pytest_and_export(tests_dir)

    target_out_base = (
        args.output_dir.expanduser().resolve()
        if args.output_dir is not None
        else (
            _default_output_base(args.config, "runs")
            if is_full
            else out_base
        )
    )

    summary = run_pilot_pipeline(
        cfg,
        output_base_dir=target_out_base,
        run_id=args.run_id,
        plan_only=False,
        limit=args.limit,
        acquisition_order=args.order,
        workers=args.workers,
        resume=args.resume,
        reuse_raw_from=args.reuse_raw_from,
        manual_masks_dir=args.manual_masks_dir,
        tests_results=tests_results,
        screen_previews=False if args.no_screen else None,
        enable_substitution=False if args.no_substitute else None,
        full_dataset=is_full,
        sensor_filter=args.sensor,
        use_cbers_scene_cache=bool(args.scene_cache),
        scene_download_workers=args.scene_download_workers,
    )
    print(
        f"[{args.command}] DONE | run_id={summary.run_id}, gate={summary.automatic_gate}, "
        f"review_pending={summary.review_pending}, rejected={summary.rejected}, "
        f"failed={summary.failed} -> {summary.report_md_path}"
    )
    return 0 if summary.automatic_gate != "BLOCKED" else 1

  if args.command == "apply-review":
    res = apply_human_review_and_masks(
        args.run_dir,
        review_json_path=args.review_json,
        masks_dir=args.masks_dir,
    )
    print(
        f"[apply-review] DONE | run={res['run_dir']}, masks_applied={res['masks_applied']}, "
        f"reviews_applied={res['reviews_applied']}, pairs_updated={res['pairs_updated']}, "
        f"gate={res['automatic_gate']}"
    )
    return 0

  if args.command == "rebuild-review":
    import geopandas as gpd  # pylint: disable=import-outside-toplevel

    run_dir = args.run_dir.expanduser().resolve()
    meta_dir = run_dir / "metadata"
    samples_df = pd.read_parquet(meta_dir / "samples.parquet")
    pairs_path = meta_dir / "pairs.parquet"
    pair_rows = pd.read_parquet(pairs_path).to_dict("records") if pairs_path.is_file() else []
    plan_gdf = gpd.read_file(cfg.sampling_plan_gpkg)
    aoi_bounds_map = {
        str(r.aoi_id): tuple(r.geometry.bounds)
        for r in plan_gdf[["aoi_id", "geometry"]].itertuples(index=False)
    }
    ws_dir = run_dir / "review_workspace"
    legacy_guide = ws_dir / "INSTRUCOES_ANOTACAO_QGIS.md"
    if legacy_guide.is_file():
      legacy_guide.unlink()
    hr_path = ws_dir / "human_review.json"
    tpl_path = ws_dir / "human_review_template.json"
    if hr_path.is_file() and tpl_path.is_file() and hr_path.read_bytes() == tpl_path.read_bytes():
      hr_path.unlink()
    ws_out = build_review_workspace(
        run_dir=run_dir,
        sample_rows=samples_df.to_dict("records"),
        pair_rows=pair_rows,
        aoi_bounds_map=aoi_bounds_map,
        epsg=int(cfg.preprocessing["grid"]["epsg"]),
    )
    print(f"[rebuild-review] DONE | samples={len(samples_df)} -> {ws_out}")
    return 0

  if args.command == "finalize-dataset":
    audit = finalize_dataset_from_run(
        args.run_dir,
        args.output_dir,
        review_json_path=args.review_json,
        masks_dir=args.masks_dir,
        skip_apply_review=args.skip_apply_review,
        copy_files=args.copy_files,
    )
    cnt = audit["counts"]
    print(
        f"[finalize-dataset] {audit['audit_status']} | accepted={cnt['accepted']}, "
        f"rejected={cnt['rejected']}, pairs={cnt['complete_pairs']}, "
        f"reclassified={cnt['reclassified']}, warnings={len(audit['warnings'])} "
        f"-> {audit['output_dir']}"
    )
    return 0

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
