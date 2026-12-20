select payer_id, payer_name, lower(payer_kind) as payer_kind from {{ source('raw', 'csv_payer') }}
