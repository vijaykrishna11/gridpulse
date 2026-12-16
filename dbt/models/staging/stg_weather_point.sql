select
    region as region_code,
    point_key,
    timestamp_trunc(time_utc, hour) as hour_utc,
    {% for v in var('weather_vars') %}{{ v }},
    {% endfor %}ingested_at,
    run_id
from {{ source('raw', 'raw_weather_point') }}
where time_utc is not null
qualify row_number() over (
    partition by point_key, time_utc
    order by ingested_at desc, run_id desc
) = 1
