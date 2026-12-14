"""Backward-compatible facade delegating to the first-class `review` package.

All visual review, QGIS annotation, and human-review ingestion logic now lives
in `geo-tools/review/` (`schema`, `config`, `workspace`, `qgis_launcher`,
`server`, `ui`, `ingest`). This module re-exports the historical symbols so
existing imports from `acquisition.review_workspace` continue to work unchanged.
"""

from __future__ import annotations

from review.ingest import (
    apply_central_review,
    apply_human_review_and_masks,
    find_manual_mask_for_sample,
    find_manual_mining_mask_for_sample,
)
from review.schema import (
    CLASS_REVIEW_OPTIONS,
    CLOUD_STATUS_OPTIONS,
    REJECTION_REASONS,
    REVIEW_CONFIDENCE_OPTIONS,
    REVIEW_CSV_COLUMNS,
    REVIEW_TAGS,
    TARGET_VISIBILITY_OPTIONS,
    resolve_confirmed_class as _resolve_confirmed_class,
)
from review.workspace import build_central_review_workspace, build_review_workspace

__all__ = [
    "CLASS_REVIEW_OPTIONS",
    "CLOUD_STATUS_OPTIONS",
    "REJECTION_REASONS",
    "REVIEW_CONFIDENCE_OPTIONS",
    "REVIEW_CSV_COLUMNS",
    "REVIEW_TAGS",
    "TARGET_VISIBILITY_OPTIONS",
    "_resolve_confirmed_class",
    "apply_central_review",
    "apply_human_review_and_masks",
    "build_central_review_workspace",
    "build_review_workspace",
    "find_manual_mask_for_sample",
    "find_manual_mining_mask_for_sample",
]
