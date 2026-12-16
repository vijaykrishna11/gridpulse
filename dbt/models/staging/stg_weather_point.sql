-- One row per weather feed x point x UTC hour, newest ingest wins.
-- feed 'hf':  Open-Meteo historical forecast (short lead time, stitched model runs).
-- feed 'pd1': Open-Meteo previous runs, *_previous_day1 (issued about a day ahead,
--             the lead time that matches EIA's day-ahead forecast).
{% set feeds = [('hf', 'raw_weather_point'), ('pd1', 'raw_weather_point_pd1')] %}
with unioned as (
    {% for feed, table in feeds %}
    select
        '{{ feed }}' as feed,
        region as region_code,
        point_key,
        timestamp_trunc(time_utc, hour) as hour_utc,
        {% for v in var('weather_vars') %}{{ v }},
        {% endfor %}ingested_at,
        run_id
    from {{ source('raw', table) }}
    where time_utc is not null
    {{ "union all" if not loop.last }}
    {% endfor %}
)

select *
from unioned
qualify row_number() over (
    partition by feed, point_key, hour_utc
    order by ingested_at desc, run_id desc
) = 1
