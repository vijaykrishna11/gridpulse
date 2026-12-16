from __future__ import annotations

import copy
from typing import Any

import pytest

from gridpulse.regions import RegistryError, load_registry, parse_registry, select_regions

GOOD: dict[str, Any] = {
    "regions": [
        {
            "code": "ERCO",
            "name": "ERCOT",
            "timezone": "America/Chicago",
            "points": [
                {"id": "a", "lat": 29.7, "lon": -95.3, "weight": 0.6},
                {"id": "b", "lat": 32.7, "lon": -96.8, "weight": 0.4},
            ],
        }
    ]
}


def test_packaged_registry_is_valid() -> None:
    regions = load_registry()
    assert len(regions) == 20
    assert len({r.code for r in regions}) == 20
    assert {"CISO", "ERCO", "PJM", "MISO", "NYIS", "ISNE"} <= {r.code for r in regions}


def test_point_keys_are_unique_across_registry() -> None:
    keys = [p.key(r.code) for r in load_registry() for p in r.points]
    assert len(keys) == len(set(keys))


def test_parse_good() -> None:
    (r,) = parse_registry(GOOD)
    assert r.code == "ERCO" and len(r.points) == 2 and r.points[0].key("ERCO") == "ERCO-a"


@pytest.mark.parametrize(
    ("mutate", "msg"),
    [
        (lambda d: d["regions"].append(copy.deepcopy(d["regions"][0])), "duplicate region"),
        (lambda d: d["regions"][0].update(timezone="Mars/Olympus"), "unknown timezone"),
        (lambda d: d["regions"][0]["points"][0].update(weight=0.9), "weights sum"),
        (lambda d: d["regions"][0]["points"][0].update(lat=123), "out of range"),
        (lambda d: d["regions"][0].update(code="erco"), "invalid region code"),
        (lambda d: d["regions"][0].update(points=[]), "at least one"),
        (lambda d: d.update(regions=[]), "non-empty"),
    ],
)
def test_parse_rejects(mutate: Any, msg: str) -> None:
    doc = copy.deepcopy(GOOD)
    mutate(doc)
    with pytest.raises(RegistryError, match=msg):
        parse_registry(doc)


def test_select_regions() -> None:
    regions = load_registry()
    assert select_regions(regions, "all") == regions
    assert [r.code for r in select_regions(regions, "pjm, ERCO")] == ["PJM", "ERCO"]
    with pytest.raises(RegistryError, match="NOPE"):
        select_regions(regions, "ERCO,NOPE")
