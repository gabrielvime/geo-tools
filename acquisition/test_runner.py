"""Runs pytest and exports structured automated test results for the pilot report."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from acquisition.config import write_strict_json


def parse_junit_xml(xml_path: Path) -> list[dict[str, Any]]:
  """Parses a pytest JUnit XML report into a list of strict JSON-safe dicts."""
  tree = ET.parse(xml_path)
  root = tree.getroot()
  results: list[dict[str, Any]] = []
  for tc in root.iter("testcase"):
    classname = tc.attrib.get("classname") or ""
    name = tc.attrib.get("name") or ""
    nodeid = f"{classname}::{name}" if classname else name
    dur = float(tc.attrib.get("time") or 0.0)
    failure = tc.find("failure")
    error = tc.find("error")
    skipped = tc.find("skipped")
    if failure is not None:
      status = "FAIL"
      message = (failure.attrib.get("message") or (failure.text or ""))[:300]
    elif error is not None:
      status = "ERROR"
      message = (error.attrib.get("message") or (error.text or ""))[:300]
    elif skipped is not None:
      status = "SKIP"
      message = (skipped.attrib.get("message") or "")[:300]
    else:
      status = "PASS"
      message = ""
    results.append({
        "nodeid": nodeid,
        "name": name,
        "status": status,
        "duration_s": round(dur, 4),
        "message": message,
    })
  return results


def run_pytest_and_export(
    tests_dir: Path,
    output_json: Path | None = None,
) -> list[dict[str, Any]]:
  """Executes `pytest` on `tests_dir` and returns structured per-test results."""
  with tempfile.TemporaryDirectory() as tmpdir:
    xml_path = Path(tmpdir) / "junit.xml"
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        f"--junitxml={xml_path}",
        str(tests_dir),
    ]
    subprocess.run(cmd, check=False, capture_output=True, text=True)
    if not xml_path.is_file():
      return []
    results = parse_junit_xml(xml_path)
  if output_json is not None:
    write_strict_json(
        output_json,
        {
            "total": len(results),
            "passed": sum(1 for r in results if r["status"] == "PASS"),
            "failed": sum(1 for r in results if r["status"] in ("FAIL", "ERROR")),
            "tests": results,
        },
    )
  return results
