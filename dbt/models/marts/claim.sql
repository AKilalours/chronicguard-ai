{{ config(materialized='incremental', unique_key='claim_id', incremental_strategy='delete+insert', on_schema_change='fail',
          post_hook=changes_read('claim')) }}
-- one row per claim; money comes from the claim's own lines (docs/decisions.md, entry 7)
with lines as (
    select
        claim_id,
        sum(case when line_type = 'charge' then amount else 0 end) as charged_amount,
        sum(case when paid_by = 'insurer' then payment else 0 end) as insurer_paid_amount,
        sum(case when paid_by = 'patient' then payment else 0 end) as patient_paid_amount
    from {{ ref('stg_claim_line') }} group by claim_id
)

select
    c.claim_id, c.patient_id, c.encounter_id, c.claim_type, c.billed_at, c.main_diagnosis_code, c.found_in,
    c.payer_id,
    coalesce(p.payer_name, case when c.payer_id is null then 'NO_INSURANCE' end) as payer_name,
    c.payer_id is not null as is_insured,
    coalesce(cast(c.billed_at as date) = b.birth_date, true) as on_birth_day,
    c.billing_status,
    l.charged_amount, l.insurer_paid_amount, l.patient_paid_amount, c.outstanding_amount,
    {{ home_clinic('c.patient_id') }} as home_clinic
from {{ ref('stg_claim') }} as c
left join lines as l on l.claim_id = c.claim_id
left join {{ ref('stg_payer') }} as p on p.payer_id = c.payer_id
left join (select distinct patient_id, birth_date from {{ ref('stg_patient') }}) as b on b.patient_id = c.patient_id
{% if is_incremental() %}
where {{ never_read('claim') }}
    or c.claim_id in ({{ unread('claim', 'claim_id') }})
    or c.patient_id in ({{ unread('claim', 'patient_id') }} and table_name = 'fhir_patient')
    or c.payer_id in ({{ unread('claim', 'payer_id') }} and table_name = 'csv_payer')
{% endif %}
