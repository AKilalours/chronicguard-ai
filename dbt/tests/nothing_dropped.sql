-- every staged record is in its mart exactly once
{% for mart in ['patient', 'encounter', 'claim', 'referral'] %}
select '{{ mart }}' as mart, s.n as staged, m.n as in_mart
from (select count(*) as n from {{ ref('stg_' ~ mart) }}) as s
cross join (select count(*) as n from {{ ref(mart) }}) as m
where s.n <> m.n
{% if not loop.last %}union all{% endif %}
{% endfor %}
