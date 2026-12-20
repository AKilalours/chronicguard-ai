select * from {{ ref('referral') }} where (source = 'simulated') <> (ehr_patient_id is not null)
