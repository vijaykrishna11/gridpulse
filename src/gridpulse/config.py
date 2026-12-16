"""Runtime configuration from the environment. Secrets are never logged."""

from __future__ import annotations

import os


class ConfigError(RuntimeError):
    pass


def eia_api_key() -> str:
    key = os.environ.get("EIA_API_KEY", "").strip()
    if not key:
        raise ConfigError(
            "EIA_API_KEY is not set. In CI it comes from the repo secret of the same name; "
            "locally, export it in your shell (never commit it)."
        )
    return key


def float_env(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
