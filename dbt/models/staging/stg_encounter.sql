select
    encounter_id,
    patient_id,
    case class_code
        when 'AMB' then 'ambulatory' when 'EMER' then 'emergency' when 'IMP' then 'inpatient'
        when 'VR' then 'virtual' when 'HH' then 'home' else 'unknown: ' || coalesce(class_code, 'empty')
    end as encounter_class,
    status,
    type_code,
    type_text,
    cast(started_at as timestamp) as started_at,
    cast(ended_at as timestamp) as ended_at,
    organization
from {{ source('raw', 'fhir_encounter') }}
