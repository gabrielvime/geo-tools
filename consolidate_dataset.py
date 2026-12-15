#!/usr/bin/env python3
"""Standalone CLI entry point for post-review dataset consolidation.

Subcommands:
  inspect       Non-destructive readiness check (decisions, goals, runs)
  audit         Dry-run mask verification + split/leakage audit (writes nothing)
  run           Full dataset consolidation, packaging, checksums & ML export
  init-config   Generate a portable consolidation_config.yaml
  hub           Launch the standalone Consolidation Hub UI on localhost
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Sequence

GEO_TOOLS_DIR = Path(__file__).resolve().parent


def _maybe_reexec_local_venv() -> None:
  if os.environ.get("GEOTOOLS_NO_VENV_REEXEC") == "1":
    return
  venv_py = GEO_TOOLS_DIR / ".venv" / "bin" / "python"
  if not venv_py.is_file():
    return
  try:
    if Path(sys.executable).resolve() != venv_py.resolve():
      os.execv(str(venv_py), [str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]])
  except OSError:
    return


if __name__ == "__main__":
  _maybe_reexec_local_venv()

if str(GEO_TOOLS_DIR) not in sys.path:
  sys.path.insert(0, str(GEO_TOOLS_DIR))

from consolidation.config import (  # noqa: E402
    ConsolidationConfig,
    create_default_consolidation_config,
    load_consolidation_config,
    save_consolidation_config,
)
from consolidation.engine import (  # noqa: E402
    inspect_consolidation_readiness,
    run_consolidation,
)
from consolidation.hub_server import serve_consolidation_hub  # noqa: E402


def _add_common_args(parser: argparse.ArgumentParser) -> None:
  parser.add_argument("--config", type=Path, default=None, help="Path to consolidation_config.yaml.")
  parser.add_argument("--workspace", type=Path, default=Path("../dataset"), help="Workspace root.")
  parser.add_argument("--review-workspace", type=Path, default=None, help="Review Hub directory.")
  parser.add_argument("--review-config", type=Path, default=None, help="review_config.yaml path.")
  parser.add_argument("--runs", type=Path, nargs="*", default=None, help="Acquisition run directories.")
  parser.add_argument("--output-dir", type=Path, default=None, help="Final consolidated dataset dir.")
  parser.add_argument("--layout", type=str, default=None, help="Layout preset (dualstem|by_split|flat|custom).")
  parser.add_argument("--link-mode", type=str, default=None, help="hardlink|symlink|copy.")
  parser.add_argument("--overwrite", action="store_true", help="Overwrite non-empty output directory.")
  parser.add_argument("--workers", type=int, default=None, help="Parallel mask verification workers.")


def _build_config(args: argparse.Namespace) -> ConsolidationConfig:
  if args.config is not None:
    cfg = load_consolidation_config(args.config)
  else:
    cfg = create_default_consolidation_config(
        workspace_dir=args.workspace,
        review_workspace=args.review_workspace,
        review_config=args.review_config,
    )
  if args.runs:
    cfg.runs = [p.expanduser().resolve() for p in args.runs]
  if args.review_workspace is not None:
    cfg.review_workspace = args.review_workspace.expanduser().resolve()
  if args.output_dir is not None:
    cfg.output_dir = args.output_dir.expanduser().resolve()
  if args.layout:
    cfg.packaging.layout = args.layout
  if args.link_mode:
    cfg.packaging.link_mode = args.link_mode
  if args.overwrite:
    cfg.packaging.overwrite = True
  if args.workers:
    cfg.workers = max(1, int(args.workers))
  return cfg


def main(argv: Sequence[str] | None = None) -> int:
  parser = argparse.ArgumentParser(
      prog="consolidate_dataset.py",
      description="Post-review dataset consolidation, mask audit, split audit, and ML export.",
  )
  sub = parser.add_subparsers(dest="command", required=True)

  p_ins = sub.add_parser("inspect", help="Check review readiness without modifying files.")
  _add_common_args(p_ins)

  p_aud = sub.add_parser("audit", help="Dry-run mask verification and split/leakage audit.")
  _add_common_args(p_aud)

  p_run = sub.add_parser("run", help="Run full dataset consolidation, packaging, and ML export.")
  _add_common_args(p_run)

  p_init = sub.add_parser("init-config", help="Write a default consolidation_config.yaml.")
  _add_common_args(p_init)
  p_init.add_argument("--out", type=Path, default=Path("../dataset/consolidation_config.yaml"))

  p_hub = sub.add_parser("hub", help="Serve the standalone Consolidation Hub UI.")
  p_hub.add_argument("--workspace", type=Path, default=Path("../dataset"))
  p_hub.add_argument("--review-workspace", type=Path, default=None)
  p_hub.add_argument("--review-config", type=Path, default=None)
  p_hub.add_argument("--host", type=str, default="127.0.0.1")
  p_hub.add_argument("--port", type=int, default=8764)

  args = parser.parse_args(argv)

  if args.command == "hub":
    serve_consolidation_hub(
        workspace_dir=args.workspace,
        review_workspace_dir=args.review_workspace,
        review_config_path=args.review_config,
        host=args.host,
        port=args.port,
    )
    return 0

  cfg = _build_config(args)
  if args.command == "init-config":
    saved = save_consolidation_config(cfg, args.out)
    print(f"Wrote consolidation config: {saved}")
    return 0

  if args.command == "inspect":
    res = inspect_consolidation_readiness(cfg)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1

  dry_run = args.command == "audit"
  audit = run_consolidation(cfg, dry_run=dry_run)
  print(json.dumps({
      "status": audit["status"],
      "dry_run": audit["dry_run"],
      "output_dir": audit["output_dir"],
      "counts": audit["counts"],
      "errors_count": len(audit["errors"]),
      "warnings_count": len(audit["warnings"]),
  }, indent=2, ensure_ascii=False))
  return 0 if audit["status"] == "PASS" else 1


if __name__ == "__main__":
  raise SystemExit(main())
