{{ config(severity='warn') }}
-- Restatements over 50% are surfaced (warn), not failed: EIA does publish large fixes.
select *
from {{ ref('fct_revisions') }}
where revision_kind = 'changed' and abs(delta_pct) > 0.5
