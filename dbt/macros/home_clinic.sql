{# One of four invented clinics, always the same one for the same ID (docs/decisions.md, entry 16). The names are also in policy.yml. #}
{% macro home_clinic(id) -%}
    case
        when {{ id }} is null then null
        when substr(md5({{ id }}), 1, 1) in ('0', '1', '2', '3') then 'Maple Clinic'
        when substr(md5({{ id }}), 1, 1) in ('4', '5', '6', '7') then 'River Clinic'
        when substr(md5({{ id }}), 1, 1) in ('8', '9', 'a', 'b') then 'Hill Clinic'
        else 'Lake Clinic'
    end
{%- endmacro %}
