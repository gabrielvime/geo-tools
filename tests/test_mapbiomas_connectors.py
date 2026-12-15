"""Unit and integration tests for MapBiomas Monitor & Brasil connectors."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.request
from pathlib import Path
from typing import Any

import pandas as pd

import build_inventory as cli
from inventory.builder import build_modular_inventory
from inventory.hub_server import make_inventory_hub_handler
from inventory.mapbiomas import (
    BRASIL_TENANT_ID,
    MapBiomasBrasilClient,
    MonitorMineracaoClient,
    build_cql_filter,
    save_stats_export,
)
from inventory.schema import (
    ModularInventoryConfig,
    OrganizationConfig,
    ProjectionConfig,
    SensorAssignmentConfig,
    SourceLayerConfig,
)


class _FakeResponse:
  """Minimal requests.Response stub for deterministic offline connector tests."""

  def __init__(
      self,
      *,
      status_code: int = 200,
      json_data: Any = None,
      content: bytes = b"",
  ) -> None:
    self.status_code = status_code
    self._json_data = json_data
    self._content = content if content else (
        json.dumps(json_data).encode("utf-8") if json_data is not None else b""
    )

  def raise_for_status(self) -> None:
    if self.status_code >= 400:
      raise RuntimeError(f"HTTP {self.status_code}")

  def json(self) -> Any:
    return self._json_data

  def iter_content(self, chunk_size: int = 8192):
    for i in range(0, len(self._content), chunk_size):
      yield self._content[i : i + chunk_size]


def _sample_geojson_bytes() -> bytes:
  fc = {
      "type": "FeatureCollection",
      "features": [
          {
              "type": "Feature",
              "properties": {
                  "id": 1,
                  "processo": "850001/2023",
                  "uf": "PA",
                  "substancia": "OURO",
                  "ano": 2023,
              },
              "geometry": {
                  "type": "Polygon",
                  "coordinates": [[
                      [-56.01, -5.01],
                      [-56.00, -5.01],
                      [-56.00, -5.00],
                      [-56.01, -5.00],
                      [-56.01, -5.01],
                  ]],
              },
          },
          {
              "type": "Feature",
              "properties": {
                  "id": 2,
                  "processo": "850002/2024",
                  "uf": "PA",
                  "substancia": "OURO",
                  "ano": 2024,
              },
              "geometry": {
                  "type": "Polygon",
                  "coordinates": [[
                      [-55.51, -5.51],
                      [-55.50, -5.51],
                      [-55.50, -5.50],
                      [-55.51, -5.50],
                      [-55.51, -5.51],
                  ]],
              },
          },
      ],
  }
  return json.dumps(fc).encode("utf-8")


def test_build_cql_filter_escaping_and_composition() -> None:
  cql = build_cql_filter(
      equals={"uf": "PA", "transbordamento_lavra": True},
      in_lists={"substancia": ["OURO", "CASSITERITA"]},
      contains={"biomas": "Amazônia's"},
      min_values={"ano": 2020},
      max_values={"ano": 2026},
      raw_cql="area_ha > 5",
  )
  assert cql is not None
  assert "uf = 'PA'" in cql
  assert "transbordamento_lavra = true" in cql
  assert "substancia IN ('OURO','CASSITERITA')" in cql
  assert "biomas ILIKE '%Amazônia''s%'" in cql
  assert "ano >= 2020" in cql and "ano <= 2026" in cql
  assert "(area_ha > 5)" in cql
  assert build_cql_filter() is None


def test_monitor_mineracao_wfs_rest_and_inventory_integration(tmp_path: Path) -> None:
  recorded_calls: list[dict[str, Any]] = []
  geojson_bytes = _sample_geojson_bytes()

  class _MockSession:
    def request(self, method, url, **kwargs):
      recorded_calls.append({"method": method, "url": url, **kwargs})
      if "geoserver" in url:
        fmt = (kwargs.get("params") or {}).get("outputFormat", "")
        if fmt == "SHAPE-ZIP":
          return _FakeResponse(content=b"PK\x03\x04fakezip")
        return _FakeResponse(content=geojson_bytes)
      if "/stats/" in url:
        return _FakeResponse(json_data={"totalProcesses": 271896, "withMining": 4200})
      if "/management/list" in url:
        return _FakeResponse(json_data={"items": [{"id": 1, "processNumber": "850001/2023"}]})
      if "/report" in url:
        return _FakeResponse(json_data={"id": 1, "status": "ACTIVE"})
      raise AssertionError(f"Unexpected URL: {url}")

  client = MonitorMineracaoClient(session=_MockSession())  # type: ignore[arg-type]

  # 1. WFS GeoJSON download with CQL_FILTER
  out_geojson = tmp_path / "pa_ouro.geojson"
  art = client.download_wfs_layer(
      "mining_processes",
      out_geojson,
      output_format="geojson",
      cql_filter="uf = 'PA' AND substancia ILIKE '%OURO%'",
      max_features=100,
  )
  assert art.local_path == out_geojson.resolve()
  assert art.feature_count == 2
  assert art.bytes_size > 0
  wfs_params = recorded_calls[0]["params"]
  assert wfs_params["typeName"] == "pto:geoserver"
  assert wfs_params["outputFormat"] == "application/json"
  assert wfs_params["maxFeatures"] == 100

  # 2. WFS Shapefile ZIP download
  out_zip = tmp_path / "sag_alerts.zip"
  art_zip = client.download_wfs_layer("garimpo_alerts", out_zip, output_format="shapefile")
  assert art_zip.local_path.is_file()
  assert recorded_calls[1]["params"]["typeName"] == "pto:daily_alerts_geo_view"
  assert recorded_calls[1]["params"]["outputFormat"] == "SHAPE-ZIP"

  # 3. REST v2 stats + listing + report + export to JSON/CSV
  stats = client.fetch_processes_stats("summary")
  assert stats["totalProcesses"] == 271896
  saved = save_stats_export(stats, tmp_path / "stats", "proc_summary")
  assert Path(saved["json_path"]).is_file()
  assert Path(saved["csv_path"]).is_file()
  assert client.fetch_alerts_stats("summary")["totalProcesses"] == 271896
  assert len(client.list_processes()["items"]) == 1
  assert client.fetch_item_report(1, kind="process")["status"] == "ACTIVE"

  # 4. Feed downloaded WFS GeoJSON directly into the modular inventory builder!
  inv_cfg = ModularInventoryConfig(
      name="from_monitor_wfs",
      output_dir=tmp_path / "inv_from_wfs",
      sources=[
          SourceLayerConfig(
              name="monitor_pa",
              path=out_geojson,
              role="positive",
              class_label="positive",
          )
      ],
      projection=ProjectionConfig(crs="EPSG:10857", aoi_mode="grid", cell_size_m=3840.0),
      organization=OrganizationConfig(mode="single", enabled_splits=["all"]),
      sensors=SensorAssignmentConfig(enabled=False),
      config_dir=tmp_path,
  )
  rep = build_modular_inventory(inv_cfg)
  assert rep.total_aois >= 2
  assert rep.manifest_csv_path is not None and rep.manifest_csv_path.is_file()


def test_mapbiomas_brasil_client_headers_catalog_gcs_stats_and_geotiff(tmp_path: Path) -> None:
  seen_headers: list[dict[str, str]] = []
  poll_calls = {"n": 0}

  class _MockSession:
    def request(self, method, url, **kwargs):
      if "prd.plataforma.mapbiomas.org" in url:
        seen_headers.append(dict(kwargs.get("headers") or {}))
      if url.endswith("/themes"):
        return _FakeResponse(json_data=[{"key": "mining", "name": "Mineração"}])
      if url.endswith("/themes/subthemes"):
        return _FakeResponse(
            json_data=[
                {
                    "key": "mining_mined-substance-96k86r",
                    "themeKey": "mining",
                    "assetId": "projects/mapbiomas-public/assets/brazil/lulc/collection11/mapbiomas_brazil_collection11_mining_substances_v1",
                },
                {"key": "coverage_coverage-30m-droufo", "themeKey": "coverage"},
            ]
        )
      if url.endswith("/territories/categories"):
        return _FakeResponse(json_data=[{"id": 4, "name": "Biomas", "downloadable": True}])
      if url.endswith("/territories/categories/4/download"):
        return _FakeResponse(
            json_data={"status": "READY", "url": "https://storage.googleapis.com/mapbiomas-downloads/BIOMES.zip"}
        )
      if url.endswith("/layers/processos-minerais/categories"):
        return _FakeResponse(
            json_data=[{
                "key": "processos-minerarios",
                "shapefilePublicUrl": "https://storage.googleapis.com/mapbiomas-platform-public/processos.zip",
            }]
        )
      if "storage.googleapis.com" in url:
        return _FakeResponse(content=b"PK\x03\x04gcs_shapefile")
      if "/statistics/area" in url:
        return _FakeResponse(
            json_data={"data": [{"year": 2023, "pixelValue": 30, "areaHa": 245000.5}]}
        )
      if url.endswith("/maps/exports") and method == "POST":
        return _FakeResponse(json_data={"exports": [{"id": "exp-123", "status": "QUEUED"}]})
      if url.endswith("/maps/exports/exp-123"):
        poll_calls["n"] += 1
        st = "READY" if poll_calls["n"] >= 2 else "EXPORTING"
        return _FakeResponse(json_data={"id": "exp-123", "status": st})
      if url.endswith("/maps/exports/exp-123/download"):
        return _FakeResponse(content=b"II*\x00fakegeotiff")
      raise AssertionError(f"Unexpected URL: {method} {url}")

  client = MapBiomasBrasilClient(session=_MockSession())  # type: ignore[arg-type]

  assert client.list_themes()[0]["key"] == "mining"
  mining_subs = client.list_subthemes(theme_key="mining")
  assert len(mining_subs) == 1
  assert "mapbiomas_brazil_collection11_mining_substances_v1" in mining_subs[0]["assetId"]

  assert client.list_territory_categories()[0]["id"] == 4

  terr_art = client.download_territory_category_shapefile(4, tmp_path / "biomes.zip")
  assert terr_art.local_path.is_file() and terr_art.bytes_size > 0

  layer_art = client.download_overlay_layer_shapefile("processos-minerais", tmp_path / "proc.zip")
  assert layer_art.local_path.is_file()

  stats = client.fetch_statistics(metric="area", params={"territoryId": 1})
  saved = save_stats_export(stats, tmp_path / "br_stats", "mining_area")
  csv_df = pd.read_csv(saved["csv_path"])
  assert csv_df.iloc[0]["areaHa"] == 245000.5

  exp = client.request_geotiff_export(
      territory_id=1,
      subtheme_key="mining_mined-substance-96k86r",
      years=[2023],
  )
  assert exp["exports"][0]["id"] == "exp-123"
  tif_art = client.download_geotiff_export(
      "exp-123",
      tmp_path / "mining_2023.tif",
      poll_interval_s=0.01,
      timeout_s=5.0,
  )
  assert tif_art.local_path.is_file() and tif_art.format == "geotiff"

  # Every API request to prd.plataforma.mapbiomas.org MUST send `tenant-id: mapbiomas`.
  assert len(seen_headers) >= 7
  assert all(h.get("tenant-id") == BRASIL_TENANT_ID for h in seen_headers)


def test_inventory_hub_mapbiomas_endpoints_and_cli(tmp_path: Path, monkeypatch) -> None:
  geojson_bytes = _sample_geojson_bytes()

  def _fake_request(self, method, url, **kwargs):
    if "geoserver" in url:
      return _FakeResponse(content=geojson_bytes)
    if "/stats/" in url:
      return _FakeResponse(json_data={"total": 5245, "areaHa": 8536.0})
    if url.endswith("/themes"):
      return _FakeResponse(json_data=[{"key": "mining", "name": "Mineração"}])
    if "/statistics/area" in url:
      return _FakeResponse(json_data={"data": [{"year": 2023, "areaHa": 1234.5}]})
    raise AssertionError(f"Unexpected URL: {url}")

  monkeypatch.setattr("inventory.mapbiomas.requests.Session.request", _fake_request)

  # Test CLI `mapbiomas list-layers`, `monitor-download`, `monitor-stats`
  assert cli.main(["mapbiomas", "list-layers"]) == 0
  cli_out = tmp_path / "cli_dl.geojson"
  assert cli.main([
      "mapbiomas", "monitor-download",
      "--layer", "mining_processes",
      "--uf", "PA",
      "--output", str(cli_out),
  ]) == 0
  assert cli_out.is_file()
  assert cli.main([
      "mapbiomas", "monitor-stats",
      "--kind", "alerts",
      "--metric", "summary",
      "--output-dir", str(tmp_path / "cli_stats"),
  ]) == 0

  # Test Inventory Hub HTTP endpoints for MapBiomas
  handler = make_inventory_hub_handler(workspace_dir=tmp_path)
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
  port = server.server_address[1]
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  base = f"http://127.0.0.1:{port}"

  def _post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
      return json.loads(r.read().decode("utf-8"))

  try:
    with urllib.request.urlopen(f"{base}/api/mapbiomas/catalog") as r:
      cat = json.loads(r.read().decode("utf-8"))
      assert cat["ok"] is True
      assert any(l["key"] == "garimpo_alerts" for l in cat["monitor_layers"])

    dl = _post(
        "/api/mapbiomas/monitor/download",
        {"layer": "mining_processes", "uf": "PA", "substance": "OURO", "output_format": "geojson"},
    )
    assert dl["ok"] is True
    assert dl["artifact"]["feature_count"] == 2
    assert Path(dl["artifact"]["local_path"]).is_file()

    st = _post("/api/mapbiomas/monitor/stats", {"kind": "alerts", "metric": "summary"})
    assert st["ok"] is True and st["stats"]["total"] == 5245

    br_cat = _post("/api/mapbiomas/brasil/catalog", {"section": "themes"})
    assert br_cat["ok"] is True and br_cat["items"][0]["key"] == "mining"

    br_st = _post("/api/mapbiomas/brasil/stats", {"metric": "area", "params": {"territoryId": 1}})
    assert br_st["ok"] is True and Path(br_st["saved"]["csv_path"]).is_file()
  finally:
    server.shutdown()
    server.server_close()


def test_official_monitor_filters_viewparams_cql_rest_and_hub_endpoints(
    tmp_path: Path, monkeypatch
) -> None:
  from inventory.mapbiomas import (
      build_monitor_process_cql,
      build_monitor_process_rest_payload,
      build_monitor_process_viewparams,
  )

  sample_filters = {
      "processosMinerariosHasMining": "Com Sinais de Mineração",
      "biomes": [2],
      "miningPhases": ["LAVRA GARIMPEIRA", "REQUERIMENTO DE LAVRA GARIMPEIRA"],
      "illegalitySigns": [
          "Processo Minerário Em Área Restrita",
          "Sinal de Mineração em Fase Inapropriada",
      ],
      "temporalInconsistency": "Sim",
      "transbordamentoLavra": "Sim",
      "cfem": "Não",
      "substances": ["OURO", "MINÉRIO DE OURO"],
      "mend": "Não",
      "guiaUtilizacao": "Sim",
      "min_year": 2020,
      "max_year": 2026,
      "search": "850001/2023",
  }

  vp = build_monitor_process_viewparams(sample_filters)
  assert vp == "embargos:;municipios:;ufs:;tis:;ucs:;biomas:2;areas_restritas:"

  cql = build_monitor_process_cql(sample_filters)
  assert cql is not None
  assert "area_mineracao IS NOT NULL" in cql
  assert "fase IN ('LAVRA GARIMPEIRA','REQUERIMENTO DE LAVRA GARIMPEIRA')" in cql
  assert "substancia IN ('OURO','MINÉRIO DE OURO')" in cql
  assert "(em_area_restrita = TRUE OR permissao_inapropriada = TRUE)" in cql
  assert "(inconsistencia_temporal = TRUE OR uc_inconsistencia_temporal = TRUE)" in cql
  assert "transbordamento_lavra = TRUE" in cql
  assert "cfem = FALSE" in cql
  assert "mend = FALSE" in cql
  assert "guia_utilizacao = TRUE" in cql
  assert "ano >= 2020 AND ano <= 2026" in cql
  assert "strToLowerCase(processo) LIKE '%850001/2023%'" in cql

  rest_body = build_monitor_process_rest_payload(sample_filters)
  assert rest_body["processosMinerariosHasMining"] == "Com Sinais de Mineração"
  assert rest_body["biomes"] == [2]
  assert rest_body["startDate"] == "2020-01-01"
  assert rest_body["endDate"] == "2026-12-31"
  assert rest_body["cfem"] == "Não"
  assert rest_body["guiaUtilizacao"] == "Sim"
  assert rest_body["search"] == "850001/2023"

  # Verify Hub HTTP endpoints handle filter-options, filtered WFS download, and filtered stats.
  seen_wfs_params: list[dict[str, Any]] = []
  seen_stats_body: list[dict[str, Any]] = []
  geojson_bytes = _sample_geojson_bytes()

  def _fake_request(self, method, url, **kwargs):
    if "/filters/states" in url:
      return _FakeResponse(json_data=[{"id": 2, "name": "Pará"}, {"id": 1, "name": "São Paulo"}])
    if "/filters/substances" in url:
      return _FakeResponse(json_data=["OURO", "ZINCO", "ZIRCONITA"])
    if "geoserver" in url:
      seen_wfs_params.append(dict(kwargs.get("params") or {}))
      return _FakeResponse(content=geojson_bytes)
    if "/stats/" in url:
      seen_stats_body.append(dict(kwargs.get("json") or {}))
      return _FakeResponse(json_data={"totalProcesses": 42})
    raise AssertionError(f"Unexpected URL: {url}")

  monkeypatch.setattr("inventory.mapbiomas.requests.Session.request", _fake_request)

  handler = make_inventory_hub_handler(workspace_dir=tmp_path)
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
  port = server.server_address[1]
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  base = f"http://127.0.0.1:{port}"

  def _post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
      return json.loads(r.read().decode("utf-8"))

  try:
    opts_states = _post("/api/mapbiomas/monitor/filter-options", {"field": "states"})
    assert opts_states["ok"] is True and opts_states["items"][0] == {"id": 2, "name": "Pará"}

    opts_subs = _post("/api/mapbiomas/monitor/filter-options", {"field": "substances"})
    assert opts_subs["ok"] is True and opts_subs["items"][0] == {"id": "OURO", "name": "OURO"}

    dl = _post(
        "/api/mapbiomas/monitor/download",
        {
            "layer": "mining_processes_filtered",
            "output_format": "geojson",
            "max_features": 50,
            "process_filters": sample_filters,
        },
    )
    assert dl["ok"] is True
    assert seen_wfs_params[0]["typeName"] == "pto:geoserver_filtrada"
    assert seen_wfs_params[0]["viewparams"] == vp
    assert "area_mineracao IS NOT NULL" in seen_wfs_params[0]["CQL_FILTER"]

    st = _post(
        "/api/mapbiomas/monitor/stats",
        {"kind": "processes", "metric": "summary", "filters": sample_filters},
    )
    assert st["ok"] is True and st["stats"]["totalProcesses"] == 42
    assert seen_stats_body[0]["biomes"] == [2]
    assert seen_stats_body[0]["processosMinerariosHasMining"] == "Com Sinais de Mineração"
  finally:
    server.shutdown()
    server.server_close()
