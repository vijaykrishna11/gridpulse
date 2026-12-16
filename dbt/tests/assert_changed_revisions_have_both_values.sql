select *
from {{ ref('fct_revisions') }}
where revision_kind = 'changed'
  and (old_value_mwh is null and new_value_mwh is null)
