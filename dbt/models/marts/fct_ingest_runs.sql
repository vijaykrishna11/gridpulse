-- One row per ingest run; every README metric should trace back to a row here.
select
    run_id,
    started_at,
    finished_at,
    timestamp_diff(finished_at, started_at, second) as duration_s,
    github_run_url,
    git_sha,
    json_value(manifest_json, '$.params.start') as range_start,
    json_value(manifest_json, '$.params.end') as range_end,
    safe_cast(json_value(manifest_json, '$.sources.eia930.rows') as int64) as eia_rows,
    safe_cast(json_value(manifest_json, '$.sources.eia930.expected_rows') as int64)
        as eia_expected_rows,
    safe_cast(json_value(manifest_json, '$.sources.eia930.requests') as int64) as eia_requests,
    safe_cast(json_value(manifest_json, '$.sources.eia930.null_values') as int64)
        as eia_null_values,
    safe_cast(json_value(manifest_json, '$.sources.open_meteo_hf.rows') as int64) as weather_rows,
    safe_cast(json_value(manifest_json, '$.sources.open_meteo_hf.requests') as int64)
        as weather_requests,
    json_value(manifest_json, '$.sources.eia930.api_version') as eia_api_version
from {{ source('raw', 'raw_ingest_runs') }}
