# ADR-0003: Unit normalization rules

## Status

Accepted

## Context

WFP reports some commodities per kilogram (KG) and others per 50 KG or 90 KG bag; liquids (e.g., cooking oil) are reported in liters or milliliters. Mixing units without normalization produces unrealistic prices (e.g., KES 6,500/kg from an undivided 90 KG bag).

## Decision

Normalize every kept price observation to a canonical unit before aggregation:

- Solids (grains, pulses): `KG`, `1 KG` → ÷ 1; `50 KG` → ÷ 50; `90 KG` → ÷ 90; `100 G`, `G` → ÷ 0.1. Canonical unit string: `"KES/kg"`.
- Liquids (cooking oil): `L`, `1 L` → ÷ 1; `500 ML`, `ML` → ÷ 0.5; `1 ML` → ÷ 0.001. Canonical unit string: `"KES/L"`.

Matching is case-insensitive and whitespace-stripped. Any unit outside this explicit map is logged and dropped. Within any single (county, commodity) group, all kept rows must resolve to the same canonical unit; a mix of weight and volume units for the same county+commodity is a validation error.

## Consequences

- Prices are directly comparable across counties and months.
- The frontend never mixes units in a single trend line; `unit` is stored per commodity in `pulse_data.json`.
- Rare or unmapped units are explicitly dropped with a visible log warning.
