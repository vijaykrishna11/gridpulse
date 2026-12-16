{{ config(severity='warn') }}
-- Hours with demand but no regional weather would be dropped from training.
select region_code, count(*) as hours_missing_weather
from {{ ref('fct_demand_hourly') }}
where demand_mwh is not null and temperature_2m is null
group by region_code
