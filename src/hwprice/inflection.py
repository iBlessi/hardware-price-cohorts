# SPDX-License-Identifier: MIT
"""Two-tier rolling 7d-vs-30d price-inflection and composition-shift detector.

Rules:
1. Never bridge across ``method_version`` eras.
2. Floor robust scale at ``max(1.4826 * MAD, 0.02 * ref_base)`` so flat series never
   trigger division-by-zero ``inf`` false alarms.
3. Require BOTH variable-basket AND matched-cohort confirmation (>= +/-6.0% relative
   move with ``|robust_z| >= 2.5``) to emit ``PRICE_SPIKE_CONFIRMED`` or
   ``PRICE_DROP_CONFIRMED``. When only the variable median moves (>= +/-5.0%) or
   eligible SKU coverage drops (>= 2 SKUs and >= 12% of queried basket) while the
   pinned matched cohort stays flat, below threshold, or incomplete, emit
   ``COMPOSITION_SHIFT_WARNING`` so stockout churn is not misreported as inflation.
"""

from __future__ import annotations

import csv
import json
import statistics
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

FAMILY_METRICS: dict[str, dict[str, Any]] = {
    "gpu": {"index_col": "median_premium_pct", "is_pct_over_msrp": True, "unit": "pp_vs_msrp"},
    "ram": {"index_col": "median_cheapest_usd_per_gb", "is_pct_over_msrp": False, "unit": "usd_per_gb"},
    "ssd": {"index_col": "median_cheapest_usd_per_tb", "is_pct_over_msrp": False, "unit": "usd_per_tb"},
    "hdd": {"index_col": "median_cheapest_usd_per_tb", "is_pct_over_msrp": False, "unit": "usd_per_tb"},
    "cpu": {"index_col": "median_premium_pct", "is_pct_over_msrp": True, "unit": "pp_vs_msrp"},
    "oled": {"index_col": "median_vs_list_pct", "is_pct_over_msrp": True, "unit": "pp_vs_list"},
    "minipc": {"index_col": "median_vs_list_pct", "is_pct_over_msrp": True, "unit": "pp_vs_list"},
}

CONFIRMED_PCT = 6.0
COMPOSITION_PCT = 5.0
ROBUST_Z_CONFIRMED = 2.5
MAD_FLOOR_PCT = 2.0
SKU_DROP_COUNT = 2
SKU_DROP_PCT = 12.0
MIN_W7_DAYS = 3
MIN_REF_DAYS = 5


def _load_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def relative_move_pct(cur: float, ref: float, *, is_pct_over_msrp: bool) -> float:
    """Compute relative percentage change, rebasing MSRP/list-delta series to 100 + pct."""
    if is_pct_over_msrp:
        base_cur = 100.0 + cur
        base_ref = 100.0 + ref
        return ((base_cur - base_ref) / base_ref * 100.0) if base_ref > 0 else 0.0
    return ((cur - ref) / ref * 100.0) if ref > 0 else 0.0


def robust_z(cur: float, ref_values: list[float], ref_median: float, *, is_pct_over_msrp: bool) -> float:
    """Compute MAD-floored robust z-score using ``max(1.4826 * MAD, 0.02 * ref_base)``."""
    devs = [abs(x - ref_median) for x in ref_values]
    mad = statistics.median(devs) if devs else 0.0
    ref_base = (100.0 + ref_median) if is_pct_over_msrp else abs(ref_median)
    floor_scale = max(ref_base * (MAD_FLOOR_PCT / 100.0), 1e-6)
    scale = max(1.4826 * mad, floor_scale)
    return round((cur - ref_median) / scale, 2)


def evaluate_series(
    family: str,
    index_rows: list[dict[str, str]],
    matched_rows: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Evaluate one hardware family's latest method era for spikes, drops, or churn."""
    if family not in FAMILY_METRICS:
        raise ValueError(f"Unknown family '{family}'. Choose from: {', '.join(FAMILY_METRICS)}")
    spec = FAMILY_METRICS[family]
    col = spec["index_col"]
    is_pct = bool(spec["is_pct_over_msrp"])

    if not index_rows:
        return {"family": family, "status": "no_data", "alert": None}

    sorted_rows = sorted(index_rows, key=lambda r: r["capture_date_utc"])
    latest = sorted_rows[-1]
    mv = latest["method_version"].strip()
    era_rows = [r for r in sorted_rows if r["method_version"].strip() == mv]
    latest_day = latest["capture_date_utc"].strip()
    d_latest = date.fromisoformat(latest_day)

    vals = [
        (r["capture_date_utc"].strip(), float(r[col]), int(r["eligible_models"]), int(r["products_queried"]))
        for r in era_rows
    ]
    w7 = [v for ds, v, _, _ in vals if (d_latest - date.fromisoformat(ds)).days < 7]
    prior_30 = [v for ds, v, _, _ in vals[:-1] if 7 <= (d_latest - date.fromisoformat(ds)).days < 37]
    fallback_prior = [v for ds, v, _, _ in vals[:-1] if (d_latest - date.fromisoformat(ds)).days < 30]
    ref = prior_30 if len(prior_30) >= MIN_REF_DAYS else fallback_prior

    if len(w7) < MIN_W7_DAYS or len(ref) < MIN_REF_DAYS:
        return {
            "family": family,
            "method_version": mv,
            "latest_date": latest_day,
            "status": "insufficient_history",
            "era_days": len(vals),
            "alert": None,
        }

    m7 = statistics.median(w7)
    mref = statistics.median(ref)
    var_pct = round(relative_move_pct(m7, mref, is_pct_over_msrp=is_pct), 2)
    var_z = robust_z(m7, ref, mref, is_pct_over_msrp=is_pct)

    elig_prior = [e for ds, _, e, _ in vals[:-1] if (d_latest - date.fromisoformat(ds)).days <= 14]
    elig_cur = vals[-1][2]
    queried = vals[-1][3]
    sku_drop = round((statistics.median(elig_prior) - elig_cur), 1) if elig_prior else 0.0
    sku_drop_pct = round((sku_drop / queried * 100.0), 1) if queried > 0 else 0.0

    matched_pct: float | None = None
    matched_latest: float | None = None
    matched_ref_med: float | None = None
    matched_rows = matched_rows or []
    m_era = [
        (r["capture_date_utc"].strip(), float(r["median_value"]))
        for r in matched_rows
        if r.get("method_version", "").strip() == mv and (r.get("median_value") or "").strip() != ""
    ]
    mw7 = [v for ds, v in m_era if (d_latest - date.fromisoformat(ds)).days < 7]
    mprior = [v for ds, v in m_era if 7 <= (d_latest - date.fromisoformat(ds)).days < 37]
    mfallback = [v for ds, v in m_era[:-1] if (d_latest - date.fromisoformat(ds)).days < 30]
    mref_vals = mprior if len(mprior) >= MIN_REF_DAYS else mfallback
    if m_era:
        matched_latest = m_era[-1][1]
    if len(mw7) >= MIN_W7_DAYS and len(mref_vals) >= MIN_REF_DAYS:
        mm7 = statistics.median(mw7)
        mmref = statistics.median(mref_vals)
        matched_ref_med = round(mmref, 3)
        matched_pct = round(relative_move_pct(mm7, mmref, is_pct_over_msrp=is_pct), 2)

    alert: dict[str, Any] | None = None
    same_dir_confirmed = (
        matched_pct is not None
        and (
            (var_pct >= CONFIRMED_PCT and matched_pct >= CONFIRMED_PCT)
            or (var_pct <= -CONFIRMED_PCT and matched_pct <= -CONFIRMED_PCT)
        )
        and abs(var_z) >= ROBUST_Z_CONFIRMED
    )
    if same_dir_confirmed:
        kind = "PRICE_SPIKE_CONFIRMED" if var_pct > 0 else "PRICE_DROP_CONFIRMED"
        alert = {
            "kind": kind,
            "family": family,
            "date": latest_day,
            "method_version": mv,
            "variable_7d_vs_ref_pct": var_pct,
            "matched_7d_vs_ref_pct": matched_pct,
            "robust_z": var_z,
            "eligible_models": elig_cur,
            "products_queried": queried,
            "sku_drop_vs_14d_median": sku_drop,
        }
    elif abs(var_pct) >= COMPOSITION_PCT or (sku_drop >= SKU_DROP_COUNT and sku_drop_pct >= SKU_DROP_PCT):
        alert = {
            "kind": "COMPOSITION_SHIFT_WARNING",
            "family": family,
            "date": latest_day,
            "method_version": mv,
            "variable_7d_vs_ref_pct": var_pct,
            "matched_7d_vs_ref_pct": matched_pct,
            "robust_z": var_z,
            "eligible_models": elig_cur,
            "products_queried": queried,
            "sku_drop_vs_14d_median": sku_drop,
            "note": (
                "Variable-basket median or SKU coverage shifted while the pinned matched cohort "
                "remained flat, below threshold, or incomplete; treat as composition/stockout churn "
                "until confirmed by matched-cohort pricing."
            ),
        }

    return {
        "family": family,
        "method_version": mv,
        "latest_date": latest_day,
        "unit": spec["unit"],
        "era_days": len(vals),
        "latest_value": vals[-1][1],
        "rolling_7d_median": round(m7, 3),
        "reference_median": round(mref, 3),
        "variable_7d_vs_ref_pct": var_pct,
        "robust_z": var_z,
        "matched_latest": matched_latest,
        "matched_ref_median": matched_ref_med,
        "matched_7d_vs_ref_pct": matched_pct,
        "eligible_models": elig_cur,
        "products_queried": queried,
        "sku_drop_vs_14d_median": sku_drop,
        "status": alert["kind"] if alert else "normal",
        "alert": alert,
    }


def detect_all(
    data_dir: Path,
    out_path: Path | None = None,
    families: list[str] | None = None,
) -> dict[str, Any]:
    """Run inflection detection across selected families in ``data_dir``."""
    selected = families or list(FAMILY_METRICS)
    results: dict[str, Any] = {}
    alerts: list[dict[str, Any]] = []
    for fam in selected:
        idx = _load_csv(data_dir / f"{fam}-price-index.csv")
        matched = _load_csv(data_dir / f"{fam}-price-index-matched.csv")
        res = evaluate_series(fam, idx, matched)
        results[fam] = res
        if res.get("alert"):
            alerts.append(res["alert"])
    payload = {
        "schema": "hwprice:inflection-alerts:1",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "thresholds": {
            "confirmed_pct": CONFIRMED_PCT,
            "composition_pct": COMPOSITION_PCT,
            "robust_z_confirmed": ROBUST_Z_CONFIRMED,
            "mad_floor_pct_of_ref": MAD_FLOOR_PCT,
            "sku_drop_count": SKU_DROP_COUNT,
            "sku_drop_pct": SKU_DROP_PCT,
            "min_w7_days": MIN_W7_DAYS,
            "min_ref_days": MIN_REF_DAYS,
        },
        "alert_count": len(alerts),
        "confirmed_count": sum(1 for a in alerts if a["kind"].endswith("_CONFIRMED")),
        "composition_warning_count": sum(1 for a in alerts if a["kind"] == "COMPOSITION_SHIFT_WARNING"),
        "alerts": alerts,
        "families": results,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload
