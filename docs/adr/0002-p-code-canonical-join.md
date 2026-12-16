# ADR-0002: P-code canonical join

## Status

Accepted

## Context

Boundary geometry uses `ADM1_PCODE` as its county key. WFP price and IPC CSVs from HDX HAPI use `admin1_code` (newer exports) or `admin1_pcode` (older exports). The column name is not stable across exports.

## Decision

Treat `ADM1_PCODE` as the canonical county identifier. At runtime in `build_data.py`, dynamically resolve the HAPI P-code column (`admin1_code` if present, else `admin1_pcode`) and normalize it to `admin1_code`. Join all datasets on this canonical key. Seed all 47 P-codes (`KEN.001`–`KEN.047`) from `kenya_counties.geojson` into `pulse_data.json`, even when a county has no market or IPC data.

## Consequences

- ETL is resilient to HAPI CSV column renames.
- Frontend always keys counties by P-code; never depends on county name for joins.
- Missing data is represented as `null`/empty state, never as a missing county.
