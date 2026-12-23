# SPDX-License-Identifier: MIT
"""Unit tests for hwprice running against both synthetic edge cases and bundled CC BY 4.0 CSVs."""

from __future__ import annotations

import csv
import io
import json
import math
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
sys.path.insert(0, str(ROOT / "src"))

from hwprice import cli, cohort, inflection  # noqa: E402


def _make_idx_rows(
    start: str,
    values: list[float],
    mv: str,
    col: str,
    eligible: list[int] | None = None,
    queried: int = 12,
) -> list[dict[str, str]]:
    d0 = date.fromisoformat(start)
    elig = eligible if eligible is not None else [8] * len(values)
    return [
        {
            "capture_date_utc": (d0 + timedelta(days=i)).isoformat(),
            "method_version": mv,
            "products_queried": str(queried),
            "eligible_models": str(elig[i]),
            col: str(val),
        }
        for i, val in enumerate(values)
    ]


def _make_matched_rows(start: str, values: list[float], mv: str) -> list[dict[str, str]]:
    d0 = date.fromisoformat(start)
    return [
        {
            "capture_date_utc": (d0 + timedelta(days=i)).isoformat(),
            "method_version": mv,
            "median_value": str(val),
        }
        for i, val in enumerate(values)
    ]


class CohortIndexTests(unittest.TestCase):
    def test_missing_member_blanks_index_and_never_carries_forward(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series = root / "ssd-price-index.csv"
            obs = root / "ssd-price-observations.csv"
            series.write_text(
                "capture_date_utc,method_version,products_queried,eligible_models,"
                "median_cheapest_usd_per_tb,min_usd_per_tb,max_usd_per_tb,"
                "median_cheapest_price_usd,publish_ready\n"
                "2026-11-27,ssd-v2,17,3,160.0,150.0,200.0,320.0,True\n"
                "2026-11-28,ssd-v2,17,2,180.0,160.0,200.0,360.0,True\n"
                "2026-11-29,ssd-v2,17,3,170.0,160.0,210.0,340.0,True\n",
                encoding="utf-8",
            )
            obs.write_text(
                "capture_date_utc,product_id,product_label,capacity_tb,title,seller,price_usd,usd_per_tb,verification_status\n"
                "2026-11-27,drive-a,Drive A,2,A high,Seller,340.0,170.0,feed\n"
                "2026-11-27,drive-a,Drive A,2,A low,Seller,300.0,150.0,feed\n"
                "2026-11-27,drive-b,Drive B,2,B,Seller,320.0,160.0,feed\n"
                "2026-11-27,drive-c,Drive C,2,C,Seller,400.0,200.0,feed\n"
                "2026-11-28,drive-b,Drive B,2,B,Seller,320.0,160.0,feed\n"
                "2026-11-28,drive-c,Drive C,2,C,Seller,400.0,200.0,feed\n"
                "2026-11-29,drive-a,Drive A,2,A,Seller,320.0,160.0,feed\n"
                "2026-11-29,drive-b,Drive B,2,B,Seller,340.0,170.0,feed\n"
                "2026-11-29,drive-c,Drive C,2,C,Seller,420.0,210.0,feed\n",
                encoding="utf-8",
            )
            pinned = {("ssd", "ssd-v2"): ("ssd-v2-3m", ("drive-a", "drive-b", "drive-c"))}
            rows = cohort.build_family_matched_rows("ssd", series, obs, pinned_baskets=pinned)
            self.assertEqual(rows[0]["median_value"], "160.00")
            self.assertEqual(rows[0]["index_value_base100"], "100.00")
            self.assertEqual(rows[1]["members_missing_today"], "drive-a")
            self.assertEqual(rows[1]["median_value"], "")
            self.assertEqual(rows[1]["index_value_base100"], "")
            self.assertEqual(rows[2]["median_value"], "170.00")
            self.assertEqual(rows[2]["index_value_base100"], "106.25")

    def test_duplicate_observation_uses_minimum_value_regardless_of_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            obs = Path(tmp) / "obs.csv"
            obs.write_text(
                "capture_date_utc,product_id,usd_per_tb,band_status\n"
                "2026-12-01,p1,180.0,in_band\n"
                "2026-12-01,p1,145.5,in_band\n"
                "2026-12-01,p1,199.9,in_band\n",
                encoding="utf-8",
            )
            res = cohort.load_min_observations(obs, "usd_per_tb")
            self.assertEqual(res["2026-12-01"]["p1"], 145.5)

    def test_out_of_band_rows_are_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            obs = Path(tmp) / "obs.csv"
            obs.write_text(
                "capture_date_utc,product_id,usd_per_tb,band_status\n"
                "2026-12-01,p1,50.0,below_expected\n"
                "2026-12-01,p1,150.0,in_band\n"
                "2026-12-01,p2,999.0,above_expected\n",
                encoding="utf-8",
            )
            res = cohort.load_min_observations(obs, "usd_per_tb")
            self.assertEqual(res["2026-12-01"]["p1"], 150.0)
            self.assertNotIn("p2", res["2026-12-01"])

    def test_method_version_boundary_resets_base_date_and_base100(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series = root / "gpu-price-index.csv"
            obs = root / "gpu-price-observations.csv"
            series.write_text(
                "capture_date_utc,method_version,products_queried,eligible_models,"
                "median_premium_pct,min_premium_pct,max_premium_pct,"
                "median_cheapest_price_usd,publish_ready\n"
                "2026-10-10,gpu-v1,8,2,50.0,40.0,60.0,800.0,False\n"
                "2026-11-17,gpu-v2,8,2,80.0,70.0,90.0,950.0,False\n"
                "2026-11-18,gpu-v2,8,2,88.0,78.0,98.0,990.0,False\n",
                encoding="utf-8",
            )
            obs.write_text(
                "capture_date_utc,product_id,premium_pct\n"
                "2026-10-10,g1,40.0\n2026-10-10,g2,60.0\n"
                "2026-11-17,g1,70.0\n2026-11-17,g2,90.0\n"
                "2026-11-18,g1,78.0\n2026-11-18,g2,98.0\n",
                encoding="utf-8",
            )
            pinned = {
                ("gpu", "gpu-v1"): ("gpu-v1-2m", ("g1", "g2")),
                ("gpu", "gpu-v2"): ("gpu-v2-2m", ("g1", "g2")),
            }
            rows = cohort.build_family_matched_rows("gpu", series, obs, pinned_baskets=pinned)
            self.assertEqual(rows[0]["base_date"], "2026-10-10")
            self.assertEqual(rows[0]["index_value_base100"], "100.00")
            self.assertEqual(rows[1]["base_date"], "2026-11-17")
            self.assertEqual(rows[1]["index_value_base100"], "100.00")
            self.assertEqual(rows[2]["index_value_base100"], "110.00")

    def test_bundled_ssd_v2_reproduces_cohort_gap_endpoint(self) -> None:
        rows = cohort.build_family_matched_rows(
            "ssd",
            DATA_DIR / "ssd-price-index.csv",
            DATA_DIR / "ssd-price-observations.csv",
        )
        ssd_v2 = [r for r in rows if r["method_version"] == "ssd-usd-per-tb-newegg-affiliate-feed-v2"]
        self.assertEqual(ssd_v2[0]["capture_date_utc"], "2026-11-27")
        self.assertEqual(ssd_v2[0]["median_value"], "175.00")
        self.assertEqual(ssd_v2[-1]["capture_date_utc"], "2026-12-01")
        self.assertEqual(ssd_v2[-1]["median_value"], "178.25")
        self.assertEqual(ssd_v2[-1]["cohort_gap_vs_published"], "31.75")

    def test_bundled_gpu_and_hdd_v1_reproduce_endpoints(self) -> None:
        gpu_rows = cohort.build_family_matched_rows(
            "gpu",
            DATA_DIR / "gpu-price-index.csv",
            DATA_DIR / "gpu-price-observations.csv",
        )
        gpu_v1 = [r for r in gpu_rows if r["method_version"] == "gpu-street-price-newegg-affiliate-feed-v1"]
        self.assertEqual(gpu_v1[0]["median_value"], "87.35")
        self.assertEqual(gpu_v1[-1]["median_value"], "94.85")
        self.assertEqual(gpu_v1[-1]["cohort_gap_vs_published"], "0.80")

        hdd_rows = cohort.build_family_matched_rows(
            "hdd",
            DATA_DIR / "hdd-price-index.csv",
            DATA_DIR / "hdd-price-observations.csv",
        )
        hdd_v1 = [r for r in hdd_rows if r["method_version"] == "hdd-usd-per-tb-newegg-affiliate-feed-v1"]
        self.assertEqual(hdd_v1[0]["median_value"], "43.75")
        self.assertEqual(hdd_v1[-1]["median_value"], "43.75")
        self.assertEqual(hdd_v1[-1]["cohort_gap_vs_published"], "-1.56")

    def test_all_seven_families_reproduce_bundled_matched_csvs(self) -> None:
        cols = [
            "capture_date_utc",
            "method_version",
            "basket_id",
            "n_members",
            "median_value",
            "index_value_base100",
            "base_date",
            "members_missing_today",
            "cohort_gap_vs_published",
        ]
        for fam in cohort.FAMILY_SPECS:
            rebuilt = cohort.build_family_matched_rows(
                fam,
                DATA_DIR / f"{fam}-price-index.csv",
                DATA_DIR / f"{fam}-price-observations.csv",
            )
            with (DATA_DIR / f"{fam}-price-index-matched.csv").open("r", encoding="utf-8", newline="") as fh:
                published = list(csv.DictReader(fh))
            self.assertEqual(len(rebuilt), len(published), f"Row count mismatch for {fam}")
            for r, p in zip(rebuilt, published):
                for c in cols:
                    self.assertEqual(str(r[c]), str(p[c]), f"{fam} {r['capture_date_utc']} col {c}")

    def test_unknown_family_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            cohort.build_family_matched_rows("psu", DATA_DIR / "gpu-price-index.csv", DATA_DIR / "gpu-price-observations.csv")

    def test_ram_correction_metadata_schema(self) -> None:
        doc = json.loads((DATA_DIR / "ram-price-correction-2026-10-11.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["correction_version"], "cas-exact-v1")
        self.assertEqual(doc["variant_correction"]["rows_relabelled"], 47)
        self.assertEqual(doc["latest_capture"]["eligible_models_before_correction"], 9)
        self.assertEqual(doc["latest_capture"]["eligible_models_after_correction"], 4)


class InflectionDetectorTests(unittest.TestCase):
    def test_flat_series_with_variable_jump_emits_composition_warning(self) -> None:
        mv = "hdd-usd-per-tb-test-v2"
        idx = _make_idx_rows("2026-12-01", [42.5] * 10 + [45.31] * 7, mv, "median_cheapest_usd_per_tb")
        mat = _make_matched_rows("2026-12-01", [42.5] * 17, mv)
        res = inflection.evaluate_series("hdd", idx, mat)
        self.assertEqual(res["status"], "COMPOSITION_SHIFT_WARNING")
        self.assertTrue(math.isfinite(res["robust_z"]))
        self.assertEqual(res["alert"]["matched_7d_vs_ref_pct"], 0.0)

    def test_variable_and_matched_spike_confirms_price_spike(self) -> None:
        mv = "ssd-usd-per-tb-test-v3"
        idx = _make_idx_rows("2026-12-01", [150.0] * 10 + [175.0] * 7, mv, "median_cheapest_usd_per_tb")
        mat = _make_matched_rows("2026-12-01", [150.0] * 10 + [172.0] * 7, mv)
        res = inflection.evaluate_series("ssd", idx, mat)
        self.assertEqual(res["status"], "PRICE_SPIKE_CONFIRMED")
        self.assertGreaterEqual(res["variable_7d_vs_ref_pct"], 6.0)
        self.assertGreaterEqual(res["matched_7d_vs_ref_pct"], 6.0)

    def test_variable_and_matched_drop_confirms_price_drop(self) -> None:
        mv = "ssd-usd-per-tb-test-v3"
        idx = _make_idx_rows("2026-12-01", [200.0] * 10 + [170.0] * 7, mv, "median_cheapest_usd_per_tb")
        mat = _make_matched_rows("2026-12-01", [200.0] * 10 + [175.0] * 7, mv)
        res = inflection.evaluate_series("ssd", idx, mat)
        self.assertEqual(res["status"], "PRICE_DROP_CONFIRMED")
        self.assertLessEqual(res["variable_7d_vs_ref_pct"], -6.0)
        self.assertLessEqual(res["matched_7d_vs_ref_pct"], -6.0)

    def test_sku_coverage_drop_emits_composition_warning(self) -> None:
        mv = "gpu-test-v1"
        elig = [10] * 16 + [7]
        idx = _make_idx_rows("2026-12-01", [50.0] * 17, mv, "median_premium_pct", eligible=elig, queried=12)
        mat = _make_matched_rows("2026-12-01", [50.0] * 17, mv)
        res = inflection.evaluate_series("gpu", idx, mat)
        self.assertEqual(res["status"], "COMPOSITION_SHIFT_WARNING")
        self.assertGreaterEqual(res["alert"]["sku_drop_vs_14d_median"], 2.0)

    def test_never_bridges_method_version_eras(self) -> None:
        old_era = _make_idx_rows("2026-11-17", [100.0] * 14, "ssd-v1", "median_cheapest_usd_per_tb")
        new_era = _make_idx_rows("2026-12-01", [200.0] * 5, "ssd-v2", "median_cheapest_usd_per_tb")
        res = inflection.evaluate_series("ssd", old_era + new_era, [])
        self.assertEqual(res["status"], "insufficient_history")
        self.assertIsNone(res["alert"])

    def test_bundled_data_detection_and_single_day_series(self) -> None:
        payload = inflection.detect_all(data_dir=DATA_DIR, out_path=None)
        self.assertEqual(payload["families"]["gpu"]["status"], "normal")
        self.assertEqual(payload["families"]["ram"]["status"], "normal")
        self.assertNotEqual(payload["families"]["hdd"]["status"], "PRICE_SPIKE_CONFIRMED")
        for fam in ("cpu", "oled", "minipc"):
            self.assertEqual(payload["families"][fam]["status"], "insufficient_history")

    def test_msrp_delta_rebase_avoids_divide_by_zero(self) -> None:
        # Moving from 0% over MSRP to +10% over MSRP is a +10% move on a 100-based price ratio.
        self.assertAlmostEqual(inflection.relative_move_pct(10.0, 0.0, is_pct_over_msrp=True), 10.0)
        z = inflection.robust_z(10.0, [0.0] * 7, 0.0, is_pct_over_msrp=True)
        self.assertEqual(z, 5.0)


class CliSmokeTests(unittest.TestCase):
    def test_cli_list_detect_audit_and_index(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["list", "--data-dir", str(DATA_DIR), "--json"])
        self.assertEqual(rc, 0)
        listed = json.loads(buf.getvalue())
        self.assertEqual(len(listed), 7)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["detect", "--data-dir", str(DATA_DIR), "--json"])
        self.assertEqual(rc, 0)
        det = json.loads(buf.getvalue())
        self.assertEqual(det["schema"], "hwprice:inflection-alerts:1")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["audit", "--data-dir", str(DATA_DIR), "--json"])
        self.assertEqual(rc, 0)
        aud = json.loads(buf.getvalue())
        self.assertIn("ssd", aud)
        self.assertGreaterEqual(len(aud["ssd"]), 3)

        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["index", "--data-dir", str(DATA_DIR), "--out-dir", tmp, "--families", "gpu,ssd"])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "gpu-price-index-matched.csv").exists())
            self.assertTrue((Path(tmp) / "ssd-price-index-matched.json").exists())

    def test_bundled_data_contains_zero_affiliate_urls(self) -> None:
        banned = (
            "linksynergy",
            "techfuelhq-20",
            "amazon.com",
            "amzn.to",
            "anrdoezrs",
            "jdoqocy",
            "dpbolvw",
            "tkqlhce",
            "kqzyfj",
            "tag=",
            "murl=",
            "sid=4715270",
            "pid=101825417",
        )
        for path in DATA_DIR.iterdir():
            if path.is_file():
                low = path.read_text(encoding="utf-8").lower()
                for token in banned:
                    self.assertNotIn(token, low, f"Found '{token}' in {path.name}")


if __name__ == "__main__":
    unittest.main()
