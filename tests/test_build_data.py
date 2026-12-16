"""Tests for the ETL pipeline in scripts/build_data.py.

Uses only the Python standard library (unittest) plus pandas, which is already
a project dependency. No pytest or other external test framework required.

Run with:

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

# Make scripts/ importable when run from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import pandas as pd  # noqa: E402

from build_data import (  # noqa: E402
    UNIT_MAP,
    _aggregate_rainfall,
    compute_change_pct,
    normalize_pcode,
    normalize_unit,
)


class TestComputeChangePct(unittest.TestCase):
    """Tests for the calendar-month change computation."""

    def test_returns_none_for_empty_history(self):
        self.assertIsNone(compute_change_pct([], 3))

    def test_returns_none_for_single_observation(self):
        self.assertIsNone(compute_change_pct([{"date": "2026-01", "price": 100.0}], 3))

    def test_three_month_change_when_baseline_exists(self):
        history = [
            {"date": "2025-10", "price": 100.0},
            {"date": "2025-11", "price": 105.0},
            {"date": "2025-12", "price": 110.0},
            {"date": "2026-01", "price": 120.0},
        ]
        self.assertEqual(compute_change_pct(history, 3), 20.0)

    def test_returns_none_when_baseline_missing_gappy_series(self):
        # Quarterly data: Jan then Apr — 3 months before Apr is Jan, which exists;
        # but if history only has Jan and Jul, 3 months before Jul is Apr — missing.
        history = [
            {"date": "2026-01", "price": 100.0},
            {"date": "2026-07", "price": 120.0},
        ]
        self.assertIsNone(compute_change_pct(history, 3))

    def test_returns_none_when_baseline_zero_or_negative(self):
        history = [
            {"date": "2025-10", "price": 0.0},
            {"date": "2026-01", "price": 120.0},
        ]
        self.assertIsNone(compute_change_pct(history, 3))

    def test_twelve_month_change_when_baseline_exists(self):
        history = [
            {"date": "2025-01", "price": 100.0},
            {"date": "2026-01", "price": 150.0},
        ]
        self.assertEqual(compute_change_pct(history, 12), 50.0)

    def test_negative_change(self):
        history = [
            {"date": "2025-10", "price": 200.0},
            {"date": "2026-01", "price": 150.0},
        ]
        self.assertEqual(compute_change_pct(history, 3), -25.0)

    def test_rounds_to_one_decimal(self):
        history = [
            {"date": "2025-10", "price": 100.0},
            {"date": "2026-01", "price": 107.0},
        ]
        self.assertEqual(compute_change_pct(history, 3), 7.0)


class TestNormalizePcode(unittest.TestCase):
    """Tests for P-code normalization (KE### -> KEN.###)."""

    def test_canonical_pcode_passthrough(self):
        self.assertEqual(normalize_pcode("KEN.001"), "KEN.001")
        self.assertEqual(normalize_pcode("KEN.047"), "KEN.047")

    def test_ke_format_converted(self):
        self.assertEqual(normalize_pcode("KE1"), "KEN.001")
        self.assertEqual(normalize_pcode("KE47"), "KEN.047")

    def test_none_returns_none(self):
        self.assertIsNone(normalize_pcode(None))

    def test_nan_returns_none(self):
        self.assertTrue(pd.isna(normalize_pcode(float("nan"))))

    def test_empty_string_passthrough(self):
        self.assertEqual(normalize_pcode(""), "")


class TestNormalizeUnit(unittest.TestCase):
    """Tests for unit normalization to canonical KES/kg or KES/L."""

    def test_kg_unit(self):
        self.assertEqual(normalize_unit("KG"), (1.0, "KES/kg"))

    def test_90kg_bag_divide_by_90(self):
        self.assertEqual(normalize_unit("90 KG"), (90.0, "KES/kg"))

    def test_50kg_bag_divide_by_50(self):
        self.assertEqual(normalize_unit("50 KG"), (50.0, "KES/kg"))

    def test_litre_unit(self):
        self.assertEqual(normalize_unit("L"), (1.0, "KES/L"))

    def test_500ml_divide_by_two(self):
        self.assertEqual(normalize_unit("500 ML"), (0.5, "KES/L"))

    def test_ml_divide_by_1000(self):
        self.assertEqual(normalize_unit("ML"), (0.001, "KES/L"))

    def test_case_insensitive(self):
        self.assertEqual(normalize_unit("kg"), (1.0, "KES/kg"))
        self.assertEqual(normalize_unit("Kg"), (1.0, "KES/kg"))

    def test_unmappable_unit_returns_none(self):
        self.assertIsNone(normalize_unit("piece"))
        self.assertIsNone(normalize_unit("bundle"))
        self.assertIsNone(normalize_unit(None))


class TestUnitMapCoverage(unittest.TestCase):
    """Ensure UNIT_MAP covers the units the ETL promises to normalize."""

    def test_solid_units_map_to_kes_per_kg(self):
        for unit, (_divisor, canonical) in UNIT_MAP.items():
            if unit in {"kg", "1 kg", "50 kg", "90 kg", "200 g", "400 g", "100 g", "g"}:
                self.assertEqual(canonical, "KES/kg", f"{unit} should normalize to KES/kg")

    def test_liquid_units_map_to_kes_per_l(self):
        for unit, (_divisor, canonical) in UNIT_MAP.items():
            if unit in {"l", "1 l", "500 ml", "ml", "1 ml"}:
                self.assertEqual(canonical, "KES/L", f"{unit} should normalize to KES/L")


class TestAggregateRainfall(unittest.TestCase):
    """Tests for CHIRPS rainfall anomaly aggregation."""

    def test_returns_empty_for_no_admin_level_1(self):
        df = pd.DataFrame([
            {"adm_level": "0", "PCODE": "KEN.001", "date": "2026-01-10",
             "version": "final", "r1q": 95.0, "r3q": 90.0},
        ])
        self.assertEqual(_aggregate_rainfall(df, min_counties=1), {})

    def test_returns_empty_for_empty_dataframe(self):
        df = pd.DataFrame(columns=["adm_level", "PCODE", "date", "version", "r1q", "r3q"])
        self.assertEqual(_aggregate_rainfall(df, min_counties=1), {})

    def test_extracts_anomaly_values(self):
        df = pd.DataFrame([
            {"adm_level": "1", "PCODE": "KEN.001", "date": "2026-01-10",
             "version": "final", "r1q": 95.5, "r3q": 80.0},
            {"adm_level": "1", "PCODE": "KEN.002", "date": "2026-01-10",
             "version": "final", "r1q": 110.0, "r3q": 125.0},
        ])
        result = _aggregate_rainfall(df, min_counties=1)
        self.assertEqual(result["KEN.001"]["dekad"], "2026-01-10")
        self.assertEqual(result["KEN.001"]["anomaly_1m_pct"], 95.5)
        self.assertEqual(result["KEN.001"]["anomaly_3m_pct"], 80.0)
        self.assertEqual(result["KEN.002"]["anomaly_1m_pct"], 110.0)
        self.assertEqual(result["KEN.002"]["anomaly_3m_pct"], 125.0)

    def test_excludes_forecast_version(self):
        df = pd.DataFrame([
            {"adm_level": "1", "PCODE": "KEN.001", "date": "2026-01-10",
             "version": "forecast", "r1q": 95.0, "r3q": 90.0},
            {"adm_level": "1", "PCODE": "KEN.001", "date": "2026-01-10",
             "version": "final", "r1q": 85.0, "r3q": 75.0},
        ])
        result = _aggregate_rainfall(df, min_counties=1)
        self.assertEqual(result["KEN.001"]["anomaly_1m_pct"], 85.0)
        self.assertEqual(result["KEN.001"]["anomaly_3m_pct"], 75.0)

    def test_selects_latest_common_dekad(self):
        df = pd.DataFrame([
            {"adm_level": "1", "PCODE": "KEN.001", "date": "2026-01-05",
             "version": "final", "r1q": 90.0, "r3q": 85.0},
            {"adm_level": "1", "PCODE": "KEN.001", "date": "2026-01-10",
             "version": "final", "r1q": 95.0, "r3q": 90.0},
            {"adm_level": "1", "PCODE": "KEN.002", "date": "2026-01-10",
             "version": "final", "r1q": 100.0, "r3q": 105.0},
        ])
        result = _aggregate_rainfall(df, min_counties=1)
        self.assertEqual(result["KEN.001"]["dekad"], "2026-01-10")
        self.assertEqual(result["KEN.001"]["anomaly_1m_pct"], 95.0)
        self.assertEqual(result["KEN.002"]["anomaly_1m_pct"], 100.0)

    def test_normalizes_ke_pcode(self):
        df = pd.DataFrame([
            {"adm_level": "1", "PCODE": "KE1", "date": "2026-01-10",
             "version": "final", "r1q": 90.0, "r3q": 85.0},
        ])
        result = _aggregate_rainfall(df, min_counties=1)
        self.assertIn("KEN.001", result)
        self.assertEqual(result["KEN.001"]["anomaly_1m_pct"], 90.0)


if __name__ == "__main__":
    unittest.main()
