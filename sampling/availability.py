"""M06: Orbital STAC availability queries without downloading imagery.

Queries CBERS-4A WPM (`CB4A-WPM-L4-DN-1`) and Sentinel-2 L2A
(`sentinel-2-c1-l2a`) STAC catalogs over the configured acquisition window,
verifying complete spatial coverage of each 3,840 m AOI and computing
preliminary `eligible_cbers`, `eligible_sentinel`, and `eligible_pair` flags.
"""

from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlsplit
import urllib.request
import xml.etree.ElementTree as ET

import geopandas as gpd
import pandas as pd
from pystac_client import Client
from shapely import STRtree, make_valid
from shapely.geometry import shape as shapely_shape
from shapely.geometry.base import BaseGeometry

from sampling.config import SamplingConfig

logger = logging.getLogger(__name__)

# Allow tiny projection/vertex rounding tolerance (~0.01%) when verifying full AOI coverage.
FULL_COVERAGE_RATIO_THRESHOLD = 0.9999


@dataclass(frozen=True)
class StacSceneRecord:
  """Minimal metadata extracted from a STAC item (zero imagery download)."""

  item_id: str
  collection_id: str
  acquisition_datetime: datetime
  cloud_cover: float | None
  footprint: BaseGeometry


@dataclass(frozen=True)
class AvailabilityResult:
  """Summary of STAC availability checks produced by M06."""

  availability_df: pd.DataFrame
  queried_aois: int
  eligible_cbers_count: int
  eligible_sentinel_count: int
  eligible_pair_count: int
  unavailable_count: int


def _parse_cloud_cover(properties: dict[str, Any]) -> float | None:
  """Extracts `eo:cloud_cover`, returning None when absent, null, or non-finite.

  Distinguishing missing cloud metadata (None) from 100% cloud cover avoids
  marking collections without `eo:cloud_cover` (such as INPE BDC CBERS-4A) as
  completely cloudy and prevents masking valid Sentinel cloud cover during pair
  selection.
  """
  raw = properties.get("eo:cloud_cover")
  if raw is None:
    return None
  try:
    val = float(raw)
    return val if math.isfinite(val) else None
  except (TypeError, ValueError):
    return None


def _cloud_sort_key(cloud_cover: float | None) -> tuple[int, float]:
  """Deterministic sort key placing measured cloud cover before missing (None)."""
  if cloud_cover is None:
    return (1, 100.0)
  return (0, cloud_cover)


def _normalize_utc(dt: datetime) -> datetime:
  """Ensures a datetime object is timezone-aware in UTC."""
  if dt.tzinfo is None:
    return dt.replace(tzinfo=timezone.utc)
  return dt.astimezone(timezone.utc)


def _search_stac_bbox(
    stac_url: str,
    collection: str,
    bbox: tuple[float, float, float, float],
    datetime_range: str,
    *,
    max_retries: int = 4,
    timeout_s: float = 30.0,
) -> list[StacSceneRecord]:
  """Executes one STAC search over `bbox` with exponential backoff retries."""
  last_err: Exception | None = None
  for attempt in range(max_retries):
    try:
      client = Client.open(stac_url, timeout=timeout_s)
      search = client.search(
          collections=[collection],
          bbox=list(bbox),
          datetime=datetime_range,
          limit=100,
      )
      records: list[StacSceneRecord] = []
      for item in search.items():
        if item.geometry is None or item.datetime is None:
          continue
        geom = shapely_shape(item.geometry)
        if not geom.is_valid:
          geom = make_valid(geom)
        if geom.is_empty:
          continue
        records.append(
            StacSceneRecord(
                item_id=str(item.id),
                collection_id=str(item.collection_id or collection),
                acquisition_datetime=_normalize_utc(item.datetime),
                cloud_cover=_parse_cloud_cover(item.properties or {}),
                footprint=geom,
            )
        )
      return records
    except Exception as exc:  # pylint: disable=broad-except
      last_err = exc
      if attempt + 1 < max_retries:
        wait_s = min(15.0, 2.0**attempt)
        logger.warning(
            "STAC query failed (%s, %s, attempt %d/%d): %s. Retrying in %.1fs...",
            stac_url,
            collection,
            attempt + 1,
            max_retries,
            exc,
            wait_s,
        )
        time.sleep(wait_s)
  raise RuntimeError(
      f"STAC query failed after {max_retries} attempts for {collection} "
      f"bbox={bbox}: {last_err}"
  )


def _build_query_bboxes(
    aois_4326: gpd.GeoDataFrame,
    cluster_deg: float = 1.0,
) -> list[tuple[float, float, float, float]]:
  """Groups AOIs into compact spatial cluster bounding boxes for fast STAC search."""
  clusters: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
  for geom in aois_4326.geometry:
    minx, miny, maxx, maxy = geom.bounds
    cx = (minx + maxx) * 0.5
    cy = (miny + maxy) * 0.5
    key = (math.floor(cx / cluster_deg), math.floor(cy / cluster_deg))
    clusters.setdefault(key, []).append((minx, miny, maxx, maxy))

  bboxes: list[tuple[float, float, float, float]] = []
  for key in sorted(clusters.keys()):
    box_list = clusters[key]
    bboxes.append((
        min(b[0] for b in box_list),
        min(b[1] for b in box_list),
        max(b[2] for b in box_list),
        max(b[3] for b in box_list),
    ))
  return bboxes


def _fetch_unique_scenes(
    stac_url: str,
    collection: str,
    bboxes: list[tuple[float, float, float, float]],
    datetime_range: str,
    *,
    max_workers: int = 6,
) -> list[StacSceneRecord]:
  """Fetches and deduplicates STAC scene metadata across all cluster bboxes."""
  by_id: dict[str, StacSceneRecord] = {}
  with ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(bboxes)))) as pool:
    future_to_bbox = {
        pool.submit(
            _search_stac_bbox, stac_url, collection, bbox, datetime_range
        ): bbox
        for bbox in bboxes
    }
    for future in as_completed(future_to_bbox):
      for record in future.result():
        if record.item_id not in by_id:
          by_id[record.item_id] = record

  scenes = sorted(
      by_id.values(),
      key=lambda r: (_cloud_sort_key(r.cloud_cover), r.acquisition_datetime, r.item_id),
  )
  logger.info(
      "Fetched %d unique STAC items from %s (%s) across %d spatial clusters.",
      len(scenes),
      collection,
      stac_url,
      len(bboxes),
  )
  return scenes


_REQUIRED_CBERS_BAND_FILES = (
    "BAND0.tif",
    "BAND1.tif",
    "BAND2.tif",
    "BAND3.tif",
    "BAND4.tif",
)


def _list_s3_complete_cbers_items(
    bucket_endpoint: str,
    prefix_root: str,
    path: str,
    row: str,
    *,
    timeout_s: float = 20.0,
    max_retries: int = 3,
) -> set[str]:
  """Lists all CBERS item IDs under `{prefix_root}/{path}/{row}/` with all 5 band COGs."""
  prefix = f"{prefix_root.strip('/')}/{path}/{row}/"
  ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
  bands_by_item: dict[str, set[str]] = {}
  token: str | None = None

  while True:
    url = (
        f"{bucket_endpoint.rstrip('/')}/?list-type=2"
        f"&prefix={quote(prefix, safe='/')}&max-keys=1000"
    )
    if token:
      url += f"&continuation-token={quote(token, safe='')}"
    root = None
    last_err: Exception | None = None
    for attempt in range(max_retries):
      try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
          root = ET.fromstring(resp.read())
        break
      except Exception as exc:  # pylint: disable=broad-except
        last_err = exc
        if attempt + 1 < max_retries:
          time.sleep(1.5 * (attempt + 1))
    if root is None:
      raise RuntimeError(f"S3 list failed for {prefix}: {last_err}")
    for elem in root.findall(".//s3:Contents/s3:Key", ns):
      key = elem.text or ""
      parts = key.split("/")
      if len(parts) < 2:
        continue
      item_id = parts[-2]
      fname = parts[-1]
      for suffix in _REQUIRED_CBERS_BAND_FILES:
        if fname.endswith(f"_{suffix}"):
          bands_by_item.setdefault(item_id, set()).add(suffix)
          break
    is_trunc = root.findtext("s3:IsTruncated", default="false", namespaces=ns)
    if is_trunc.lower() == "true":
      token = root.findtext("s3:NextContinuationToken", default=None, namespaces=ns)
      if not token:
        break
    else:
      break

  return {
      item_id
      for item_id, found in bands_by_item.items()
      if len(found) == len(_REQUIRED_CBERS_BAND_FILES)
  }


def filter_cbers_scenes_by_cog_mirror(
    scenes: list[StacSceneRecord],
    cog_mirror_base_url: str,
    *,
    max_workers: int = 8,
) -> list[StacSceneRecord]:
  """Keeps only CBERS STAC scenes verified to have all 5 band COGs on the AWS mirror."""
  if not scenes:
    return []
  parsed = urlsplit(cog_mirror_base_url.strip())
  bucket_endpoint = f"{parsed.scheme}://{parsed.netloc}"
  prefix_root = parsed.path.strip("/")

  prs: set[tuple[str, str]] = set()
  for sc in scenes:
    parts = sc.item_id.split("_")
    if len(parts) >= 6:
      prs.add((parts[4], parts[5]))

  available_items: set[str] = set()
  with ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(prs)))) as pool:
    futs = {
        pool.submit(
            _list_s3_complete_cbers_items, bucket_endpoint, prefix_root, p, r
        ): (p, r)
        for p, r in sorted(prs)
    }
    for fut in as_completed(futs):
      pr = futs[fut]
      try:
        available_items.update(fut.result())
      except Exception as exc:  # pylint: disable=broad-except
        logger.warning("AWS COG mirror listing failed for path/row %s: %s", pr, exc)

  kept = [sc for sc in scenes if sc.item_id in available_items]
  logger.info(
      "Filtered CBERS STAC scenes against AWS COG mirror (%s): kept %d/%d items across %d path/rows.",
      cog_mirror_base_url,
      len(kept),
      len(scenes),
      len(prs),
  )
  return kept


def _match_covering_scenes(
    aois_4326: gpd.GeoDataFrame,
    scenes: list[StacSceneRecord],
) -> dict[str, list[StacSceneRecord]]:
  """Matches each AOI to all STAC scenes providing complete spatial coverage."""
  matches: dict[str, list[StacSceneRecord]] = {
      str(aid): [] for aid in aois_4326["aoi_id"]
  }
  if not scenes:
    return matches

  footprints = [s.footprint for s in scenes]
  tree = STRtree(footprints)

  for aoi_id, aoi_geom in zip(aois_4326["aoi_id"], aois_4326.geometry):
    aoi_area = aoi_geom.area
    if aoi_area <= 0.0:
      continue
    candidate_idxs = tree.query(aoi_geom, predicate="intersects")
    covered: list[StacSceneRecord] = []
    for idx in candidate_idxs:
      fp = footprints[int(idx)]
      if fp.covers(aoi_geom):
        covered.append(scenes[int(idx)])
      else:
        ratio = fp.intersection(aoi_geom).area / aoi_area
        if ratio >= FULL_COVERAGE_RATIO_THRESHOLD:
          covered.append(scenes[int(idx)])
    covered.sort(
        key=lambda r: (_cloud_sort_key(r.cloud_cover), r.acquisition_datetime, r.item_id)
    )
    matches[str(aoi_id)] = covered

  return matches


def _find_best_temporal_pair(
    cbers_scenes: list[StacSceneRecord],
    sentinel_scenes: list[StacSceneRecord],
    max_delta_days: int,
) -> tuple[StacSceneRecord | None, StacSceneRecord | None, float | None, int]:
  """Finds the best CBERS/Sentinel pair within `max_delta_days`.

  Orders candidate pairs by `(max_cloud_cover, mean_cloud_cover, delta_days)`
  so cloud-free, temporally close combinations are selected deterministically.

  Returns:
    Tuple `(best_cbers, best_sentinel, best_delta_days, total_valid_pairs)`.
  """
  if not cbers_scenes or not sentinel_scenes:
    return None, None, None, 0

  max_delta_seconds = max_delta_days * 86400.0
  best_key: tuple[int, float, float, float, str, str] | None = None
  best_pair: tuple[StacSceneRecord, StacSceneRecord, float] | None = None
  valid_count = 0

  for c_item in cbers_scenes:
    for s_item in sentinel_scenes:
      delta_s = abs(
          (c_item.acquisition_datetime - s_item.acquisition_datetime).total_seconds()
      )
      if delta_s <= max_delta_seconds:
        valid_count += 1
        delta_days = delta_s / 86400.0
        known_clouds = [
            v for v in (c_item.cloud_cover, s_item.cloud_cover) if v is not None
        ]
        if known_clouds:
          missing_rank = 0 if len(known_clouds) == 2 else 1
          max_cloud = max(known_clouds)
          mean_cloud = sum(known_clouds) / len(known_clouds)
        else:
          missing_rank = 2
          max_cloud = 100.0
          mean_cloud = 100.0
        key = (
            missing_rank,
            max_cloud,
            mean_cloud,
            delta_days,
            c_item.item_id,
            s_item.item_id,
        )
        if best_key is None or key < best_key:
          best_key = key
          best_pair = (c_item, s_item, delta_days)

  if best_pair is None:
    return None, None, None, 0
  return best_pair[0], best_pair[1], best_pair[2], valid_count


def query_stac_availability(
    target_aois_gdf: gpd.GeoDataFrame,
    config: SamplingConfig,
    *,
    max_workers: int = 6,
) -> AvailabilityResult:
  """Queries CBERS-4A and Sentinel-2 STAC catalogs for `target_aois_gdf` (M06).

  Transforms AOIs to EPSG:4326, queries STAC catalogs without downloading any
  raster assets, enforces complete spatial coverage per AOI, and evaluates
  temporal pairability within `config.pairing.max_delta_days`.

  Args:
    target_aois_gdf: GeoDataFrame containing `aoi_id` and `geometry` in
      `EPSG:10857` (typically the 1,561 priority + negative AOIs).
    config: Loaded SamplingConfig.
    max_workers: Maximum concurrent HTTP worker threads per STAC catalog.

  Returns:
    AvailabilityResult with per-AOI flags and best candidate scene metadata.
  """
  if target_aois_gdf.empty:
    empty_df = pd.DataFrame(
        columns=[
            "aoi_id",
            "eligible_cbers",
            "eligible_sentinel",
            "eligible_pair",
            "cbers_scene_count",
            "sentinel_scene_count",
            "pair_count",
            "best_cbers_item_id",
            "best_cbers_datetime",
            "best_cbers_cloud_cover",
            "best_sentinel_item_id",
            "best_sentinel_datetime",
            "best_sentinel_cloud_cover",
            "best_pair_cbers_item_id",
            "best_pair_cbers_datetime",
            "best_pair_sentinel_item_id",
            "best_pair_sentinel_datetime",
            "best_pair_delta_days",
        ]
    )
    return AvailabilityResult(empty_df, 0, 0, 0, 0, 0)

  aois_4326 = target_aois_gdf[["aoi_id", "geometry"]].to_crs("EPSG:4326")
  bboxes = _build_query_bboxes(aois_4326, cluster_deg=1.0)
  dt_range = (
      f"{config.acquisition.start_date}T00:00:00Z/"
      f"{config.acquisition.end_date}T23:59:59Z"
  )

  logger.info(
      "M06 querying STAC for %d AOIs across %d spatial clusters (%s)...",
      len(aois_4326),
      len(bboxes),
      dt_range,
  )

  cbers_scenes = _fetch_unique_scenes(
      config.acquisition.cbers.stac_url,
      config.acquisition.cbers.collection,
      bboxes,
      dt_range,
      max_workers=max_workers,
  )
  if (
      config.acquisition.cbers.cog_mirror_base_url
      and config.acquisition.cbers.require_cog_mirror
  ):
    cbers_scenes = filter_cbers_scenes_by_cog_mirror(
        cbers_scenes,
        config.acquisition.cbers.cog_mirror_base_url,
        max_workers=max(max_workers, 8),
    )
  sentinel_scenes = _fetch_unique_scenes(
      config.acquisition.sentinel.stac_url,
      config.acquisition.sentinel.collection,
      bboxes,
      dt_range,
      max_workers=max_workers,
  )

  cbers_matches = _match_covering_scenes(aois_4326, cbers_scenes)
  sentinel_matches = _match_covering_scenes(aois_4326, sentinel_scenes)

  rows: list[dict[str, object]] = []
  max_delta = config.pairing.max_delta_days

  for aoi_id in sorted(aois_4326["aoi_id"].astype(str).tolist()):
    c_list = cbers_matches.get(aoi_id, [])
    s_list = sentinel_matches.get(aoi_id, [])
    best_c = c_list[0] if c_list else None
    best_s = s_list[0] if s_list else None
    pair_c, pair_s, pair_delta, pair_cnt = _find_best_temporal_pair(
        c_list, s_list, max_delta
    )

    rows.append({
        "aoi_id": aoi_id,
        "eligible_cbers": bool(c_list),
        "eligible_sentinel": bool(s_list),
        "eligible_pair": bool(pair_cnt > 0),
        "cbers_scene_count": int(len(c_list)),
        "sentinel_scene_count": int(len(s_list)),
        "pair_count": int(pair_cnt),
        "best_cbers_item_id": best_c.item_id if best_c else None,
        "best_cbers_datetime": (
            best_c.acquisition_datetime.isoformat() if best_c else None
        ),
        "best_cbers_cloud_cover": best_c.cloud_cover if best_c else None,
        "best_sentinel_item_id": best_s.item_id if best_s else None,
        "best_sentinel_datetime": (
            best_s.acquisition_datetime.isoformat() if best_s else None
        ),
        "best_sentinel_cloud_cover": best_s.cloud_cover if best_s else None,
        "best_pair_cbers_item_id": pair_c.item_id if pair_c else None,
        "best_pair_cbers_datetime": (
            pair_c.acquisition_datetime.isoformat() if pair_c else None
        ),
        "best_pair_sentinel_item_id": pair_s.item_id if pair_s else None,
        "best_pair_sentinel_datetime": (
            pair_s.acquisition_datetime.isoformat() if pair_s else None
        ),
        "best_pair_delta_days": pair_delta,
    })

  avail_df = pd.DataFrame(rows).sort_values("aoi_id").reset_index(drop=True)
  elig_c = int(avail_df["eligible_cbers"].sum())
  elig_s = int(avail_df["eligible_sentinel"].sum())
  elig_p = int(avail_df["eligible_pair"].sum())
  unavail = int((~avail_df["eligible_cbers"] & ~avail_df["eligible_sentinel"]).sum())

  logger.info(
      "M06 complete: queried=%d, eligible_cbers=%d, eligible_sentinel=%d, "
      "eligible_pair=%d, unavailable=%d.",
      len(avail_df),
      elig_c,
      elig_s,
      elig_p,
      unavail,
  )
  return AvailabilityResult(
      availability_df=avail_df,
      queried_aois=int(len(avail_df)),
      eligible_cbers_count=elig_c,
      eligible_sentinel_count=elig_s,
      eligible_pair_count=elig_p,
      unavailable_count=unavail,
  )


def apply_availability_to_plan(
    sampling_plan_gdf: gpd.GeoDataFrame,
    availability_df: pd.DataFrame,
) -> gpd.GeoDataFrame:
  """Merges preliminary STAC eligibility booleans onto `sampling_plan_gdf`."""
  plan = sampling_plan_gdf.copy()
  avail_lookup = availability_df.set_index("aoi_id")
  for col in ("eligible_cbers", "eligible_sentinel", "eligible_pair"):
    mapped = plan["aoi_id"].map(avail_lookup[col])
    mask = mapped.notna()
    plan.loc[mask, col] = mapped[mask].astype("boolean")
  return plan


def check_partition_orbital_feasibility(
    sampling_plan_gdf: gpd.GeoDataFrame,
    config: SamplingConfig,
) -> tuple[bool, list[str]]:
  """Checks whether the current split assignment meets orbital & pairing quotas.

  Specifically verifies Section 10.3 requirements (at least 80 pairable
  positives and 20 pairable negatives in `test`, plus sufficient CBERS and
  Sentinel availability in every split).

  Returns:
    Tuple `(is_feasible, list_of_deficit_messages)`.
  """
  issues: list[str] = []
  assigned = sampling_plan_gdf[
      sampling_plan_gdf["split"].isin(["train", "val", "test"])
  ]

  def _bool_col(df: pd.DataFrame, col: str) -> pd.Series:
    return df[col].fillna(False).astype(bool)

  # Test pairing feasibility
  test_df = assigned[assigned["split"] == "test"]
  test_pos = test_df[test_df["class_candidate"] == "positive"]
  test_neg = test_df[test_df["class_candidate"] == "negative"]

  test_pos_pairs = int(_bool_col(test_pos, "eligible_pair").sum())
  test_neg_pairs = int(_bool_col(test_neg, "eligible_pair").sum())
  if config.pairing.enabled:
    if test_pos_pairs < config.pairing.positive_pairs:
      issues.append(
          f"test pairable positives={test_pos_pairs} < {config.pairing.positive_pairs}"
      )
    if test_neg_pairs < config.pairing.negative_pairs:
      issues.append(
          f"test pairable negatives={test_neg_pairs} < {config.pairing.negative_pairs}"
      )

  # Per-split sensor feasibility
  quotas = {
      ("train", "positive"): (
          config.sensor_targets.cbers.train_positive,
          config.sensor_targets.sentinel.train_positive,
          config.partitions.train.positive_locations,
      ),
      ("train", "negative"): (
          config.sensor_targets.cbers.train_negative,
          config.sensor_targets.sentinel.train_negative,
          config.partitions.train.negative_locations,
      ),
      ("val", "positive"): (
          config.sensor_targets.cbers.val_positive,
          config.sensor_targets.sentinel.val_positive,
          config.partitions.val.positive_locations,
      ),
      ("val", "negative"): (
          config.sensor_targets.cbers.val_negative,
          config.sensor_targets.sentinel.val_negative,
          config.partitions.val.negative_locations,
      ),
      ("test", "positive"): (
          config.sensor_targets.cbers.test_exclusive_positive
          + config.pairing.positive_pairs,
          config.sensor_targets.sentinel.test_exclusive_positive
          + config.pairing.positive_pairs,
          config.partitions.test.positive_locations,
      ),
      ("test", "negative"): (
          config.sensor_targets.cbers.test_exclusive_negative
          + config.pairing.negative_pairs,
          config.sensor_targets.sentinel.test_exclusive_negative
          + config.pairing.negative_pairs,
          config.partitions.test.negative_locations,
      ),
  }

  for (split_name, cls_name), (min_c, min_s, min_any) in quotas.items():
    sub = assigned[
        (assigned["split"] == split_name)
        & (assigned["class_candidate"] == cls_name)
    ]
    c_ok = _bool_col(sub, "eligible_cbers")
    s_ok = _bool_col(sub, "eligible_sentinel")
    if int(c_ok.sum()) < min_c:
      issues.append(f"{split_name}/{cls_name} eligible_cbers={int(c_ok.sum())} < {min_c}")
    if int(s_ok.sum()) < min_s:
      issues.append(f"{split_name}/{cls_name} eligible_sentinel={int(s_ok.sum())} < {min_s}")
    if int((c_ok | s_ok).sum()) < min_any:
      issues.append(
          f"{split_name}/{cls_name} eligible_any={int((c_ok | s_ok).sum())} < {min_any}"
      )

  return len(issues) == 0, issues
