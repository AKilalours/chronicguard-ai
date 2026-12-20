{# Raw tables are text. A value that does not fit its type stops the build. #}
{% macro money(column) %}cast({{ column }} as decimal(18, 2)){% endmacro %}
{% macro flag(column) %}case {{ column }} when 'true' then true when 'false' then false end{% endmacro %}
