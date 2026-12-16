# Master Plan: Kenya County Market & Food Security Pulse

## 1. Project Overview & Architecture

Build a static, zero-backend interactive web application hosted on **GitHub Pages** that monitors sub-national staple food prices and acute food insecurity across Kenya's 47 counties (`KEN.001` – `KEN.047`).

* **Runtime Architecture:** Pure static frontend (`HTML5` + `CSS` + vanilla ES6 `JavaScript`) loading pre-aggregated JSON and simplified GeoJSON files. No server, database, or bundler required.
* **Data Pipeline (ETL):** A Python script executed via **GitHub Actions** on a weekly cron schedule downloads live standardized CSVs from the **UN OCHA Humanitarian Data Exchange (HDX HAPI)**, joins them via OCHA Common Operational Dataset P-codes (`admin1_pcode` $\leftrightarrow$ `ADM1_PCODE`), and commits compact JSON artifacts (`< 300 KB`) back to the repository.

---

## 2. Exact Data Sources & Verified Schemas

### Source A: Admin 1 County Boundaries (Static Geometry)

* **HDX Dataset:** Kenya - Subnational Administrative Boundaries (`cod-ab-ken`)
* **Direct Resource URL:** `https://data.humdata.org/dataset/2c0b7571-4bef-4347-9b81-b2174c13f9ef/resource/674ea496-5451-4312-bcab-8aa95fa3f36c/download/ken_admin_boundaries.geojson.zip`
* **Archive Contents & Shape:**
  * The `.zip` archive (\~6.6 MB) contains multiple boundary levels (`admin0`, `admin1`, `admin2`). Extract **only the Admin 1 (47 counties) GeoJSON** file (typically named `ken_admin1.geojson` or `ken_admbnda_adm1_iebc_20191031.geojson`—inspect the zip archive programmatically in Python to select the file with `47` features).
  * **Coordinate Reference System:** `EPSG:4326` (WGS84).
  * **Feature Properties Schema:**
    * `ADM1_PCODE` (string): Primary join key, format `"KEN.001"` through `"KEN.047"` (e.g., `"KEN.001"` = Mombasa, `"KEN.047"` = Nairobi).
    * `ADM1_EN` (string): English county name (e.g., `"Mombasa"`, `"Turkana"`, `"Nairobi"`).
    * `ADM0_PCODE` (string): `"KEN"`.
* **Optimization Requirement:** Simplify polygon geometries using `shapely` (`tolerance=0.005`, `preserve_topology=True`) and strip unused property columns so the final `data/kenya_counties.geojson` is **`< 200 KB`**.

---

### Source B: WFP Retail Food Prices (`hdx_hapi_food_price_ken.csv`)

* **HDX Dataset:** HDX HAPI Data for Kenya (`hdx-hapi-ken`) — Food Prices & Market Monitor

* **Direct CSV URL:** `https://data.humdata.org/dataset/3ba4208a-4e5e-4bdd-926c-665e5ab9b7a9/resource/ed87b64b-bd36-4f80-b7bc-1e4a3c018ef1/download/hdx_hapi_food_price_ken.csv`

* **File Size & Shape:** \~3.5 MB CSV, updated monthly/daily via WFP VAM.

* **Verified HAPI `food_price` Column Schema:**

  | Column Name | Type | Description / Example Values |
  | :--- | :--- | :--- |
  | `location_code` | string | `"KEN"` |
  | `has_hrp` | boolean | `False` |
  | `in_gho` | boolean | `True` |
  | `provider_admin1_name` | string | Raw source admin1 string |
  | `provider_admin2_name` | string | Raw source admin2 string |
  | `admin1_code` | string | Standardized P-code (`"KEN.001"` – `"KEN.047"`) or empty for national rows |
  | `admin1_name` | string | Standardized OCHA Admin 1 name |
  | `admin2_code` | string | Standardized Admin 2 P-code (`"KEN.001.001"`) |
  | `admin2_name` | string | Standardized Admin 2 name |
  | `admin_level` | int | `0`, `1`, or `2` |
  | `market_code` | string | WFP market identifier |
  | `market_name` | string | e.g., `"Lodwar (Turkana)"`, `"Nairobi"`, `"Garissa"` |
  | `lat` / `lon` | float | Market coordinates |
  | `commodity_category` | string | e.g., `"cereals and tubers"`, `"pulses and nuts"` |
  | `commodity_code` | string | WFP commodity code |
  | `commodity_name` | string | e.g., `"Maize (white)"`, `"Beans (dry)"`, `"Rice"` |
  | `unit` | string | e.g., `"KG"`, `"90 KG"`, `"1 L"` |
  | `price_flag` | string | `"actual"` or `"forecast"` |
  | `price_type` | string | `"Retail"` or `"Wholesale"` |
  | `currency_code` | string | `"KES"` |
  | `price` | float | Numeric price in KES |
  | `reference_period_start` | date | ISO date `YYYY-MM-DD` (start of reporting month) |
  | `reference_period_end` | date | ISO date `YYYY-MM-DD` |

* **Data Hygiene & Normalization Rules (CRITICAL):**

  1. **P-Code Column Check:** Newer HAPI CSV exports name the P-code column `admin1_code` (while older HAPI specs used `admin1_pcode`). Inspect `df.columns` dynamically in Python and normalize to `admin1_code`.
  2. **Unit Standardization:** WFP reports some maize observations per `"KG"` and others per `"90 KG"` bag. Normalize all prices to **1 KG** (`price / 90.0` when `unit == "90 KG"`, `price / 50.0` when `unit == "50 KG"`, etc.) before aggregating!
  3. **Filtering:** Filter strictly to `price_type == "Retail"`, `price_flag == "actual"`, and `admin1_code.notna()`.
  4. **Coverage Reality:** WFP monitors markets primarily in ASAL (Arid and Semi-Arid Lands), refugee-hosting, and major urban counties (\~15–22 of the 47 counties). Counties without WFP markets must gracefully render as `"No WFP market data"` without breaking the UI.

---

### Source C: IPC Acute Food Insecurity (`hdx_hapi_food_security_ken.csv`)

* **HDX Dataset:** HDX HAPI Data for Kenya (`hdx-hapi-ken`) — Food Security (IPC)

* **Direct CSV URL:** `https://data.humdata.org/dataset/3ba4208a-4e5e-4bdd-926c-665e5ab9b7a9/resource/b6dcf880-7939-49a5-bcb7-e51ae8dc8b0e/download/hdx_hapi_food_security_ken.csv`

* **File Size & Shape:** \~382 KB CSV.

* **Verified HAPI `food_security` Column Schema:**

  | Column Name | Type | Description / Example Values |
  | :--- | :--- | :--- |
  | `location_code` | string | `"KEN"` |
  | `admin1_code` | string | `"KEN.001"` – `"KEN.047"` (empty when `admin_level == 0`) |
  | `admin1_name` | string | Standardized county name |
  | `admin_level` | int | `0` (national), `1` (county), or `2` (sub-county) |
  | `ipc_phase` | string | `"all"`, `"1"`, `"2"`, `"3"`, `"4"`, `"5"`, `"3+"` |
  | `ipc_type` | string | `"current"`, `"first projection"`, `"second projection"` |
  | `population_in_phase` | int | Number of people in that IPC phase |
  | `population_fraction_in_phase` | float | Share (`0.0` to `1.0`) of analyzed population in phase |
  | `reference_period_start` | date | ISO date `YYYY-MM-DD` |
  | `reference_period_end` | date | ISO date `YYYY-MM-DD` |

* **Filtering Rules:** Filter to `admin_level == 1`, `ipc_type == "current"`, and `ipc_phase == "3+"` (Crisis or worse), selecting the latest `reference_period_start` per `admin1_code`.

---

## 3. Repository Structure

```text
kenya-food-pulse/
├── .github/
│   └── workflows/
│       └── update_data.yml        # Weekly cron + manual dispatch ETL workflow
├── scripts/
│   ├── init_boundaries.py         # One-time script to extract & simplify Admin 1 GeoJSON
│   └── build_data.py              # Weekly ETL script generating data/pulse_data.json
├── data/
│   ├── kenya_counties.geojson     # Simplified 47-county GeoJSON (< 200 KB)
│   └── pulse_data.json            # Aggregated market prices + IPC food security (< 150 KB)
├── index.html                     # Single-file responsive dashboard (Map + Charts + Controls)
├── requirements.txt               # pandas, geopandas, shapely, requests
└── README.md                      # Documentation, data attribution, and methodology
```

---

## 4. Output Data Contract (`data/pulse_data.json`)

The ETL script `scripts/build_data.py` must generate `data/pulse_data.json` adhering strictly to this schema so the frontend remains decoupled from CSV quirks:

```json
{
  "metadata": {
    "generated_at_utc": "2026-12-16T15:00:00Z",
    "commodities": ["Maize (white)", "Beans (dry)", "Rice"],
    "latest_price_month": "2026-11",
    "latest_ipc_period": "2026-07-01 to 2026-10-31"
  },
  "counties": {
    "KEN.023": {
      "pcode": "KEN.023",
      "name": "Turkana",
      "ipc": {
        "phase_3_plus_pop": 412500,
        "phase_3_plus_pct": 42.0,
        "period": "2026-07-01 to 2026-10-31"
      },
      "markets": ["Lodwar (Turkana)", "Kakuma"],
      "commodities": {
        "Maize (white)": {
          "unit": "1 KG",
          "latest_kes": 78.5,
          "change_3m_pct": 12.4,
          "change_12m_pct": 18.9,
          "history": [
            { "date": "2025-12", "price": 66.0 },
            { "date": "2026-01", "price": 68.2 }
          ]
        }
      }
    }
  }
}
```

---

## 5. Step-by-Step Implementation Tasks for the Coding Agent

### Task 1: Environment & Boundary Preparation (`scripts/init_boundaries.py`)

1. Download `ken_admin_boundaries.geojson.zip` into a temporary directory.
2. Inspect all `.geojson` files inside the zip archive and load the one containing `47` features (`ADM1_PCODE` present).
3. Keep only `["ADM1_PCODE", "ADM1_EN", "geometry"]`.
4. Simplify geometries with `gdf["geometry"] = gdf["geometry"].simplify(tolerance=0.005, preserve_topology=True)`.
5. Save to `data/kenya_counties.geojson` and verify file size is `< 250 KB`.

### Task 2: Weekly ETL Pipeline (`scripts/build_data.py`)

1. Fetch `hdx_hapi_food_price_ken.csv` and `hdx_hapi_food_security_ken.csv` with `requests` (include a descriptive `User-Agent` header) and load into `pandas`.
2. **Dynamic Column Resolution:** Support both `admin1_code` and `admin1_pcode` column names (`pcode_col = "admin1_code" if "admin1_code" in df.columns else "admin1_pcode"`).
3. **Price Normalization:**
   * Filter `price_type == "Retail"` and `price_flag == "actual"`.
   * Normalize units (`"90 KG"` $\rightarrow \div 90$, `"50 KG"` $\rightarrow \div 50$, `"1 KG"` / `"KG"` $\rightarrow \div 1$). Drop rows with unconvertible/non-weight units if filtering to grains/pulses.
   * Select the top 3–4 staple commodities with the broadest county coverage (e.g., `Maize (white)`, `Beans (dry)`, `Rice`, `Sorghum`).
   * Group by `[pcode_col, "commodity_name", month]` to compute monthly mean retail price per county, keeping the trailing **18 months** of history.
   * Compute `latest_kes`, `change_3m_pct`, and `change_12m_pct`.
4. **IPC Food Security Join:**
   * Filter `hdx_hapi_food_security_ken.csv` to `admin_level == 1`, `ipc_type == "current"`, and `ipc_phase == "3+"`.
   * For each county P-code, extract the most recent assessment's `population_in_phase` and `population_fraction_in_phase * 100`.
5. **Seed All 47 Counties:** Ensure every P-code from `KEN.001` to `KEN.047` (read from `data/kenya_counties.geojson`) exists in `output["counties"]` even if `commodities` or `ipc` is `null`.
6. Write formatted JSON to `data/pulse_data.json`.

### Task 3: Interactive Frontend (`index.html`)

Build a clean, responsive, single-file web application using **Leaflet 1.9.4** and **Chart.js 4.x** via CDN:

1. **Top Control Bar:**
   * **Commodity Selector:** Dropdown (`Maize (white)`, `Beans (dry)`, `Rice`, etc.).
   * **Map Layer Toggle:** Switch choropleth coloring between:
     * *Retail Price (KES/kg)*
     * *3-Month Price Change (%)*
     * *IPC Phase 3+ Acute Food Insecurity (%)*
2. **Interactive Choropleth Map (Left/Top Pane):**
   * Render `data/kenya_counties.geojson` over CartoDB Positron light basemap.
   * Color-blind-safe sequential/diverging palette with a dynamic floating legend and clear `"No data"` hatch/gray styling.
   * Hover tooltip showing County Name, Latest Price (`KES/kg`), and IPC Phase 3+ `%`.
3. **County Detail & Comparison Drawer (Right/Bottom Pane):**
   * **National KPI Strip:** National median price, highest-price county badge, and total population in IPC Phase 3+.
   * **Selected County Card:** County name, monitored WFP markets list, KPI cards (`Latest Price`, `3M Change`, `IPC Phase 3+ Pop & %`).
   * **18-Month Price Trend Line Chart (`Chart.js`):** Plots the selected county's monthly price curve overlaid against the **National Median** dashed reference line for immediate context.
   * **Top Movers Table:** Sortable mini-table of top 5 counties by 3-month price spike.
4. **Data Attribution Footer:** Include mandatory HDX/WFP/IPC attribution links (`CC BY-IGO` / `CC0`).

### Task 4: GitHub Actions & GitHub Pages Deployment

1. Create `.github/workflows/update_data.yml` triggered on `schedule: cron: "0 6 * * 1"` (Mondays 06:00 UTC) and `workflow_dispatch`.
2. Workflow steps: Checkout $\rightarrow$ Setup Python 3.11 $\rightarrow$ `pip install -r requirements.txt` $\rightarrow$ Run `python scripts/build_data.py` $\rightarrow$ Commit & push `data/pulse_data.json` if changed.
3. Configure repository **Settings $\rightarrow$ Pages** to deploy from branch `main` (`/root`).

---

## 6. Edge Cases & Verification Checklist

* \[ \] **Empty Market Counties:** Clicking a county without WFP market monitoring (e.g., Nyeri or Kiambu) displays IPC food security data (if available) and a clean empty-state message for prices without console errors.
* \[ \] **Unit Consistency Check:** Verify in `build_data.py` logs that no county reports unrealistic prices (e.g., `KES 6,500/kg` caused by an un-divided `90 KG` bag).
* \[ \] **Asset Size Check:** Confirm `data/kenya_counties.geojson` + `data/pulse_data.json` combined total is `< 400 KB` for fast mobile loading on 3G networks.
* \[ \] **Mobile Responsiveness:** Verify layout stacks vertically cleanly below `768px` viewport width.
