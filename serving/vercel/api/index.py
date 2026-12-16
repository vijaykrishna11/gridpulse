"""GridPulse read-only API (FastAPI on Vercel Hobby).

Serves the snapshot that the daily forecast workflow publishes to GitHub Pages.
No database, no credentials: the function only fetches one public JSON file and
caches it in memory for a few minutes.
"""

from __future__ import annotations

import html
import json
import os
import time
import urllib.request
from typing import Any
from urllib.parse import parse_qsl, urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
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


ENDPOINTS = ["/health", "/v1/benchmark", "/v1/regions", "/v1/regions/{code}"]
PAGE_URL = "https://vijaykrishna11.github.io/gridpulse/"
DASHBOARD_URL = "https://vijay-gridpulse.streamlit.app"


def _home_html(s: dict[str, Any]) -> str:
    """A short page for people who open the API address in a browser."""
    o = s["overall"]
    esc = html.escape
    run = esc(str(s["github_run_url"]), quote=True)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GridPulse API</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem}}
code{{background:#f2f2f2;padding:0 .25rem}}</style></head><body>
<h1>GridPulse API</h1>
<p>This address serves GridPulse's results as data for programs. For a readable view,
open the <a href="{PAGE_URL}">web page</a> or the <a href="{DASHBOARD_URL}">dashboard</a>.</p>
<p>Latest results: GridPulse's day-ahead forecast was off by
<b>{float(o["gridpulse_mape"]):.2f}%</b> on average, EIA's own forecast by
<b>{float(o["eia_mape"]):.2f}%</b>
(<a href="{run}">source run</a>, generated {esc(str(s["generated_at"]))}).</p>
<h2>Try it</h2>
<ul>
<li><a href="/docs">Interactive docs</a></li>
<li><a href="/health"><code>/health</code></a></li>
<li><a href="/v1/benchmark"><code>/v1/benchmark</code></a></li>
<li><a href="/v1/regions"><code>/v1/regions</code></a></li>
<li><a href="/v1/regions/ERCO"><code>/v1/regions/ERCO</code></a></li>
</ul></body></html>"""


@app.get("/", response_model=None)
def root(request: Request) -> Response:
    """JSON index for programs; a short readable page for browsers."""
    s = snapshot()
    if "text/html" in request.headers.get("accept", ""):
        return HTMLResponse(_home_html(s))
    return JSONResponse(
        {
            "service": "gridpulse",
            "generated_at": s["generated_at"],
            "github_run_url": s["github_run_url"],
            "endpoints": ENDPOINTS,
        }
    )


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
