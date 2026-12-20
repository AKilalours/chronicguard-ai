select * from {{ ref('referral') }}
where is_complete and (missing_items is not null or wrong_codes is not null or npi_status <> 'registered')
