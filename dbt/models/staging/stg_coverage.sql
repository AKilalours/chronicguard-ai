-- one row per patient and coverage period; the end is not part of the period
select
    v.patient_id || '/' || v.started_at as coverage_id,
    v.patient_id,
    v.payer_id,
    p.payer_name,
    v.member_id as insurance_id,
    cast(v.started_at as timestamp) as started_at,
    cast(v.ended_at as timestamp) as ended_at,
    v.payer_id is not null and coalesce(p.payer_kind, '') <> 'NO_INSURANCE' as is_insured
from {{ source('raw', 'csv_coverage') }} as v
left join {{ source('raw', 'csv_payer') }} as p on p.payer_id = v.payer_id
