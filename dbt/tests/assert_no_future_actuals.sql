-- Actual demand (D) cannot exist for hours that have not happened yet.
select region_code, hour_utc
from {{ ref('fct_demand_hourly') }}
where demand_mwh is not null
  and hour_utc > timestamp_add(current_timestamp(), interval 1 hour)
