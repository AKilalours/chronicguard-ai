-- a visit, claim or referral shown at another clinic than its patient would cross the row limit
select r.patient_id
from (
    select patient_id, home_clinic from {{ ref('encounter') }}
    union all select patient_id, home_clinic from {{ ref('claim') }}
    union all select ehr_patient_id, home_clinic from {{ ref('referral') }}
) as r
inner join {{ ref('patient') }} as p on p.patient_id = r.patient_id
where r.home_clinic <> p.home_clinic
