select
    line_id,
    claim_id,
    patient_id,
    lower(line_type) as line_type,
    case when line_type = 'PAYMENT' then case when method = 'ECHECK' then 'insurer' else 'patient' end end as paid_by,
    {{ money('amount') }} as amount,
    {{ money('payment') }} as payment,
    procedure_code,
    cast(line_at as timestamp) as line_at
from {{ source('raw', 'csv_claim_line') }}
