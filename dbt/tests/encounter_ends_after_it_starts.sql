select * from {{ ref('encounter') }} where ended_at is null or ended_at < started_at
