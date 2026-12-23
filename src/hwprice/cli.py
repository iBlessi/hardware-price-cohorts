# SPDX-License-Identifier: MIT
"""Command-line interface for hwprice."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from .cohort import FAMILY_SPECS, audit_eras, build_all
from .inflection import detect_all


def _default_data_dir() -> Path:
    candidates = [
        Path(__file__).resolve().parents[2] / "data",
        Path(sys.prefix) / "share" / "hwprice" / "data",
        Path.cwd() / "data",
    ]
    for cand in candidates:
        if (cand / "gpu-price-index.csv").exists():
            return cand
    return Path("data")


def _parse_families(raw: str) -> list[str]:
    if raw.strip().lower() == "all":
        return list(FAMILY_SPECS)
    fams = [part.strip().lower() for part in raw.split(",") if part.strip()]
    unknown = [f for f in fams if f not in FAMILY_SPECS]
    if unknown:
        raise ValueError(f"Unknown family(s): {', '.join(unknown)}. Valid: {', '.join(FAMILY_SPECS)}")
    return fams


def _cmd_list(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir
    rows_out = []
    for fam in FAMILY_SPECS:
        idx_path = data_dir / f"{fam}-price-index.csv"
        obs_path = data_dir / f"{fam}-price-observations.csv"
        if not idx_path.exists():
            continue
        with idx_path.open("r", encoding="utf-8", newline="") as fh:
            idx_rows = list(csv.DictReader(fh))
        with obs_path.open("r", encoding="utf-8", newline="") as fh:
            obs_count = sum(1 for _ in csv.DictReader(fh)) if obs_path.exists() else 0
        dates = sorted(r["capture_date_utc"] for r in idx_rows)
        eras = sorted({r["method_version"] for r in idx_rows})
        rows_out.append(
            {
                "family": fam,
                "unit": FAMILY_SPECS[fam]["unit"],
                "index_days": len(idx_rows),
                "observations": obs_count,
                "start_date": dates[0] if dates else "",
                "end_date": dates[-1] if dates else "",
                "eras": len(eras),
            }
        )
    if args.json:
        print(json.dumps(rows_out, indent=2))
        return 0
    print(f"{'family':<8} {'unit':<11} {'days':>5} {'obs':>6} {'range':<24} {'eras':>4}")
    print("-" * 64)
    for item in rows_out:
        rng = f"{item['start_date']}..{item['end_date']}"
        print(
            f"{item['family']:<8} {item['unit']:<11} {item['index_days']:>5} "
            f"{item['observations']:>6} {rng:<24} {item['eras']:>4}"
        )
    return 0


def _cmd_index(args: argparse.Namespace) -> int:
    fams = _parse_families(args.families)
    report = build_all(
        data_dir=args.data_dir,
        out_dir=args.out_dir,
        evidence_root=args.evidence_root,
        families=fams,
    )
    print(json.dumps(report, indent=2))
    return 0


def _cmd_detect(args: argparse.Namespace) -> int:
    fams = _parse_families(args.families)
    payload = detect_all(data_dir=args.data_dir, out_path=args.out, families=fams)
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    print(
        f"alerts={payload['alert_count']} confirmed={payload['confirmed_count']} "
        f"composition_warnings={payload['composition_warning_count']}"
    )
    print(f"{'family':<8} {'status':<27} {'var_7d%':>8} {'mat_7d%':>8} {'rob_z':>7} {'days':>5}")
    print("-" * 68)
    for fam in fams:
        res = payload["families"][fam]
        vp = f"{res['variable_7d_vs_ref_pct']:+.2f}" if "variable_7d_vs_ref_pct" in res else "-"
        mp = (
            f"{res['matched_7d_vs_ref_pct']:+.2f}"
            if res.get("matched_7d_vs_ref_pct") is not None
            else "-"
        )
        rz = f"{res['robust_z']:+.2f}" if "robust_z" in res else "-"
        days = str(res.get("era_days", 0))
        print(f"{fam:<8} {res['status']:<27} {vp:>8} {mp:>8} {rz:>7} {days:>5}")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    fams = _parse_families(args.families)
    report = audit_eras(args.data_dir, families=fams)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"{'family':<7} {'era':<42} {'days':>4} {'pub_d':>8} {'mat_d':>8} {'gap':>8} {'miss':>4}")
    print("-" * 88)
    for fam, eras in report.items():
        for er in eras:
            md = f"{er['matched_delta']:+.2f}" if er["matched_delta"] is not None else "-"
            gp = f"{er['cohort_gap_vs_published']:+.2f}" if er["cohort_gap_vs_published"] is not None else "-"
            print(
                f"{fam:<7} {er['method_version'][:42]:<42} {er['days']:>4} "
                f"{er['published_delta']:>+8.2f} {md:>8} {gp:>8} {er['missing_member_days']:>4}"
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    default_data = _default_data_dir()
    parser = argparse.ArgumentParser(
        prog="hwprice",
        description="Matched-cohort hardware price indexing and MAD-floored inflection detection.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List available families, row counts, and eras.")
    p_list.add_argument("--data-dir", type=Path, default=default_data)
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)

    p_idx = sub.add_parser("index", help="Rebuild matched-cohort CSV and JSON files.")
    p_idx.add_argument("--data-dir", type=Path, default=default_data)
    p_idx.add_argument("--out-dir", type=Path, default=Path("out"))
    p_idx.add_argument("--evidence-root", type=Path, default=None)
    p_idx.add_argument("--families", default="all")
    p_idx.set_defaults(func=_cmd_index)

    p_det = sub.add_parser("detect", help="Run MAD-floored 7d-vs-30d inflection detection.")
    p_det.add_argument("--data-dir", type=Path, default=default_data)
    p_det.add_argument("--families", default="all")
    p_det.add_argument("--out", type=Path, default=None)
    p_det.add_argument("--json", action="store_true")
    p_det.set_defaults(func=_cmd_detect)

    p_aud = sub.add_parser("audit", help="Compare variable-basket vs matched-cohort drift per era.")
    p_aud.add_argument("--data-dir", type=Path, default=default_data)
    p_aud.add_argument("--families", default="all")
    p_aud.add_argument("--json", action="store_true")
    p_aud.set_defaults(func=_cmd_audit)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
