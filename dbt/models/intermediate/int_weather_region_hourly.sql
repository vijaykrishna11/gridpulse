-- One row per feed x region x UTC hour. Region weather = weight-normalised mean of its points. Weights are renormalised
-- over the points that actually reported a value, so one missing city does not
-- drag the regional average toward zero.
select
    w.feed,
    w.region_code,
    w.hour_utc,
    count(*) as weather_points_reporting,
    {% for v in var('weather_vars') %}
    safe_divide(
        sum(p.weight * w.{{ v }}),
        sum(if(w.{{ v }} is null, 0, p.weight))
    ) as {{ v }}{{ "," if not loop.last }}
    {% endfor %}
from {{ ref('stg_weather_point') }} as w
inner join {{ ref('weather_points') }} as p
    on w.point_key = p.point_key
group by w.feed, w.region_code, w.hour_utc
