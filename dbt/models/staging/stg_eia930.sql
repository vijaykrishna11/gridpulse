-- One row per (region, series, hour). The landing zone overwrites partitions, so
-- duplicates should not exist; QUALIFY is the guard that keeps the newest ingest.
select
    respondent as region_code,
    type as series_type,
    timestamp_trunc(period_utc, hour) as hour_utc,
    value_mwh,
    value_units,
    ingested_at,
    run_id
from {{ source('raw', 'raw_eia930') }}
where type in ('D', 'DF')
qualify row_number() over (
    partition by respondent, type, period_utc
    order by ingested_at desc, run_id desc
) = 1
