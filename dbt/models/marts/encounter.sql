{{ config(materialized='incremental', unique_key='encounter_id', incremental_strategy='delete+insert', on_schema_change='fail',
          post_hook=changes_read('encounter')) }}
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
    -- a visit on the day of birth gives the birth date away, so masking needs to know; unknown patient counts as yes
    coalesce(cast(e.started_at as date) = p.birth_date or cast(e.ended_at as date) = p.birth_date, true) as on_birth_day,
    e.organization,
    coalesce(c.claim_count, 0) as claim_count,
    c.visit_total_cost,
    {{ home_clinic('e.patient_id') }} as home_clinic
from {{ ref('stg_encounter') }} as e
left join claims as c on c.encounter_id = e.encounter_id
left join (select distinct patient_id, birth_date from {{ ref('stg_patient') }}) as p on p.patient_id = e.patient_id
{% if is_incremental() %}
where {{ never_read('encounter') }}
    or e.encounter_id in ({{ unread('encounter', 'encounter_id') }})
    or e.patient_id in ({{ unread('encounter', 'patient_id') }} and table_name = 'fhir_patient')
{% endif %}
