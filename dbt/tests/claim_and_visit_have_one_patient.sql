select c.claim_id
from {{ ref('claim') }} as c
inner join {{ ref('encounter') }} as e on e.encounter_id = c.encounter_id
where e.patient_id <> c.patient_id
