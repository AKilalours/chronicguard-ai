{# Incremental marts: which IDs were touched since this mart last read the change log (docs/decisions.md, entry 15). #}
{% macro unread(reader, column) -%}
    select {{ column }} from {{ source('raw', 'change_log') }}
    where {{ column }} is not null
        and change_no > (select coalesce(max(change_no), 0) from {{ source('raw', 'change_position') }} where reader = '{{ reader }}')
{%- endmacro %}

{# No position yet: this mart was never built by this method, so every row is computed. #}
{% macro never_read(reader) -%}
    not exists (select 1 from {{ source('raw', 'change_position') }} where reader = '{{ reader }}')
{%- endmacro %}

{# Runs in the same transaction as the mart. Reading the same changes twice would do no harm. #}
{% macro changes_read(reader) -%}
    {{ return(["delete from raw.change_position where reader = '" ~ reader ~ "'",
               "insert into raw.change_position select '" ~ reader ~ "', coalesce(max(change_no), 0) from raw.change_log"]) }}
{%- endmacro %}
