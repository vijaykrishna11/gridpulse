from __future__ import annotations

from typing import Any

import pytest
import requests

from gridpulse.http import HttpError, RateLimiter, RequestsHttpClient, build_retry, redact


def test_redact_hides_keys() -> None:
    s = "GET https://api.eia.gov/v2/x/?api_key=SECRET123&start=2026 failed"
    out = redact(s)
    assert "SECRET123" not in out and "api_key=***" in out and "start=2026" in out


def test_http_error_message_is_redacted() -> None:
    assert "abc" not in str(HttpError("boom ?api_key=abc"))


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def test_rate_limiter_spaces_calls() -> None:
    c = FakeClock()
    rl = RateLimiter(1.0, clock=c.now, sleep=c.sleep)
    assert rl.wait() == 0.0
    c.t += 0.25
    assert rl.wait() == pytest.approx(0.75)
    c.t += 5
    assert rl.wait() == 0.0
    assert c.slept == [pytest.approx(0.75)]


def test_rate_limiter_rejects_negative() -> None:
    with pytest.raises(ValueError, match=">= 0"):
        RateLimiter(-1)


def test_retry_policy() -> None:
    r = build_retry()
    assert r.total == 5 and 429 in r.status_forcelist and 503 in r.status_forcelist
    assert r.respect_retry_after_header


class FakeResp:
    def __init__(self, status: int, body: Any = None, text: str = "") -> None:
        self.status_code = status
        self._body = body
        self.text = text

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeSession(requests.Session):
    def __init__(self, resp: FakeResp | Exception) -> None:
        super().__init__()
        self.resp = resp
        self.seen: list[Any] = []

    def get(self, url: str | bytes, **kw: Any) -> Any:
        self.seen.append((url, kw))
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def _client(resp: FakeResp | Exception) -> tuple[RequestsHttpClient, FakeSession]:
    s = FakeSession(resp)
    return RequestsHttpClient(RateLimiter(0), session=s), s


def test_get_json_ok_sets_user_agent() -> None:
    c, s = _client(FakeResp(200, {"ok": 1}))
    assert c.get_json("https://x/", [("a", 1)]) == {"ok": 1}
    assert str(s.headers["User-Agent"]).startswith("gridpulse/")
    assert s.seen[0][1]["timeout"] == 60.0


def test_get_json_http_error_redacts() -> None:
    c, _ = _client(FakeResp(403, text="bad api_key=LEAKED"))
    with pytest.raises(HttpError) as ei:
        c.get_json("https://x/?api_key=LEAKED", [])
    assert "LEAKED" not in str(ei.value) and ei.value.status == 403


def test_get_json_transport_error_redacts() -> None:
    c, _ = _client(requests.ConnectionError("conn to https://x/?api_key=LEAKED"))
    with pytest.raises(HttpError) as ei:
        c.get_json("https://x/", [])
    assert "LEAKED" not in str(ei.value)
    assert ei.value.__cause__ is None


def test_get_json_non_json() -> None:
    c, _ = _client(FakeResp(200, None))
    with pytest.raises(HttpError, match="non-JSON"):
        c.get_json("https://x/", [])
