-- one row per claim, from both sources: FHIR gives the type and the visit's cost, the CSV the payer, diagnosis and balance
select
    coalesce(f.claim_id, c.claim_id) as claim_id,
    coalesce(f.patient_id, c.patient_id) as patient_id,
    coalesce(f.encounter_id, c.encounter_id) as encounter_id,
    case when f.claim_id is null then 'csv only' when c.claim_id is null then 'fhir only' else 'both' end as found_in,
    f.claim_type,
    cast(coalesce(f.billed_from, c.service_at) as timestamp) as billed_at,
    c.payer_id,
    f.payer as fhir_payer_name,
    lower(c.status) as billing_status,
    c.diagnosis_1 as main_diagnosis_code,
    {{ money('f.total_amount') }} as fhir_total,
    {{ money('c.outstanding') }} as outstanding_amount
from {{ source('raw', 'fhir_claim') }} as f
full outer join {{ source('raw', 'csv_claim') }} as c on c.claim_id = f.claim_id
