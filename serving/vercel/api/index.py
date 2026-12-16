"""GridPulse read-only API (FastAPI on Vercel Hobby).

Serves the snapshot that the daily forecast workflow publishes to GitHub Pages.
No database, no credentials: the function only fetches one public JSON file and
caches it in memory for a few minutes.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any
from urllib.parse import parse_qsl, urlencode

from fastapi import FastAPI, HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

# The forecast workflow commits the snapshot to the `landing` branch (always
# reachable) and also deploys it to GitHub Pages next to the static page.
SNAPSHOT_URL = os.environ.get(
    "SNAPSHOT_URL",
    "https://raw.githubusercontent.com/vijaykrishna11/gridpulse/landing/_site/data/snapshot.json",
)
CACHE_SECONDS = 300
_cache: dict[str, Any] = {"at": 0.0, "doc": None}

app = FastAPI(
    title="GridPulse API",
    version="1",
    description="Day-ahead US grid demand forecasts scored against EIA's own forecast.",
)

FUNCTION_PATH = "/api/index"


class RestoreRewrittenPath:
    """Give the router the path the client asked for.

    vercel.json rewrites every request to the one function at /api/index and passes
    the original path as ``__path``. Depending on the runtime the function sees
    either the original path or /api/index, so both cases are handled here.
    """

    def __init__(self, inner: ASGIApp) -> None:
        self.inner = inner

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            raw_query = scope.get("query_string", b"").decode("latin-1")
            query = parse_qsl(raw_query, keep_blank_values=True)
            wanted = next((v for k, v in query if k == "__path"), None)
            path = scope["path"]
            if wanted is not None:
                path = "/" + wanted.lstrip("/")
            elif path == FUNCTION_PATH or path.startswith(FUNCTION_PATH + "/"):
                path = path[len(FUNCTION_PATH) :] or "/"
            if path != scope["path"] or wanted is not None:
                rest = [(k, v) for k, v in query if k != "__path"]
                scope = {
                    **scope,
                    "path": path,
                    "raw_path": path.encode("utf-8"),
                    "query_string": urlencode(rest).encode("latin-1"),
                }
        await self.inner(scope, receive, send)


app.add_middleware(RestoreRewrittenPath)


def fetch_snapshot() -> dict[str, Any]:
    if not SNAPSHOT_URL.startswith("https://"):
        raise RuntimeError("SNAPSHOT_URL must be https")
    with urllib.request.urlopen(SNAPSHOT_URL, timeout=10) as resp:  # noqa: S310 - https checked above
        doc: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
    return doc


def snapshot() -> dict[str, Any]:
    now = time.monotonic()
    if _cache["doc"] is None or now - float(_cache["at"]) > CACHE_SECONDS:
        try:
            _cache["doc"], _cache["at"] = fetch_snapshot(), now
        except Exception as exc:
            if _cache["doc"] is None:
                raise HTTPException(503, "snapshot unavailable") from exc
    doc: dict[str, Any] = _cache["doc"]
    return doc


def _region(code: str) -> dict[str, Any]:
    for r in snapshot()["regions"]:
        if r["code"] == code.upper():
            region: dict[str, Any] = r
            return region
    raise HTTPException(404, f"unknown region {code!r}")


@app.get("/")
def root() -> dict[str, Any]:
    s = snapshot()
    return {
        "service": "gridpulse",
        "generated_at": s["generated_at"],
        "github_run_url": s["github_run_url"],
        "endpoints": ["/health", "/v1/benchmark", "/v1/regions", "/v1/regions/{code}"],
    }


@app.get("/health")
def health() -> dict[str, Any]:
    s = snapshot()
    return {"ok": True, "generated_at": s["generated_at"], "regions": len(s["regions"])}


@app.get("/v1/benchmark")
def benchmark() -> dict[str, Any]:
    s = snapshot()
    return {
        "holdout_start_utc": s["holdout_start_utc"],
        "holdout_end_utc": s["holdout_end_utc"],
        "overall": s["overall"],
        "by_region": {r["code"]: r["benchmark"] for r in s["regions"]},
        "github_run_url": s["github_run_url"],
    }


@app.get("/v1/regions")
def regions() -> list[dict[str, Any]]:
    return [
        {"code": r["code"], "name": r["name"], "timezone": r["timezone"]}
        for r in snapshot()["regions"]
    ]


@app.get("/v1/regions/{code}")
def region(code: str) -> dict[str, Any]:
    r = _region(code)
    return {
        "code": r["code"],
        "name": r["name"],
        "benchmark": r["benchmark"],
        "ahead": r["ahead"],
        "recent": r["recent"],
    }
