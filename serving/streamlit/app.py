"""GridPulse dashboard (Streamlit Community Cloud).

Reads the same public snapshot as the API and the static page, so all three
show identical numbers. No secrets.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

import pandas as pd
import streamlit as st

# The forecast workflow commits the snapshot to the `landing` branch (always
# reachable) and also deploys it to GitHub Pages next to the static page.
SNAPSHOT_URL = os.environ.get(
    "SNAPSHOT_URL",
    "https://raw.githubusercontent.com/vijaykrishna11/gridpulse/landing/_site/data/snapshot.json",
)


@st.cache_data(ttl=600)
def load() -> dict[str, Any]:
    if not SNAPSHOT_URL.startswith("https://"):
        raise RuntimeError("SNAPSHOT_URL must be https")
    with urllib.request.urlopen(SNAPSHOT_URL, timeout=10) as resp:  # noqa: S310 - https checked
        doc: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
    return doc


st.set_page_config(page_title="GridPulse", layout="wide")
st.title("GridPulse")
st.caption(
    "Day-ahead demand forecasts for 20 US balancing authorities, scored against "
    "the U.S. EIA's own day-ahead forecast on the same hours."
)

try:
    snap = load()
except Exception as exc:  # pragma: no cover - network
    st.error(f"Snapshot not available yet: {exc}")
    st.stop()

o = snap["overall"]
c1, c2, c3, c4 = st.columns(4)
c1.metric("GridPulse MAPE", f"{o['gridpulse_mape']:.2f}%")
c2.metric("EIA day-ahead MAPE", f"{o['eia_mape']:.2f}%")
c3.metric("Weekly persistence MAPE", f"{o['persistence_mape']:.2f}%")
c4.metric("Region-hours scored", f"{o['hours_scored']:,} of {o['hours_in_holdout']:,}")

regions = {r["code"]: r for r in snap["regions"]}
code = st.selectbox("Region", list(regions), format_func=lambda c: f"{c} · {regions[c]['name']}")
r = regions[code]
frame = pd.DataFrame(r["recent"] + r["ahead"])
if not frame.empty:
    frame["hour_utc"] = pd.to_datetime(frame["hour_utc"])
    frame = frame.set_index("hour_utc").rename(
        columns={"actual_mwh": "Actual", "gridpulse_mwh": "GridPulse", "eia_mwh": "EIA day-ahead"}
    )
    st.line_chart(frame[["Actual", "GridPulse", "EIA day-ahead"]])
    st.caption("MWh per hour, UTC. The last hours with no actual line are the forecast ahead.")

table = pd.DataFrame(
    [
        {
            "region": c,
            "GridPulse MAPE %": (x["benchmark"] or {}).get("gridpulse_mape"),
            "EIA MAPE %": (x["benchmark"] or {}).get("eia_mape"),
            "persistence MAPE %": (x["benchmark"] or {}).get("persistence_mape"),
            "hours scored": (x["benchmark"] or {}).get("hours_scored"),
            "coverage": (x["benchmark"] or {}).get("coverage"),
        }
        for c, x in regions.items()
    ]
)
st.subheader("Holdout accuracy by region")
st.dataframe(table, hide_index=True, use_container_width=True)

st.caption(
    f"Holdout {snap['holdout_start_utc'][:10]} to {snap['holdout_end_utc'][:10]} UTC. "
    f"Generated {snap['generated_at']} by [this Actions run]({snap['github_run_url']}). "
    + " ".join(snap["attribution"])
)
