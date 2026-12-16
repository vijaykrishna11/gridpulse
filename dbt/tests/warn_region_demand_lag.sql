{{ config(severity='warn') }}
-- Source freshness looks at the newest row in the whole table, so one lagging region
-- can hide behind 19 punctual ones. This lists each region whose newest valid demand
-- hour is more than 24 hours old at build time.
select region_code, max(hour_utc) as newest_hour_utc
from {{ ref('fct_demand_hourly') }}
where demand_status = 'ok'
group by region_code
having max(hour_utc) < timestamp_sub(current_timestamp(), interval 24 hour)
