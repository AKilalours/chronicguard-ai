{# Use the schema names as written (staging, marts), without the target's name in front.
   On Snowflake the full tables go to core, which only the admin role can open; marts there holds secure views only. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ 'core' if target.type == 'snowflake' and custom_schema_name == 'marts' else custom_schema_name or target.schema }}
{%- endmacro %}
