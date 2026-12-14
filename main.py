"""Main CLI dispatcher for geo-tools (inventory and pilot acquisition)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence


def main(argv: Sequence[str] | None = None) -> int:
  """Dispatches to inventory build or pilot acquisition pipelines."""
  parser = argparse.ArgumentParser(
      description="geo-tools: geographic inventory and pilot satellite acquisition CLI."
  )
  parser.add_argument(
      "--source",
      type=str,
      required=True,
      choices=[
          "inventory",
          "inventory-hub",
          "pilot",
          "pilot-plan",
          "webtiles",
          "webtiles-plan",
      ],
      help=(
          "Execution target: inventory, inventory-hub, pilot, pilot-plan, "
          "webtiles, or webtiles-plan."
      ),
  )
  parser.add_argument(
      "--config",
      type=Path,
      default=None,
      help="Path to YAML configuration (required for all targets except inventory-hub).",
  )
  parser.add_argument(
      "--host",
      type=str,
      default="127.0.0.1",
      help="Bind host for inventory-hub (default: 127.0.0.1).",
  )
  parser.add_argument(
      "--port",
      type=int,
      default=8766,
      help="HTTP port for inventory-hub (default: 8766).",
  )
  parser.add_argument(
      "--output-dir",
      type=Path,
      default=None,
      help="Optional output base directory for pilot runs.",
  )
  parser.add_argument(
      "--run-id",
      type=str,
      default=None,
      help="Optional explicit run ID (or target run ID when using --resume).",
  )
  parser.add_argument(
      "--order",
      type=str,
      default=None,
      help="Download/processing order preset or 'sensor:split' rules.",
  )
  parser.add_argument(
      "--workers",
      type=int,
      default=None,
      help="Number of simultaneous image acquisitions (default: 1).",
  )
  parser.add_argument(
      "--resume",
      action="store_true",
      help="Resume an interrupted pilot run without re-downloading completed images.",
  )
  parser.add_argument(
      "--limit",
      type=int,
      default=None,
      help="Optional image cap when running pilot smoke tests.",
  )
  args = parser.parse_args(argv)

  if args.source == "inventory-hub":
    from build_inventory import main as build_inventory_main  # pylint: disable=import-outside-toplevel

    hub_args = ["serve", "--host", str(args.host), "--port", str(args.port)]
    if args.config is not None:
      hub_args += ["--config", str(args.config)]
    return build_inventory_main(hub_args)

  if args.config is None:
    parser.error("--config is required for this --source target.")

  if args.source == "inventory":
    from build_inventory import main as build_inventory_main  # pylint: disable=import-outside-toplevel

    return build_inventory_main(["build", "--config", str(args.config)])

  if args.source in ("webtiles", "webtiles-plan"):
    from acquire_webtiles import main as webtiles_main  # pylint: disable=import-outside-toplevel

    wt_cmd = "plan" if args.source == "webtiles-plan" else "run"
    wt_args = [wt_cmd, "--config", str(args.config)]
    if args.output_dir is not None:
      wt_args += ["--output-dir", str(args.output_dir)]
    if args.run_id is not None:
      wt_args += ["--run-id", str(args.run_id)]
    if args.workers is not None:
      wt_args += ["--workers", str(args.workers)]
    if args.resume:
      wt_args.append("--resume")
    if args.limit is not None:
      wt_args += ["--limit", str(args.limit)]
    return webtiles_main(wt_args)

  from acquire_dataset import main as acquire_main  # pylint: disable=import-outside-toplevel

  cli_args = ["--config", str(args.config)]
  if args.output_dir is not None:
    cli_args += ["--output-dir", str(args.output_dir)]
  if args.source == "pilot-plan":
    cli_args.append("plan-pilot")
    if args.run_id is not None:
      cli_args += ["--run-id", str(args.run_id)]
  else:
    cli_args.append("run-pilot")
    if args.run_id is not None:
      cli_args += ["--run-id", str(args.run_id)]
    if args.order is not None:
      cli_args += ["--order", str(args.order)]
    if args.workers is not None:
      cli_args += ["--workers", str(args.workers)]
    if args.resume:
      cli_args.append("--resume")
    if args.limit is not None:
      cli_args += ["--limit", str(args.limit)]
  return acquire_main(cli_args)


if __name__ == "__main__":
  raise SystemExit(main())
