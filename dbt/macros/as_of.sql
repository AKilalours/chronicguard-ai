{# The day treated as today. Default: the last day of the data. An environment variable, so dbt need not read the project again. #}
{% macro as_of() %}{{ return(env_var('CHRONICGUARD_AS_OF', '2026-12-01')) }}{% endmacro %}
