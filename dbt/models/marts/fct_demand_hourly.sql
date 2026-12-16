-- Grain: one row per region per UTC hour.
-- Joins actual demand (D), EIA's own day-ahead forecast (DF) and forecast weather:
-- plain weather columns are the 'hf' feed, d1_* columns the day-ahead 'pd1' feed.
-- Demand is a physical load, so a reported value <= 0 is a reporting error, not a
-- measurement (seen live: PSCO reported 0 MWh for 60 hours in Dec 2026). Such hours
-- keep the raw figure in demand_reported_mwh, get demand_status = 'nonpositive', and
-- have demand_mwh set to null so no metric or model trains on them.
with demand as (
    select
        region_code,
        hour_utc,
        value_mwh as demand_reported_mwh,
        if(value_mwh > 0, value_mwh, null) as demand_mwh,
        ingested_at
    from {{ ref('stg_eia930') }}
    where series_type = 'D'
),

eia_forecast as (
    select region_code, hour_utc, value_mwh as eia_forecast_mwh
    from {{ ref('stg_eia930') }}
    where series_type = 'DF'
),

keys as (
    select region_code, hour_utc from demand
    union distinct
    select region_code, hour_utc from eia_forecast
)

select
    k.region_code,
    k.hour_utc,
    datetime(k.hour_utc, r.timezone) as hour_local,
    date(k.hour_utc, r.timezone) as date_local,
    extract(hour from datetime(k.hour_utc, r.timezone)) as hour_of_day_local,
    extract(dayofweek from datetime(k.hour_utc, r.timezone)) as day_of_week_local,
    d.demand_reported_mwh,
    d.demand_mwh,
    case
        when d.demand_reported_mwh is null then 'missing'
        when d.demand_mwh is null then 'nonpositive'
        else 'ok'
    end as demand_status,
    f.eia_forecast_mwh,
    f.eia_forecast_mwh - d.demand_mwh as eia_forecast_error_mwh,
    safe_divide(abs(f.eia_forecast_mwh - d.demand_mwh), d.demand_mwh) as eia_abs_pct_error,
    w.weather_points_reporting,
    {% for v in var('weather_vars') %}w.{{ v }},
    {% endfor %}w1.weather_points_reporting as d1_weather_points_reporting,
    {% for v in var('weather_vars') %}w1.{{ v }} as d1_{{ v }},
    {% endfor %}d.ingested_at as demand_ingested_at
from keys as k
inner join {{ ref('dim_region') }} as r
    on k.region_code = r.region_code
left join demand as d
    on k.region_code = d.region_code and k.hour_utc = d.hour_utc
left join eia_forecast as f
    on k.region_code = f.region_code and k.hour_utc = f.hour_utc
left join {{ ref('int_weather_region_hourly') }} as w
    on k.region_code = w.region_code and k.hour_utc = w.hour_utc and w.feed = 'hf'
left join {{ ref('int_weather_region_hourly') }} as w1
    on k.region_code = w1.region_code and k.hour_utc = w1.hour_utc and w1.feed = 'pd1'
