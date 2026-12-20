select
    event_id,
    control_id,
    event_type,
    case event_type
        when 'A01' then 'admitted' when 'A03' then 'discharged' when 'A04' then 'registered'
        when 'A08' then 'details updated' when 'A40' then 'records merged' else 'other'
    end as event_name,
    hl7_version, sending_app, mrn, first_name, last_name,
    cast(birth_date as date) as birth_date,
    sex, patient_class, visit_number,
    cast(message_at as timestamp) as message_at,
    cast(admitted_at as timestamp) as admitted_at,
    cast(discharged_at as timestamp) as discharged_at,
    merged_from_mrn
from {{ source('raw', 'adt_event') }}
