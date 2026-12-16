select
    r.region_code,
    r.region_name,
    r.timezone,
    count(p.point_key) as weather_points
from {{ ref('regions') }} as r
left join {{ ref('weather_points') }} as p
    on r.region_code = p.region_code
group by r.region_code, r.region_name, r.timezone
