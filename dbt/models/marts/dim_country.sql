{{
    config(
        materialized='table'
    )
}}

with countries as (
    select * from {{ ref('int_countries__profile') }}
),

-- take the most recent year as the current country profile
latest as (
    select *
    from countries
    qualify row_number() over (
        partition by country_code
        order by reference_year desc
    ) = 1
),

-- most recent year where the energy profile is actually known
latest_known_profile as (
    select
        country_code,
        energy_profile,
        reference_year as energy_profile_year
    from countries
    where energy_profile != 'unknown'
    qualify row_number() over (
        partition by country_code
        order by reference_year desc
    ) = 1
)

select
    l.country_code as country_key,
    l.country_name,
    l.reference_year as profile_year,
    l.population,
    l.gdp_usd,
    l.gdp_per_capita_usd,
    p.energy_profile_year,
    l.co2_per_unit_energy,
    coalesce(p.energy_profile, 'unknown') as energy_profile,

    -- metadata
    current_timestamp() as dbt_updated_at

from latest as l
left join latest_known_profile as p
    on l.country_code = p.country_code
