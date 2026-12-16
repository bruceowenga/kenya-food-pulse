"""One-time ETL: download Admin 1 county boundaries from HDX, simplify, save.

Downloads ken_admin_boundaries.geojson.zip, inspects every .geojson member,
selects the Admin 1 (county) layer, keeps only the 47 Kenyan counties
(KEN.001–KEN.047), normalizes columns to [ADM1_PCODE, ADM1_EN, geometry],
simplifies geometries (tolerance=0.005), and writes
data/kenya_counties.geojson (< 200 KB).
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import requests

BOUNDARIES_ZIP_URL = (
    "https://data.humdata.org/dataset/2c0b7571-4bef-4347-9b81-b2174c13f9ef/"
    "resource/108034ea-bb5a-408c-8ea4-388bfa9db70b/"
    "download/ken_admin_boundaries.geojson.zip"
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
OUTPUT_PATH = DATA_DIR / "kenya_counties.geojson"

EXPECTED_FEATURES = 47
SIMPLIFY_TOLERANCE = 0.005
MAX_SIZE_KB = 200
PCODE_RE = re.compile(r"^KEN\.\d{3}$")

# Actual source columns (lowercase in the HDX export) -> canonical output names
SOURCE_PCODE_COL = "adm1_pcode"
SOURCE_NAME_COL = "adm1_name"
CANONICAL_PCODE = "ADM1_PCODE"
CANONICAL_NAME = "ADM1_EN"


def download_zip(url: str, dest_dir: Path) -> Path:
    """Download the boundaries zip to dest_dir and return the local path."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir / "ken_admin_boundaries.geojson.zip"
    headers = {"User-Agent": "kenya-food-pulse-etl/1.0"}
    response = requests.get(url, headers=headers, timeout=300)
    response.raise_for_status()
    if len(response.content) == 0:
        raise RuntimeError("Downloaded boundaries zip is empty")
    zip_path.write_bytes(response.content)
    print(f"Downloaded boundaries zip: {zip_path} ({len(response.content):,} bytes)")
    return zip_path


def select_admin1_geojson(zip_path: Path) -> gpd.GeoDataFrame:
    """Inspect zip members; load the Admin 1 county layer."""
    with zipfile.ZipFile(zip_path) as zf:
        geojson_members = [n for n in zf.namelist() if n.lower().endswith(".geojson")]
        if not geojson_members:
            raise RuntimeError("No .geojson files found in boundaries zip")

        # Prefer the Admin 1 layer by name (e.g. ken_admin1.geojson)
        admin1_member = next(
            (m for m in geojson_members if "admin1" in m.lower()), None
        )
        if admin1_member:
            with zf.open(admin1_member) as fh:
                gdf = gpd.read_file(fh)
            print(f"  Zip member '{admin1_member}': {len(gdf)} features, "
                  f"{SOURCE_PCODE_COL}={SOURCE_PCODE_COL in gdf.columns}")
            if SOURCE_PCODE_COL in gdf.columns:
                return gdf

        # Fallback: any member whose KEN.### filter yields exactly 47 counties
        for member in geojson_members:
            with zf.open(member) as fh:
                gdf = gpd.read_file(fh)
            if SOURCE_PCODE_COL not in gdf.columns:
                continue
            county_count = gdf[gdf[SOURCE_PCODE_COL].astype(str).str.match(PCODE_RE)].shape[0]
            print(f"  Zip member '{member}': {len(gdf)} features, "
                  f"{county_count} counties match KEN.###")
            if county_count == EXPECTED_FEATURES:
                return gdf

    raise RuntimeError(
        f"No zip member with {SOURCE_PCODE_COL} and 47 county features found. "
        f"Candidates: {geojson_members}"
    )


def filter_and_normalize(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Keep only 47 Kenyan counties, normalize column names."""
    # Filter to features whose pcode matches KEN.### (excludes XIT etc.)
    gdf = gdf[gdf[SOURCE_PCODE_COL].astype(str).str.match(PCODE_RE)].copy()
    gdf = gdf[[SOURCE_PCODE_COL, SOURCE_NAME_COL, "geometry"]].copy()
    gdf = gdf.rename(columns={
        SOURCE_PCODE_COL: CANONICAL_PCODE,
        SOURCE_NAME_COL: CANONICAL_NAME,
    })
    gdf = gdf.sort_values(CANONICAL_PCODE).reset_index(drop=True)

    if len(gdf) != EXPECTED_FEATURES:
        raise RuntimeError(
            f"Expected {EXPECTED_FEATURES} county features after filtering, "
            f"got {len(gdf)}"
        )
    return gdf


def simplify_and_save(gdf: gpd.GeoDataFrame, output_path: Path) -> None:
    """Simplify geometries, round coordinates, and write GeoJSON."""
    gdf["geometry"] = gdf["geometry"].simplify(
        tolerance=SIMPLIFY_TOLERANCE, preserve_topology=True
    )

    # Round coordinates to 5 decimal places (~1 m precision) to shrink file size
    def _round_coords(geom, ndigits: int = 5):
        from shapely.ops import transform

        def round_func(x, y, z=None):
            return (round(x, ndigits), round(y, ndigits))

        return transform(round_func, geom)

    gdf["geometry"] = gdf["geometry"].apply(lambda g: _round_coords(g, 5))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(output_path, driver="GeoJSON")

    size_kb = output_path.stat().st_size / 1024
    print(f"Wrote {output_path} ({size_kb:.1f} KB, {len(gdf)} features)")

    if size_kb > MAX_SIZE_KB:
        print(
            f"WARNING: {output_path.name} is {size_kb:.1f} KB, exceeding {MAX_SIZE_KB} KB budget",
            file=sys.stderr,
        )


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = download_zip(BOUNDARIES_ZIP_URL, Path(tmp))
        gdf = select_admin1_geojson(zip_path)
        gdf = filter_and_normalize(gdf)
        simplify_and_save(gdf, OUTPUT_PATH)


if __name__ == "__main__":
    main()
