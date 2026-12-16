# Glossary — Kenya County Market & Food Security Pulse

Canonical terms and invariants for the project. This document contains no implementation details.

## County

A first-level administrative division of Kenya, one of 47 counties identified by a P-code `KEN.001` through `KEN.047` (e.g., `KEN.001` = Mombasa, `KEN.047` = Nairobi). Each county has an English name (`ADM1_EN`) and a polygon geometry.

## P-code

The OCHA Common Operational Dataset administrative code used as the canonical join key between boundary geometry, WFP price observations, and IPC food-security assessments. On boundaries it is `ADM1_PCODE`; on HAPI CSVs it is `admin1_code` (newer exports) or `admin1_pcode` (older exports). All 47 counties are always seeded, even when no market or food-security data exists for a given county.

## WFP retail food price

A market-level price observation from the UN World Food Programme (WFP) Vulnerability Analysis and Mapping (VAM) data, published via HDX HAPI. Relevant prices are strictly `price_type == "Retail"` and `price_flag == "actual"` (forecasts and wholesale prices are excluded). Prices are reported in various units (KG, 50 KG, 90 KG, L, etc.) and are normalized to a canonical unit of 1 KG for solids ("KES/kg") or 1 L for liquids ("KES/L") before aggregation. The dashboard tracks seven canonical staple commodities selected by county coverage: Sugar, Wheat flour, Milk (cow, pasteurized), Maize (white, dry), Beans, Oil (vegetable, fortified), and Maize flour (white).

## IPC

The Integrated Food Security Phase Classification, a standardized scale for acute food insecurity. The dashboard uses county-level (`admin_level == 1`) assessments focused on Phase 3+ (Crisis or worse), for both the latest current period (`ipc_type == "current"`) and the active first projection period (`ipc_type == "first projection"`). Each is validated to a single shared reference period across counties. Counties without an IPC assessment for a given type render an empty state rather than inventing a value.

## Phase 3+

IPC phases 3, 4, and 5 (Crisis, Emergency, Catastrophe/Famine), aggregated together as the primary food-security signal. `phase_3_plus_pop` is the number of people in Phase 3+; `phase_3_plus_pct` is that population as a percentage of the analyzed population.

## Drought-stressed

A county is considered drought-stressed when its 3-month CHIRPS rainfall anomaly falls below 80% of normal, indicating significant moisture deficit relative to the long-term average for that period.

## pulse_data.json

The aggregated data contract (`data/pulse_data.json`) consumed by the frontend. It contains `metadata` and a `counties` map keyed by P-code. Each county entry includes `pcode`, `name`, optional `ipc` (`{current: {period, phase_3_plus_pop, phase_3_plus_pct}|null, projection: {period, phase_3_plus_pop, phase_3_plus_pct}|null}`), optional `markets` (WFP market names), and optional `commodities` (per-commodity unit, latest price, 3-month and 12-month change, 18-month price history).

## kenya_counties.geojson

The simplified Admin 1 boundary GeoJSON (`data/kenya_counties.geojson`) containing exactly 47 features, keyed by `ADM1_PCODE`, with geometries simplified to stay under 200 KB.

## Empty state

The rendering mode for a county that has no WFP market price data and/or no IPC assessment. Prices show "No WFP market data"; IPC shows "No IPC data". Empty states never break the UI or leave blank map regions.

## HDX HAPI

The UN OCHA Humanitarian Data Exchange Humanitarian API, the source of WFP retail food prices and IPC food-security CSVs for Kenya.

## Rainfall anomaly

CHIRPS subnational rainfall indicators from HDX HAPI (CC BY — CHC UCSB & WFP). Each county has a 1-month rainfall anomaly (`r1q`) and 3-month rainfall anomaly (`r3q`), expressed as a percentage of normal (100% = normal). Data is reported at dekadal (10-day) intervals with a version column (forecast/prelim/final). The dashboard displays the 3-month anomaly at the latest dekad; values below 80% indicate drought stress.

## Choropleth

A thematic map in which each county polygon is colored according to a data value (retail price KES/kg, 3-month price change %, or IPC Phase 3+ %). Counties with no data for the active layer render in a neutral empty-state style.

## National median price

The median of latest retail prices across all counties that have price data for the selected commodity. Used as a dashed reference line on the county trend chart and as a KPI in the national strip.

## Top movers

The five counties with the largest 3-month price increase (`change_3m_pct`) for the selected commodity, excluding counties with null change values.

## SRI

Subresource Integrity — a cryptographic hash (`sha384-<base64>`) pinned on external `<script>` and `<link>` tags so the browser refuses to load a CDN resource whose content has changed.
