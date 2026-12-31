#!/usr/bin/env python3
"""Apply the QC gates declared in config (qc.gates) to per-step metric tables.

Each gate: {name, table, column, op, threshold | threshold_key, action, [aggregate], [optional]}
  table          basename of a metrics TSV emitted by a pipeline step (sample_id column, or first column)
  op             >=  >  <=  <
  threshold_key  dotted key into params, so the SOP threshold lives in one place (e.g. amplicon.min_reads)
  action         drop  - samples failing the gate are removed from passing_samples.tsv
                 fail  - any failure stops the pipeline
                 warn  - recorded only
  aggregate      optional median | mean | min | max: test one run-level value instead of each sample
  optional       true if this gate is allowed NOT to run (its metric table may legitimately be
                 absent, e.g. controls that do not exist). Default false: a gate whose table is
                 missing, or whose threshold resolves to null, is a hard failure, because a gate
                 that did not run is not a pass (rule 19).

Writes gates.tsv (one row per gate, with failing samples) and passing_samples.tsv. Exits 1 if a
'fail' gate fails, a non-optional gate could not run, or drop gates remove more than
qc.max_drop_fraction of samples.
"""
from __future__ import annotations

import argparse
import json
import operator
import sys
from pathlib import Path

import pandas as pd

OPS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt}


def get(params: dict, dotted: str):
    cur = params
    for part in dotted.split("."):
        cur = cur[part]
    return cur


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--params", required=True)
    ap.add_argument("--samples", required=True, help="samples.validated.tsv")
    ap.add_argument("--tables", required=True, help="directory holding the metric tables")
    ap.add_argument("--outdir", default=".")
    args = ap.parse_args()

    params = json.loads(Path(args.params).read_text())
    qc = params.get("qc") or {}
    samples = pd.read_csv(args.samples, sep="\t", dtype=str)
    all_ids = set(samples["sample_id"])
    dropped: dict[str, list[str]] = {}
    rows, hard_fail = [], False

    for g in qc.get("gates") or []:
        thr = g["threshold"] if "threshold" in g else get(params, g["threshold_key"])
        row = {"gate": g["name"], "table": g["table"], "column": g["column"], "op": g["op"],
               "threshold": thr, "action": g["action"], "aggregate": g.get("aggregate", ""),
               "n_tested": 0, "n_failed": 0, "value": "", "failed_samples": "", "status": "not_run"}
        path = Path(args.tables) / g["table"]
        # A gate that did not run is NOT a pass (rule 19). A missing metric table or a null threshold
        # used to leave status "not_run"/"no_threshold" while the script still exited 0 and printed
        # "N/N samples pass all gates", so a typo in a table name, a process that failed to emit its
        # output, or a renamed output silently disabled the gate -- and the green run then read as
        # evidence the gate had passed. Declare `optional: true` on gates that are genuinely allowed
        # not to run (controls that may not exist, rule 14); anything else is now a hard failure.
        optional = bool(g.get("optional", False))
        if thr is None:
            row["status"] = "no_threshold" if optional else "FAIL_NO_THRESHOLD"
            if not optional:
                hard_fail = True
        elif not path.exists():
            row["status"] = "not_run" if optional else "FAIL_TABLE_MISSING"
            if not optional:
                hard_fail = True
        elif path.exists():
            t = pd.read_csv(path, sep="\t")
            sid = "sample_id" if "sample_id" in t.columns else t.columns[0]
            if g["column"] not in t.columns:
                sys.exit(f"gate {g['name']}: column '{g['column']}' not in {g['table']} (columns: {list(t.columns)})")
            vals = pd.to_numeric(t[g["column"]], errors="coerce")
            row["n_tested"] = int(vals.notna().sum())
            op = OPS[g["op"]]
            if g.get("aggregate"):
                agg = float(getattr(vals, g["aggregate"])())
                ok = op(agg, float(thr))
                row.update(value=f"{agg:.4g}", n_failed=0 if ok else row["n_tested"])
                failed = [] if ok else t[sid].astype(str).tolist()
            else:
                mask = ~vals.apply(lambda x: op(x, float(thr)) if pd.notna(x) else False)
                failed = t.loc[mask, sid].astype(str).tolist()
                row["n_failed"] = len(failed)
            row["failed_samples"] = ",".join(failed)
            if not failed:
                row["status"] = "pass"
            elif g["action"] == "drop":
                row["status"] = "dropped"
                for s in failed:
                    dropped.setdefault(s, []).append(g["name"])
            elif g["action"] == "fail":
                row["status"] = "FAIL"
                hard_fail = True
            else:
                row["status"] = "warn"
        rows.append(row)

    out = Path(args.outdir)
    gates = pd.DataFrame(rows, columns=["gate", "table", "column", "op", "threshold", "action", "aggregate",
                                        "n_tested", "n_failed", "value", "failed_samples", "status"])
    gates.to_csv(out / "gates.tsv", sep="\t", index=False)
    keep = samples[~samples["sample_id"].isin(dropped)]
    keep.to_csv(out / "passing_samples.tsv", sep="\t", index=False)
    pd.DataFrame([{"sample_id": s, "dropped_by": ",".join(v)} for s, v in sorted(dropped.items())],
                 columns=["sample_id", "dropped_by"]).to_csv(out / "dropped_samples.tsv", sep="\t", index=False)

    frac = len(set(dropped) & all_ids) / max(len(all_ids), 1)
    print(gates.drop(columns=["failed_samples"]).to_string(index=False))
    print(f"\n{len(keep)}/{len(samples)} samples pass all gates ({frac:.1%} dropped)")
    max_drop = qc.get("max_drop_fraction")
    if max_drop is not None and frac > max_drop:
        print(f"QC FAILED: {frac:.1%} of samples dropped > qc.max_drop_fraction {max_drop}", file=sys.stderr)
        return 1
    if hard_fail:
        print("QC FAILED: a 'fail' gate did not pass (see gates.tsv)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
