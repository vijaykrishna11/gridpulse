"""EIA API v2 client for the EIA-930 hourly region data route.

EIA's public docs do not document this route's facets or type codes, so the
constants below are *assumptions*. ``gridpulse verify-eia-route`` checks them
against the live route metadata before any ingested row is trusted.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from gridpulse.http import HttpClient, HttpError, ParamValue
from gridpulse.timeutil import parse_eia_period, to_iso_z

EIA_BASE_URL = "https://api.eia.gov/v2"
REGION_DATA_ROUTE = "electricity/rto/region-data"
FREQUENCY = "hourly"  # UTC hours; "local-hourly" also exists per route metadata (to verify)
DATA_COLUMN = "value"
EXPECTED_TYPES = ("D", "DF")  # demand, day-ahead demand forecast
EXPECTED_UNITS = "megawatthours"
MAX_PAGE = 5000  # documented API v2 row limit per request


class EiaContractError(RuntimeError):
    """The live API does not match the assumed contract."""


@dataclass(frozen=True)
class EiaRow:
    period_utc: str
    respondent: str
    respondent_name: str
    type: str
    type_name: str
    value_mwh: float | None
    value_units: str

    def key(self) -> tuple[str, str, str]:
        return (self.respondent, self.type, self.period_utc)

    def to_record(self) -> dict[str, Any]:
        return {
            "period_utc": self.period_utc,
            "respondent": self.respondent,
            "respondent_name": self.respondent_name,
            "type": self.type,
            "type_name": self.type_name,
            "value_mwh": self.value_mwh,
            "value_units": self.value_units,
        }


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise EiaContractError(f"non-numeric value {value!r}") from exc


def parse_row(raw: dict[str, Any]) -> EiaRow:
    try:
        period = parse_eia_period(str(raw["period"]))
        return EiaRow(
            period_utc=to_iso_z(period),
            respondent=str(raw["respondent"]),
            respondent_name=str(raw.get("respondent-name", "")),
            type=str(raw["type"]),
            type_name=str(raw.get("type-name", "")),
            value_mwh=_to_float(raw.get("value")),
            value_units=str(raw.get("value-units", "")),
        )
    except KeyError as exc:
        raise EiaContractError(f"row missing field {exc}: {raw!r}") from exc
    except ValueError as exc:
        raise EiaContractError(f"bad period in row {raw!r}") from exc


def _response(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise EiaContractError("payload is not a JSON object")
    if "error" in payload:
        raise EiaContractError(f"API error: {payload['error']}")
    resp = payload.get("response")
    if not isinstance(resp, dict):
        raise EiaContractError("payload has no 'response' object")
    return resp


class EiaClient:
    def __init__(self, http: HttpClient, api_key: str, base_url: str = EIA_BASE_URL) -> None:
        if not api_key:
            raise ValueError("EIA API key is empty (set EIA_API_KEY)")
        self._http = http
        self._key = api_key
        self._base = base_url.rstrip("/")
        self.last_api_version: str | None = None

    def _get(self, path: str, params: Sequence[tuple[str, ParamValue]]) -> dict[str, Any]:
        url = f"{self._base}/{path.strip('/')}/"
        payload = self._http.get_json(url, [("api_key", self._key), *params])
        if isinstance(payload, dict) and isinstance(payload.get("apiVersion"), str):
            self.last_api_version = payload["apiVersion"]
        return _response(payload)

    def route_metadata(self) -> dict[str, Any]:
        return self._get(REGION_DATA_ROUTE, [])

    def facet_values(self, facet: str) -> list[dict[str, Any]]:
        resp = self._get(f"{REGION_DATA_ROUTE}/facet/{facet}", [])
        facets = resp.get("facets")
        if not isinstance(facets, list):
            raise EiaContractError(f"facet/{facet} response has no 'facets' list")
        return [f for f in facets if isinstance(f, dict)]

    def iter_region_data(
        self,
        respondents: Sequence[str],
        types: Sequence[str],
        start: date,
        end: date,
        page_size: int = MAX_PAGE,
    ) -> Iterator[EiaRow]:
        """Yield every hourly row in ``[start 00:00, end 23:00]`` UTC, paging by offset.

        Paging uses a total sort order so offsets are stable across pages.
        """
        if not 1 <= page_size <= MAX_PAGE:
            raise ValueError(f"page_size must be in 1..{MAX_PAGE}")
        base: list[tuple[str, ParamValue]] = [
            ("frequency", FREQUENCY),
            ("data[0]", DATA_COLUMN),
            ("start", f"{start.isoformat()}T00"),
            ("end", f"{end.isoformat()}T23"),
            ("sort[0][column]", "period"),
            ("sort[0][direction]", "asc"),
            ("sort[1][column]", "respondent"),
            ("sort[1][direction]", "asc"),
            ("sort[2][column]", "type"),
            ("sort[2][direction]", "asc"),
        ]
        base += [("facets[respondent][]", r) for r in respondents]
        base += [("facets[type][]", t) for t in types]
        offset = 0
        while True:
            resp = self._get(
                f"{REGION_DATA_ROUTE}/data",
                [*base, ("offset", offset), ("length", page_size)],
            )
            data = resp.get("data")
            if not isinstance(data, list):
                raise EiaContractError("data response has no 'data' list")
            try:
                total = int(resp.get("total", 0))
            except (TypeError, ValueError) as exc:
                raise EiaContractError(f"bad 'total' {resp.get('total')!r}") from exc
            for raw in data:
                yield parse_row(raw)
            offset += len(data)
            if not data or offset >= total:
                return


__all__ = [
    "EXPECTED_TYPES",
    "EXPECTED_UNITS",
    "EiaClient",
    "EiaContractError",
    "EiaRow",
    "HttpError",
    "parse_row",
]
