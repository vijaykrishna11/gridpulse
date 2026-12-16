"""HTTP plumbing: retries, client-side rate limiting and secret redaction.

Clients depend on the small :class:`HttpClient` protocol, never on ``requests``
directly, so every test runs with zero network access.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from gridpulse import __version__

USER_AGENT = f"gridpulse/{__version__} (+https://github.com/vijaykrishna11/gridpulse)"

ParamValue = str | int | float
Params = Sequence[tuple[str, ParamValue]]

_SECRET_PARAM = re.compile(r"(api_key|apikey|key|token)=([^&\s]+)", re.IGNORECASE)


def redact(text: str) -> str:
    """Strip secret query-string values from any text before it is logged or raised."""
    return _SECRET_PARAM.sub(lambda m: f"{m.group(1)}=***", text)


class HttpError(RuntimeError):
    """A request failed after retries. The message is always redacted."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(redact(message))
        self.status = status


class HttpClient(Protocol):
    def get_json(self, url: str, params: Params) -> Any: ...


class RateLimiter:
    """Minimum-interval limiter (thread-safe). Clock and sleep are injectable for tests."""

    def __init__(
        self,
        min_interval_s: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if min_interval_s < 0:
            raise ValueError("min_interval_s must be >= 0")
        self._min_interval = min_interval_s
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None
        self._lock = threading.Lock()

    def wait(self) -> float:
        """Block until the next call is allowed; return seconds slept."""
        with self._lock:
            now = self._clock()
            slept = 0.0
            if self._last is not None:
                remaining = self._min_interval - (now - self._last)
                if remaining > 0:
                    self._sleep(remaining)
                    slept = remaining
                    now = self._clock()
            self._last = now
            return slept


def build_retry(total: int = 5, backoff_factor: float = 1.0) -> Retry:
    return Retry(
        total=total,
        connect=total,
        read=total,
        status=total,
        backoff_factor=backoff_factor,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )


class RequestsHttpClient:
    """Production client: pooled session + urllib3 retries + rate limiting."""

    def __init__(
        self,
        rate_limiter: RateLimiter,
        timeout_s: float = 60.0,
        retry: Retry | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self._limiter = rate_limiter
        self._timeout = timeout_s
        self._session = session or requests.Session()
        adapter = HTTPAdapter(max_retries=retry or build_retry())
        self._session.mount("https://", adapter)
        self._session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})

    def get_json(self, url: str, params: Params) -> Any:
        self._limiter.wait()
        try:
            resp = self._session.get(url, params=list(params), timeout=self._timeout)
        except requests.RequestException as exc:
            raise HttpError(f"GET {url} failed: {type(exc).__name__}: {exc}") from None
        if resp.status_code >= 400:
            body = resp.text[:300].replace("\n", " ")
            raise HttpError(f"GET {url} -> HTTP {resp.status_code}: {body}", resp.status_code)
        try:
            return resp.json()
        except ValueError:
            raise HttpError(f"GET {url} returned non-JSON body") from None


def params_from_mapping(mapping: Mapping[str, ParamValue]) -> list[tuple[str, ParamValue]]:
    return list(mapping.items())
