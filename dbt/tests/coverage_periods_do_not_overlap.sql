select a.coverage_id, b.coverage_id as overlaps
from {{ ref('stg_coverage') }} as a
inner join {{ ref('stg_coverage') }} as b
    on b.patient_id = a.patient_id and b.started_at > a.started_at and b.started_at < a.ended_at
