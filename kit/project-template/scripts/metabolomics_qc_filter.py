#!/usr/bin/env python3
"""Blank, detection-rate and QC-RSD filters for an untargeted metabolomics feature table.

Run this on the drift-corrected table for the RSD step (or with --report-only on the
uncorrected table to get "before" numbers). Thresholds default to config/config.yaml.

Inputs
  --features  TSV, rows = features (first column = feature_id), columns = injections/samples.
  --metadata  TSV with columns: sample_id, sample_type (sample | qc | blank | conditioning),
              injection_order, and optionally group, batch.
Outputs
  --out           filtered feature table
  --report        per-feature metrics + pass/fail per filter
  --summary       counts remaining after each step (put this in the report)
"""
from __future__ import annotations

import argparse
import sys

import numpy as np
import pandas as pd


def load_cfg(path: str) -> dict:
    try:
        import yaml  # type: ignore

        return yaml.safe_load(open(path)).get("metabolomics", {})
    except Exception:
        return {}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--features", required=True)
    ap.add_argument("--metadata", required=True)
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--blank-ratio", type=float)
    ap.add_argument("--min-detect-qc", type=float)
    ap.add_argument("--min-detect-group", type=float)
    ap.add_argument("--max-qc-rsd", type=float)
    ap.add_argument("--out", default="features_filtered.tsv")
    ap.add_argument("--report", default="feature_qc_report.tsv")
    ap.add_argument("--summary", default="filter_summary.tsv")
    ap.add_argument("--report-only", action="store_true", help="compute metrics, do not drop features")
    args = ap.parse_args()

    cfg = load_cfg(args.config)
    blank_ratio = args.blank_ratio or cfg.get("blank_ratio", 3)
    min_qc = args.min_detect_qc or cfg.get("min_detect_qc", 0.7)
    min_grp = args.min_detect_group or cfg.get("min_detect_group", 0.5)
    max_rsd = args.max_qc_rsd or cfg.get("max_qc_rsd", 0.30)

    X = pd.read_csv(args.features, sep="\t", index_col=0)
    meta = pd.read_csv(args.metadata, sep="\t", dtype={"sample_id": str}).set_index("sample_id")
    missing = set(X.columns) - set(meta.index)
    if missing:
        sys.exit(f"{len(missing)} feature-table columns missing from metadata, e.g. {sorted(missing)[:5]}")
    meta = meta.loc[X.columns]
    st = meta["sample_type"].str.lower()
    X = X.drop(columns=meta.index[st == "conditioning"])
    meta = meta.loc[X.columns]
    st = meta["sample_type"].str.lower()

    Xn = X.replace(0, np.nan)
    smp, qc, blk = X.columns[st == "sample"], X.columns[st == "qc"], X.columns[st == "blank"]
    if len(qc) < 5:
        print(f"WARNING: only {len(qc)} QC injections; RSD and drift estimates are unreliable.", file=sys.stderr)

    # Confounding check: group vs injection order
    if "group" in meta and "injection_order" in meta:
        sm = meta.loc[smp]
        if sm["group"].nunique() > 1:
            ranks = sm.groupby("group")["injection_order"].median()
            spread = ranks.max() - ranks.min()
            if spread > 0.25 * (sm["injection_order"].max() - sm["injection_order"].min()):
                print("WARNING: group medians of injection order differ by >25% of the run: possible order/group confounding.", file=sys.stderr)

    rep = pd.DataFrame(index=X.index)
    rep["mean_sample"] = Xn[smp].mean(axis=1)
    rep["mean_blank"] = Xn[blk].mean(axis=1) if len(blk) else np.nan
    rep["sample_blank_ratio"] = rep["mean_sample"] / rep["mean_blank"]
    rep["pass_blank"] = rep["mean_blank"].isna() | rep["mean_sample"].isna() | (rep["sample_blank_ratio"] >= blank_ratio)

    rep["detect_qc"] = Xn[qc].notna().mean(axis=1) if len(qc) else np.nan
    if "group" in meta:
        det_grp = pd.concat({g: Xn[c].notna().mean(axis=1) for g, c in meta.loc[smp].groupby("group").groups.items()}, axis=1)
        rep["detect_best_group"] = det_grp.max(axis=1)
    else:
        rep["detect_best_group"] = Xn[smp].notna().mean(axis=1)
    rep["pass_detect"] = (rep["detect_qc"].fillna(1) >= min_qc) & (rep["detect_best_group"] >= min_grp)

    rep["qc_rsd"] = Xn[qc].std(axis=1, ddof=1) / Xn[qc].mean(axis=1) if len(qc) else np.nan
    rep["d_ratio"] = Xn[qc].std(axis=1, ddof=1) / Xn[smp].std(axis=1, ddof=1) if len(qc) else np.nan
    rep["pass_rsd"] = rep["qc_rsd"].isna() | (rep["qc_rsd"] <= max_rsd)

    steps = [("input", pd.Series(True, index=rep.index)), ("blank", rep["pass_blank"])]
    steps.append(("detection", steps[-1][1] & rep["pass_detect"]))
    steps.append(("qc_rsd", steps[-1][1] & rep["pass_rsd"]))
    summary = pd.DataFrame({"step": [s for s, _ in steps], "features_remaining": [int(m.sum()) for _, m in steps]})
    summary["thresholds"] = ["", f"sample/blank>={blank_ratio}", f"QC>={min_qc}, group>={min_grp}", f"QC RSD<={max_rsd}"]

    rep["kept"] = steps[-1][1]
    rep.to_csv(args.report, sep="\t", float_format="%.4g")
    summary.to_csv(args.summary, sep="\t", index=False)
    if not args.report_only:
        X.loc[rep["kept"]].to_csv(args.out, sep="\t")
    print(summary.to_string(index=False))
    print(f"median QC RSD (all features): {rep['qc_rsd'].median():.3f}; kept features: {rep.loc[rep.kept, 'qc_rsd'].median():.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
