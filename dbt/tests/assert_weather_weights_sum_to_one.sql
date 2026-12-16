select region_code, sum(weight) as total
from {{ ref('weather_points') }}
group by region_code
having abs(sum(weight) - 1.0) > 0.000001
