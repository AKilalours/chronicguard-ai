-- one row per referral; packet referrals have no EHR patient and say so
select
    r.referral_id, r.source, r.ehr_patient_id,
    case when r.ehr_patient_id is null then 'no EHR match' else 'matched by ID' end as ehr_match,
    r.patient_name, r.patient_birth_date, r.insurance_id, r.payer_name, r.referring_npi, r.referring_practice,
    r.diagnosis_codes, r.requested_service, r.signature_present, r.received_on,
    -- empty for a packet dated after the as_of day: the fax packets run to 13 December, the EHR data ends in November
    case when r.received_on <= cast('{{ as_of() }}' as date)
        then {{ dbt.datediff('r.received_on', "cast('" ~ as_of() ~ "' as date)", 'day') }}
    end as days_since_received,
    r.missing_items, r.npi_status, r.wrong_codes, r.prior_auth_need, r.is_complete,
    -- a fax packet has no EHR patient: the clinic is where the fax arrived
    {{ home_clinic('coalesce(r.ehr_patient_id, r.referral_id)') }} as home_clinic
from {{ ref('stg_referral') }} as r
