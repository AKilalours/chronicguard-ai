select
    patient_id, first_name, last_name, cast(birth_date as date) as birth_date, sex, address, city, state, postal_code
from {{ source('raw', 'fhir_patient') }}
