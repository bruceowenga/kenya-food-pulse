"""Weekly ETL: fetch HDX HAPI CSVs, normalize, aggregate, join IPC, write pulse_data.json.

Produces data/pulse_data.json (< 150 KB) adhering to the data contract, with all
47 Kenyan counties seeded. Runs validation before any atomic write so a failed
run never overwrites the last good data on main.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
BOUNDARIES_PATH = DATA_DIR / "kenya_counties.geojson"
OUTPUT_PATH = DATA_DIR / "pulse_data.json"
LOCK_PATH = DATA_DIR / ".etl.lock"

FOOD_PRICE_URL = (
    "https://data.humdata.org/dataset/3ba4208a-4e5e-4bdd-926c-665e5ab9b7a9/"
    "resource/ed87b64b-bd36-4f80-b7bc-1e4a3c018ef1/"
    "download/hdx_hapi_food_price_ken.csv"
)

FOOD_SECURITY_URL = (
    "https://data.humdata.org/dataset/3ba4208a-4e5e-4bdd-926c-665e5ab9b7a9/"
    "resource/b6dcf880-7939-49a5-bcb7-e51ae8dc8b0e/"
    "download/hdx_hapi_food_security_ken.csv"
)

# CHIRPS subnational rainfall indicators (5-year to date), CC BY — CHC UCSB & WFP.
RAINFALL_URL = (
    "https://data.humdata.org/dataset/83018a6e-87ce-4af0-bc58-0f614f87dd55/"
    "resource/d76caa45-276c-4d6c-acd5-ce49d6c0f27d/"
    "download/ken-rainfall-subnat-5ytd.csv"
)

USER_AGENT = "kenya-food-pulse-etl/1.0 (https://github.com/bruceowenga/kenya-food-pulse)"

# Canonical unit map: lowercase stripped unit -> (divisor, canonical_unit_string)
# Solids normalize to 1 KG ("KES/kg"); liquids normalize to 1 L ("KES/L").
UNIT_MAP: dict[str, tuple[float, str]] = {
    "kg": (1.0, "KES/kg"),
    "1 kg": (1.0, "KES/kg"),
    "50 kg": (50.0, "KES/kg"),
    "90 kg": (90.0, "KES/kg"),
    "200 g": (0.2, "KES/kg"),
    "400 g": (0.4, "KES/kg"),
    "100 g": (0.1, "KES/kg"),
    "g": (0.001, "KES/kg"),
    "l": (1.0, "KES/L"),
    "1 l": (1.0, "KES/L"),
    "500 ml": (0.5, "KES/L"),
    "ml": (0.001, "KES/L"),
    "1 ml": (0.001, "KES/L"),
}


def normalize_pcode(pcode: str | float | None) -> str | None:
    """Convert HDX 'KE###' format to canonical 'KEN.###'."""
    if pcode is None or (isinstance(pcode, float) and pd.isna(pcode)):
        return None
    p = str(pcode).strip()
    if p.startswith("KEN."):
        return p
    if p.startswith("KE") and p[2:].isdigit():
        return f"KEN.{int(p[2:]):03d}"
    return p

MAX_HISTORY_MONTHS = 18
MIN_COUNTIES_WITH_PRICE = 10
MIN_COUNTIES_WITH_IPC = 15
MIN_COUNTIES_WITH_RAINFALL = 40
MAX_COMBINED_SIZE_KB = 400
LOCK_TTL_SECONDS = 30 * 60  # 30 minutes


class ETLError(Exception):
    """Fatal ETL error; causes non-zero exit without writing data."""


def download_csv(url: str, dest_dir: Path) -> Path:
    """Download a CSV to dest_dir and return the local path."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = url.rsplit("/", 1)[-1]
    local_path = dest_dir / filename
    headers = {"User-Agent": USER_AGENT}
    response = requests.get(url, headers=headers, timeout=300)
    response.raise_for_status()
    if len(response.content) == 0:
        raise ETLError(f"Downloaded CSV is empty: {url}")
    local_path.write_bytes(response.content)
    print(f"Downloaded {filename}: {len(response.content):,} bytes")
    return local_path


def resolve_pcode_column(df: pd.DataFrame, source_name: str) -> str:
    """Return the canonical P-code column name, normalizing admin1_pcode -> admin1_code."""
    if "admin1_code" in df.columns:
        return "admin1_code"
    if "admin1_pcode" in df.columns:
        print(f"  {source_name}: using legacy 'admin1_pcode' column")
        return "admin1_pcode"
    raise ETLError(f"{source_name}: neither 'admin1_code' nor 'admin1_pcode' column found")


def normalize_unit(unit_raw: str | float | None) -> tuple[float, str] | None:
    """Normalize a raw unit string to (divisor, canonical_unit). Returns None if unmapped."""
    if unit_raw is None or (isinstance(unit_raw, float) and pd.isna(unit_raw)):
        return None
    key = str(unit_raw).strip().lower()
    return UNIT_MAP.get(key)


def load_and_normalize_prices(path: Path) -> pd.DataFrame:
    """Load food-price CSV, filter retail+actual, normalize units to 1 KG / 1 L."""
    df = pd.read_csv(path, dtype=str, low_memory=False)
    print(f"  Food price raw rows: {len(df):,}")

    pcode_col = resolve_pcode_column(df, "food prices")

    # Filter: retail + actual + non-null admin1
    df = df[(df.get("price_type") == "Retail") & (df.get("price_flag") == "actual")]
    df = df[df[pcode_col].notna() & df[pcode_col].astype(str).str.strip().ne("")]
    print(f"  After retail+actual+admin1 filter: {len(df):,} rows")

    # Normalize units
    unit_info = df.get("unit").map(normalize_unit) if "unit" in df.columns else pd.Series([None] * len(df))
    df = df.assign(
        _divisor=unit_info.map(lambda x: x[0] if x else None),
        _canonical_unit=unit_info.map(lambda x: x[1] if x else None),
    )
    before_drop = len(df)
    df = df[df["_divisor"].notna() & (df["_divisor"] > 0)]
    dropped = before_drop - len(df)
    if dropped:
        print(f"  Dropped {dropped} rows with unmappable units")

    # Convert price to float and divide by divisor
    df["price"] = pd.to_numeric(df.get("price"), errors="coerce")
    df = df[df["price"].notna() & (df["price"] > 0)]
    df["price_kes"] = df["price"] / df["_divisor"]

    # Keep needed columns
    df = df[
        [
            pcode_col,
            "commodity_name",
            "reference_period_start",
            "market_name",
            "price_kes",
            "_canonical_unit",
        ]
    ].copy()
    df = df.rename(columns={pcode_col: "admin1_code"})
    df["admin1_code"] = df["admin1_code"].map(normalize_pcode)
    return df


def select_top_commodities(df: pd.DataFrame, top_n: int = 4) -> list[str]:
    """Select top N commodities by distinct county coverage."""
    coverage = (
        df.dropna(subset=["admin1_code", "commodity_name"])
        .groupby("commodity_name")["admin1_code"]
        .nunique()
        .sort_values(ascending=False)
    )
    print("  Commodity county coverage:")
    for name, count in coverage.items():
        print(f"    {name}: {count} counties")
    return coverage.head(top_n).index.tolist()


def compute_change_pct(history: list[dict], months_back: int) -> float | None:
    """Compute % change between latest price and the price N calendar months earlier.

    Looks up the baseline by calendar month (not observation count), so quarterly
    or gappy series don't produce bogus deltas. Returns None when no baseline
    exists exactly N months before the latest observation, or when baseline <= 0.
    """
    if not history:
        return None
    latest_period = pd.Period(history[-1]["date"], "M")
    target_period = str(latest_period - months_back)
    baseline = None
    for h in history:
        if h["date"] == target_period:
            baseline = h["price"]
            break
    if baseline is None or baseline <= 0:
        return None
    return round((history[-1]["price"] - baseline) / baseline * 100, 1)


def aggregate_prices(df: pd.DataFrame, commodities: list[str]) -> dict:
    """Aggregate monthly mean price per county+commodity; compute change metrics."""
    df = df[df["commodity_name"].isin(commodities)].copy()
    if df.empty:
        return {}

    # Month bucket from reference_period_start (YYYY-MM)
    df["month"] = pd.to_datetime(df["reference_period_start"], errors="coerce").dt.to_period("M")
    df = df[df["month"].notna()]

    # Monthly mean price per county+commodity+month
    monthly = (
        df.groupby(["admin1_code", "commodity_name", "month"], as_index=False)["price_kes"]
        .mean()
    )
    monthly["price_kes"] = monthly["price_kes"].round(2)

    # Determine trailing window: latest month present, go back MAX_HISTORY_MONTHS
    latest_month = monthly["month"].max()
    min_month = latest_month - (MAX_HISTORY_MONTHS - 1)
    monthly = monthly[(monthly["month"] >= min_month) & (monthly["month"] <= latest_month)]

    result: dict[str, dict] = {}
    for (pcode, commodity), group in monthly.groupby(["admin1_code", "commodity_name"]):
        group = group.sort_values("month")
        # Unit consistency check within this county+commodity across all source rows
        src = df[(df["admin1_code"] == pcode) & (df["commodity_name"] == commodity)]
        units = src["_canonical_unit"].dropna().unique()
        if len(units) > 1:
            raise ETLError(
                f"Unit mismatch for {pcode}/{commodity}: {units.tolist()} "
                "(weight and volume units cannot be blended)"
            )
        unit_str = units[0] if len(units) == 1 else "KES/kg"

        history = [
            {"date": str(row["month"]), "price": float(row["price_kes"])}
            for _, row in group.iterrows()
        ]
        if not history:
            continue

        latest_price = history[-1]["price"]

        # Change metrics: latest vs N months prior (by calendar month, not by observation count)
        result.setdefault(pcode, {})[commodity] = {
            "unit": unit_str,
            "latest_kes": round(latest_price, 2),
            "change_3m_pct": compute_change_pct(history, 3),
            "change_12m_pct": compute_change_pct(history, 12),
            "history": history,
        }

    return result


def _aggregate_ipc_type(df: pd.DataFrame, ipc_type: str) -> dict[str, dict]:
    """Aggregate IPC assessments for a given ipc_type at latest common period.

    Filters to admin_level=1 + the given ipc_type, keeps only the latest
    reference_period_start shared across all counties, and returns
    {pcode: {period, phase_3_plus_pop, phase_3_plus_pct}}.
    """
    type_df = df[
        (df.get("admin_level").astype(str) == "1")
        & (df.get("ipc_type") == ipc_type)
        & df["admin1_code"].notna()
        & df["admin1_code"].astype(str).str.strip().ne("")
    ].copy()

    print(f"  IPC {ipc_type}: {len(type_df):,} raw rows")

    if type_df.empty:
        return {}

    type_df["reference_period_start"] = pd.to_datetime(type_df["reference_period_start"], errors="coerce")
    type_df = type_df[type_df["reference_period_start"].notna()]

    if type_df.empty:
        return {}

    # Latest common period across all counties
    latest_period = type_df["reference_period_start"].max()
    type_df = type_df[type_df["reference_period_start"] == latest_period].copy()

    period_start = latest_period
    period_end = pd.to_datetime(type_df["reference_period_end"].max(), errors="coerce")
    period_str = (
        f"{period_start.strftime('%Y-%m-%d')} to {period_end.strftime('%Y-%m-%d')}"
        if pd.notna(period_end)
        else str(period_start.date())
    )

    result: dict[str, dict] = {}

    for pcode, group in type_df.groupby("admin1_code"):
        def pop_in_phase(phase_values: list[str]) -> int:
            rows = group[group.get("ipc_phase").isin(phase_values)]
            return int(rows["population_in_phase"].fillna(0).astype(float).sum())

        def analyzed_population() -> float:
            # Prefer an explicit "all"/total analyzed-population row for this period
            all_row = group[group.get("ipc_phase") == "all"]
            if not all_row.empty:
                return float(all_row.iloc[0].get("population_in_phase", 0) or 0)
            # Fallback: sum across all phases present for this county+period
            return float(group["population_in_phase"].fillna(0).astype(float).sum())

        # Try explicit "3+" row first
        plus_row = group[group.get("ipc_phase") == "3+"]
        if not plus_row.empty:
            agg = plus_row.iloc[0]
            phase_3_plus_pop = int(agg.get("population_in_phase", 0) or 0)
            fraction = float(agg.get("population_fraction_in_phase", 0) or 0)
            analyzed_pop = (
                phase_3_plus_pop / fraction if fraction > 0 else float(phase_3_plus_pop)
            )
        else:
            # Sum phases 3, 4, 5 (never combine "3+" with "3"/"4"/"5")
            phase_3_plus_pop = pop_in_phase(["3", "4", "5"])

        analyzed_pop = analyzed_population()
        if analyzed_pop <= 0:
            analyzed_pop = float(phase_3_plus_pop) if phase_3_plus_pop > 0 else 1.0

        phase_3_plus_pct = round((phase_3_plus_pop / analyzed_pop) * 100, 1)

        result[pcode] = {
            "period": period_str,
            "phase_3_plus_pop": phase_3_plus_pop,
            "phase_3_plus_pct": phase_3_plus_pct,
        }

    return result


def _aggregate_rainfall(df: pd.DataFrame, min_counties: int = MIN_COUNTIES_WITH_RAINFALL) -> dict[str, dict]:
    """Aggregate CHIRPS rainfall anomaly for Admin 1 counties at latest dekad with coverage.

    Includes adm_level 1 (county) and 2 (sub-county) rows, extracts county-level
    P-codes from sub-county codes (KE###### -> KE### -> KEN.###), excludes
    forecast-only version rows, aggregates to county level (mean if multiple
    sub-counties per county per dekad), finds the latest dekad that has >=
    min_counties counties, and returns
    {pcode: {dekad, anomaly_1m_pct, anomaly_3m_pct}}.
    """
    rain_df = df[df.get("adm_level").astype(str).isin(["1", "2"])].copy()

    print(f"  Rainfall admin_level=1/2 rows: {len(rain_df):,}")

    if rain_df.empty:
        return {}

    # Debug: inspect columns and sample values
    print(f"  Rainfall columns: {list(rain_df.columns)}")
    pcode_col_for_debug = "PCODE" if "PCODE" in rain_df.columns else resolve_pcode_column(rain_df, "rainfall")
    if pcode_col_for_debug in rain_df.columns:
        print(f"  Rainfall PCODE sample: {rain_df[pcode_col_for_debug].dropna().unique()[:10].tolist()}")
    if "version" in rain_df.columns:
        print(f"  Rainfall version values: {rain_df['version'].dropna().unique().tolist()}")
    if "date" in rain_df.columns:
        print(f"  Rainfall date sample: {rain_df['date'].dropna().unique()[:10].tolist()}")

    # Normalize PCODE column
    pcode_col = "PCODE" if "PCODE" in rain_df.columns else resolve_pcode_column(rain_df, "rainfall")
    rain_df = rain_df.rename(columns={pcode_col: "pcode"})

    # For admin_level=2 sub-county codes (KE######), extract county-level code (KE###)
    # Skip already-normalized KEN.### codes to avoid truncating them to KEN.0
    rain_df["pcode"] = rain_df["pcode"].map(
        lambda p: p[:5] if isinstance(p, str) and len(p) > 5 and not p.startswith("KEN.") else p
    )
    rain_df["pcode"] = rain_df["pcode"].map(normalize_pcode)
    rain_df = rain_df[rain_df["pcode"].notna()]

    # Exclude forecast-only rows; prefer final/prelim
    if "version" in rain_df.columns:
        before_ver = len(rain_df)
        rain_df = rain_df[rain_df["version"].isin(["final", "prelim"])]
        dropped = before_ver - len(rain_df)
        if dropped:
            print(f"  Rainfall: dropped {dropped} forecast-version rows")

    if rain_df.empty:
        return {}

    # Parse dekad date and coerce anomaly values to numeric
    rain_df["date"] = pd.to_datetime(rain_df["date"], errors="coerce")
    rain_df["r1q"] = pd.to_numeric(rain_df["r1q"], errors="coerce")
    rain_df["r3q"] = pd.to_numeric(rain_df["r3q"], errors="coerce")
    rain_df = rain_df[rain_df["date"].notna()]

    if rain_df.empty:
        return {}

    # Aggregate to county level (mean if multiple sub-counties per county per dekad)
    rain_df = (
        rain_df.groupby(["pcode", "date"], as_index=False)[["r1q", "r3q"]]
        .mean()
    )

    # Find the latest dekad with >= min_counties counties
    # (the max date may be forecast-only or have 0 county rows)
    dekads_sorted = rain_df["date"].sort_values(ascending=False).unique()
    selected_dekad = None
    for dekad in dekads_sorted:
        dekad_counties = rain_df[rain_df["date"] == dekad]["pcode"].nunique()
        print(f"  Rainfall dekad {dekad}: {dekad_counties} counties")
        if dekad_counties >= min_counties:
            selected_dekad = dekad
            break

    if selected_dekad is None:
        print(f"  Rainfall: no dekad has >= {min_counties} counties")
        return {}

    rain_df = rain_df[rain_df["date"] == selected_dekad].copy()
    dekad_str = selected_dekad.strftime("%Y-%m-%d")
    print(f"  Rainfall selected dekad: {dekad_str} ({len(rain_df)} county rows)")

    result: dict[str, dict] = {}
    for pcode, group in rain_df.groupby("pcode"):
        row = group.iloc[0]
        result[pcode] = {
            "dekad": dekad_str,
            "anomaly_1m_pct": round(float(row["r1q"]), 1),
            "anomaly_3m_pct": round(float(row["r3q"]), 1),
        }

    return result


def load_and_aggregate_ipc(path: Path) -> dict[str, dict]:
    """Load food-security CSV; return per-county IPC for current and first projection periods.

    Each county maps to {"current": {...}|None, "projection": {...}|None} where each
    entry has period, phase_3_plus_pop, and phase_3_plus_pct. Missing assessment types
    are simply absent for that county.
    """
    df = pd.read_csv(path, dtype=str, low_memory=False)
    print(f"  Food security raw rows: {len(df):,}")

    pcode_col = resolve_pcode_column(df, "food security")
    df = df.rename(columns={pcode_col: "admin1_code"})
    df["admin1_code"] = df["admin1_code"].map(normalize_pcode)

    current = _aggregate_ipc_type(df, "current")
    projection = _aggregate_ipc_type(df, "first projection")

    print(f"  IPC current-period counties: {len(current)}")
    print(f"  IPC projection-period counties: {len(projection)}")

    all_pcodes = set(current) | set(projection)
    result: dict[str, dict] = {}
    for pcode in sorted(all_pcodes):
        entry: dict[str, dict | None] = {}
        if pcode in current:
            entry["current"] = current[pcode]
        if pcode in projection:
            entry["projection"] = projection[pcode]
        result[pcode] = entry

    return result


def load_county_names() -> dict[str, str]:
    """Read county pcode -> name from kenya_counties.geojson."""
    import geopandas as gpd

    gdf = gpd.read_file(BOUNDARIES_PATH)
    return dict(zip(gdf["ADM1_PCODE"], gdf["ADM1_EN"]))


def acquire_lock() -> None:
    """Acquire exclusive lock on LOCK_PATH with TTL; exit if held by a live run."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(str(LOCK_PATH), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # Lock held — check staleness by mtime
        try:
            mtime = os.path.getmtime(LOCK_PATH)
            if (datetime.now().timestamp() - mtime) > LOCK_TTL_SECONDS:
                print("  Stale lock detected (>30 min); removing and retrying", file=sys.stderr)
                os.close(lock_fd)
                os.remove(LOCK_PATH)
                lock_fd = os.open(str(LOCK_PATH), os.O_RDWR | os.O_CREAT, 0o644)
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                raise ETLError("Another ETL run is in progress (lock held)")
        except ETLError:
            os.close(lock_fd)
            raise
    # Store pid so we can identify our lock
    os.write(lock_fd, str(os.getpid()).encode())
    os.fsync(lock_fd)
    # Keep fd open for the duration; returned implicitly via closure in finally
    _LOCK_FD.append(lock_fd)


_LOCK_FD: list[int] = []


def release_lock() -> None:
    """Release the ETL lock."""
    if _LOCK_FD:
        try:
            fcntl.flock(_LOCK_FD[-1], fcntl.LOCK_UN)
        finally:
            os.close(_LOCK_FD[-1])
            _LOCK_FD.pop()
        try:
            os.remove(LOCK_PATH)
        except FileNotFoundError:
            pass


def validate_output(counties: dict, geojson_path: Path, json_path: Path) -> None:
    """Run all assertions before any write. Raises ETLError on failure."""
    expected_pcodes = {f"KEN.{i:03d}" for i in range(1, 48)}
    actual_pcodes = set(counties.keys())

    missing = expected_pcodes - actual_pcodes
    if missing:
        raise ETLError(f"Missing counties in output: {sorted(missing)}")

    for pcode, c in counties.items():
        if not c.get("pcode") or not c.get("name"):
            raise ETLError(f"County {pcode}: missing pcode or name")

    counties_with_price = sum(
        1 for c in counties.values() if c.get("commodities") and any(
            com.get("latest_kes") is not None for com in c["commodities"].values()
        )
    )
    if counties_with_price < MIN_COUNTIES_WITH_PRICE:
        raise ETLError(
            f"Only {counties_with_price} counties have price data; need >= {MIN_COUNTIES_WITH_PRICE}"
        )

    counties_with_ipc = sum(
        1 for c in counties.values() if (c.get("ipc") or {}).get("current")
        or (c.get("ipc") or {}).get("projection")
    )
    if counties_with_ipc < MIN_COUNTIES_WITH_IPC:
        raise ETLError(
            f"Only {counties_with_ipc} counties have IPC data; need >= {MIN_COUNTIES_WITH_IPC}"
        )

    # IPC period consistency: every IPC current entry shares one period, and every
    # IPC projection entry shares one (separate) period.
    current_periods = {
        c["ipc"]["current"]["period"]
        for c in counties.values()
        if (c.get("ipc") or {}).get("current")
    }
    projection_periods = {
        c["ipc"]["projection"]["period"]
        for c in counties.values()
        if (c.get("ipc") or {}).get("projection")
    }
    for label, periods in (("current", current_periods), ("projection", projection_periods)):
        if len(periods) > 1:
            raise ETLError(
                f"IPC {label} entries span multiple reference periods: {sorted(periods)}"
            )

    # Rainfall dekad consistency: all counties with rainfall data share one dekad
    rainfall_dekads = {
        c["rainfall"]["dekad"]
        for c in counties.values()
        if c.get("rainfall")
    }
    if len(rainfall_dekads) > 1:
        raise ETLError(
            f"Rainfall entries span multiple dekads: {sorted(rainfall_dekads)}"
        )

    counties_with_rainfall = sum(1 for c in counties.values() if c.get("rainfall"))
    if counties_with_rainfall < MIN_COUNTIES_WITH_RAINFALL:
        raise ETLError(
            f"Only {counties_with_rainfall} counties have rainfall data; need >= {MIN_COUNTIES_WITH_RAINFALL}"
        )

    # Change-metric baseline validation: every non-None change value must have
    # a history entry exactly N months before the latest observation
    for pcode, c in counties.items():
        coms = c.get("commodities") or {}
        for commodity, com in coms.items():
            hist = com.get("history", [])
            if not hist:
                continue
            latest_date = hist[-1]["date"]
            latest_period = pd.Period(latest_date, "M")
            for months_back, key in ((3, "change_3m_pct"), (12, "change_12m_pct")):
                change_val = com.get(key)
                if change_val is None:
                    continue
                target_period = str(latest_period - months_back)
                if not any(h["date"] == target_period for h in hist):
                    raise ETLError(
                        f"{pcode}/{commodity}: {key}={change_val}% has no baseline "
                        f"exactly {months_back} months before {latest_date} "
                        f"(expected {target_period} in history)"
                    )

    # Combined size check
    json_size = json_path.stat().st_size if json_path.exists() else 0
    geo_size = geojson_path.stat().st_size if geojson_path.exists() else 0
    combined_kb = (json_size + geo_size) / 1024
    print(f"  Combined size: {combined_kb:.1f} KB (budget < {MAX_COMBINED_SIZE_KB} KB)")
    if combined_kb >= MAX_COMBINED_SIZE_KB:
        raise ETLError(
            f"Combined size {combined_kb:.1f} KB exceeds {MAX_COMBINED_SIZE_KB} KB budget"
        )


def atomic_write_json(data: dict, output_path: Path) -> None:
    """Write JSON to a temp file in the same directory, fsync, then os.replace()."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(f".tmp.{os.getpid()}")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, output_path)
    print(f"Wrote {output_path} ({output_path.stat().st_size / 1024:.1f} KB)")


def main() -> None:
    acquire_lock()
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        # 1. County names from boundaries
        county_names = load_county_names()
        print(f"Loaded {len(county_names)} counties from boundaries")

        # 2. Download both CSVs once and process inside the temp dir
        #    (so the downloaded files stay alive until processing is done)
        with tempfile.TemporaryDirectory() as tmp:
            price_path = download_csv(FOOD_PRICE_URL, Path(tmp))
            sec_path = download_csv(FOOD_SECURITY_URL, Path(tmp))
            rain_path = download_csv(RAINFALL_URL, Path(tmp))

            # 3. Process prices
            prices = load_and_normalize_prices(price_path)
            # Canonical staple commodities selected by county coverage (see GLOSSARY.md).
            # 5 solids (KES/kg) + 2 liquids (KES/L), each covering 14–15 counties.
            COMMODITIES = [
                "Sugar",
                "Wheat flour",
                "Milk (cow, pasteurized)",
                "Maize (white, dry)",
                "Beans",
                "Oil (vegetable, fortified)",
                "Maize flour (white)",
            ]
            commodities = COMMODITIES
            print(f"Selected commodities: {commodities}")
            price_by_county = aggregate_prices(prices, commodities)

            # 4. IPC
            ipc_by_county = load_and_aggregate_ipc(sec_path)

            # 5. Rainfall anomaly
            rain_df = pd.read_csv(rain_path, dtype=str, low_memory=False)
            rainfall_by_county = _aggregate_rainfall(rain_df)

        # 6. Seed all 47 counties
        all_pcodes = sorted({f"KEN.{i:03d}" for i in range(1, 48)})
        counties: dict[str, dict] = {}
        markets_by_county: dict[str, list[str]] = {}
        for _, row in prices.iterrows():
            pcode = row["admin1_code"]
            market = row.get("market_name")
            if pd.notna(market):
                markets_by_county.setdefault(pcode, set()).add(market)

        for pcode in all_pcodes:
            counties[pcode] = {
                "pcode": pcode,
                "name": county_names.get(pcode, ""),
                "ipc": ipc_by_county.get(pcode),
                "rainfall": rainfall_by_county.get(pcode),
                "markets": sorted(markets_by_county.get(pcode, [])) or None,
                "commodities": price_by_county.get(pcode) or None,
            }

        # 6. Metadata
        latest_price_month = None
        for c in counties.values():
            if c.get("commodities"):
                for com in c["commodities"].values():
                    hist = com.get("history", [])
                    if hist:
                        m = hist[-1]["date"]
                        if latest_price_month is None or m > latest_price_month:
                            latest_price_month = m

        ipc_periods = [
            c["ipc"]["current"]["period"]
            for c in counties.values()
            if (c.get("ipc") or {}).get("current")
        ]
        latest_ipc_period = max(ipc_periods) if ipc_periods else None

        projection_periods = [
            c["ipc"]["projection"]["period"]
            for c in counties.values()
            if (c.get("ipc") or {}).get("projection")
        ]
        latest_ipc_projection_period = max(projection_periods) if projection_periods else None

        dekads = [
            c["rainfall"]["dekad"]
            for c in counties.values()
            if c.get("rainfall")
        ]
        latest_rainfall_dekad = max(dekads) if dekads else None

        metadata = {
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "commodities": commodities,
            "latest_price_month": latest_price_month,
            "latest_ipc_period": latest_ipc_period,
        }
        if latest_ipc_projection_period:
            metadata["latest_ipc_projection_period"] = latest_ipc_projection_period
        if latest_rainfall_dekad:
            metadata["latest_rainfall_dekad"] = latest_rainfall_dekad

        output = {
            "metadata": metadata,
            "counties": counties,
        }

        # 7. Validate BEFORE writing
        validate_output(counties, BOUNDARIES_PATH, OUTPUT_PATH)

        # 8. Atomic write
        atomic_write_json(output, OUTPUT_PATH)

    except ETLError as exc:
        print(f"ETL validation failed: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        release_lock()


if __name__ == "__main__":
    main()
