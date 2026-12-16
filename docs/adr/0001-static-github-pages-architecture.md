# ADR-0001: Single-file static GitHub Pages architecture

## Status

Accepted

## Context

The dashboard must be a zero-backend static site hosted on GitHub Pages. The frontend needs Leaflet for mapping and Chart.js for the trend line, both available via CDN.

## Decision

Build a single-file `index.html` containing all HTML, CSS, and vanilla ES6 JavaScript. Load Leaflet 1.9.4 (CSS + JS) and Chart.js 4.4.x from CDN with Subresource Integrity (SRI) hashes. No build step, no bundler, no framework. Deploy from `main` branch `/root` via GitHub Pages.

## Consequences

- Zero build complexity; trivially deployable to GitHub Pages.
- External CDN dependency for Leaflet and Chart.js (mitigated by pinned versions + SRI).
- Single file grows large; maintainability is accepted as an MVP trade-off.
- Data (`kenya_counties.geojson`, `pulse_data.json`) lives in `data/` and is fetched at runtime.
