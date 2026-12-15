"""End-to-end dataset consolidation engine with live progress tracking.

Orchestrates all five stages:
  1. Collect samples and merge Review Hub decisions (non-destructive)
  2. Resolve final splits and pair demotions
  3. Verify masks, clean vector topology, and materialize rasters + images
  4. Audit splits (group/AOI/spatial leakage, balance, ratio drift, goals)
  5. Export ML manifests, band stats, class weights, checksums, and dataset card
"""

from __future__ import annotations

import shutil
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from consolidation.collect import collect_samples, summarize_collection
from consolidation.config import ConsolidationConfig, save_consolidation_config
from consolidation.masks import process_and_verify_sample_masks, summarize_mask_hygiene
from consolidation.ml_export import export_ml_manifests
from consolidation.package import (
    create_dataset_archive,
    format_sample_id,
    generate_rgb_preview,
    place_file,
    resolve_sample_output_paths,
    write_audit_files,
    write_checksums,
    write_metadata_tables,
)
from consolidation.splits import audit_splits, resolve_splits


class ConsolidationProgress:
  """Thread-safe progress tracker for background consolidation jobs."""

  def __init__(self, *, dry_run: bool = False) -> None:
    self._lock = threading.Lock()
    self._cancel = threading.Event()
    self.status = "running"
    self.dry_run = dry_run
    self.stage = "starting"
    self.total = 0
    self.completed = 0
    self.passed = 0
    self.failed = 0
    self.warnings_count = 0
    self.started_at = time.monotonic()
    self.logs: list[dict[str, Any]] = []
    self.result: dict[str, Any] | None = None
    self.error: str | None = None

  def cancel(self) -> None:
    self._cancel.set()
    with self._lock:
      if self.status == "running":
        self.status = "cancelling"

  @property
  def is_cancelled(self) -> bool:
    return self._cancel.is_set()

  def set_stage(self, stage: str, *, total: int | None = None) -> None:
    with self._lock:
      self.stage = stage
      if total is not None:
        self.total = total
        self.completed = 0

  def log(self, message: str, *, level: str = "info") -> None:
    with self._lock:
      self.logs.append({
          "ts": datetime.now(timezone.utc).strftime("%H:%M:%S"),
          "level": level,
          "message": message,
      })
      if len(self.logs) > 400:
        self.logs = self.logs[-400:]

  def record_sample(self, *, ok: bool, warning_count: int = 0) -> None:
    with self._lock:
      self.completed += 1
      if ok:
        self.passed += 1
      else:
        self.failed += 1
      self.warnings_count += warning_count

  def finish(self, result: dict[str, Any]) -> None:
    with self._lock:
      self.result = result
      self.status = "cancelled" if self._cancel.is_set() else "completed"
      self.stage = "done"

  def fail(self, error: str) -> None:
    with self._lock:
      self.error = error
      self.status = "failed"

  def snapshot(self) -> dict[str, Any]:
    with self._lock:
      pct = round(100.0 * self.completed / self.total, 1) if self.total > 0 else 0.0
      return {
          "status": self.status,
          "dry_run": self.dry_run,
          "stage": self.stage,
          "total": self.total,
          "completed": self.completed,
          "passed": self.passed,
          "failed": self.failed,
          "warnings_count": self.warnings_count,
          "percent": pct,
          "elapsed_s": round(time.monotonic() - self.started_at, 1),
          "logs": list(self.logs[-80:]),
          "error": self.error,
          "result": self.result,
      }


_ARTIFACT_KEYS = (
    ("image", "pkg_image"),
    ("mask", "pkg_mask"),
    ("validity", "pkg_validity"),
    ("mining_vector", "pkg_mining_vector"),
    ("cloud_vector", "pkg_cloud_vector"),
    ("stac", "pkg_stac"),
    ("preview", "pkg_preview"),
)


def _check_duplicate_final_ids(records: list[dict[str, Any]]) -> list[str]:
  counts = Counter(str(r.get("final_id") or "") for r in records)
  dups = sorted(fid for fid, n in counts.items() if n > 1)
  return [
      f"Duplicate packaged sample ID '{fid}' ({counts[fid]} samples); customize packaging.id_template."
      for fid in dups
  ]


def _relocate_packaged_files(
    records: list[dict[str, Any]],
    cfg: ConsolidationConfig,
    output_dir: Path,
) -> list[str]:
  """Relocates already-written files in two phases when splits/IDs change after Stage 3."""
  moves: list[tuple[Path, Path, dict[str, Any], str]] = []
  for rec in records:
    rec["final_id"] = format_sample_id(rec, cfg)
    new_dsts = resolve_sample_output_paths(rec, cfg, output_dir)
    for dst_key, pkg_key in _ARTIFACT_KEYS:
      old_rel = str(rec.get(pkg_key) or "")
      if not old_rel:
        continue
      old_path = output_dir / old_rel
      new_path = new_dsts[dst_key]
      if old_path.resolve() != new_path.resolve() and old_path.exists():
        moves.append((old_path, new_path, rec, pkg_key))

  if moves:
    tmp_root = output_dir / ".relocate_tmp"
    staged: list[tuple[Path, Path, dict[str, Any], str]] = []
    for idx, (old_path, new_path, rec, pkg_key) in enumerate(moves):
      tmp_path = tmp_root / f"{idx}_{old_path.name}"
      tmp_path.parent.mkdir(parents=True, exist_ok=True)
      shutil.move(str(old_path), str(tmp_path))
      staged.append((tmp_path, new_path, rec, pkg_key))
    for tmp_path, new_path, rec, pkg_key in staged:
      new_path.parent.mkdir(parents=True, exist_ok=True)
      shutil.move(str(tmp_path), str(new_path))
      rec[pkg_key] = new_path.relative_to(output_dir).as_posix()
    shutil.rmtree(tmp_root, ignore_errors=True)

  all_rels: list[str] = []
  for rec in records:
    for _, pkg_key in _ARTIFACT_KEYS:
      rel = str(rec.get(pkg_key) or "")
      if rel:
        all_rels.append(rel)
  return all_rels


def inspect_consolidation_readiness(cfg: ConsolidationConfig) -> dict[str, Any]:
  """Performs a fast non-destructive readiness check before consolidation."""
  cfg_errors = cfg.validate()
  if cfg_errors:
    return {"ok": False, "config_errors": cfg_errors}
  records, _ = collect_samples(cfg)
  summary = summarize_collection(records, goals=cfg.splits.goals)
  return {
      "ok": True,
      "config_errors": [],
      "summary": summary,
  }


def run_consolidation(
    cfg: ConsolidationConfig,
    *,
    dry_run: bool = False,
    progress: ConsolidationProgress | None = None,
) -> dict[str, Any]:
  """Executes the full post-review dataset consolidation pipeline."""
  prog = progress or ConsolidationProgress(dry_run=dry_run)
  t0 = time.monotonic()

  cfg_errors = cfg.validate()
  if cfg_errors:
    msg = "; ".join(cfg_errors)
    prog.fail(msg)
    raise ValueError(f"Invalid consolidation configuration: {msg}")

  output_dir = cfg.output_dir.expanduser().resolve()
  if not dry_run and output_dir.exists() and any(output_dir.iterdir()) and not cfg.packaging.overwrite:
    msg = f"Output directory already exists and is non-empty (set overwrite=True): {output_dir}"
    prog.fail(msg)
    raise FileExistsError(msg)

  # Stage 1: Collect samples & merge Review Hub decisions.
  prog.set_stage("collect")
  prog.log("Collecting samples from runs and merging human review decisions...")
  all_records, pair_rows = collect_samples(cfg)
  collection_summary = summarize_collection(all_records, goals=cfg.splits.goals)
  included = [r for r in all_records if r["included"]]
  excluded = [r for r in all_records if not r["included"]]
  prog.log(
      f"Collected {len(all_records)} sample(s): {len(included)} included, {len(excluded)} excluded."
  )

  # Stage 2: Resolve final splits and pair demotions.
  prog.set_stage("splits")
  included, pair_demotions = resolve_splits(included, cfg)
  for r in included:
    r["final_id"] = format_sample_id(r, cfg)

  dup_errors = _check_duplicate_final_ids(included)
  if dup_errors and not dry_run:
    msg = "; ".join(dup_errors[:5])
    prog.fail(msg)
    raise ValueError(msg)

  # Stage 3: Verify masks, clean vectors, and materialize packaged files.
  prog.set_stage("masks", total=len(included))
  prog.log(
      f"{'Auditing' if dry_run else 'Packaging & verifying'} {len(included)} sample(s) "
      f"with {cfg.workers} worker(s)..."
  )

  verification_errors: list[str] = []
  warnings: list[str] = []
  packaged_rel_files: list[str] = []
  surviving_included: list[dict[str, Any]] = []
  post_excluded: list[dict[str, Any]] = list(excluded)

  def _handle_one(rec: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str], list[str], bool]:
    if prog.is_cancelled:
      return rec, [], [], [], True
    dsts = resolve_sample_output_paths(rec, cfg, output_dir)
    mres = process_and_verify_sample_masks(
        rec,
        cfg,
        dst_mask=dsts["mask"] if not dry_run else None,
        dst_validity=dsts["validity"] if not dry_run else None,
        dst_mining_vec=dsts["mining_vector"] if not dry_run else None,
        dst_cloud_vec=dsts["cloud_vector"] if not dry_run else None,
        write_outputs=not dry_run,
    )
    rec.update(mres.metrics)
    if mres.reclassified_to:
      rec["reclassified_from"] = rec.get("confirmed_class") or ""
      rec["confirmed_class"] = mres.reclassified_to
    if mres.excluded:
      rec["included"] = False
      rec["exclusion_reason"] = mres.exclusion_reason
      return rec, mres.errors, mres.warnings, [], False

    rel_written: list[str] = []
    if not dry_run:
      link_mode = cfg.packaging.link_mode
      place_file(Path(rec["src_image"]), dsts["image"], link_mode=link_mode)
      rec["pkg_image"] = dsts["image"].relative_to(output_dir).as_posix()
      rec["pkg_mask"] = dsts["mask"].relative_to(output_dir).as_posix()
      rec["pkg_validity"] = dsts["validity"].relative_to(output_dir).as_posix()
      rel_written.extend([rec["pkg_image"], rec["pkg_mask"], rec["pkg_validity"]])

      if cfg.masks.write_vectors:
        if dsts["mining_vector"].is_file():
          rec["pkg_mining_vector"] = dsts["mining_vector"].relative_to(output_dir).as_posix()
          rel_written.append(rec["pkg_mining_vector"])
        if dsts["cloud_vector"].is_file():
          rec["pkg_cloud_vector"] = dsts["cloud_vector"].relative_to(output_dir).as_posix()
          rel_written.append(rec["pkg_cloud_vector"])

      if cfg.packaging.include_stac and rec.get("src_stac"):
        place_file(Path(rec["src_stac"]), dsts["stac"], link_mode=link_mode)
        rec["pkg_stac"] = dsts["stac"].relative_to(output_dir).as_posix()
        rel_written.append(rec["pkg_stac"])

      if cfg.packaging.include_previews:
        if generate_rgb_preview(
            dsts["image"], dsts["preview"], bands_1based=cfg.packaging.preview_bands
        ):
          rec["pkg_preview"] = dsts["preview"].relative_to(output_dir).as_posix()
          rel_written.append(rec["pkg_preview"])

    return rec, mres.errors, mres.warnings, rel_written, False

  if cfg.workers <= 1 or len(included) <= 1:
    for rec in included:
      if prog.is_cancelled:
        break
      out_rec, errs, warns, rels, skipped = _handle_one(rec)
      if skipped:
        continue
      verification_errors.extend(errs)
      warnings.extend(warns)
      packaged_rel_files.extend(rels)
      if out_rec["included"]:
        surviving_included.append(out_rec)
      else:
        post_excluded.append(out_rec)
      prog.record_sample(ok=not errs, warning_count=len(warns))
  else:
    with ThreadPoolExecutor(max_workers=cfg.workers) as pool:
      futs = [pool.submit(_handle_one, rec) for rec in included]
      for fut in as_completed(futs):
        out_rec, errs, warns, rels, skipped = fut.result()
        if skipped:
          continue
        verification_errors.extend(errs)
        warnings.extend(warns)
        packaged_rel_files.extend(rels)
        if out_rec["included"]:
          surviving_included.append(out_rec)
        else:
          post_excluded.append(out_rec)
        prog.record_sample(ok=not errs, warning_count=len(warns))

  verification_errors.extend(dup_errors)

  # Re-run split/pair resolution and relocate files if any sample was excluded during Stage 3.
  if not prog.is_cancelled and len(surviving_included) != len(included):
    surviving_included, pair_demotions = resolve_splits(surviving_included, cfg)
    if not dry_run:
      packaged_rel_files = _relocate_packaged_files(surviving_included, cfg, output_dir)
    else:
      for r in surviving_included:
        r["final_id"] = format_sample_id(r, cfg)
    verification_errors.extend(_check_duplicate_final_ids(surviving_included))

  # Stage 4: Split audits & mask hygiene summary.
  prog.set_stage("audit")
  prog.log("Running split leakage, balance, and pair completeness audits...")
  split_audit = audit_splits(surviving_included, cfg, pair_demotions=pair_demotions)
  mask_hygiene = summarize_mask_hygiene(surviving_included)
  all_errors = list(verification_errors) + list(split_audit.get("errors") or [])
  all_warnings = list(warnings) + list(split_audit.get("warnings") or [])

  # Stage 5: ML manifest export, metadata tables, checksums, dataset card, and archive.
  ml_summary: dict[str, Any] = {"exported_files": {}, "band_stats": {}, "class_weights": {}}
  meta_files: dict[str, str] = {}
  checksum_count = 0
  archive_path: str | None = None
  audit_files: dict[str, str] = {}

  if not dry_run and not prog.is_cancelled:
    prog.set_stage("export")
    prog.log("Exporting ML manifests, band statistics, and class weights...")
    output_dir.mkdir(parents=True, exist_ok=True)
    save_consolidation_config(cfg, output_dir / "consolidation_config.yaml")
    ml_summary = export_ml_manifests(surviving_included, output_dir, cfg)
    all_errors.extend(ml_summary.get("errors") or [])
    all_warnings.extend(ml_summary.get("warnings") or [])
    meta_files = write_metadata_tables(output_dir, surviving_included, post_excluded, pair_rows)

  reclassified = [
      {
          "sample_id": r["sample_id"],
          "final_id": r.get("final_id"),
          "reclassified_from": r.get("reclassified_from"),
          "confirmed_class": r.get("confirmed_class"),
          "review_note": r.get("review_note") or "",
      }
      for r in surviving_included
      if r.get("reclassified_from")
  ]

  audit: dict[str, Any] = {
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
      "elapsed_s": round(time.monotonic() - t0, 2),
      "dataset_name": cfg.dataset_name,
      "dataset_version": cfg.dataset_version,
      "dry_run": dry_run,
      "cancelled": prog.is_cancelled,
      "output_dir": str(output_dir),
      "status": "PASS" if not all_errors else "FAIL",
      "counts": {
          "total_collected": len(all_records),
          "included": len(surviving_included),
          "excluded": len(post_excluded),
          "confirmed_positive": sum(
              1 for r in surviving_included if r.get("confirmed_class") == "positive"
          ),
          "confirmed_negative": sum(
              1 for r in surviving_included if r.get("confirmed_class") == "negative"
          ),
          "reclassified": len(reclassified),
          "complete_pairs": int(split_audit.get("complete_pairs") or 0),
      },
      "collection_summary": collection_summary,
      "split_audit": split_audit,
      "mask_hygiene": mask_hygiene,
      "ml_export": ml_summary,
      "metadata_files": meta_files,
      "reclassified_samples": reclassified,
      "errors": all_errors,
      "warnings": all_warnings,
  }

  if not dry_run and not prog.is_cancelled:
    audit_files = write_audit_files(output_dir, audit, cfg, ml_summary)
    audit["audit_files"] = audit_files
    if cfg.packaging.compute_checksums:
      prog.log("Computing SHA-256 checksums...")
      all_rel = (
          packaged_rel_files
          + list((ml_summary.get("exported_files") or {}).values())
          + list(meta_files.values())
          + list(audit_files.values())
      )
      chk_path, checksum_count = write_checksums(output_dir, all_rel)
      audit["checksums_file"] = chk_path.relative_to(output_dir).as_posix()
      audit["checksums_count"] = checksum_count
    if cfg.packaging.archive != "none":
      prog.log(f"Creating {cfg.packaging.archive} archive...")
      arch = create_dataset_archive(output_dir, cfg.packaging.archive)
      archive_path = str(arch) if arch else None
      audit["archive_path"] = archive_path
    # Re-write audit JSON with final checksum & archive fields.
    write_audit_files(output_dir, audit, cfg, ml_summary)

  prog.log(
      f"Consolidation finished: {audit['status']} "
      f"({audit['counts']['included']} included, {len(all_errors)} error(s), {len(all_warnings)} warning(s)).",
      level="info" if not all_errors else "error",
  )
  prog.finish(audit)
  return audit
