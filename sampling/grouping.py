"""M03: Geographic dependency graph and indivisible group construction.

Constructs connected components of L3 spatial blocks over the priority +
negative universe U = AOI_both U AOI_process U AOI_negative using:
  1. Implicit L3 block membership.
  2. Proximity dependency (< 2,000 m between square cell boundaries in EPSG:10857).
  3. Candidate mining process spatial dependency (positive-area intersection).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import geopandas as gpd
import pandas as pd
from shapely import STRtree

from sampling.config import SamplingConfig
from sampling.inventory_loader import (
    CLASS_NEGATIVE,
    SPLIT_UNASSIGNED,
    format_block_id,
    parse_block_id,
)

logger = logging.getLogger(__name__)


class UnionFind:
  """Deterministic Disjoint Set Union keyed by `(block_row, block_col)`."""

  def __init__(self, nodes: list[tuple[int, int]]) -> None:
    self._parent: dict[tuple[int, int], tuple[int, int]] = {
        node: node for node in nodes
    }

  def find(self, node: tuple[int, int]) -> tuple[int, int]:
    """Finds the canonical minimum-index representative of `node`."""
    root = node
    while self._parent[root] != root:
      root = self._parent[root]
    curr = node
    while self._parent[curr] != root:
      nxt = self._parent[curr]
      self._parent[curr] = root
      curr = nxt
    return root

  def union(self, a: tuple[int, int], b: tuple[int, int]) -> bool:
    """Unions sets containing `a` and `b`, keeping the lexicographically smaller root.

    Returns:
      True if two previously distinct components were merged, False otherwise.
    """
    root_a = self.find(a)
    root_b = self.find(b)
    if root_a == root_b:
      return False
    if root_a < root_b:
      self._parent[root_b] = root_a
    else:
      self._parent[root_a] = root_b
    return True

  def components(self) -> dict[tuple[int, int], list[tuple[int, int]]]:
    """Returns mapping from canonical root to sorted list of member nodes."""
    groups: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for node in sorted(self._parent.keys()):
      root = self.find(node)
      groups.setdefault(root, []).append(node)
    return groups


@dataclass(frozen=True)
class GeographicGroupingResult:
  """Outputs and verifiable metrics from M03 geographic grouping."""

  sampling_plan_gdf: gpd.GeoDataFrame
  groups_df: pd.DataFrame
  initial_universe_aois: int
  initial_block_nodes: int
  connected_components: int
  proximity_merges: int
  process_merges: int


def format_group_id(
    min_block_row: int,
    min_block_col: int,
    level: int = 3,
) -> str:
  """Formats a deterministic geographic group identifier.

  Example: `"GRP_L3_R000329_C000156"`.
  """
  return f"GRP_{format_block_id(min_block_row, min_block_col, level=level)}"


def cell_boundary_distance_m(
    row_i: int,
    col_i: int,
    row_j: int,
    col_j: int,
    aoi_size_m: float = 3840.0,
) -> float:
  """Computes Euclidean distance between boundaries of two aligned grid cells.

  Formula:
      dx = L * max(0, |col_i - col_j| - 1)
      dy = L * max(0, |row_i - row_j| - 1)
      d  = sqrt(dx^2 + dy^2)
  """
  dx = aoi_size_m * max(0, abs(col_i - col_j) - 1)
  dy = aoi_size_m * max(0, abs(row_i - row_j) - 1)
  return math.hypot(dx, dy)


def build_geographic_groups(
    sampling_plan_gdf: gpd.GeoDataFrame,
    processes_gdf: gpd.GeoDataFrame,
    config: SamplingConfig,
) -> GeographicGroupingResult:
  """Builds indivisible geographic groups over U = both U process U negative (M03).

  `mapped_surface` AOIs are intentionally excluded from initial connected
  component construction and retain `group_id = None`.

  Args:
    sampling_plan_gdf: Consolidated AOI GeoDataFrame produced by M01/M02.
    processes_gdf: Candidate mining processes GeoDataFrame in EPSG:10857.
    config: Loaded SamplingConfig.

  Returns:
    GeographicGroupingResult containing updated `sampling_plan_gdf` and the
    summary `groups_df` table.
  """
  grp_cfg = config.geographic_grouping
  aoi_size = config.grid.aoi_size_m
  min_dist = grp_cfg.minimum_distance_m
  block_level = grp_cfg.block_level
  initial_sources = set(grp_cfg.initial_sources)

  plan = sampling_plan_gdf.copy()
  universe_mask = plan["source_type"].isin(initial_sources)
  universe = plan[universe_mask].copy()

  if universe.empty:
    raise ValueError("Initial priority + negative universe U is empty.")

  # Map each AOI cell `(row, col)` to its `(block_row, block_col)` tuple.
  block_tuples: list[tuple[int, int]] = [
      parse_block_id(bid) for bid in universe["block_id"]
  ]
  unique_blocks = sorted(set(block_tuples))
  uf = UnionFind(unique_blocks)

  # 1. Proximity dependency: link blocks of any two AOIs in U with d_ij < min_dist.
  # For min_dist = 2000 m and L = 3840 m, step_radius = 1 (8-neighborhood).
  step_radius = max(1, math.ceil(min_dist / aoi_size))
  cell_to_block: dict[tuple[int, int], tuple[int, int]] = {}
  for (r, c), blk in zip(
      zip(universe["row"].astype(int), universe["col"].astype(int)),
      block_tuples,
  ):
    cell_to_block[(r, c)] = blk

  proximity_merges = 0
  for (r, c), blk_a in cell_to_block.items():
    for dr in range(-step_radius, step_radius + 1):
      for dc in range(-step_radius, step_radius + 1):
        if dr == 0 and dc == 0:
          continue
        nbr = (r + dr, c + dc)
        blk_b = cell_to_block.get(nbr)
        if blk_b is None or blk_b == blk_a:
          continue
        if cell_boundary_distance_m(r, c, nbr[0], nbr[1], aoi_size) < min_dist:
          if uf.union(blk_a, blk_b):
            proximity_merges += 1

  # 2. Process spatial dependency: link blocks sharing any candidate process
  # with strictly positive intersection area.
  process_merges = 0
  if grp_cfg.enforce_process_dependency and not processes_gdf.empty:
    u_geoms = universe.geometry.tolist()
    u_tree = STRtree(u_geoms)

    for proc_geom in processes_gdf.geometry:
      if proc_geom is None or proc_geom.is_empty:
        continue
      candidate_idxs = u_tree.query(proc_geom, predicate="intersects")
      if len(candidate_idxs) <= 1:
        continue
      touched_blocks: set[tuple[int, int]] = set()
      for idx in candidate_idxs:
        if u_geoms[idx].intersection(proc_geom).area > 0.0:
          touched_blocks.add(block_tuples[idx])
      if len(touched_blocks) > 1:
        ordered = sorted(touched_blocks)
        anchor = ordered[0]
        for other in ordered[1:]:
          if uf.union(anchor, other):
            process_merges += 1

  # 3. Assign deterministic group_id from the minimum `(block_row, block_col)`
  # in each connected component.
  components = uf.components()
  block_id_to_group: dict[str, str] = {}
  group_block_counts: dict[str, int] = {}

  for root_tuple, members in components.items():
    group_id = format_group_id(root_tuple[0], root_tuple[1], level=block_level)
    group_block_counts[group_id] = len(members)
    for member in members:
      block_id = format_block_id(member[0], member[1], level=block_level)
      block_id_to_group[block_id] = group_id

  plan["group_id"] = None
  plan.loc[universe_mask, "group_id"] = (
      plan.loc[universe_mask, "block_id"].map(block_id_to_group)
  )

  # 4. Build Section 7.1 / 13.4 groups summary table.
  u_with_groups = plan[universe_mask]
  rows: list[dict[str, object]] = []
  for group_id, grp_df in u_with_groups.groupby("group_id", sort=True):
    both_count = int((grp_df["source_type"] == "both").sum())
    process_count = int((grp_df["source_type"] == "process").sum())
    negative_count = int((grp_df["class_candidate"] == CLASS_NEGATIVE).sum())
    rows.append({
        "group_id": str(group_id),
        "block_count": int(group_block_counts[str(group_id)]),
        "both_count": both_count,
        "process_count": process_count,
        "negative_count": negative_count,
        "total_count": int(len(grp_df)),
        "selected_count": 0,
        "split": SPLIT_UNASSIGNED,
    })

  groups_df = pd.DataFrame(rows).sort_values("group_id").reset_index(drop=True)

  logger.info(
      "M03 complete: universe=%d AOIs, nodes=%d L3 blocks, components=%d groups "
      "(proximity_merges=%d, process_merges=%d).",
      len(universe),
      len(unique_blocks),
      len(groups_df),
      proximity_merges,
      process_merges,
  )

  return GeographicGroupingResult(
      sampling_plan_gdf=plan,
      groups_df=groups_df,
      initial_universe_aois=int(len(universe)),
      initial_block_nodes=int(len(unique_blocks)),
      connected_components=int(len(groups_df)),
      proximity_merges=proximity_merges,
      process_merges=process_merges,
  )
