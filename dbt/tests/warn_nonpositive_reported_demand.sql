{{ config(severity='warn') }}
-- Hours where EIA reported demand <= 0. They are nulled in demand_mwh; this test
-- keeps them visible in every build so the count is on record.
select region_code, hour_utc, demand_reported_mwh
from {{ ref('fct_demand_hourly') }}
where demand_status = 'nonpositive'
