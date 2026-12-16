{{ config(severity='warn') }}
-- Hours more than 3x or under 1/3 of the region's median demand: likely bad data.
with med as (
    select region_code, approx_quantiles(demand_mwh, 2)[offset(1)] as median_mwh
    from {{ ref('fct_demand_hourly') }}
    where demand_mwh is not null
    group by region_code
)
select f.region_code, f.hour_utc, f.demand_mwh, m.median_mwh
from {{ ref('fct_demand_hourly') }} as f
inner join med as m on f.region_code = m.region_code
where f.demand_mwh > 3 * m.median_mwh or f.demand_mwh < m.median_mwh / 3
