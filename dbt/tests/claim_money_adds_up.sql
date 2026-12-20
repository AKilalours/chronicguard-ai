-- what was charged is what insurer and patient paid plus what is still open, to the cent per line
select * from {{ ref('claim') }}
where charged_amount < 0 or insurer_paid_amount < 0 or patient_paid_amount < 0
    or abs(charged_amount - insurer_paid_amount - patient_paid_amount - outstanding_amount) > 0.01
