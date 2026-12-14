"""Canonical review metadata schema, vocabulary constants, and value normalizers.

Kept strictly stdlib-only so the host review server and QGIS launcher start
instantly without requiring heavy GIS dependencies.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

CLOUD_STATUS_OPTIONS: tuple[str, ...] = (
    "undetermined",
    "clear",
    "haze_smoke",
    "cloudy",
    "cloud_covered",
)

REJECTION_REASONS: tuple[str, ...] = (
    "",
    "EXCESS_CLOUD",
    "EXCESS_SHADOW",
    "HAZE_SMOKE",
    "EXCESS_NODATA",
    "SENSOR_ARTIFACT",
    "MISREGISTRATION",
    "TARGET_NOT_VISIBLE",
    "CLASS_CANDIDATE_MISMATCH",
    "GS_ARTIFACT",
    "OUT_OF_SCOPE",
    "OTHER",
)

TARGET_VISIBILITY_OPTIONS: tuple[str, ...] = (
    "uncertain",
    "clear",
    "partial",
    "obstructed",
    "negative",
)

CLASS_REVIEW_OPTIONS: tuple[str, ...] = (
    "pending",
    "confirmed_positive",
    "confirmed_negative",
    "relabel_to_positive",
    "relabel_to_negative",
    "ambiguous",
    "out_of_scope",
)

REVIEW_CONFIDENCE_OPTIONS: tuple[str, ...] = (
    "low",
    "medium",
    "high",
)

REVIEW_TAGS: tuple[str, ...] = (
    "agriculture",
    "aquaculture",
    "bare_soil",
    "deforestation",
    "false_positive",
    "fusion_artifact",
    "haze_smoke",
    "indigenous_locality",
    "industrial",
    "lakes",
    "non_forest_natural_formation",
    "pair_misalignment",
    "partial_cloud",
    "river",
    "sandbank",
    "target_near_cloud",
    "target_partially_covered",
    "turbid_water",
    "urban_area",
    "visible_mining",
)

REVIEW_CSV_COLUMNS: tuple[str, ...] = (
    "sample_id",
    "aoi_id",
    "sensor_id",
    "split",
    "class_candidate",
    "pair_id",
    "stac_item_id",
    "source_run",
    "decision",
    "rejected",
    "review_status",
    "cloud_status",
    "no_clouds",
    "has_manual_qgis_mask",
    "rejection_reason",
    "tags",
    "target_visibility",
    "candidate_class_review",
    "review_confidence",
    "visible_change",
    "pair_status",
    "review_note",
)


def is_missing(val: Any) -> bool:
  """Returns True if `val` is None, NaN, or a placeholder missing string."""
  if val is None:
    return True
  if isinstance(val, float) and math.isnan(val):
    return True
  if isinstance(val, str):
    return val.strip().lower() in ("", "nan", "none", "<na>")
  # Handles pandas.NA / numpy.nan without importing pandas or numpy.
  try:
    if val != val:  # pylint: disable=comparison-with-itself
      return True
  except Exception:  # pylint: disable=broad-except
    pass
  if type(val).__name__ == "NAType":
    return True
  return False


def clean_str(val: Any, default: str = "") -> str:
  """Returns a stripped string or `default` when missing."""
  return default if is_missing(val) else str(val).strip()


def clean_opt_str(val: Any) -> str | None:
  """Returns a stripped string or None when missing."""
  return None if is_missing(val) else str(val).strip()


def clean_num(val: Any) -> float | None:
  """Returns a finite float or None when missing/non-finite."""
  if is_missing(val):
    return None
  try:
    f = float(val)
    return f if math.isfinite(f) else None
  except Exception:  # pylint: disable=broad-except
    return None


def clean_int(val: Any) -> int | None:
  """Returns an integer or None when missing/non-finite."""
  f = clean_num(val)
  return int(f) if f is not None else None


def resolve_processed_image(run_dir: Path, sensor: str, sample_id: str, attempt_id: str) -> Path:
  """Locates the exported processed GeoTIFF (`<attempt_id>.tif` or legacy `image.tif`)."""
  img_dir = run_dir / "processed" / sensor / sample_id / attempt_id
  named = img_dir / f"{attempt_id}.tif"
  if named.is_file():
    return named
  return img_dir / "image.tif"


def resolve_confirmed_class(
    class_candidate: str, candidate_class_review: str | None
) -> tuple[str, str | None]:
  """Resolves final class ('positive'|'negative'|'out_of_scope') and `reclassified_from`."""
  orig = "negative" if str(class_candidate).strip().lower() == "negative" else "positive"
  rev = str(candidate_class_review or "").strip().lower()
  if rev == "out_of_scope":
    confirmed = "out_of_scope"
  elif rev in ("relabel_to_negative", "confirmed_negative"):
    confirmed = "negative"
  elif rev in ("relabel_to_positive", "confirmed_positive"):
    confirmed = "positive"
  else:
    confirmed = orig
  reclassified_from = orig if confirmed != orig else None
  return confirmed, reclassified_from
