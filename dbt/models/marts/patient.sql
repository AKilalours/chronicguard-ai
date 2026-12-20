-- one row per EHR patient, with the coverage and visit count as of the as_of day
with visits as (
    select patient_id, count(*) as encounter_count, max(started_at) as last_encounter_at
    from {{ ref('stg_encounter') }} group by patient_id
),

cover as (
    select * from {{ ref('stg_coverage') }}
    where is_insured
        and started_at <= cast('{{ as_of() }}' as timestamp) and ended_at > cast('{{ as_of() }}' as timestamp)
)

select
    p.patient_id, p.first_name, p.last_name, p.birth_date, p.sex, p.address, p.city, p.state, p.postal_code,
    c.insurance_id,
    c.payer_name,
    c.coverage_id is not null as is_insured,
    coalesce(v.encounter_count, 0) as encounter_count,
    v.last_encounter_at,
    coalesce(cast(v.last_encounter_at as date) = p.birth_date, false) as on_birth_day,
    {{ home_clinic('p.patient_id') }} as home_clinic
from {{ ref('stg_patient') }} as p
left join visits as v on v.patient_id = p.patient_id
left join cover as c on c.patient_id = p.patient_id
