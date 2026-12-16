{# Datasets: <target>_<custom>, e.g. gridpulse_staging, gridpulse_marts, gridpulse_ref. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
  {%- if custom_schema_name is none -%}{{ target.schema }}
  {%- else -%}{{ target.schema }}_{{ custom_schema_name | trim }}{%- endif -%}
{%- endmacro %}
