#!/usr/bin/env python3
"""Score positive (mock community) and negative (blank) controls against known answers.

Inputs
  --table      wide TSV: first column = taxon, other columns = samples (counts or relative abundance)
  --expected   TSV with columns: taxon, rel_abundance (theoretical mock composition, same taxon naming/rank)
  --params     JSON params; uses controls.* (mock_samples, blank_samples, detection_threshold and gates)

Per mock sample: Bray-Curtis to the expected profile (scipy.spatial.distance.braycurtis),
recall (expected taxa detected), precision (detected taxa that are expected), and number of
spurious taxa. Per blank: reads as a fraction of the median biological-sample depth, and its top taxa.
Gates (controls.max_mock_bray_curtis, min_mock_recall, max_blank_read_fraction) are applied only
if set; null = report only. Writes controls_report.tsv; exits 1 if a gate fails and controls.action == fail.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd
from scipy.spatial.distance import braycurtis


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--table", required=True)
    ap.add_argument("--expected", required=True)
    ap.add_argument("--params", required=True)
    ap.add_argument("--out", default="controls_report.tsv")
    args = ap.parse_args()

    c = json.loads(Path(args.params).read_text()).get("controls") or {}
    tab = pd.read_csv(args.table, sep="\t", index_col=0)
    exp = pd.read_csv(args.expected, sep="\t").set_index("taxon")["rel_abundance"]
    exp = exp / exp.sum()
    det = float(c.get("detection_threshold") or 0)
    mocks = [m for m in c.get("mock_samples") or [] if m in tab.columns]
    blanks = [b for b in c.get("blank_samples") or [] if b in tab.columns]
    missing = sorted(set((c.get("mock_samples") or []) + (c.get("blank_samples") or [])) - set(tab.columns))
    bio = [s for s in tab.columns if s not in mocks + blanks]
    rows, failed = [], []

    for m in mocks:
        rel = tab[m] / tab[m].sum()
        taxa = rel.index.union(exp.index)
        o, e = rel.reindex(taxa, fill_value=0), exp.reindex(taxa, fill_value=0)
        detected = set(o[o > det].index)
        recall = len(detected & set(exp.index)) / len(exp)
        precision = len(detected & set(exp.index)) / max(len(detected), 1)
        bc = float(braycurtis(o.to_numpy(), e.to_numpy()))
        row = {"sample_id": m, "type": "mock", "bray_curtis_to_expected": round(bc, 4), "recall": round(recall, 3),
               "precision": round(precision, 3), "spurious_taxa": len(detected - set(exp.index)),
               "read_fraction_of_median": "", "top_taxa": ",".join(o.sort_values(ascending=False).index[:5])}
        bad = []
        if c.get("max_mock_bray_curtis") is not None and bc > c["max_mock_bray_curtis"]:
            bad.append("bray_curtis")
        if c.get("min_mock_recall") is not None and recall < c["min_mock_recall"]:
            bad.append("recall")
        row["status"] = "FAIL:" + "+".join(bad) if bad else "pass"
        failed += bad
        rows.append(row)

    med = float(tab[bio].sum().median()) if bio else float("nan")
    for b in blanks:
        frac = float(tab[b].sum()) / med if med else float("nan")
        row = {"sample_id": b, "type": "blank", "bray_curtis_to_expected": "", "recall": "", "precision": "",
               "spurious_taxa": "", "read_fraction_of_median": round(frac, 4),
               "top_taxa": ",".join(tab[b].sort_values(ascending=False).index[:5])}
        lim = c.get("max_blank_read_fraction")
        row["status"] = "FAIL:blank_reads" if lim is not None and frac > lim else "pass"
        failed += ["blank"] if row["status"] != "pass" else []
        rows.append(row)

    rep = pd.DataFrame(rows)
    rep.to_csv(args.out, sep="\t", index=False)
    print(rep.to_string(index=False) if len(rep) else "no control samples found in the table")
    if missing:
        print(f"WARNING: control samples listed in config but absent from table: {missing}", file=sys.stderr)
    if not mocks:
        print("WARNING: no mock community scored; say so in the report (SOP).", file=sys.stderr)
    if failed and c.get("action", "fail") == "fail":
        print(f"CONTROLS FAILED: {sorted(set(failed))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
