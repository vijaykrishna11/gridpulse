-- One row per UTC hour spanned by the data. Region-local calendar fields live on
-- the fact table because they depend on each region's time zone.
with bounds as (
    select min(hour_utc) as lo, max(hour_utc) as hi
    from {{ ref('stg_eia930') }}
)
select
    hour_utc,
    date(hour_utc) as date_utc,
    extract(hour from hour_utc) as hour_of_day_utc,
    extract(dayofweek from hour_utc) as day_of_week_utc
from bounds,
    unnest(generate_timestamp_array(bounds.lo, bounds.hi, interval 1 hour)) as hour_utc
