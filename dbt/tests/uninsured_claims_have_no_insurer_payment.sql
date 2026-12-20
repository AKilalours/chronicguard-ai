select * from {{ ref('claim') }} where not is_insured and insurer_paid_amount > 0
