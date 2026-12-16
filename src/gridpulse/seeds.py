"""Export the region registry as dbt seeds, so the warehouse and code share one source."""

from __future__ import annotations

import csv
import io

from gridpulse.regions import Region

SEED_FILES = ("regions.csv", "weather_points.csv")


def render_seeds(regions: tuple[Region, ...]) -> dict[str, str]:
    reg = io.StringIO()
    w = csv.writer(reg, lineterminator="\n")
    w.writerow(["region_code", "region_name", "timezone"])
    for r in regions:
        w.writerow([r.code, r.name, r.timezone])
    pts = io.StringIO()
    w = csv.writer(pts, lineterminator="\n")
    w.writerow(["region_code", "point_key", "latitude", "longitude", "weight"])
    for r in regions:
        for p in r.points:
            w.writerow([r.code, p.key(r.code), f"{p.lat:.2f}", f"{p.lon:.2f}", f"{p.weight:.2f}"])
    return {"regions.csv": reg.getvalue(), "weather_points.csv": pts.getvalue()}
