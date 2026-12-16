-- Every EIA restatement GridPulse has observed, with its size.
select
    region_code,
    series_type,
    hour_utc,
    revision_kind,
    old_value_mwh,
    new_value_mwh,
    new_value_mwh - old_value_mwh as delta_mwh,
    safe_divide(new_value_mwh - old_value_mwh, old_value_mwh) as delta_pct,
    timestamp_diff(detected_at, hour_utc, hour) as hours_after_period,
    detected_at,
    run_id
from {{ ref('stg_eia930_revisions') }}
