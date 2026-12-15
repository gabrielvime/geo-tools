"""Post-review dataset consolidation for geo-tools.

Turns reviewed acquisition runs (+ QGIS annotations from the Review Hub) into a
final, ML-ready dataset package. Stages:

  1. `collect`  Gathers samples from acquisition runs and merges human review
                decisions (non-destructive: source runs are never modified).
  2. `masks`    Rasterizes and verifies mining / cloud / validity masks.
  3. `splits`   Resolves final splits and audits balance, leakage and pairs.
  4. `package`  Writes the final directory layout, checksums and dataset card.
  5. `ml_export` Exports ML manifests (Dual-Stem, CSV, Parquet, JSONL) plus
                normalization statistics and class weights.

The `engine` module orchestrates all stages with live progress tracking.
"""

from consolidation.config import ConsolidationConfig
from consolidation.config import create_default_consolidation_config
from consolidation.config import load_consolidation_config
from consolidation.config import save_consolidation_config

__all__ = [
    "ConsolidationConfig",
    "create_default_consolidation_config",
    "load_consolidation_config",
    "save_consolidation_config",
]
