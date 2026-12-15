"""Configuration and persisted project state for the unified geo-tools Hub."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_STATE_FILENAME = "geotools_project.json"


@dataclass
class StudioConfig:
  """Runtime configuration for the unified geo-tools Studio Hub."""

  workspace_dir: Path
  project_name: str = "Untitled Project"
  inventory_config_path: Path | None = None
  inventory_main_path: Path | None = None
  acquisition_config_path: Path | None = None
  review_config_path: Path | None = None
  review_workspace_dir: Path | None = None
  consolidation_config_path: Path | None = None
  aux_dir: Path | None = None
  qgis_bin: str | None = None
  assistant_endpoint: str = "http://127.0.0.1:8769"
  host: str = "127.0.0.1"
  port: int = 8760

  def to_state_dict(self) -> dict[str, Any]:
    return {
        "project_name": self.project_name,
        "workspace_dir": str(self.workspace_dir),
        "review_workspace_dir": (
            str(self.review_workspace_dir) if self.review_workspace_dir else ""
        ),
        "aux_dir": str(self.aux_dir) if self.aux_dir else "",
    }


def discover_review_workspaces(root_dir: Path, *, max_depth: int = 4) -> list[str]:
  """Finds directories containing `review_app.html` under `root_dir`."""
  root = root_dir.expanduser().resolve()
  if not root.is_dir():
    return []

  found: list[Path] = []
  if (root / "review_app.html").is_file():
    found.append(root)

  # Bounded breadth-first scan so large datasets stay fast.
  queue: list[tuple[Path, int]] = [(root, 0)]
  visited: set[Path] = {root}
  while queue:
    curr, depth = queue.pop(0)
    if depth >= max_depth:
      continue
    try:
      entries = sorted(curr.iterdir(), key=lambda p: p.name.lower())
    except OSError:
      continue
    for entry in entries:
      if not entry.is_dir() or entry.name.startswith(".") or entry.name in ("raw", "tile_cache", "qgis_aois"):
        continue
      resolved = entry.resolve()
      if resolved in visited:
        continue
      visited.add(resolved)
      if (resolved / "review_app.html").is_file():
        found.append(resolved)
      else:
        queue.append((resolved, depth + 1))

  return [str(p) for p in found]


def load_studio_state(workspace_dir: Path) -> dict[str, Any]:
  """Loads saved `geotools_project.json` if present."""
  state_path = workspace_dir.expanduser().resolve() / PROJECT_STATE_FILENAME
  if not state_path.is_file():
    return {}
  try:
    parsed = json.loads(state_path.read_text(encoding="utf-8"))
    return parsed if isinstance(parsed, dict) else {}
  except Exception:  # pylint: disable=broad-except
    return {}


def save_studio_state(workspace_dir: Path, state: dict[str, Any]) -> Path:
  """Persists project state atomically under `workspace_dir`."""
  ws = workspace_dir.expanduser().resolve()
  ws.mkdir(parents=True, exist_ok=True)
  state_path = ws / PROJECT_STATE_FILENAME
  state_path.write_text(
      json.dumps(state, indent=2, ensure_ascii=False) + "\n",
      encoding="utf-8",
  )
  return state_path
