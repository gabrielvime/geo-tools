"""Deterministic Python connectors for MapBiomas Monitor da Mineração & Brasil.

Provides programmatic access to both public MapBiomas platforms without browser
scraping or authentication:
  - Monitor da Mineração (v2.0):
      * GeoServer OGC WFS (`https://plataforma.geoserver.mapbiomas.org/geoserver/pto/ows`)
        for filtered Shapefile (`.zip`) and GeoJSON vector downloads.
      * REST API v2 (`https://plataforma.monitormineracao.mapbiomas.org/api/v2`)
        for aggregated statistics, paginated records (with GeoJSON), and reports.
  - MapBiomas Brasil:
      * REST API (`https://prd.plataforma.mapbiomas.org/api/v1/brazil`, header
        `tenant-id: mapbiomas`) for themes/subthemes + public GEE `assetId`
        discovery, area/transition/ranking statistics, GCS Shapefile downloads
        (territories and overlay layers), CAR lookup, and async GeoTIFF exports.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

MONITOR_API_BASE_URL = "https://plataforma.monitormineracao.mapbiomas.org/api/v2"
MONITOR_WFS_BASE_URL = "https://plataforma.geoserver.mapbiomas.org/geoserver/pto/ows"
BRASIL_API_BASE_URL = "https://prd.plataforma.mapbiomas.org/api/v1/brazil"
BRASIL_TENANT_ID = "mapbiomas"

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": "geo-tools-mapbiomas/1.0 (geospatial research connector)",
    "Accept": "application/json",
}

# Verified GeoServer WFS layers in workspace `pto` on Monitor da Mineração.
MONITOR_WFS_LAYERS: dict[str, dict[str, Any]] = {
    "mining_processes": {
        "layer": "pto:geoserver",
        "display_name": "Mining Processes (ANM/SIGMINE + MapBiomas)",
        "default_role": "positive",
        "filter_fields": ["uf", "biomas", "substancia", "fase", "ano", "processo"],
        "description": "Active ANM mining processes enriched with MapBiomas mining detection, CFEM, and inconsistency flags.",
    },
    "mining_processes_filtered": {
        "layer": "pto:geoserver_filtrada",
        "display_name": "Mining Processes (Filtered View)",
        "default_role": "positive",
        "filter_fields": ["uf", "biomas", "substancia", "fase", "ano", "processo"],
        "description": "Filtered mining processes view used by Monitor da Mineração exports.",
    },
    "garimpo_alerts": {
        "layer": "pto:daily_alerts_geo_view",
        "display_name": "Artisanal Mining Alerts (SAG Beta)",
        "default_role": "positive",
        "filter_fields": ["uf_nome", "bioma_nome", "classe", "confidence", "year", "municipio_nome"],
        "description": "Weekly AI (Sentinel-1/2) + human-validated artisanal mining and dredge alerts.",
    },
    "mining_age": {
        "layer": "pto:mining_age",
        "display_name": "MapBiomas Mining Polygons (by Year)",
        "default_role": "positive",
        "filter_fields": ["ano"],
        "description": "Mapped mining surface polygons attributed by year.",
    },
    "airstrips": {
        "layer": "pto:geo_pistas_pouso",
        "display_name": "Airstrips (Pistas de Pouso)",
        "default_role": "custom",
        "filter_fields": [],
        "description": "Mapped airstrips monitored by Monitor da Mineração.",
    },
    "dredges_aoi": {
        "layer": "pto:geo_area_interesse_balsas",
        "display_name": "Dredge Monitoring AOIs (Balsas)",
        "default_role": "custom",
        "filter_fields": [],
        "description": "Fluvial dredge monitoring areas of interest.",
    },
    "mining_mask": {
        "layer": "pto:mining_mask",
        "display_name": "Mining Mask Reference Layer",
        "default_role": "positive",
        "filter_fields": [],
        "description": "Consolidated mining mask vector layer.",
    },
    "biomes": {
        "layer": "pto:geo_bioma",
        "display_name": "Brazilian Biomes (Boundary)",
        "default_role": "boundary",
        "filter_fields": [],
        "description": "Official biome boundaries.",
    },
    "states": {
        "layer": "pto:geo_uf",
        "display_name": "Brazilian States / UFs (Boundary)",
        "default_role": "boundary",
        "filter_fields": [],
        "description": "State administrative boundaries.",
    },
    "municipalities": {
        "layer": "pto:geo_municipios",
        "display_name": "Municipalities (Boundary)",
        "default_role": "boundary",
        "filter_fields": [],
        "description": "Municipal administrative boundaries.",
    },
    "indigenous_lands": {
        "layer": "pto:geo_ti",
        "display_name": "Indigenous Lands (Terras Indígenas)",
        "default_role": "custom",
        "filter_fields": [],
        "description": "Restricted indigenous territories reference layer.",
    },
    "conservation_units": {
        "layer": "pto:geo_uc",
        "display_name": "Conservation Units (UCs)",
        "default_role": "custom",
        "filter_fields": ["grupo", "jurisdicao"],
        "description": "Conservation units reference layer.",
    },
    "embargoes": {
        "layer": "pto:geo_embargos",
        "display_name": "Environmental Embargoes",
        "default_role": "custom",
        "filter_fields": [],
        "description": "IBAMA environmental embargo polygons.",
    },
}

MONITOR_PROCESS_STATS_METRICS: tuple[str, ...] = (
    "summary",
    "count-by-has-mining",
    "count-by-year",
    "count-by-state",
    "count-by-mining-phase",
    "count-by-illegality-sign",
    "count-by-temporal-inconsistency",
    "count-by-mining-overflow",
    "count-by-arrecadacao-cfem",
)

MONITOR_ALERT_STATS_METRICS: tuple[str, ...] = (
    "summary",
    "count-by-year",
    "count-by-state",
    "count-by-class",
    "count-by-confidence",
)

# Official Monitor da Mineração filter definitions matching plataforma.monitormineracao.mapbiomas.org.
MONITOR_HAS_MINING_OPTIONS: tuple[str, ...] = (
    "Com Sinais de Mineração",
    "Sem Sinais de Mineração",
)

MONITOR_TERRITORIAL_CUTS: tuple[dict[str, str], ...] = (
    {"key": "biomes", "label": "Biome (Bioma)", "endpoint": "biomes", "viewparam": "biomas"},
    {"key": "states", "label": "State (Estado)", "endpoint": "states", "viewparam": "ufs"},
    {
        "key": "municipalities",
        "label": "Municipality (Município)",
        "endpoint": "municipalities",
        "viewparam": "municipios",
    },
    {
        "key": "conservationUnits",
        "label": "Conservation Units (Unidades de Conservação)",
        "endpoint": "conservation-units",
        "viewparam": "ucs",
    },
    {
        "key": "indigenousLands",
        "label": "Indigenous Lands (Terras Indígenas)",
        "endpoint": "indigenous-lands",
        "viewparam": "tis",
    },
)

MONITOR_ILLEGALITY_SIGN_OPTIONS: tuple[str, ...] = (
    "Processo Minerário Em Área Restrita",
    "Sem Inconsistência Processual",
    "Sinal de Mineração em Fase Inapropriada",
)

MONITOR_YES_NO_OPTIONS: tuple[str, ...] = ("Sim", "Não")

MONITOR_DEFAULT_MINING_PHASES: tuple[str, ...] = (
    "APTO PARA DISPONIBILIDADE",
    "AUTORIZAÇÃO DE PESQUISA",
    "CONCESSÃO DE LAVRA",
    "DADO NÃO CADASTRADO",
    "DIREITO DE REQUERER A LAVRA",
    "DISPONIBILIDADE",
    "LAVRA GARIMPEIRA",
    "LICENCIAMENTO",
    "RECONHECIMENTO GEOLÓGICO",
    "REGISTRO DE EXTRAÇÃO",
    "REQUERIMENTO DE LAVRA",
    "REQUERIMENTO DE LAVRA GARIMPEIRA",
    "REQUERIMENTO DE LICENCIAMENTO",
    "REQUERIMENTO DE PESQUISA",
    "REQUERIMENTO DE REGISTRO DE EXTRAÇÃO",
)

MONITOR_DEFAULT_BIOMES: tuple[dict[str, Any], ...] = (
    {"id": 2, "name": "Amazônia"},
    {"id": 5, "name": "Caatinga"},
    {"id": 3, "name": "Cerrado"},
    {"id": 4, "name": "Mata Atlântica"},
    {"id": 1, "name": "Pampa"},
    {"id": 6, "name": "Pantanal"},
)

MONITOR_FILTER_OPTION_ENDPOINTS: dict[str, str] = {
    "biomes": "biomes",
    "states": "states",
    "municipalities": "municipalities",
    "conservationUnits": "conservation-units",
    "indigenousLands": "indigenous-lands",
    "miningPhases": "mining-phases",
    "substances": "substances",
    "illegalitySigns": "illegality-signs",
    "temporalInconsistency": "temporal-inconsistency",
    "transbordamentoLavra": "transbordamento-lavra",
    "cfem": "cfem",
    "mend": "mend",
    "guiaUtilizacao": "guia-utilizacao",
}

MONITOR_PROCESS_FILTER_PROPERTIES: tuple[str, ...] = (
    "id",
    "geom",
    "processo",
    "ano",
    "area_ha",
    "fase",
    "nome",
    "substancia",
    "uso",
    "uf",
    "em_area_restrita",
    "inconsistencia_temporal",
    "mend",
    "permissao_inapropriada",
    "uc_inconsistencia_temporal",
    "cfem",
    "cfem_ultimo_recolhimento",
    "cfem_acumulado_12_meses",
    "guia_utilizacao",
    "transbordamento_lavra",
    "area_mineracao",
    "municipios",
    "biomas",
    "terras_indigenas",
    "unidades_conservacao",
)

BRASIL_STATS_ENDPOINTS: dict[str, str] = {
    "area": "statistics/area",
    "transitions": "statistics/transitions/area",
    "ranking": "statistics/ranking/area",
    "relative_area": "statistics/relative-area",
    "count_per_class": "statistics/count-per-class",
    "subtheme": "statistics/subtheme",
}


@dataclass(frozen=True)
class DownloadArtifact:
  """Provenance metadata for a file downloaded from MapBiomas."""

  source: str
  layer_or_id: str
  local_path: Path
  format: str
  bytes_size: int
  sha256: str
  downloaded_utc: str
  feature_count: int | None = None
  query_summary: str = ""

  def to_dict(self) -> dict[str, Any]:
    return {
        "source": self.source,
        "layer_or_id": self.layer_or_id,
        "local_path": str(self.local_path),
        "format": self.format,
        "bytes_size": self.bytes_size,
        "sha256": self.sha256,
        "downloaded_utc": self.downloaded_utc,
        "feature_count": self.feature_count,
        "query_summary": self.query_summary,
    }


def _sha256_file(path: Path) -> str:
  digest = hashlib.sha256()
  with path.open("rb") as fh:
    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
      digest.update(chunk)
  return digest.hexdigest()


def _escape_cql_string(value: str) -> str:
  """Escapes single quotes for safe OGC CQL string literals."""
  return str(value).replace("'", "''")


def build_cql_filter(
    *,
    equals: dict[str, Any] | None = None,
    in_lists: dict[str, list[Any]] | None = None,
    contains: dict[str, str] | None = None,
    min_values: dict[str, float | int] | None = None,
    max_values: dict[str, float | int] | None = None,
    raw_cql: str | None = None,
) -> str | None:
  """Builds a clean OGC CQL_FILTER expression from structured criteria.

  Args:
    equals: Mapping `{column: value}` producing `col = 'val'` or `col = num`.
    in_lists: Mapping `{column: [v1, v2]}` producing `col IN ('v1','v2')`.
    contains: Mapping `{column: substr}` producing `col ILIKE '%substr%'`.
    min_values: Mapping `{column: min_val}` producing `col >= min_val`.
    max_values: Mapping `{column: max_val}` producing `col <= max_val`.
    raw_cql: Optional additional raw CQL expression appended with `AND`.

  Returns:
    Combined CQL string, or None when no clauses are provided.
  """
  clauses: list[str] = []

  for col, val in (equals or {}).items():
    if val is None or (isinstance(val, str) and not val.strip()):
      continue
    if isinstance(val, bool):
      clauses.append(f"{col} = {'true' if val else 'false'}")
    elif isinstance(val, (int, float)):
      clauses.append(f"{col} = {val}")
    else:
      clauses.append(f"{col} = '{_escape_cql_string(str(val).strip())}'")

  for col, values in (in_lists or {}).items():
    clean_vals = [v for v in values if v is not None and str(v).strip() != ""]
    if not clean_vals:
      continue
    formatted = []
    for v in clean_vals:
      if isinstance(v, (int, float)) and not isinstance(v, bool):
        formatted.append(str(v))
      else:
        formatted.append(f"'{_escape_cql_string(str(v).strip())}'")
    clauses.append(f"{col} IN ({','.join(formatted)})")

  for col, substr in (contains or {}).items():
    if substr is None or not str(substr).strip():
      continue
    clauses.append(f"{col} ILIKE '%{_escape_cql_string(str(substr).strip())}%'")

  for col, min_v in (min_values or {}).items():
    if min_v is not None:
      clauses.append(f"{col} >= {min_v}")

  for col, max_v in (max_values or {}).items():
    if max_v is not None:
      clauses.append(f"{col} <= {max_v}")

  if raw_cql and raw_cql.strip():
    clauses.append(f"({raw_cql.strip()})")

  return " AND ".join(clauses) if clauses else None


def _normalize_yes_no(value: Any) -> str | None:
  """Normalizes boolean / Portuguese yes-no filter values to `'Sim'` or `'Não'`."""
  if value is None:
    return None
  if isinstance(value, bool):
    return "Sim" if value else "Não"
  low = str(value).strip().lower()
  if not low:
    return None
  if low in ("sim", "s", "yes", "y", "true", "1"):
    return "Sim"
  if low in ("não", "nao", "n", "no", "false", "0"):
    return "Não"
  return None


def _clean_id_list(values: Any) -> list[int]:
  """Extracts unique integer territory IDs from list/scalar inputs."""
  if values is None:
    return []
  raw = values if isinstance(values, (list, tuple, set)) else [values]
  out: list[int] = []
  seen: set[int] = set()
  for item in raw:
    val = item.get("id") if isinstance(item, dict) else item
    if val is None or str(val).strip() == "":
      continue
    iv = int(val)
    if iv not in seen:
      seen.add(iv)
      out.append(iv)
  return out


def _clean_str_list(values: Any) -> list[str]:
  """Extracts unique non-empty strings from list/scalar inputs."""
  if values is None:
    return []
  raw = values if isinstance(values, (list, tuple, set)) else [values]
  out: list[str] = []
  seen: set[str] = set()
  for item in raw:
    val = item.get("id", item.get("name")) if isinstance(item, dict) else item
    s = str(val).strip() if val is not None else ""
    if s and s not in seen:
      seen.add(s)
      out.append(s)
  return out


def build_monitor_process_viewparams(filters: dict[str, Any] | None) -> str | None:
  """Builds GeoServer `viewparams` for `pto:geoserver_filtrada` territorial cuts.

  Returns None when no territorial cut IDs are specified so simple queries remain
  clean; otherwise returns the exact SQL-view parameter string used by Monitor da
  Mineração (`embargos:;municipios:...;ufs:...;tis:...;ucs:...;biomas:...;areas_restritas:`).
  """
  flt = filters or {}
  muni = _clean_id_list(flt.get("municipalities"))
  states = _clean_id_list(flt.get("states"))
  tis = _clean_id_list(flt.get("indigenousLands"))
  ucs = _clean_id_list(flt.get("conservationUnits"))
  biomes = _clean_id_list(flt.get("biomes"))
  if not (muni or states or tis or ucs or biomes):
    return None
  parts = [
      "embargos:",
      f"municipios:{'_'.join(str(x) for x in muni)}",
      f"ufs:{'_'.join(str(x) for x in states)}",
      f"tis:{'_'.join(str(x) for x in tis)}",
      f"ucs:{'_'.join(str(x) for x in ucs)}",
      f"biomas:{'_'.join(str(x) for x in biomes)}",
      "areas_restritas:",
  ]
  return ";".join(parts)


def build_monitor_process_cql(
    filters: dict[str, Any] | None,
    *,
    raw_cql: str | None = None,
) -> str | None:
  """Builds the official Monitor da Mineração OGC `CQL_FILTER` for mining processes."""
  flt = filters or {}
  clauses: list[str] = []

  has_mining = str(flt.get("processosMinerariosHasMining") or "").strip()
  if has_mining == "Com Sinais de Mineração":
    clauses.append("area_mineracao IS NOT NULL")
  elif has_mining == "Sem Sinais de Mineração":
    clauses.append("area_mineracao IS NULL")

  substances = _clean_str_list(flt.get("substances"))
  if substances:
    vals = ",".join(f"'{_escape_cql_string(s)}'" for s in substances)
    clauses.append(f"substancia IN ({vals})")

  phases = _clean_str_list(flt.get("miningPhases"))
  if phases:
    vals = ",".join(f"'{_escape_cql_string(p)}'" for p in phases)
    clauses.append(f"fase IN ({vals})")

  illegality_signs = _clean_str_list(flt.get("illegalitySigns"))
  if illegality_signs:
    sign_clauses: list[str] = []
    for sign in illegality_signs:
      if sign == "Processo Minerário Em Área Restrita":
        sign_clauses.append("em_area_restrita = TRUE")
      elif sign == "Sinal de Mineração em Fase Inapropriada":
        sign_clauses.append("permissao_inapropriada = TRUE")
      elif sign == "Sem Inconsistência Processual":
        sign_clauses.append("(permissao_inapropriada = FALSE AND em_area_restrita = FALSE)")
    if sign_clauses:
      clauses.append(f"({' OR '.join(sign_clauses)})")

  temp_inc = _normalize_yes_no(flt.get("temporalInconsistency"))
  if temp_inc == "Sim":
    clauses.append("(inconsistencia_temporal = TRUE OR uc_inconsistencia_temporal = TRUE)")
  elif temp_inc == "Não":
    clauses.append("(inconsistencia_temporal = FALSE AND uc_inconsistencia_temporal = FALSE)")

  for key, col in (
      ("transbordamentoLavra", "transbordamento_lavra"),
      ("cfem", "cfem"),
      ("mend", "mend"),
      ("guiaUtilizacao", "guia_utilizacao"),
  ):
    yn = _normalize_yes_no(flt.get(key))
    if yn == "Sim":
      clauses.append(f"{col} = TRUE")
    elif yn == "Não":
      clauses.append(f"{col} = FALSE")

  min_year = flt.get("min_year")
  max_year = flt.get("max_year")
  if min_year in (None, "") and flt.get("startDate"):
    min_year = str(flt["startDate"])[:4]
  if max_year in (None, "") and flt.get("endDate"):
    max_year = str(flt["endDate"])[:4]
  if flt.get("year") not in (None, "") and min_year in (None, "") and max_year in (None, ""):
    min_year = max_year = flt["year"]
  if min_year not in (None, ""):
    clauses.append(f"ano >= {int(min_year)}")
  if max_year not in (None, ""):
    clauses.append(f"ano <= {int(max_year)}")

  search = str(flt.get("search") or "").strip()
  if search:
    for quoted, plain in re.findall(r'"([^"]+)"|(\S+)', search):
      token = (quoted or plain).strip().lower()
      if not token:
        continue
      esc = _escape_cql_string(token)
      clauses.append(
          f"(strToLowerCase(processo) LIKE '%{esc}%' OR strToLowerCase(nome) LIKE '%{esc}%')"
      )

  if raw_cql and raw_cql.strip():
    clauses.append(f"({raw_cql.strip()})")

  return " AND ".join(clauses) if clauses else None


def build_monitor_process_rest_payload(filters: dict[str, Any] | None) -> dict[str, Any]:
  """Builds the official Monitor da Mineração REST API v2 filter payload."""
  flt = filters or {}
  payload: dict[str, Any] = {}

  has_mining = str(flt.get("processosMinerariosHasMining") or "").strip()
  if has_mining in MONITOR_HAS_MINING_OPTIONS:
    payload["processosMinerariosHasMining"] = has_mining

  for key in ("biomes", "states", "municipalities", "conservationUnits", "indigenousLands"):
    ids = _clean_id_list(flt.get(key))
    if ids:
      payload[key] = ids

  for key in ("miningPhases", "illegalitySigns", "substances"):
    items = _clean_str_list(flt.get(key))
    if items:
      payload[key] = items

  for key in (
      "temporalInconsistency",
      "transbordamentoLavra",
      "cfem",
      "mend",
      "guiaUtilizacao",
  ):
    yn = _normalize_yes_no(flt.get(key))
    if yn is not None:
      payload[key] = yn

  min_year = flt.get("min_year")
  max_year = flt.get("max_year")
  if flt.get("year") not in (None, "") and min_year in (None, "") and max_year in (None, ""):
    min_year = max_year = flt["year"]
  if min_year not in (None, ""):
    payload["startDate"] = f"{int(min_year)}-01-01"
  elif flt.get("startDate"):
    payload["startDate"] = str(flt["startDate"]).strip()
  if max_year not in (None, ""):
    payload["endDate"] = f"{int(max_year)}-12-31"
  elif flt.get("endDate"):
    payload["endDate"] = str(flt["endDate"]).strip()

  search = str(flt.get("search") or "").strip()
  if search:
    payload["search"] = search

  return payload


def _request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    stream: bool = False,
    timeout_s: float = 90.0,
    max_retries: int = 3,
    retry_wait_s: float = 2.0,
) -> requests.Response:
  """Executes an HTTP request with exponential backoff on HTTP 429/5xx errors."""
  merged_headers = {**DEFAULT_HEADERS, **(headers or {})}
  last_exc: Exception | None = None

  for attempt in range(1, max_retries + 1):
    try:
      resp = session.request(
          method=method,
          url=url,
          headers=merged_headers,
          params=params,
          json=json_body,
          stream=stream,
          timeout=timeout_s,
      )
      if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
        time.sleep(retry_wait_s * (2 ** (attempt - 1)))
        continue
      resp.raise_for_status()
      return resp
    except requests.RequestException as exc:
      last_exc = exc
      if attempt < max_retries:
        time.sleep(retry_wait_s * (2 ** (attempt - 1)))
        continue
      raise

  raise RuntimeError(f"Request failed for {url}: {last_exc}")


def _stream_response_to_file(resp: requests.Response, output_path: Path) -> tuple[int, str]:
  """Streams an HTTP response atomically to `output_path` and returns `(bytes, sha256)`."""
  resolved = output_path.expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  tmp = resolved.with_suffix(f"{resolved.suffix}.{threading.get_ident()}.tmp")
  size = 0
  try:
    with tmp.open("wb") as fh:
      for chunk in resp.iter_content(chunk_size=1024 * 256):
        if chunk:
          fh.write(chunk)
          size += len(chunk)
    tmp.replace(resolved)
  except Exception:
    if tmp.exists():
      tmp.unlink()
    raise
  return size, _sha256_file(resolved)


def save_stats_export(
    stats_payload: Any,
    output_dir: str | Path,
    stem: str,
) -> dict[str, str]:
  """Saves JSON statistics and a flattened CSV table (when list/dict records exist)."""
  out_dir = Path(output_dir).expanduser().resolve()
  out_dir.mkdir(parents=True, exist_ok=True)
  json_path = out_dir / f"{stem}.json"
  json_path.write_text(
      json.dumps(stats_payload, indent=2, ensure_ascii=False) + "\n",
      encoding="utf-8",
  )

  rows: list[dict[str, Any]] = []
  if isinstance(stats_payload, list):
    rows = [r for r in stats_payload if isinstance(r, dict)]
  elif isinstance(stats_payload, dict):
    for key in ("data", "items", "results", "rows", "statistics"):
      val = stats_payload.get(key)
      if isinstance(val, list) and val and isinstance(val[0], dict):
        rows = val
        break
    if not rows:
      flat = {
          k: v
          for k, v in stats_payload.items()
          if not isinstance(v, (dict, list))
      }
      if flat:
        rows = [flat]

  csv_path: Path | None = None
  if rows:
    cols: list[str] = []
    for r in rows:
      for k in r.keys():
        if k not in cols:
          cols.append(str(k))
    csv_path = out_dir / f"{stem}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
      writer = csv.DictWriter(fh, fieldnames=cols)
      writer.writeheader()
      for r in rows:
        writer.writerow({c: r.get(c) for c in cols})

  return {
      "json_path": str(json_path),
      "csv_path": str(csv_path) if csv_path else "",
  }


class MonitorMineracaoClient:
  """Client for MapBiomas Monitor da Mineração (GeoServer WFS + REST API v2)."""

  def __init__(
      self,
      *,
      api_base_url: str = MONITOR_API_BASE_URL,
      wfs_base_url: str = MONITOR_WFS_BASE_URL,
      timeout_s: float = 120.0,
      session: requests.Session | None = None,
  ) -> None:
    self.api_base_url = api_base_url.rstrip("/")
    self.wfs_base_url = wfs_base_url
    self.timeout_s = float(timeout_s)
    self._session = session or requests.Session()

  @staticmethod
  def list_layers() -> list[dict[str, Any]]:
    """Returns built-in Monitor da Mineração GeoServer WFS layers."""
    return [{"key": k, **v} for k, v in MONITOR_WFS_LAYERS.items()]

  @staticmethod
  def resolve_layer_name(layer_key_or_name: str) -> str:
    """Resolves a friendly layer key (e.g. `mining_processes`) or raw `pto:*` name."""
    raw = str(layer_key_or_name).strip()
    if raw in MONITOR_WFS_LAYERS:
      return str(MONITOR_WFS_LAYERS[raw]["layer"])
    if ":" in raw:
      return raw
    return f"pto:{raw}"

  def download_wfs_layer(
      self,
      layer: str,
      output_path: str | Path,
      *,
      output_format: str = "geojson",
      cql_filter: str | None = None,
      viewparams: str | None = None,
      bbox: tuple[float, float, float, float] | None = None,
      max_features: int | None = None,
      property_names: list[str] | None = None,
      srs_name: str = "EPSG:4326",
  ) -> DownloadArtifact:
    """Downloads a Monitor da Mineração layer via GeoServer WFS GetFeature.

    Args:
      layer: Layer key from `MONITOR_WFS_LAYERS` or raw `pto:<name>`.
      output_path: Destination `.geojson` or `.zip` path.
      output_format: `'geojson'` (`application/json`) or `'shapefile'` (`SHAPE-ZIP`).
      cql_filter: Optional OGC `CQL_FILTER` expression.
      viewparams: Optional GeoServer SQL-view `viewparams` string (for `pto:geoserver_filtrada`).
      bbox: Optional `(minx, miny, maxx, maxy)` bounding box in `srs_name`.
      max_features: Optional cap on returned features.
      property_names: Optional subset of attribute columns (include `'geom'`).
      srs_name: Target SRS for WFS output (default `'EPSG:4326'`).

    Returns:
      DownloadArtifact describing the saved local file and provenance.
    """
    fmt_key = output_format.strip().lower()
    if fmt_key not in ("geojson", "shapefile"):
      raise ValueError(f"Unsupported output_format={output_format!r}; use 'geojson' or 'shapefile'.")

    type_name = self.resolve_layer_name(layer)
    wfs_fmt = "application/json" if fmt_key == "geojson" else "SHAPE-ZIP"
    params: dict[str, Any] = {
        "service": "WFS",
        "version": "1.0.0",
        "request": "GetFeature",
        "typeName": type_name,
        "outputFormat": wfs_fmt,
        "srsName": srs_name,
    }
    if fmt_key == "shapefile":
      params["format_options"] = "charset:UTF-8"
    if viewparams:
      params["viewparams"] = viewparams
    if cql_filter:
      params["CQL_FILTER"] = cql_filter
    if bbox is not None:
      params["BBOX"] = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]},{srs_name}"
    if max_features is not None and int(max_features) > 0:
      params["maxFeatures"] = int(max_features)
    if property_names:
      params["propertyName"] = ",".join(property_names)

    out_path = Path(output_path).expanduser().resolve()
    resp = _request_with_retry(
        self._session,
        "GET",
        self.wfs_base_url,
        params=params,
        stream=True,
        timeout_s=self.timeout_s,
    )
    size, sha = _stream_response_to_file(resp, out_path)

    feature_count: int | None = None
    if fmt_key == "geojson":
      try:
        parsed = json.loads(out_path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict) and isinstance(parsed.get("features"), list):
          feature_count = len(parsed["features"])
      except Exception:  # pylint: disable=broad-except
        feature_count = None

    query_parts = [p for p in (f"viewparams={viewparams}" if viewparams else "", cql_filter or "") if p]
    return DownloadArtifact(
        source="monitor_mineracao_wfs",
        layer_or_id=type_name,
        local_path=out_path,
        format=fmt_key,
        bytes_size=size,
        sha256=sha,
        downloaded_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        feature_count=feature_count,
        query_summary=" | ".join(query_parts) if query_parts else "(unfiltered)",
    )

  def fetch_filter_options(
      self,
      option_key: str,
      *,
      filters: dict[str, Any] | None = None,
      kind: str = "processes",
  ) -> list[dict[str, Any]]:
    """Fetches official dropdown/multi-select filter options from Monitor REST API v2.

    Normalizes both string lists (`["OURO", ...]`) and object lists
    (`[{"id": 2, "name": "Amazônia"}, ...]`) into uniform `{"id", "name"}` entries.
    """
    endpoint = MONITOR_FILTER_OPTION_ENDPOINTS.get(option_key, option_key.strip())
    prefix = "alertas-diarios" if kind == "alerts" else "processos-minerarios"
    url = f"{self.api_base_url}/{prefix}/filters/{endpoint}"
    body = build_monitor_process_rest_payload(filters) if filters else {}
    resp = _request_with_retry(
        self._session,
        "POST",
        url,
        json_body=body,
        timeout_s=self.timeout_s,
    )
    raw = resp.json()
    items = raw if isinstance(raw, list) else (raw.get("data") or raw.get("items") or [])
    normalized: list[dict[str, Any]] = []
    for item in items:
      if isinstance(item, dict):
        entry = {
            "id": item.get("id", item.get("name")),
            "name": str(item.get("name", item.get("id", ""))),
        }
        if item.get("category"):
          entry["category"] = str(item["category"])
        if item.get("group"):
          entry["group"] = str(item["group"])
        normalized.append(entry)
      elif item is not None and str(item).strip():
        s = str(item).strip()
        normalized.append({"id": s, "name": s})
    return normalized

  def fetch_processes_stats(
      self,
      metric: str = "summary",
      *,
      filters: dict[str, Any] | None = None,
  ) -> Any:
    """Queries Monitor da Mineração v2 mining-process statistics endpoint."""
    url = f"{self.api_base_url}/processos-minerarios/stats/{metric.strip()}"
    resp = _request_with_retry(
        self._session,
        "POST",
        url,
        json_body=filters or {},
        timeout_s=self.timeout_s,
    )
    return resp.json()

  def fetch_alerts_stats(
      self,
      metric: str = "summary",
      *,
      filters: dict[str, Any] | None = None,
  ) -> Any:
    """Queries Monitor da Mineração v2 SAG artisanal mining alert statistics."""
    url = f"{self.api_base_url}/alertas-diarios/stats/{metric.strip()}"
    resp = _request_with_retry(
        self._session,
        "POST",
        url,
        json_body=filters or {},
        timeout_s=self.timeout_s,
    )
    return resp.json()

  def list_processes(
      self,
      *,
      page: int = 1,
      limit: int = 25,
      filters: dict[str, Any] | None = None,
  ) -> dict[str, Any]:
    """Fetches a paginated list of mining processes (including inline GeoJSON)."""
    url = f"{self.api_base_url}/processos-minerarios/management/list"
    resp = _request_with_retry(
        self._session,
        "POST",
        url,
        params={"page": int(page), "limit": int(limit)},
        json_body=filters or {},
        timeout_s=self.timeout_s,
    )
    return resp.json()

  def list_alerts(
      self,
      *,
      page: int = 1,
      limit: int = 25,
      filters: dict[str, Any] | None = None,
  ) -> dict[str, Any]:
    """Fetches a paginated list of SAG garimpo alerts."""
    url = f"{self.api_base_url}/alertas-diarios/management/list"
    resp = _request_with_retry(
        self._session,
        "POST",
        url,
        params={"page": int(page), "limit": int(limit)},
        json_body=filters or {},
        timeout_s=self.timeout_s,
    )
    return resp.json()

  def fetch_item_report(self, item_id: str | int, *, kind: str = "process") -> dict[str, Any]:
    """Fetches detailed report JSON for a single process or SAG alert ID."""
    prefix = "processos-minerarios" if kind == "process" else "alertas-diarios"
    url = f"{self.api_base_url}/{prefix}/management/{item_id}/report"
    resp = _request_with_retry(self._session, "GET", url, timeout_s=self.timeout_s)
    return resp.json()


class MapBiomasBrasilClient:
  """Client for MapBiomas Brasil REST API (`tenant-id: mapbiomas`) and GCS assets."""

  def __init__(
      self,
      *,
      api_base_url: str = BRASIL_API_BASE_URL,
      tenant_id: str = BRASIL_TENANT_ID,
      timeout_s: float = 90.0,
      session: requests.Session | None = None,
  ) -> None:
    self.api_base_url = api_base_url.rstrip("/")
    self.tenant_id = tenant_id
    self.timeout_s = float(timeout_s)
    self._session = session or requests.Session()

  def _headers(self) -> dict[str, str]:
    return {"tenant-id": self.tenant_id}

  def _get_json(self, rel_path: str, params: dict[str, Any] | None = None) -> Any:
    url = f"{self.api_base_url}/{rel_path.lstrip('/')}"
    resp = _request_with_retry(
        self._session,
        "GET",
        url,
        headers=self._headers(),
        params=params,
        timeout_s=self.timeout_s,
    )
    return resp.json()

  def _post_json(self, rel_path: str, payload: dict[str, Any]) -> Any:
    url = f"{self.api_base_url}/{rel_path.lstrip('/')}"
    resp = _request_with_retry(
        self._session,
        "POST",
        url,
        headers=self._headers(),
        json_body=payload,
        timeout_s=self.timeout_s,
    )
    return resp.json()

  def list_themes(self) -> list[dict[str, Any]]:
    """Lists all public themes on MapBiomas Brasil (coverage, mining, fire, etc.)."""
    data = self._get_json("themes", params={"page": 1, "pageSize": 1000, "expand": "false"})
    return data if isinstance(data, list) else (data.get("themes") or data.get("data") or [])

  def list_subthemes(self, *, theme_key: str | None = None) -> list[dict[str, Any]]:
    """Lists subthemes along with their public Google Earth Engine `assetId`s."""
    data = self._get_json("themes/subthemes", params={"page": 1, "pageSize": 200})
    items = data if isinstance(data, list) else (data.get("subthemes") or data.get("data") or [])
    if theme_key:
      key_low = theme_key.strip().lower()
      items = [
          it
          for it in items
          if str(it.get("themeKey") or "").lower() == key_low
          or str(it.get("key") or "").lower().startswith(key_low)
      ]
    return items

  def list_territory_categories(self) -> list[dict[str, Any]]:
    """Lists downloadable territorial categories (Biomes, States, Municipalities, TIs, UCs)."""
    data = self._get_json("territories/categories")
    return data if isinstance(data, list) else (data.get("categories") or data.get("data") or [])

  def search_territories(
      self,
      *,
      category_id: int | str | None = None,
      query: str | None = None,
      limit: int = 100,
  ) -> list[dict[str, Any]]:
    """Searches territories by category and optional name substring."""
    params: dict[str, Any] = {"page": 1, "pageSize": int(limit), "orderBy": "name"}
    if category_id is not None:
      params["categoryId"] = category_id
    if query:
      params["search"] = query.strip()
    data = self._get_json("territories", params=params)
    return data if isinstance(data, list) else (data.get("territories") or data.get("data") or [])

  def list_overlay_layer_types(self) -> list[dict[str, Any]]:
    """Lists auxiliary overlay layer types (e.g. `processos-minerais`, `indigenous_territories`)."""
    data = self._get_json("layers/types")
    return data if isinstance(data, list) else (data.get("types") or data.get("data") or [])

  def list_overlay_layers(self, type_key: str) -> list[dict[str, Any]]:
    """Lists categories and public GCS shapefile URLs for an overlay layer type."""
    data = self._get_json(f"layers/{type_key.strip()}/categories")
    return data if isinstance(data, list) else (data.get("categories") or data.get("data") or [])

  def fetch_statistics(
      self,
      *,
      metric: str = "area",
      params: dict[str, Any] | None = None,
  ) -> Any:
    """Queries MapBiomas Brasil statistics (`area`, `transitions`, `ranking`, `relative_area`, etc.)."""
    rel = BRASIL_STATS_ENDPOINTS.get(metric.strip().lower())
    if rel is None:
      raise ValueError(
          f"Unsupported metric={metric!r}; expected one of {sorted(BRASIL_STATS_ENDPOINTS)}."
      )
    return self._get_json(rel, params=params or {})

  def download_territory_category_shapefile(
      self,
      category_id: int | str,
      output_path: str | Path,
  ) -> DownloadArtifact:
    """Downloads the Shapefile ZIP for a MapBiomas Brasil territory category via GCS."""
    meta = self._get_json(f"territories/categories/{category_id}/download")
    dl_url = meta.get("url")
    if not dl_url:
      raise RuntimeError(f"Territory category {category_id} download not ready: {meta}")

    out_path = Path(output_path).expanduser().resolve()
    resp = _request_with_retry(self._session, "GET", str(dl_url), stream=True, timeout_s=self.timeout_s)
    size, sha = _stream_response_to_file(resp, out_path)
    return DownloadArtifact(
        source="mapbiomas_brasil_territory",
        layer_or_id=str(category_id),
        local_path=out_path,
        format="shapefile",
        bytes_size=size,
        sha256=sha,
        downloaded_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        query_summary=f"territory_category={category_id}",
    )

  def download_overlay_layer_shapefile(
      self,
      type_key: str,
      output_path: str | Path,
      *,
      category_index: int = 0,
  ) -> DownloadArtifact:
    """Downloads a static public GCS Shapefile ZIP for an overlay layer (e.g. `processos-minerais`)."""
    categories = self.list_overlay_layers(type_key)
    if not categories or category_index >= len(categories):
      raise ValueError(f"No overlay layer category found for type_key={type_key!r}.")
    chosen = categories[category_index]
    dl_url = chosen.get("shapefilePublicUrl") or chosen.get("url")
    if not dl_url:
      raise RuntimeError(f"Overlay layer {type_key!r} exposes no public shapefile URL: {chosen}")

    out_path = Path(output_path).expanduser().resolve()
    resp = _request_with_retry(self._session, "GET", str(dl_url), stream=True, timeout_s=self.timeout_s)
    size, sha = _stream_response_to_file(resp, out_path)
    return DownloadArtifact(
        source="mapbiomas_brasil_layer",
        layer_or_id=f"{type_key}:{chosen.get('key') or chosen.get('name') or category_index}",
        local_path=out_path,
        format="shapefile",
        bytes_size=size,
        sha256=sha,
        downloaded_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        query_summary=f"overlay_type={type_key}",
    )

  def fetch_car_property(self, car_code: str, *, include_analysis: bool = False) -> dict[str, Any]:
    """Queries CAR/SICAR property geometry and optional environmental analysis."""
    prop = self._get_json(f"properties/{car_code.strip()}")
    if include_analysis:
      analysis = self._get_json(f"properties/{car_code.strip()}/analysis")
      return {"property": prop, "analysis": analysis}
    return prop

  def request_geotiff_export(
      self,
      *,
      territory_id: int | str,
      subtheme_key: str,
      years: list[int],
      notify_email: str | None = None,
      extra_params: dict[str, Any] | None = None,
  ) -> dict[str, Any]:
    """Submits an asynchronous custom GeoTIFF export job (`POST /maps/exports`)."""
    payload: dict[str, Any] = {
        "territoryId": territory_id,
        "subthemeKey": subtheme_key,
        "years": [int(y) for y in years],
        **(extra_params or {}),
    }
    if notify_email:
      payload["email"] = notify_email
    return self._post_json("maps/exports", payload)

  def poll_geotiff_export(self, export_id: str) -> dict[str, Any]:
    """Checks the status of an async GeoTIFF export (`QUEUED` -> `READY`)."""
    return self._get_json(f"maps/exports/{export_id.strip()}")

  def download_geotiff_export(
      self,
      export_id: str,
      output_path: str | Path,
      *,
      poll_interval_s: float = 5.0,
      timeout_s: float = 600.0,
  ) -> DownloadArtifact:
    """Polls until an async export reaches `READY` and downloads the GeoTIFF."""
    deadline = time.monotonic() + float(timeout_s)
    while True:
      status_obj = self.poll_geotiff_export(export_id)
      state = str(status_obj.get("status") or "").upper()
      if state == "READY":
        break
      if state in ("FAILED", "ERROR", "CANCELLED"):
        raise RuntimeError(f"MapBiomas GeoTIFF export {export_id} failed: {status_obj}")
      if time.monotonic() >= deadline:
        raise TimeoutError(f"Timed out waiting for MapBiomas export {export_id} (last={state}).")
      time.sleep(poll_interval_s)

    url = f"{self.api_base_url}/maps/exports/{export_id.strip()}/download"
    resp = _request_with_retry(
        self._session,
        "GET",
        url,
        headers=self._headers(),
        params={"tenantId": self.tenant_id},
        stream=True,
        timeout_s=self.timeout_s,
    )
    out_path = Path(output_path).expanduser().resolve()
    size, sha = _stream_response_to_file(resp, out_path)
    return DownloadArtifact(
        source="mapbiomas_brasil_geotiff",
        layer_or_id=str(export_id),
        local_path=out_path,
        format="geotiff",
        bytes_size=size,
        sha256=sha,
        downloaded_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        query_summary=f"export_id={export_id}",
    )
