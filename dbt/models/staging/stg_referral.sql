select
    referral_id, source, ehr_patient_id, patient_name,
    cast(patient_dob as date) as patient_birth_date,
    insurance_id,
    payer as payer_name,
    referring_npi, referring_practice, diagnosis_codes, requested_service,
    {{ flag('signature_present') }} as signature_present,
    cast(received_on as date) as received_on,
    missing_items, npi_status, wrong_codes,
    prior_auth as prior_auth_need,
    {{ flag('is_complete') }} as is_complete
from {{ source('raw', 'referral') }}
