select
    respondent as region_code,
    type as series_type,
    timestamp_trunc(period_utc, hour) as hour_utc,
    kind as revision_kind,
    old_value_mwh,
    new_value_mwh,
    detected_at,
    run_id
from {{ source('raw', 'raw_eia930_revisions') }}
where kind in ('changed', 'added', 'removed')
