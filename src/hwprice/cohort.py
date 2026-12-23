# SPDX-License-Identifier: MIT
"""Endpoint- and era-matched fixed-basket price index computation.

Computes matched-cohort index CSVs alongside variable-basket medians under four rules:
1. Never bridge across a ``method_version`` boundary: each contiguous era gets its own
   pinned ``basket_id``, ``basket_members`` list, and ``base_date`` (``index_value_base100 = 100.00``).
2. Deduplicate repeated ``(capture_date_utc, product_id)`` observations by taking the
   minimum in-band unit value, removing row-order sensitivity.
3. Never carry forward or impute missing cohort members: if any pinned member has no
   qualifying observation on a day, ``median_value``, ``index_value_base100``, and
   ``cohort_gap_vs_published`` are left blank and ``members_missing_today`` lists the gaps.
4. ``cohort_gap_vs_published`` equals
   ``(published_median - base_published_median) - (matched_median - base_matched_median)``
   inside the same ``method_version`` era. Because medians are nonlinear, this is a
   cohort-definition sensitivity statistic rather than an additive causal decomposition.
"""

from __future__ import annotations

import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

MATCHED_FIELDS = [
    "capture_date_utc",
    "method_version",
    "basket_id",
    "basket_members",
    "n_members",
    "median_value",
    "index_value_base100",
    "base_date",
    "members_missing_today",
    "cohort_gap_vs_published",
    "band_excluded_count",
]

FAMILY_SPECS: dict[str, dict[str, Any]] = {
    "gpu": {
        "obs_metric": "premium_pct",
        "series_metric": "median_premium_pct",
        "evidence_dir": "gpu-street-price-pilot",
        "unit": "pp_vs_msrp",
        "decimals": 2,
    },
    "ram": {
        "obs_metric": "usd_per_gb",
        "series_metric": "median_cheapest_usd_per_gb",
        "evidence_dir": "ram-usd-per-gb-pilot",
        "unit": "usd_per_gb",
        "decimals": 3,
    },
    "ssd": {
        "obs_metric": "usd_per_tb",
        "series_metric": "median_cheapest_usd_per_tb",
        "evidence_dir": "ssd-usd-per-tb-pilot",
        "unit": "usd_per_tb",
        "decimals": 2,
    },
    "hdd": {
        "obs_metric": "usd_per_tb",
        "series_metric": "median_cheapest_usd_per_tb",
        "evidence_dir": "hdd-usd-per-tb-pilot",
        "unit": "usd_per_tb",
        "decimals": 2,
    },
    "cpu": {
        "obs_metric": "premium_pct",
        "series_metric": "median_premium_pct",
        "evidence_dir": "cpu-street-price-pilot",
        "unit": "pp_vs_msrp",
        "decimals": 2,
    },
    "oled": {
        "obs_metric": "vs_list_pct",
        "series_metric": "median_vs_list_pct",
        "evidence_dir": "oled-monitor-price-pilot",
        "unit": "pp_vs_list",
        "decimals": 2,
    },
    "minipc": {
        "obs_metric": "vs_list_pct",
        "series_metric": "median_vs_list_pct",
        "evidence_dir": "minipc-price-pilot",
        "unit": "pp_vs_list",
        "decimals": 2,
    },
}

# Dated pinned cohorts matching the published CC BY 4.0 method eras.
PINNED_BASKETS: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {
    (
        "gpu",
        "gpu-street-price-discovery-v1",
    ): (
        "gpu-discovery-v1-7models-20260914",
        (
            "geforce-rtx-5060-ti-16gb",
            "geforce-rtx-5070-12gb",
            "geforce-rtx-5070-ti-16gb",
            "geforce-rtx-5080-16gb",
            "geforce-rtx-5090-32gb",
            "radeon-rx-9070-16gb",
            "radeon-rx-9070-xt-16gb",
        ),
    ),
    (
        "gpu",
        "gpu-street-price-newegg-direct-v2",
    ): (
        "gpu-direct-v2-7models-20260926",
        (
            "geforce-rtx-5060-ti-16gb",
            "geforce-rtx-5070-12gb",
            "geforce-rtx-5070-ti-16gb",
            "geforce-rtx-5080-16gb",
            "radeon-rx-9060-xt-16gb",
            "radeon-rx-9070-16gb",
            "radeon-rx-9070-xt-16gb",
        ),
    ),
    (
        "gpu",
        "gpu-street-price-newegg-affiliate-feed-v1",
    ): (
        "gpu-feed-v1-6models-20261117",
        (
            "geforce-rtx-5060-ti-16gb",
            "geforce-rtx-5070-12gb",
            "geforce-rtx-5070-ti-16gb",
            "geforce-rtx-5080-16gb",
            "radeon-rx-9060-xt-16gb",
            "radeon-rx-9070-xt-16gb",
        ),
    ),
    (
        "gpu",
        "gpu-street-price-newegg-affiliate-feed-v2",
    ): (
        "gpu-feed-v2-6models-20261202",
        (
            "geforce-rtx-5060-ti-16gb",
            "geforce-rtx-5070-12gb",
            "geforce-rtx-5070-ti-16gb",
            "geforce-rtx-5080-16gb",
            "radeon-rx-9060-xt-16gb",
            "radeon-rx-9070-xt-16gb",
        ),
    ),
    (
        "ram",
        "ram-usd-per-gb-discovery-v2+cas-exact-v1",
    ): (
        "ram-discovery-v2-6models-20260830",
        (
            "corsair-dominator-titanium-6000c30",
            "corsair-vengeance-6000c30",
            "corsair-vengeance-rgb-6000c30",
            "gskill-ripjaws-s5-6000c30",
            "gskill-trident-z5-neo-6000c30",
            "gskill-trident-z5-rgb-6400c32",
        ),
    ),
    (
        "ram",
        "ram-usd-per-gb-newegg-direct-v4",
    ): (
        "ram-direct-v4-9models-20261011",
        (
            "corsair-dominator-titanium-6000c30",
            "corsair-vengeance-6000c30",
            "corsair-vengeance-rgb-6000c30",
            "gskill-flare-x5-6000c30",
            "gskill-ripjaws-s5-6000c30",
            "gskill-trident-z5-neo-6000c30",
            "gskill-trident-z5-rgb-6400c32",
            "kingston-fury-beast-6000c30",
            "teamgroup-delta-rgb-6000c30",
        ),
    ),
    (
        "ram",
        "ram-usd-per-gb-newegg-affiliate-feed-v1",
    ): (
        "ram-feed-v1-7models-20261117",
        (
            "corsair-vengeance-6000c30",
            "corsair-vengeance-rgb-6000c30",
            "gskill-flare-x5-6000c30",
            "gskill-ripjaws-s5-6000c30",
            "gskill-trident-z5-neo-6000c30",
            "gskill-trident-z5-rgb-6400c32",
            "kingston-fury-beast-6000c30",
        ),
    ),
    (
        "ram",
        "ram-usd-per-gb-newegg-affiliate-feed-v2",
    ): (
        "ram-feed-v2-7models-20261202",
        (
            "corsair-vengeance-6000c30",
            "corsair-vengeance-rgb-6000c30",
            "gskill-flare-x5-6000c30",
            "gskill-ripjaws-s5-6000c30",
            "gskill-trident-z5-neo-6000c30",
            "gskill-trident-z5-rgb-6400c32",
            "kingston-fury-beast-6000c30",
        ),
    ),
    (
        "ssd",
        "ssd-usd-per-tb-newegg-direct-v3",
    ): (
        "ssd-direct-v3-12models-20260929",
        (
            "crucial-p310-2tb",
            "kingston-kc3000-2tb",
            "kingston-nv3-2tb",
            "samsung-9100-pro-2tb",
            "samsung-990-evo-plus-2tb",
            "samsung-990-pro-2tb",
            "teamgroup-cardea-a440-2tb",
            "teamgroup-mp44-2tb",
            "teamgroup-t-force-g50-2tb",
            "wd-black-sn7100-2tb",
            "wd-black-sn850x-2tb",
            "wd-blue-sn5100-2tb",
        ),
    ),
    (
        "ssd",
        "ssd-usd-per-tb-newegg-affiliate-feed-v1",
    ): (
        "ssd-feed-v1-6models-20261117",
        (
            "kingston-nv3-2tb",
            "teamgroup-cardea-a440-2tb",
            "teamgroup-mp44-2tb",
            "teamgroup-t-force-g50-2tb",
            "wd-black-sn7100-2tb",
            "wd-blue-sn5100-2tb",
        ),
    ),
    (
        "ssd",
        "ssd-usd-per-tb-newegg-affiliate-feed-v2",
    ): (
        "ssd-feed-v2-4models-20261127",
        (
            "corsair-mp700-pro-2tb",
            "msi-spatium-m470-pro-2tb",
            "teamgroup-t-force-g50-2tb",
            "teamgroup-t-force-g70-pro-graphene-2tb",
        ),
    ),
    (
        "ssd",
        "ssd-usd-per-tb-newegg-affiliate-feed-v3",
    ): (
        "ssd-feed-v3-6models-20261202",
        (
            "corsair-mp700-pro-2tb",
            "kingston-nv3-2tb",
            "msi-spatium-m470-pro-2tb",
            "samsung-9100-pro-2tb",
            "teamgroup-t-force-g50-2tb",
            "teamgroup-t-force-g70-pro-graphene-2tb",
        ),
    ),
    (
        "hdd",
        "hdd-usd-per-tb-newegg-affiliate-feed-v1",
    ): (
        "hdd-feed-v1-7models-20261120",
        (
            "seagate-barracuda-8tb",
            "seagate-exos-7e10-8tb",
            "seagate-ironwolf-8tb",
            "wd-blue-8tb",
            "wd-gold-8tb",
            "wd-red-plus-8tb",
            "wd-red-pro-8tb",
        ),
    ),
    (
        "hdd",
        "hdd-usd-per-tb-newegg-affiliate-feed-v2",
    ): (
        "hdd-feed-v2-6models-20261202",
        (
            "seagate-barracuda-8tb",
            "seagate-exos-7e10-8tb",
            "seagate-ironwolf-8tb",
            "wd-blue-8tb",
            "wd-gold-8tb",
            "wd-red-pro-8tb",
        ),
    ),
}


def _fmt(val: float, decimals: int) -> str:
    return f"{round(val, decimals):.{decimals}f}"


def load_out_of_band_models_by_day(
    evidence_root: Path | None,
    evidence_dir: str,
) -> dict[str, set[str]]:
    """Return product IDs marked out-of-band in optional per-day ``summary.json`` receipts."""
    out: dict[str, set[str]] = defaultdict(set)
    if evidence_root is None or not evidence_root.exists():
        return out
    for day_dir in evidence_root.iterdir():
        if not day_dir.is_dir():
            continue
        summary_path = day_dir / evidence_dir / "summary.json"
        if not summary_path.exists():
            continue
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for item in summary.get("cheapest_observed_offer_by_model") or []:
            bstatus = (item.get("band_status") or "in_band").strip()
            if bstatus not in ("", "in_band") and item.get("product_id"):
                out[day_dir.name].add(str(item["product_id"]))
    return out


def load_min_observations(
    obs_path: Path,
    metric_col: str,
    out_of_band_by_day: dict[str, set[str]] | None = None,
) -> dict[str, dict[str, float]]:
    """Return lowest in-band observed metric value per ``(capture_date_utc, product_id)``."""
    by_day: dict[str, dict[str, float]] = defaultdict(dict)
    oob = out_of_band_by_day or {}
    with obs_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("band_status", "in_band") not in ("", "in_band"):
                continue
            day = (row.get("capture_date_utc") or "").strip()
            pid = (row.get("product_id") or "").strip()
            raw_val = (row.get(metric_col) or "").strip()
            if not day or not pid or not raw_val or pid in oob.get(day, set()):
                continue
            val = float(raw_val)
            if pid not in by_day[day] or val < by_day[day][pid]:
                by_day[day][pid] = val
    return dict(by_day)


def count_band_excluded(
    evidence_root: Path | None,
    evidence_dir: str,
    day: str,
) -> int:
    """Count models excluded by sanity-band checks in an optional receipt directory."""
    if evidence_root is None:
        return 0
    summary_path = evidence_root / day / evidence_dir / "summary.json"
    if not summary_path.exists():
        return 0
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    excluded_ids: set[str] = set()
    for item in summary.get("cheapest_observed_offer_by_model") or []:
        if (item.get("band_status") or "in_band").strip() not in ("", "in_band") and item.get("product_id"):
            excluded_ids.add(str(item["product_id"]))
    for item in summary.get("models_without_offer") or []:
        ex = item.get("cheapest_excluded") or {}
        reasons = ex.get("excluded_by") or []
        if "price_outside_sanity_range" in reasons and item.get("product_id"):
            excluded_ids.add(str(item["product_id"]))
    for warn in summary.get("band_warnings") or []:
        if warn.get("product_id"):
            excluded_ids.add(str(warn["product_id"]))
    return len(excluded_ids)


def build_family_matched_rows(
    family: str,
    series_path: Path,
    obs_path: Path,
    *,
    evidence_root: Path | None = None,
    pinned_baskets: dict[tuple[str, str], tuple[str, tuple[str, ...]]] | None = None,
) -> list[dict[str, Any]]:
    """Generate matched-cohort index rows for every date in ``series_path``."""
    if family not in FAMILY_SPECS:
        raise ValueError(f"Unknown family '{family}'. Choose from: {', '.join(FAMILY_SPECS)}")
    spec = FAMILY_SPECS[family]
    decimals = int(spec["decimals"])
    baskets = PINNED_BASKETS if pinned_baskets is None else pinned_baskets
    oob = load_out_of_band_models_by_day(evidence_root, spec["evidence_dir"])
    by_day = load_min_observations(obs_path, spec["obs_metric"], out_of_band_by_day=oob)

    with series_path.open("r", encoding="utf-8", newline="") as handle:
        series_rows = sorted(csv.DictReader(handle), key=lambda r: r["capture_date_utc"])

    eras: list[tuple[str, list[dict[str, str]]]] = []
    for srow in series_rows:
        mv = srow["method_version"].strip()
        if not eras or eras[-1][0] != mv:
            eras.append((mv, [srow]))
        else:
            eras[-1][1].append(srow)

    out_rows: list[dict[str, Any]] = []
    for mv, era_rows in eras:
        base_date = era_rows[0]["capture_date_utc"].strip()
        last_date = era_rows[-1]["capture_date_utc"].strip()
        key = (family, mv)
        if key in baskets:
            basket_id, members = baskets[key]
            pinned = tuple(sorted(members))
        else:
            overlap = sorted(set(by_day.get(base_date, {})) & set(by_day.get(last_date, {})))
            pinned = tuple(overlap)
            basket_id = f"{family}-{mv}-{len(pinned)}models-{base_date.replace('-', '')}"

        members_joined = ";".join(pinned)
        base_published = float(era_rows[0][spec["series_metric"]])
        base_day_obs = by_day.get(base_date, {})
        base_missing = [pid for pid in pinned if pid not in base_day_obs]
        base_matched: float | None = None
        if pinned and not base_missing:
            base_matched = float(statistics.median(base_day_obs[pid] for pid in pinned))

        for srow in era_rows:
            day = srow["capture_date_utc"].strip()
            pub_val = float(srow[spec["series_metric"]])
            day_obs = by_day.get(day, {})
            present = [pid for pid in pinned if pid in day_obs]
            missing = [pid for pid in pinned if pid not in day_obs]
            band_excluded = count_band_excluded(evidence_root, spec["evidence_dir"], day)

            if not pinned or missing or base_matched is None:
                out_rows.append(
                    {
                        "capture_date_utc": day,
                        "method_version": mv,
                        "basket_id": basket_id,
                        "basket_members": members_joined,
                        "n_members": len(present),
                        "median_value": "",
                        "index_value_base100": "",
                        "base_date": base_date,
                        "members_missing_today": ";".join(missing),
                        "cohort_gap_vs_published": "",
                        "band_excluded_count": band_excluded,
                    }
                )
                continue

            matched_med = float(statistics.median(day_obs[pid] for pid in pinned))
            if day == base_date:
                idx_str = "100.00"
            elif base_matched != 0.0:
                idx_str = f"{round((matched_med / base_matched) * 100.0, 2):.2f}"
            else:
                idx_str = ""

            gap = (pub_val - base_published) - (matched_med - base_matched)
            out_rows.append(
                {
                    "capture_date_utc": day,
                    "method_version": mv,
                    "basket_id": basket_id,
                    "basket_members": members_joined,
                    "n_members": len(pinned),
                    "median_value": _fmt(matched_med, decimals),
                    "index_value_base100": idx_str,
                    "base_date": base_date,
                    "members_missing_today": "",
                    "cohort_gap_vs_published": _fmt(gap, decimals),
                    "band_excluded_count": band_excluded,
                }
            )

    return out_rows


def write_matched_csv(out_path: Path, rows: list[dict[str, Any]]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MATCHED_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_matched_json(out_path: Path, family: str, rows: list[dict[str, Any]]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "dataset_id": f"hardware-price-cohorts-{family}-matched",
        "family": family,
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "fields": MATCHED_FIELDS,
        "row_count": len(rows),
        "latest_capture_date_utc": rows[-1]["capture_date_utc"] if rows else "",
        "rows": rows,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def build_all(
    data_dir: Path,
    out_dir: Path | None = None,
    evidence_root: Path | None = None,
    families: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Rebuild matched-cohort CSV and JSON files for the selected families."""
    target_out = out_dir or data_dir
    selected = families or list(FAMILY_SPECS)
    summary: dict[str, dict[str, Any]] = {}
    for fam in selected:
        series_path = data_dir / f"{fam}-price-index.csv"
        obs_path = data_dir / f"{fam}-price-observations.csv"
        out_path = target_out / f"{fam}-price-index-matched.csv"
        out_json_path = target_out / f"{fam}-price-index-matched.json"
        rows = build_family_matched_rows(fam, series_path, obs_path, evidence_root=evidence_root)
        write_matched_csv(out_path, rows)
        write_matched_json(out_json_path, fam, rows)
        latest = rows[-1] if rows else {}
        summary[fam] = {
            "rows": len(rows),
            "csv_file": out_path.name,
            "json_file": out_json_path.name,
            "latest_date": latest.get("capture_date_utc"),
            "latest_basket_id": latest.get("basket_id"),
            "latest_n_members": latest.get("n_members"),
            "latest_median": latest.get("median_value"),
            "latest_index_base100": latest.get("index_value_base100"),
            "latest_cohort_gap": latest.get("cohort_gap_vs_published"),
        }
    return summary


def audit_eras(data_dir: Path, families: list[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Summarize variable-vs-matched drift across every contiguous method era."""
    selected = families or list(FAMILY_SPECS)
    report: dict[str, list[dict[str, Any]]] = {}
    for fam in selected:
        spec = FAMILY_SPECS[fam]
        idx_path = data_dir / f"{fam}-price-index.csv"
        mat_path = data_dir / f"{fam}-price-index-matched.csv"
        if not idx_path.exists() or not mat_path.exists():
            report[fam] = []
            continue
        with idx_path.open("r", encoding="utf-8", newline="") as fh:
            idx_rows = sorted(csv.DictReader(fh), key=lambda r: r["capture_date_utc"])
        with mat_path.open("r", encoding="utf-8", newline="") as fh:
            mat_by_key = {
                (r["capture_date_utc"].strip(), r["method_version"].strip()): r
                for r in csv.DictReader(fh)
            }
        eras: list[tuple[str, list[dict[str, str]]]] = []
        for row in idx_rows:
            mv = row["method_version"].strip()
            if not eras or eras[-1][0] != mv:
                eras.append((mv, [row]))
            else:
                eras[-1][1].append(row)
        fam_eras: list[dict[str, Any]] = []
        for mv, erows in eras:
            base = erows[0]
            end = erows[-1]
            m_base = mat_by_key.get((base["capture_date_utc"].strip(), mv), {})
            m_end = mat_by_key.get((end["capture_date_utc"].strip(), mv), {})
            missing_days = sum(
                1
                for r in erows
                if (mat_by_key.get((r["capture_date_utc"].strip(), mv), {}).get("members_missing_today") or "").strip()
            )
            pub_base = float(base[spec["series_metric"]])
            pub_end = float(end[spec["series_metric"]])
            pub_delta = round(pub_end - pub_base, int(spec["decimals"]))
            m_base_val = float(m_base["median_value"]) if m_base.get("median_value") else None
            m_end_val = float(m_end["median_value"]) if m_end.get("median_value") else None
            m_delta = (
                round(m_end_val - m_base_val, int(spec["decimals"]))
                if m_base_val is not None and m_end_val is not None
                else None
            )
            gap = (
                round(pub_delta - m_delta, int(spec["decimals"]))
                if m_delta is not None
                else None
            )
            fam_eras.append(
                {
                    "method_version": mv,
                    "unit": spec["unit"],
                    "base_date": base["capture_date_utc"].strip(),
                    "latest_date": end["capture_date_utc"].strip(),
                    "days": len(erows),
                    "missing_member_days": missing_days,
                    "basket_id": m_end.get("basket_id", ""),
                    "published_base": pub_base,
                    "published_latest": pub_end,
                    "published_delta": pub_delta,
                    "matched_base": m_base_val,
                    "matched_latest": m_end_val,
                    "matched_delta": m_delta,
                    "cohort_gap_vs_published": gap,
                }
            )
        report[fam] = fam_eras
    return report
