# ADR-0004: IPC normalization rules

## Status

Accepted

## Context

HDX HAPI food-security CSVs contain IPC phase rows per admin level, phase, type, and reference period. The dashboard needs county-level current acute food insecurity (Phase 3+).

## Decision

Filter IPC data to `admin_level == 1`, `ipc_type == "current"`. For each county, take the latest `reference_period_start`. Compute `phase_3_plus_pop` as the sum of `population_in_phase` for the explicit `ipc_phase == "3+"` row if present; otherwise sum `population_in_phase` across `ipc_phase in ["3", "4", "5"]` (never sum "3+" together with "3"/"4"/"5", which would double-count). Compute `phase_3_plus_pct` as `(phase_3_plus_pop / analyzed_pop) * 100`, rounded to 1 decimal, where `analyzed_pop` comes from the "all"/total analyzed-population row for the same period, falling back to the sum of all phases present for that period if no "all" row exists. Counties with no IPC rows get `ipc: null`.

## Consequences

- IPC values are population-weighted percentages, not sums of raw fractions.
- Each county keeps its own latest assessment period; no forced global alignment.
- Missing IPC is an explicit empty state, not a zero value.
