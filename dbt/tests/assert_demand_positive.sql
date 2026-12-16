-- Demand is a physical load; zero or negative values are reporting errors.
select region_code, hour_utc, demand_mwh
from {{ ref('fct_demand_hourly') }}
where demand_mwh <= 0
