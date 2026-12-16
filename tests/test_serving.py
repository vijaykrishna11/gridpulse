from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gridpulse import cli, forecast_job, snapshot
from gridpulse.regions import Region
from test_forecast import synthetic

ROOT = Path(__file__).resolve().parents[1]
REGIONS = [
    Region("AAA", "Alpha", "America/New_York", ()),
    Region("BBB", "Bravo", "America/Chicago", ()),
    Region("CCC", "Charlie", "America/Los_Angeles", ()),
]


@pytest.fixture(scope="module")
def snap(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    out = tmp_path_factory.mktemp("fc")
    result = forecast_job.run(synthetic(days=40), holdout_days=7, params={"max_iter": 50})
    forecast_job.write_outputs(
        result, out, {"generated_at": "2026-12-16T00:00:00Z", "github_run_url": "https://x/1"}
    )
    return snapshot.write(out, out / "site" / "snapshot.json", REGIONS)


def test_snapshot_shape(snap: dict[str, Any]) -> None:
    assert [r["code"] for r in snap["regions"]] == ["AAA", "BBB", "CCC"]
    r = snap["regions"][0]
    assert len(r["recent"]) == 7 * 24 and len(r["ahead"]) == 24
    assert all(h["actual_mwh"] is None for h in r["ahead"])
    assert r["benchmark"]["hours_scored"] == 7 * 24
    assert snap["overall"]["hours_scored"] == 3 * 7 * 24
    assert snap["github_run_url"] == "https://x/1"
    json.dumps(snap, allow_nan=False)  # valid JSON: no NaN anywhere


def test_snapshot_region_without_benchmark(snap: dict[str, Any], tmp_path: Path) -> None:
    metrics: dict[str, Any] = {"benchmark": {"overall": {}, "by_region": {}}}
    metrics |= {"holdout_start_utc": "a", "holdout_end_utc": "b"}
    doc = snapshot.build(metrics, {}, {}, REGIONS[:1])
    assert doc["regions"][0]["benchmark"] is None and doc["regions"][0]["recent"] == []


def test_cli_snapshot(tmp_path: Path) -> None:
    out = tmp_path / "fc"
    result = forecast_job.run(synthetic(days=40), holdout_days=7, params={"max_iter": 30})
    forecast_job.write_outputs(result, out, {})
    target = tmp_path / "site" / "data" / "snapshot.json"
    assert cli.main(["snapshot", "--forecast-dir", str(out), "--out", str(target)]) == 0
    doc = json.loads(target.read_text())
    assert len(doc["regions"]) == 20  # the real registry; synthetic codes have no rows
    assert all(r["recent"] == [] for r in doc["regions"])


def _api() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gp_api", ROOT / "serving/vercel/api/index.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_api_endpoints(snap: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api()
    monkeypatch.setattr(api, "fetch_snapshot", lambda: snap)
    client = TestClient(api.app)
    assert client.get("/health").json() == {
        "ok": True,
        "generated_at": "2026-12-16T00:00:00Z",
        "regions": 3,
    }
    bench = client.get("/v1/benchmark").json()
    assert set(bench["by_region"]) == {"AAA", "BBB", "CCC"}
    assert client.get("/v1/regions").json()[1]["code"] == "BBB"
    assert len(client.get("/v1/regions/aaa").json()["ahead"]) == 24
    assert client.get("/v1/regions/ZZZ").status_code == 404


def test_api_root_json_and_html(snap: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api()
    monkeypatch.setattr(api, "fetch_snapshot", lambda: snap)
    client = TestClient(api.app)
    index = client.get("/", headers={"accept": "application/json"})
    assert index.json()["endpoints"][0] == "/health"
    page = client.get("/", headers={"accept": "text/html,application/xhtml+xml"})
    assert page.headers["content-type"].startswith("text/html")
    assert "GridPulse API" in page.text and 'href="/docs"' in page.text


def test_api_unavailable_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api()

    def boom() -> dict[str, Any]:
        raise OSError("offline")

    monkeypatch.setattr(api, "fetch_snapshot", boom)
    assert TestClient(api.app).get("/health").status_code == 503


def test_api_keeps_last_good_snapshot(
    snap: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = _api()
    monkeypatch.setattr(api, "fetch_snapshot", lambda: snap)
    client = TestClient(api.app)
    assert client.get("/health").status_code == 200
    api._cache["at"] = -1e9  # force a refresh that fails

    def boom() -> dict[str, Any]:
        raise OSError("offline")

    monkeypatch.setattr(api, "fetch_snapshot", boom)
    assert client.get("/health").status_code == 200


def test_site_reads_snapshot_path() -> None:
    html = (ROOT / "site/index.html").read_text()
    assert 'fetch("data/snapshot.json"' in html


@pytest.mark.parametrize(
    "url",
    [
        "/health",
        "/api/index?__path=health",
        "/api/index/health",
        "/api/index?__path=v1/regions/aaa",
        "/api/index?__path=",
    ],
)
def test_api_restores_rewritten_path(
    url: str, snap: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = _api()
    monkeypatch.setattr(api, "fetch_snapshot", lambda: snap)
    resp = TestClient(api.app).get(url)
    assert resp.status_code == 200, resp.text
