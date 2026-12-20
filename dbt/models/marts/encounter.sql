-- one row per visit
with claims as (
    select
        encounter_id,
        count(*) as claim_count,
        max(case when claim_type <> 'pharmacy' then fhir_total end) as visit_total_cost
    from {{ ref('stg_claim') }} group by encounter_id
)

select
    e.encounter_id, e.patient_id, e.encounter_class, e.status, e.type_code, e.type_text, e.started_at, e.ended_at,
    {{ dbt.datediff('e.started_at', 'e.ended_at', 'minute') }} as minutes,
    e.organization,
    coalesce(c.claim_count, 0) as claim_count,
    c.visit_total_cost
from {{ ref('stg_encounter') }} as e
left join claims as c on c.encounter_id = e.encounter_id
