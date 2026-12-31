#!/usr/bin/env python3
"""Apply the QC gates declared in config (qc.gates) to per-step metric tables.

Each gate: {name, table, column, op, value | threshold | threshold_key, action,
            [aggregate], [optional], [na], [covers_all_samples], [sheet]}
  table          basename of a metrics TSV emitted by a pipeline step. Its id column is
                 validation.id_column (default sample_id) if present, else the first column.
  column         the metric column tested.
  op             >=  >  <=  <   numeric; the threshold must be a number
                 ==  !=         numeric if the threshold is a number, else compared as strings
                                (e.g. status == "optimal")
                 in_range       threshold is [min, max], numeric, inclusive at both ends
  value          a literal comparison value (a fixed check, not an SOP knob)
  threshold      the same, for a numeric limit
  threshold_key  dotted key into params, so the SOP threshold lives in one place (e.g. amplicon.min_reads)
                 Exactly one of value / threshold / threshold_key.
  action         drop   - samples failing the gate are removed from passing_samples.tsv
                 fail   - any failure stops the pipeline
                 warn   - recorded only
                 report - same as warn
  aggregate      median | mean | min | max: test one run-level value instead of each sample
  optional       true if this gate is allowed NOT to run (its metric table may legitimately be
                 absent, e.g. controls that do not exist). Default false: a gate whose table is
                 missing, whose threshold resolves to null, or whose table has no testable value is
                 a hard failure whatever its action, because a gate that did not run is not a pass
                 (rule 19).
  na             "fail" (default) or "pass": what a MISSING value means for that sample ("pass" = the
                 gate does not apply to it). Missing = an empty cell or an NA marker (NA, NaN, nan,
                 <NA>, None, null). A value that is present but not a number, under a numeric
                 threshold ("O", "n/a ", "0.8x"), always FAILS its sample, whatever `na` says.
  covers_all_samples  true if every sample in the sample sheet must appear in the table (per-sample
                 gates only). Default false, because many tables legitimately cover a subset (one
                 dataset, one omics layer). Absent samples are counted in gates.tsv n_missing
                 either way, so the gap is visible.
  sheet          the sample sheet the gate belongs to. Gates without it run on the main sheet; run
                 with --sheet NAME (and --prefix) to apply another sheet's gates. Every sheet used must
                 be declared in a `sheets` list beside the gate list (e.g. qc.sheets: [metabolomics]);
                 --sheet NAME must be declared and must match a gate. check_release.py checks that
                 the workflow invokes --sheet for every declared sheet, since a sheet nothing invokes
                 would never run and that cannot be seen from inside one invocation.

Other gate lists (e.g. SCFA wells) can be read with --gates-key scfa.gates --prefix scfa_, which
also takes max_drop_fraction from scfa.max_drop_fraction and writes scfa_gates.tsv etc.

The whole gate list is validated before anything is evaluated: an unknown key (e.g. `agregate`),
an unknown op or action (e.g. `fial`, which used to fall through to warn), a non-boolean
`optional`, an ordering op with a text threshold, or a duplicate gate name stops the script.
Metric tables are read as text, so IDs such as "001" match the sample sheet; the tested column is
then converted to numbers on its own when the threshold is numeric.

Writes gates.tsv (one row per gate, with failing samples), passing_samples.tsv and
dropped_samples.tsv. Exits 1 if a 'fail' gate fails, a non-optional gate could not be evaluated,
a covers_all_samples gate is missing samples, or drop gates remove more than max_drop_fraction.
"""
from __future__ import annotations

import argparse
import json
import operator
import sys
from pathlib import Path

import pandas as pd

ORDER_OPS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt}
EQ_OPS = {"==": operator.eq, "!=": operator.ne}
RANGE_OPS = {"in_range"}
ALL_OPS = set(ORDER_OPS) | set(EQ_OPS) | RANGE_OPS
ACTIONS = {"drop", "fail", "warn", "report"}
AGGREGATES = {"median", "mean", "min", "max"}
KEYS = {"name", "table", "column", "op", "value", "threshold", "threshold_key", "action",
        "aggregate", "optional", "na", "covers_all_samples", "sheet"}
SOURCES = ("value", "threshold", "threshold_key")
MISSING = {"", "NA", "NaN", "nan", "<NA>", "None", "null"}
COLUMNS = ["gate", "sheet", "table", "column", "op", "threshold", "action", "aggregate", "optional",
           "n_tested", "n_failed", "n_no_value", "n_missing", "value", "failed_samples", "status"]


def get(params: dict, dotted: str):
    cur = params
    for part in dotted.split("."):
        cur = cur[part]
    return cur


def is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def threshold_problem(op: str, thr, aggregate) -> str | None:
    """Why this threshold cannot be used with this op, or None. Checked on the RESOLVED value, so a
    threshold_key pointing at the wrong kind of value is caught too."""
    if op in RANGE_OPS:
        if not (isinstance(thr, (list, tuple)) and len(thr) == 2 and all(is_number(v) for v in thr)):
            return f"op 'in_range' needs a numeric [min, max] threshold, got {thr!r}"
        if thr[0] > thr[1]:
            return f"in_range threshold {list(thr)} has min > max"
        return None
    if op in ORDER_OPS and not is_number(thr):
        return f"op '{op}' needs a numeric threshold, got {thr!r} (text compares alphabetically)"
    if op in EQ_OPS and not (is_number(thr) or isinstance(thr, str)):
        return f"op '{op}' needs a number or a text threshold, got {thr!r}"
    if aggregate and not is_number(thr) and op not in RANGE_OPS:
        return f"aggregate '{aggregate}' needs a numeric threshold, got {thr!r}"
    return None


def validate(gates: list, sheets=None) -> list[str]:
    """Every way a gate config can silently change what is tested. Returns the problems found.
    `sheets` is the declared sheet list (None if the config declares none)."""
    errs, seen = [], set()
    if not isinstance(gates, list):
        return [f"the gate list must be a list, got {type(gates).__name__}"]
    if sheets is not None and not (isinstance(sheets, list) and all(isinstance(x, str) and x for x in sheets)):
        return [f"sheets must be a list of names, got {sheets!r}"]
    declared = set(sheets or [])
    for i, g in enumerate(gates):
        if not isinstance(g, dict):
            errs.append(f"gate #{i + 1}: must be a mapping, got {g!r}")
            continue
        name = g.get("name", f"gate #{i + 1}")
        if unknown := set(g) - KEYS:
            errs.append(f"{name}: unknown key(s) {sorted(unknown)} (allowed: {sorted(KEYS)})")
        for k in ("name", "table", "column", "op", "action"):
            if k not in g:
                errs.append(f"{name}: missing required key '{k}'")
        if sum(k in g for k in SOURCES) != 1:
            errs.append(f"{name}: give exactly one of {', '.join(SOURCES)}")
        if "op" in g and g["op"] not in ALL_OPS:
            errs.append(f"{name}: op {g['op']!r} not one of {sorted(ALL_OPS)}")
        if "action" in g and g["action"] not in ACTIONS:
            errs.append(f"{name}: action {g['action']!r} not one of {sorted(ACTIONS)}")
        if g.get("aggregate") not in (None, "", *AGGREGATES):
            errs.append(f"{name}: aggregate {g['aggregate']!r} not one of {sorted(AGGREGATES)}")
        if g.get("na", "fail") not in ("fail", "pass"):
            errs.append(f"{name}: na must be 'fail' or 'pass', got {g['na']!r}")
        for k in ("optional", "covers_all_samples"):
            if k in g and not isinstance(g[k], bool):
                errs.append(f"{name}: {k} must be true/false, got {g[k]!r}")
        if g.get("covers_all_samples") and g.get("aggregate"):
            errs.append(f"{name}: covers_all_samples applies to per-sample gates, not aggregate ones")
        if "sheet" in g and not (isinstance(g["sheet"], str) and g["sheet"]):
            errs.append(f"{name}: sheet must be a non-empty name, got {g['sheet']!r}")
        elif "sheet" in g and g["sheet"] not in declared:
            errs.append(f"{name}: sheet {g['sheet']!r} is not declared in the sheets list beside the "
                        f"gates (declared: {sorted(declared)})")
        literal = next((g[k] for k in ("value", "threshold") if k in g), None)
        if literal is not None and g.get("op") in ALL_OPS:
            if why := threshold_problem(g["op"], literal, g.get("aggregate")):
                errs.append(f"{name}: {why}")
        if name in seen:
            errs.append(f"{name}: duplicate gate name")
        seen.add(name)
    return errs


def evaluate(col: pd.Series, op: str, thr) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Element-wise gate test on a column read as text. Returns (missing, testable, passes):
    missing = empty cell or NA marker; testable = the value could be compared; passes = it was
    compared and met the threshold. A present value that cannot be compared is neither missing nor
    testable, so it fails its sample even under na: pass. Numeric or text comparison is decided by
    the threshold: coercing `status == "optimal"` to numbers would fail every row for the wrong
    reason, and comparing numbers as text would order "10" before "9"."""
    text = col.fillna("").astype(str).str.strip()
    missing = text.isin(MISSING)
    if op in RANGE_OPS or is_number(thr):
        nums = pd.to_numeric(text.where(~missing), errors="coerce")
        testable = nums.notna()
        if op in RANGE_OPS:
            ok = nums.between(float(thr[0]), float(thr[1]), inclusive="both")
        else:
            fn = {**ORDER_OPS, **EQ_OPS}[op]
            ok = nums.apply(lambda x: bool(fn(x, float(thr))) if pd.notna(x) else False)
        return missing, testable, testable & ok
    testable = ~missing
    ok = text.apply(lambda x: bool(EQ_OPS[op](x, str(thr))))
    return missing, testable, testable & ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--params", required=True)
    ap.add_argument("--samples", required=True, help="samples.validated.tsv (or the sheet these gates belong to)")
    ap.add_argument("--tables", required=True, help="directory holding the metric tables")
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--gates-key", default="qc.gates", help="dotted params key of the gate list")
    ap.add_argument("--sheet", default=None, help="apply only gates with this `sheet` (default: gates without one)")
    ap.add_argument("--prefix", default="", help="prefix for the output file names")
    args = ap.parse_args()

    params = json.loads(Path(args.params).read_text())
    parent, _, leaf = args.gates_key.rpartition(".")
    qc = (get(params, parent) if parent else params) or {}
    gate_list = qc.get(leaf) or []
    sheets = qc.get("sheets")
    if errs := validate(gate_list, sheets):
        sys.exit(f"{args.gates_key} config is invalid:\n  " + "\n  ".join(errs))
    # Resolve every threshold_key before anything runs: a key renamed in config would otherwise
    # surface as a bare KeyError part-way through, after other gates had been evaluated.
    unresolved = []
    for g in gate_list:
        if "threshold_key" in g:
            try:
                get(params, g["threshold_key"])
            except (KeyError, TypeError):
                unresolved.append(f"{g['name']}: threshold_key '{g['threshold_key']}' is not in config")
    if unresolved:
        sys.exit(f"{args.gates_key}: threshold_key(s) do not resolve (renamed or misspelt?):\n  " + "\n  ".join(unresolved))
    selected = [g for g in gate_list if g.get("sheet") == args.sheet]
    if args.sheet is not None and args.sheet not in (sheets or []):
        sys.exit(f"--sheet {args.sheet!r} is not declared in {parent + '.' if parent else ''}sheets ({sheets})")
    if args.sheet is not None and not selected:
        sheets = sorted({g["sheet"] for g in gate_list if "sheet" in g})
        sys.exit(f"--sheet {args.sheet!r} matches no gate in {args.gates_key} (sheets declared: {sheets})")
    other = sorted({g.get("sheet") or "(main)" for g in gate_list} - {args.sheet or "(main)"})

    idc = (params.get("validation") or {}).get("id_column") or "sample_id"
    samples = pd.read_csv(args.samples, sep="\t", dtype=str, keep_default_na=False)
    if idc not in samples.columns:
        sys.exit(f"id column '{idc}' (validation.id_column) not in {args.samples} (columns: {list(samples.columns)})")
    samples[idc] = samples[idc].str.strip()
    all_ids = set(samples[idc])
    dropped: dict[str, list[str]] = {}
    rows, hard_fail = [], False

    for g in selected:
        src = next(k for k in SOURCES if k in g)
        thr = get(params, g["threshold_key"]) if src == "threshold_key" else g[src]
        optional = g.get("optional", False)
        row = {"gate": g["name"], "sheet": g.get("sheet", ""), "table": g["table"], "column": g["column"],
               "op": g["op"], "threshold": json.dumps(thr) if isinstance(thr, (list, tuple)) else thr,
               "action": g["action"], "aggregate": g.get("aggregate", ""), "optional": optional,
               "n_tested": 0, "n_failed": 0, "n_no_value": 0, "n_missing": "", "value": "", "failed_samples": "", "status": ""}
        rows.append(row)
        path = Path(args.tables) / g["table"]

        def cannot_run(status: str) -> None:
            nonlocal hard_fail
            # Optional gates keep kit main's status names, so existing reports and tests read the same.
            soft = {"TABLE_MISSING": "not_run", "NO_THRESHOLD": "no_threshold", "NO_VALUES": "no_values"}
            row["status"] = soft[status] if optional else f"FAIL_{status}"
            hard_fail = hard_fail or not optional

        if thr is None:
            cannot_run("NO_THRESHOLD")
            continue
        if why := threshold_problem(g["op"], thr, g.get("aggregate")):
            sys.exit(f"gate {g['name']}: {why} (from {g.get('threshold_key', src)})")
        if not path.exists():
            cannot_run("TABLE_MISSING")
            continue
        # Read every column as text, so IDs such as "001" stay "001" and match the sample sheet
        # (read numerically they became 1, and a drop gate then dropped nothing).
        t = pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False)
        if g["column"] not in t.columns:
            sys.exit(f"gate {g['name']}: column '{g['column']}' not in {g['table']} (columns: {list(t.columns)})")
        sid = idc if idc in t.columns else t.columns[0]
        t[sid] = t[sid].astype(str).str.strip()
        absent, comparable, passes = evaluate(t[g["column"]], g["op"], thr)
        na_pass = g.get("na", "fail") == "pass"
        # Counting rule, so gates.tsv is self-consistent:
        #   n_tested   values present in the table and examined (a present value that does not parse
        #              under a numeric threshold WAS examined, and fails)
        #   n_failed   of those, how many failed
        #   n_no_value empty / NA cells: they fail under na: fail (and are listed in failed_samples)
        #              and are skipped under na: pass, but are never counted as tested
        #   n_missing  sheet samples with no row in the table at all (per-sample gates)
        row["n_tested"] = int((~absent).sum())
        row["n_no_value"] = int(absent.sum())
        missing = sorted(all_ids - set(t[sid])) if not g.get("aggregate") else []
        if not g.get("aggregate"):
            row["n_missing"] = len(missing)
        if not comparable.any():
            # Header-only table, all cells empty, or nothing parses: nothing could be compared.
            cannot_run("NO_VALUES")
            continue
        if g.get("covers_all_samples") and missing:
            row.update(status="FAIL_SAMPLES_MISSING", failed_samples=",".join(missing))
            hard_fail = True
            continue
        unparseable = ~absent & ~comparable
        no_value_fails = absent & (not na_pass)
        if g.get("aggregate"):
            # The aggregate is taken over comparable values only, so a value it would have to skip
            # fails the gate instead: `max` must not pass over the blank growth rate of a failed solve.
            nums = pd.to_numeric(t.loc[comparable, g["column"]].str.strip())
            agg = float(getattr(nums, g["aggregate"])())
            ok = bool(evaluate(pd.Series([repr(agg)]), g["op"], thr)[2].iloc[0])
            row["value"] = f"{agg:.4g}"
            if not ok:
                failed = t.loc[~absent | no_value_fails, sid].tolist()
                row["n_failed"] = row["n_tested"]
            else:
                failed = t.loc[unparseable | no_value_fails, sid].tolist()
                row["n_failed"] = int(unparseable.sum())
        else:
            tested_fail = ~absent & ~passes
            failed = t.loc[tested_fail | no_value_fails, sid].tolist()
            row["n_failed"] = int(tested_fail.sum())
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

    out, pre = Path(args.outdir), args.prefix
    gates = pd.DataFrame(rows, columns=COLUMNS)
    gates.to_csv(out / f"{pre}gates.tsv", sep="\t", index=False)
    keep = samples[~samples[idc].isin(dropped)]
    keep.to_csv(out / f"{pre}passing_samples.tsv", sep="\t", index=False)
    pd.DataFrame([{idc: s, "dropped_by": ",".join(v)} for s, v in sorted(dropped.items())],
                 columns=[idc, "dropped_by"]).to_csv(out / f"{pre}dropped_samples.tsv", sep="\t", index=False)

    frac = len(set(dropped) & all_ids) / max(len(all_ids), 1)
    print(gates.drop(columns=["failed_samples"]).to_string(index=False))
    if other:
        print(f"\n(gates of other sheets not applied in this call: {other})")
    failed_gates = gates.loc[gates["status"].astype(str).str.startswith("FAIL"), "gate"].tolist()
    print(f"\n{len(keep)}/{len(samples)} samples kept by the drop gates ({frac:.1%} dropped)")
    print(f"gates that FAILED: {failed_gates}" if failed_gates else "no gate failed")
    rc = 0
    max_drop = qc.get("max_drop_fraction")
    if max_drop is not None and frac > max_drop:
        print(f"QC FAILED: {frac:.1%} of samples dropped > max_drop_fraction {max_drop}", file=sys.stderr)
        rc = 1
    if hard_fail:
        for status, msg in [
            ("FAIL_NO_THRESHOLD", "no threshold set (resolves to null): set it in config"),
            ("FAIL_TABLE_MISSING", "no step emitted the metric table: check the basename against what the step publishes"),
            ("FAIL_NO_VALUES", "the table has no value that can be tested (header only, or nothing parses)"),
            ("FAIL_SAMPLES_MISSING", "covers_all_samples is set but samples are absent from the table"),
        ]:
            hit = gates.loc[gates["status"] == status, ["gate", "table"]]
            if len(hit):
                pairs = [f"{r.gate} ({r.table})" for r in hit.itertuples()]
                print(f"QC FAILED: {msg}: {pairs}. gate(s) could not be evaluated, and a gate that could not be evaluated is not a pass; "
                      "declare `optional: true` only if it is genuinely allowed not to run.", file=sys.stderr)
        if (gates["status"] == "FAIL").any():
            print("QC FAILED: a 'fail' gate did not pass (see gates.tsv)", file=sys.stderr)
        rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
