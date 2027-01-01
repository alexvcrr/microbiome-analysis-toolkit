"""Unit tests for the kit's validation / QC / provenance scripts. Run: python -m pytest tests/ -q"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def run(script, *args, cwd=None):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True, cwd=cwd)


def make_project(tmp, samples, files=(), params_extra=None):
    (tmp / "data/meta").mkdir(parents=True)
    (tmp / "data/raw/16s").mkdir(parents=True)
    pd.DataFrame(samples).to_csv(tmp / "data/meta/samples.tsv", sep="\t", index=False)
    for f in files:
        (tmp / "data/raw/16s" / f).write_text(f)
    params = {"seed": 1, "samples": "data/meta/samples.tsv", "amplicon": {"reads_dir": "data/raw/16s"},
              "validation": {"required_columns": ["sample_id", "group", "batch"], "id_pattern": r"^[A-Za-z0-9._-]+$",
                             "variables_of_interest": ["group"], "nuisance_variables": ["batch"],
                             "fail_cramers_v": 0.9, "warn_cramers_v": 0.5,
                             "raw_files": ["{amplicon.reads_dir}/{sample_id}_R1.fastq.gz"],
                             "orphan_raw_files": "warn", "raw_checksums": "off"}}
    for k, v in (params_extra or {}).items():
        params["validation"][k] = v
    (tmp / "params.json").write_text(json.dumps(params))
    return tmp


def balanced():
    return {"sample_id": ["S1", "S2", "S3", "S4"], "group": ["A", "B", "A", "B"], "batch": ["x", "x", "y", "y"]}


def test_validate_passes_balanced_design(tmp_path):
    p = make_project(tmp_path, balanced(), [f"S{i}_R1.fastq.gz" for i in range(1, 5)])
    r = run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    assert r.returncode == 0, r.stdout + r.stderr
    v = pd.read_csv(p / "sample_validation.tsv", sep="\t")
    assert (v["status"] != "FAIL").all()


def test_validate_fails_duplicate_ids_and_missing_files(tmp_path):
    s = balanced()
    s["sample_id"] = ["S1", "S1", "s3 ", "S4"]
    p = make_project(tmp_path, s, ["S1_R1.fastq.gz"])
    r = run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    assert r.returncode == 1
    v = pd.read_csv(p / "sample_validation.tsv", sep="\t").set_index("check")["status"]
    assert v["sample_id_unique"] == "FAIL" and v["raw_files_present"] == "FAIL" and v["sample_id_pattern"] == "FAIL"


def test_validate_fails_confounded_design(tmp_path):
    s = balanced()
    s["batch"] = ["x", "y", "x", "y"]          # batch == group: fully confounded
    p = make_project(tmp_path, s, [f"S{i}_R1.fastq.gz" for i in range(1, 5)])
    r = run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    assert r.returncode == 1
    v = pd.read_csv(p / "sample_validation.tsv", sep="\t").set_index("check")["status"]
    assert v["confounding:group~batch"] == "FAIL"


def test_validate_reports_orphan_raw_file(tmp_path):
    p = make_project(tmp_path, balanced(), [f"S{i}_R1.fastq.gz" for i in range(1, 6)])
    run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    v = pd.read_csv(p / "sample_validation.tsv", sep="\t").set_index("check")
    assert v.loc["raw_files_without_sample_row", "status"] == "WARN" and "S5" in v.loc["raw_files_without_sample_row", "detail"]


def test_validate_checksum_mismatch(tmp_path):
    p = make_project(tmp_path, balanced(), [f"S{i}_R1.fastq.gz" for i in range(1, 5)],
                     {"raw_checksums": "full", "raw_manifest": "data/meta/raw_manifest.sha256"})
    (p / "data/meta/raw_manifest.sha256").write_text("0" * 64 + "  ./16s/S1_R1.fastq.gz\n")
    r = run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    assert r.returncode == 1
    v = pd.read_csv(p / "sample_validation.tsv", sep="\t").set_index("check")["status"]
    assert v["raw_checksums"] == "FAIL"


def gate_setup(tmp, gates, max_drop=0.5, min_reads=5000):
    (tmp / "tables").mkdir()
    pd.DataFrame({"sample_id": ["S1", "S2", "S3", "S4"], "nonchim": [9000, 100, 8000, 7000]}).to_csv(tmp / "tables/read_tracking.tsv", sep="\t", index=False)
    pd.DataFrame({"sample_id": ["S1", "S2", "S3", "S4"]}).to_csv(tmp / "samples.tsv", sep="\t", index=False)
    (tmp / "params.json").write_text(json.dumps({"amplicon": {"min_reads": min_reads}, "qc": {"max_drop_fraction": max_drop, "gates": gates}}))
    return run("qc_gates.py", "--params", tmp / "params.json", "--samples", tmp / "samples.tsv", "--tables", tmp / "tables", "--outdir", tmp)


def test_qc_gates_drop_and_fail(tmp_path):
    # The absent gate is marked optional: a gate is allowed not to run only when that is declared.
    g = [{"name": "min_reads", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold_key": "amplicon.min_reads", "action": "drop"},
         {"name": "absent", "table": "nope.tsv", "column": "x", "op": ">=", "threshold": 1, "action": "fail", "optional": True}]
    r = gate_setup(tmp_path, g)
    assert r.returncode == 0, r.stderr
    gates = pd.read_csv(tmp_path / "gates.tsv", sep="\t").set_index("gate")
    assert gates.loc["min_reads", "status"] == "dropped" and gates.loc["absent", "status"] == "not_run"
    assert pd.read_csv(tmp_path / "passing_samples.tsv", sep="\t")["sample_id"].tolist() == ["S1", "S3", "S4"]


def test_qc_gates_missing_table_is_not_a_pass(tmp_path):
    """A gate whose metric table never arrived must fail, not report a silent pass.

    This is the behaviour the previous version of test_qc_gates_drop_and_fail asserted was correct:
    exit 0 with status "not_run" for a `fail` gate pointing at a table that does not exist.
    """
    g = [{"name": "absent", "table": "nope.tsv", "column": "x", "op": ">=", "threshold": 1, "action": "fail"}]
    r = gate_setup(tmp_path, g)
    assert r.returncode == 1, "a fail gate with no metric table must not exit 0"
    gates = pd.read_csv(tmp_path / "gates.tsv", sep="\t").set_index("gate")
    assert gates.loc["absent", "status"] == "FAIL_TABLE_MISSING"


def test_qc_gates_missing_table_fails_for_drop_gates_too(tmp_path):
    g = [{"name": "absent_drop", "table": "nope.tsv", "column": "x", "op": ">=", "threshold": 1, "action": "drop"}]
    assert gate_setup(tmp_path, g).returncode == 1


def test_qc_gates_null_threshold_is_not_a_pass(tmp_path):
    """threshold_key resolves to an explicit null: the threshold exists in config but was never set.

    This is a real configuration state, not a hypothetical -- a parameter deliberately left `null`
    pending an analysis decision (a tradeoff awaiting its selection run, say) resolves to None here.
    A gate that cannot evaluate its threshold must not report a pass. (A key that is absent
    altogether already raises KeyError and exits non-zero, so that path was never silent.)
    """
    g = [{"name": "unset", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold_key": "amplicon.min_reads", "action": "fail"}]
    r = gate_setup(tmp_path, g, min_reads=None)
    assert r.returncode == 1, "a gate with no threshold must not exit 0"
    gates = pd.read_csv(tmp_path / "gates.tsv", sep="\t").set_index("gate")
    assert gates.loc["unset", "status"] == "FAIL_NO_THRESHOLD"


def test_qc_gates_max_drop_fraction(tmp_path):
    g = [{"name": "min_reads", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold": 8500, "action": "drop"}]
    assert gate_setup(tmp_path, g, max_drop=0.5).returncode == 1     # 3/4 dropped


def test_qc_gates_aggregate_fail(tmp_path):
    g = [{"name": "median_reads", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold": 9000, "action": "fail", "aggregate": "median"}]
    assert gate_setup(tmp_path, g).returncode == 1


GATE = {"name": "min_reads", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold": 5000, "action": "fail"}


@pytest.mark.parametrize("bad, why", [
    ({"action": "fial"}, "action"),                  # used to fall through to warn
    ({"agregate": "median"}, "unknown key"),         # used to be ignored: per-sample instead of median
    ({"optional": "false"}, "optional"),             # bool("false") is True
    ({"op": "=>"}, "op"),
    ({"threshold_key": "amplicon.min_reads"}, "exactly one"),
])
def test_qc_gates_invalid_config_stops(tmp_path, bad, why):
    r = gate_setup(tmp_path, [{**GATE, **bad}])
    assert r.returncode != 0 and why in r.stderr, r.stderr
    assert not (tmp_path / "gates.tsv").exists(), "nothing may be evaluated from an invalid gate config"


def test_qc_gates_duplicate_names_stop(tmp_path):
    r = gate_setup(tmp_path, [GATE, GATE])
    assert r.returncode != 0 and "duplicate" in r.stderr


def test_qc_gates_report_action_is_recorded_only(tmp_path):
    r = gate_setup(tmp_path, [{**GATE, "action": "report"}])
    assert r.returncode == 0, r.stderr
    assert pd.read_csv(tmp_path / "gates.tsv", sep="\t")["status"].tolist() == ["warn"]


def test_qc_gates_header_only_table_is_not_a_pass(tmp_path):
    r = gate_setup(tmp_path, [{**GATE, "table": "empty.tsv"}])
    (tmp_path / "tables/empty.tsv").write_text("sample_id\tnonchim\n")
    r = run("qc_gates.py", "--params", tmp_path / "params.json", "--samples", tmp_path / "samples.tsv", "--tables", tmp_path / "tables", "--outdir", tmp_path)
    assert r.returncode == 1
    assert pd.read_csv(tmp_path / "gates.tsv", sep="\t")["status"].tolist() == ["FAIL_NO_VALUES"]


def test_qc_gates_ids_with_leading_zeros_are_dropped(tmp_path):
    """A table whose IDs look numeric must still match the sample sheet: "001" must not become 1."""
    gate_setup(tmp_path, [])
    pd.DataFrame({"sample_id": ["001", "002", "003"]}).to_csv(tmp_path / "samples.tsv", sep="\t", index=False)
    (tmp_path / "tables/zeros.tsv").write_text("sample_id\tnonchim\n001\t9000\n002\t100\n003\t8000\n")
    g = [{**GATE, "table": "zeros.tsv", "action": "drop"}]
    (tmp_path / "params.json").write_text(json.dumps({"qc": {"max_drop_fraction": 0.5, "gates": g}}))
    r = run("qc_gates.py", "--params", tmp_path / "params.json", "--samples", tmp_path / "samples.tsv", "--tables", tmp_path / "tables", "--outdir", tmp_path)
    assert r.returncode == 0, r.stderr
    kept = pd.read_csv(tmp_path / "passing_samples.tsv", sep="\t", dtype=str)["sample_id"].tolist()
    assert kept == ["001", "003"]


def test_qc_gates_missing_samples_counted_and_optionally_fatal(tmp_path):
    gate_setup(tmp_path, [])
    pd.DataFrame({"sample_id": ["S1", "S2", "S3", "S4", "S5"]}).to_csv(tmp_path / "samples.tsv", sep="\t", index=False)
    args = ("qc_gates.py", "--params", tmp_path / "params.json", "--samples", tmp_path / "samples.tsv", "--tables", tmp_path / "tables", "--outdir", tmp_path)
    (tmp_path / "params.json").write_text(json.dumps({"qc": {"gates": [{**GATE, "action": "warn"}]}}))
    assert run(*args).returncode == 0
    assert pd.read_csv(tmp_path / "gates.tsv", sep="\t")["n_missing"].tolist() == [1]
    (tmp_path / "params.json").write_text(json.dumps({"qc": {"gates": [{**GATE, "action": "warn", "covers_all_samples": True}]}}))
    r = run(*args)
    assert r.returncode == 1
    row = pd.read_csv(tmp_path / "gates.tsv", sep="\t").iloc[0]
    assert row["status"] == "FAIL_SAMPLES_MISSING" and row["failed_samples"] == "S5"


def gates_run(tmp, table, gates, ids=None, params=None, args=(), name="m.tsv"):
    """Run qc_gates.py on one hand-written table (all cells as text; "" = empty cell)."""
    (tmp / "tables").mkdir(exist_ok=True)
    pd.DataFrame(table, dtype=str).to_csv(tmp / "tables" / name, sep="\t", index=False)
    idc = (params or {}).get("validation", {}).get("id_column", "sample_id")
    pd.DataFrame({idc: ids or list(table[idc])}).to_csv(tmp / "samples.tsv", sep="\t", index=False)
    p = {**(params or {})}
    p.setdefault("qc", {})["gates"] = gates
    (tmp / "params.json").write_text(json.dumps(p))
    r = run("qc_gates.py", "--params", tmp / "params.json", "--samples", tmp / "samples.tsv",
            "--tables", tmp / "tables", "--outdir", tmp, *args)
    out = tmp / f"{dict(zip(args[::2], args[1::2])).get('--prefix', '')}gates.tsv"
    g = pd.read_csv(out, sep="\t", dtype=str, keep_default_na=False).set_index("gate") if out.exists() else None
    return r, g


# The table the xanthan session measured: an unparseable value, empty cells, a string status.
XAN = {"sample_id": ["S1", "S2", "S3", "S4"], "nonchim": ["9000", "abc", "8000", ""],
       "status": ["optimal", "optimal", "", "infeasible"]}


def _g(name, **kw):
    return {"name": name, "table": "m.tsv", "action": "warn", **kw}


def test_qc_gates_counts_are_self_consistent(tmp_path):
    """Unparseable = tested and failed; empty = not tested, fails under the default na: fail."""
    r, g = gates_run(tmp_path, XAN, [_g("reads", column="nonchim", op=">=", threshold=5000)])
    assert r.returncode == 0, r.stderr
    row = g.loc["reads"]
    assert (row.n_tested, row.n_failed, row.n_no_value) == ("3", "1", "1")
    assert row.failed_samples == "S2,S4"


def test_qc_gates_na_pass_skips_empty_but_not_unparseable(tmp_path):
    r, g = gates_run(tmp_path, XAN, [_g("reads", column="nonchim", op=">=", threshold=5000, na="pass")])
    assert g.loc["reads", "failed_samples"] == "S2"


def test_qc_gates_string_ops_treat_empty_as_missing(tmp_path):
    """An empty status is not an optimal solve, and must not slip through != either
    (stringifying NaN to "nan" made `!= "infeasible"` pass an empty status)."""
    r, g = gates_run(tmp_path, XAN, [_g("eq", column="status", op="==", value="optimal"),
                                     _g("ne", column="status", op="!=", value="infeasible")])
    assert r.returncode == 0, r.stderr
    assert g.loc["eq", "failed_samples"] == "S3,S4" and g.loc["eq", "n_failed"] == "1"
    assert g.loc["ne", "failed_samples"] == "S3,S4"


def test_qc_gates_aggregate_does_not_skip_missing(tmp_path):
    """min over [0.9, NA, 0.95] used to be 0.9 and pass: the strictest aggregate ignored the one
    sample it exists to catch."""
    t = {"sample_id": ["s1", "s2", "s3"], "x": ["0.9", "", "0.95"]}
    gate = _g("agg_min", column="x", op=">=", threshold=0.8, aggregate="min", action="fail")
    r, g = gates_run(tmp_path, t, [gate])
    assert r.returncode == 1 and g.loc["agg_min", "status"] == "FAIL" and g.loc["agg_min", "failed_samples"] == "s2"
    r, g = gates_run(tmp_path, t, [{**gate, "na": "pass"}])
    assert r.returncode == 0 and g.loc["agg_min", "status"] == "pass", r.stderr


def test_qc_gates_aggregate_fails_on_unparseable(tmp_path):
    t = {"sample_id": ["s1", "s2"], "growth": ["0.5", "inf?"]}
    r, g = gates_run(tmp_path, t, [_g("max_growth", column="growth", op="<=", threshold=2, aggregate="max", action="fail", na="pass")])
    assert r.returncode == 1 and g.loc["max_growth", "failed_samples"] == "s2"


def test_qc_gates_in_range(tmp_path):
    t = {"sample_id": ["a", "b", "c"], "mu": ["0.1", "1.0", "3"]}
    r, g = gates_run(tmp_path, t, [_g("mu", column="mu", op="in_range", threshold_key="qc.mu_range")],
                     params={"qc": {"mu_range": [0.1, 1.0]}})
    assert r.returncode == 0 and g.loc["mu", "failed_samples"] == "c", r.stderr     # inclusive at both ends
    r, _ = gates_run(tmp_path, t, [_g("mu", column="mu", op="in_range", threshold_key="qc.mu_range")],
                     params={"qc": {"mu_range": 1.0}})
    assert r.returncode != 0 and "in_range" in r.stderr
    r, _ = gates_run(tmp_path, t, [_g("mu", column="mu", op="in_range", threshold=[1.0, 0.1])])
    assert r.returncode != 0 and "min > max" in r.stderr
    r, g = gates_run(tmp_path, t, [_g("mu", column="mu", op="in_range", threshold_key="qc.mu_range")],
                     params={"qc": {"mu_range": None}})
    assert r.returncode == 1 and g.loc["mu", "status"] == "FAIL_NO_THRESHOLD"    # undecided, not malformed


def test_qc_gates_ordering_op_rejects_text_threshold(tmp_path):
    r, _ = gates_run(tmp_path, XAN, [_g("bad", column="status", op=">=", value="optimal")])
    assert r.returncode != 0 and "numeric threshold" in r.stderr


def test_qc_gates_all_values_unparseable_is_no_values(tmp_path):
    t = {"sample_id": ["a", "b"], "x": ["yes", "no"]}
    r, g = gates_run(tmp_path, t, [_g("x", column="x", op=">=", threshold=1)])
    assert r.returncode == 1 and g.loc["x", "status"] == "FAIL_NO_VALUES"


def test_qc_gates_summary_does_not_say_all_pass_when_a_gate_failed(tmp_path):
    r, _ = gates_run(tmp_path, XAN, [_g("reads", column="nonchim", op=">=", threshold=5000, action="fail")])
    assert r.returncode == 1
    assert "pass all gates" not in r.stdout and "gates that FAILED: ['reads']" in r.stdout


def test_qc_gates_id_column_from_validation(tmp_path):
    t = {"enrichment_id": ["1a_D08", "001"], "x": ["5", "0"]}
    r, g = gates_run(tmp_path, t, [_g("x", column="x", op=">=", threshold=1, action="drop")],
                     params={"validation": {"id_column": "enrichment_id"}, "qc": {"max_drop_fraction": 0.9}})
    assert r.returncode == 0, r.stderr
    kept = pd.read_csv(tmp_path / "passing_samples.tsv", sep="\t", dtype=str)["enrichment_id"].tolist()
    assert kept == ["1a_D08"]


def test_qc_gates_sheets_must_be_declared_and_selected(tmp_path):
    t = {"sample_id": ["a", "b"], "x": ["5", "0"]}
    met = _g("met", column="x", op=">=", threshold=1, sheet="metabolomics")
    main = _g("main", column="x", op=">=", threshold=1)
    r, _ = gates_run(tmp_path, t, [main, met])                                   # sheet not declared
    assert r.returncode != 0 and "not declared" in r.stderr
    params = {"qc": {"sheets": ["metabolomics"]}}
    r, g = gates_run(tmp_path, t, [main, met], params=params)
    assert r.returncode == 0 and list(g.index) == ["main"], r.stderr              # main sheet only
    r, g = gates_run(tmp_path, t, [main, met], params=params, args=("--sheet", "metabolomics", "--prefix", "met_"))
    assert r.returncode == 0 and list(g.index) == ["met"], r.stderr
    r, _ = gates_run(tmp_path, t, [main, met], params=params, args=("--sheet", "metabolomic"))
    assert r.returncode != 0 and "not declared" in r.stderr                       # misspelt invocation


def _qc_project(tmp, gates_rows, config=None, nf=""):
    (tmp / "results/qc").mkdir(parents=True)
    (tmp / "results/qc/design_report.md").write_text("ok")
    pd.DataFrame(gates_rows).to_csv(tmp / "results/qc/gates.tsv", sep="\t", index=False)
    (tmp / "config").mkdir()
    (tmp / "config/config.yaml").write_text(yaml.safe_dump(config or {"qc": {"gates": []}}))
    (tmp / "workflow").mkdir()
    (tmp / "workflow/main.nf").write_text(nf)
    return tmp


@pytest.mark.parametrize("status", ["FAIL", "FAIL_TABLE_MISSING", "FAIL_NO_VALUES"])
def test_check_release_reads_gate_status_by_name(tmp_path, status):
    """`optional` now follows `status`, and FAIL_* statuses exist: neither may read as a pass."""
    root = _qc_project(tmp_path, [{"gate": "g1", "status": status, "optional": False}])
    s, detail = _load("check_release").qc_status(root)
    assert s == "FAIL" and "g1" in detail, detail


def test_check_release_reads_prefixed_gate_tables(tmp_path):
    root = _qc_project(tmp_path, [{"gate": "g1", "status": "pass"}])
    pd.DataFrame([{"gate": "m1", "status": "FAIL"}]).to_csv(root / "results/qc/metabolomics_gates.tsv", sep="\t", index=False)
    s, detail = _load("check_release").qc_status(root)
    assert s == "FAIL" and "m1" in detail, detail


def test_check_release_declared_sheet_must_be_invoked(tmp_path):
    cfg = {"qc": {"sheets": ["metabolomics"], "gates": []}}
    root = _qc_project(tmp_path, [{"gate": "g1", "status": "pass"}], cfg, nf="qc_gates.py --params p.json")
    s, detail = _load("check_release").qc_status(root)
    assert s == "FAIL" and "metabolomics" in detail, detail
    (root / "workflow/main.nf").write_text("qc_gates.py --params p.json --sheet metabolomics --prefix metabolomics_")
    assert _load("check_release").qc_status(root)[0] == "PASS"


def test_qc_gates_unresolvable_threshold_key_stops_with_a_clear_message(tmp_path):
    """A threshold_key pointing at a renamed config key: stop before any gate runs, naming the key."""
    r, g = gates_run(tmp_path, XAN, [_g("reads", column="nonchim", op=">=", threshold_key="amplicon.min_reads_renamed")],
                     params={"amplicon": {"min_reads": 5000}})
    assert r.returncode != 0 and "amplicon.min_reads_renamed" in r.stderr and "is not in config" in r.stderr, r.stderr
    assert g is None, "no gate may be evaluated when a threshold_key does not resolve"


def test_score_mock(tmp_path):
    pd.DataFrame({"taxon": ["a", "b", "c", "z"], "MOCK": [50, 50, 0, 0], "BLANK": [0, 0, 0, 5000], "S1": [10, 10, 10, 10000]}).to_csv(tmp_path / "t.tsv", sep="\t", index=False)
    pd.DataFrame({"taxon": ["a", "b", "c"], "rel_abundance": [1, 1, 1]}).to_csv(tmp_path / "e.tsv", sep="\t", index=False)
    (tmp_path / "p.json").write_text(json.dumps({"controls": {"mock_samples": ["MOCK"], "blank_samples": ["BLANK"], "detection_threshold": 0.001,
                                                             "min_mock_recall": 0.9, "max_blank_read_fraction": 0.1, "action": "fail"}}))
    r = run("score_mock.py", "--table", tmp_path / "t.tsv", "--expected", tmp_path / "e.tsv", "--params", tmp_path / "p.json", "--out", tmp_path / "o.tsv")
    assert r.returncode == 1
    o = pd.read_csv(tmp_path / "o.tsv", sep="\t").set_index("sample_id")
    assert abs(o.loc["MOCK", "recall"] - 2 / 3) < 0.01 and o.loc["BLANK", "status"].startswith("FAIL")


def test_plan_hash_ignores_deviations(tmp_path):
    sys.path.insert(0, str(SCRIPTS))
    from plan_hash import plan_hash
    p = tmp_path / "plan.md"
    p.write_text("# Plan\nPrimary: X\n\n## Deviations\n")
    h = plan_hash(p)
    p.write_text("# Plan\nPrimary: X\n\n## Deviations\n- 2026-12-10: changed Y because Z\n")
    assert plan_hash(p) == h
    p.write_text("# Plan\nPrimary: CHANGED\n\n## Deviations\n")
    assert plan_hash(p) != h


def _git_repo(path: Path) -> callable:
    def git(*a):
        return subprocess.run(["git", *a], cwd=path, capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    git("config", "user.email", "t@example.org"); git("config", "user.name", "t")
    return git


def test_freeze_commit_is_the_commit_of_the_current_plan_body(tmp_path, monkeypatch):
    # The scaffold adds a template plan long before the real one: the freeze commit must be the commit where the
    # current body first appears, and appending a deviation must not move it.
    sys.path.insert(0, str(SCRIPTS))
    import plan_hash as ph
    git = _git_repo(tmp_path)
    plan = tmp_path / "docs" / "analysis_plan.md"; plan.parent.mkdir()
    plan.write_text("# Plan\nPrimary: <fill me>\n\n## Deviations\n"); git("add", "."); git("commit", "-qm", "scaffold")
    plan.write_text("# Plan\nPrimary: X\n\n## Deviations\n"); git("commit", "-qam", "real plan")
    real = git("rev-parse", "HEAD")
    plan.write_text("# Plan\nPrimary: X\n\n## Deviations\n- 2026-01-01: Y\n"); git("commit", "-qam", "deviation")
    monkeypatch.chdir(tmp_path)
    assert ph.freeze_commit(Path("docs/analysis_plan.md")) == real


def test_code_diff_ignores_write_ups_but_not_code(tmp_path, monkeypatch):
    # Provenance maps results to the launch commit; later commits that change only docs/reviews/reports/results
    # keep that mapping valid, a script change does not.
    sys.path.insert(0, str(SCRIPTS))
    import write_provenance as wp
    git = _git_repo(tmp_path)
    for d in ("docs", "scripts", "results"):
        (tmp_path / d).mkdir()
    (tmp_path / "scripts" / "a.py").write_text("x = 1\n"); git("add", "."); git("commit", "-qm", "launch")
    launch = git("rev-parse", "HEAD")
    (tmp_path / "docs" / "memo.md").write_text("notes\n"); (tmp_path / "results" / "PROVENANCE.json").write_text("{}\n")
    git("add", "."); git("commit", "-qm", "docs + provenance")
    monkeypatch.chdir(tmp_path)
    assert wp.code_diff(launch, git("rev-parse", "HEAD")) == []
    (tmp_path / "scripts" / "a.py").write_text("x = 2\n"); git("commit", "-qam", "code")
    assert wp.code_diff(launch, git("rev-parse", "HEAD")) == ["scripts/a.py"]
    r = subprocess.run([sys.executable, str(SCRIPTS / "write_provenance.py"), "--code-diff", launch, "HEAD"],
                       cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 1 and "scripts/a.py" in r.stdout


def test_compare_outputs(tmp_path):
    for d, txt in (("a", "1"), ("b", "1")):
        (tmp_path / d).mkdir()
        (tmp_path / d / "x.tsv").write_text(txt)
    assert run("compare_outputs.py", tmp_path / "a", tmp_path / "b", tmp_path / "o.tsv", "x.tsv").returncode == 0
    (tmp_path / "b/x.tsv").write_text("2")
    assert run("compare_outputs.py", tmp_path / "a", tmp_path / "b", tmp_path / "o.tsv", "x.tsv").returncode == 1


def test_report_numbers(tmp_path):
    q = tmp_path / "r.qmd"
    q.write_text("---\ntitle: x\n---\n# Results 2.1\nShannon was higher (p = 0.03).\n"
                 "Shannon was higher (`r fmt_p(res$p)`).\nWe used the V4 region.\n```{r}\nx <- 0.05\n```\n"
                 "Retention was 85% <!-- literal-ok -->\n")
    r = run("check_report_numbers.py", q)
    assert r.returncode == 1 and r.stdout.count("\n") == 1 and "p = 0.03" in r.stdout


@pytest.mark.parametrize("fc,expect_effects", [(4.0, 10), (1.0, 0)])
def test_simulator_truth(tmp_path, fc, expect_effects):
    sim = ROOT / "tests/known_answer/simulate.py"
    r = subprocess.run([sys.executable, str(sim), "--outdir", tmp_path, "--seed", "3", "--fold-change", str(fc)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert pd.read_csv(tmp_path / "truth.tsv", sep="\t")["is_effect"].sum() == expect_effects
    counts = pd.read_csv(tmp_path / "counts.tsv", sep="\t", index_col=0)
    assert (counts.sum() == 20000).all()


def test_validate_subject_id_vs_label(tmp_path):
    s = {"sample_id": ["M01.d0", "M01.d14", "M02.d0", "M02.d14"], "group": ["A", "A", "B", "B"],
         "batch": ["x", "y", "x", "y"], "mouse_id": ["M01", "M01", "M02", "M01"]}   # last row wrong
    p = make_project(tmp_path, s, [f"{i}_R1.fastq.gz" for i in s["sample_id"]],
                     {"subject_column": "mouse_id", "subject_label_regex": r"^(M[0-9]+)[.]"})
    r = run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    assert r.returncode == 1
    v = pd.read_csv(p / "sample_validation.tsv", sep="	").set_index("check")
    assert v.loc["subject_id_vs_label", "status"] == "FAIL" and "M02.d14" in v.loc["subject_id_vs_label", "detail"]


def test_validate_unquoted_off_means_off(tmp_path):
    p = make_project(tmp_path, balanced(), [f"S{i}_R1.fastq.gz" for i in range(1, 5)], {"raw_checksums": False})
    run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    v = pd.read_csv(p / "sample_validation.tsv", sep="	").set_index("check")
    assert v.loc["raw_checksums", "status"] == "WARN"


def env_project(tmp, envs, modules, overrides=""):
    """Fake project + fake conda envs root for scripts/project_envs.py check."""
    import os
    root = tmp / "conda_envs"
    for name in ("alpha", "beta"):
        (root / name / "conda-meta").mkdir(parents=True)
    (tmp / "workflow/lib").mkdir(parents=True)
    (tmp / "workflow/conf").mkdir(parents=True)
    entries = "\n".join(f"        {k}: [env: '{e}', used_for: '{u}']," for k, (e, u) in envs.items())
    (tmp / "workflow/lib/Env.groovy").write_text(f"class Env {{\n    static final Map ENVS = [\n{entries}\n    ]\n}}\n")
    (tmp / "workflow/conf/envs.config").write_text(f"process {{\n{overrides}\n}}\n")
    for i, (name, conda) in enumerate(modules.items()):
        (tmp / f"workflow/m{i}.nf").write_text(f"process {name} {{\n    label 'low'\n    conda {conda}\n    input:\n    path x\n}}\n")
    env = dict(os.environ, CONDA_ENVS_ROOT=str(root))
    env.pop("NXF_PROJECT_ENV", None)
    return subprocess.run([sys.executable, str(SCRIPTS / "project_envs.py"), "check"], capture_output=True, text=True, cwd=tmp, env=env)


def test_project_envs_check_passes_registered_envs(tmp_path):
    r = env_project(tmp_path, {"project": ("alpha", "everything"), "r": ("beta", "DADA2")},
                    {"A": "Env.project()", "B": "Env.of('r')", "FASTQC": '"${moduleDir}/environment.yml"'},
                    "    withName: 'FASTQC' { conda = \"${ENVS_ROOT}/alpha\" }")
    assert r.returncode == 0, r.stdout
    assert "A, FASTQC" in r.stdout and "B" in r.stdout


@pytest.mark.parametrize("envs,modules,overrides,expect", [
    ({"project": ("FILL_ME", "x")}, {"A": "Env.project()"}, "", "not set"),
    ({"project": ("gamma", "x")}, {"A": "Env.project()"}, "", "no conda env at"),
    ({"project": ("alpha", "x")}, {"A": "Env.of('stats')"}, "", "not in ENVS"),
    ({"project": ("alpha", "x")}, {"A": "'envs/a.yml'"}, "", "build an env"),
    ({"project": ("alpha", "x")}, {"A": "'bioconda::fastqc=0.12.1'"}, "", "build an env"),
    ({"project": ("alpha", "x")}, {"A": "Env.project()"}, "    withName: 'A' { conda = \"${ENVS_ROOT}/beta\" }", "not in ENVS"),
])
def test_project_envs_check_fails(tmp_path, envs, modules, overrides, expect):
    r = env_project(tmp_path, envs, modules, overrides)
    assert r.returncode == 1 and expect in r.stdout, r.stdout


def _db_project(tmp_path, databases: str, required=(), config_extra: dict | None = None):
    """A minimal project root: config/config.yaml + config/databases.yaml."""
    import textwrap
    import yaml

    (tmp_path / "config").mkdir(exist_ok=True)
    cfg = {"validation": {"required_databases": list(required)}, **(config_extra or {})}
    (tmp_path / "config" / "config.yaml").write_text(yaml.safe_dump(cfg))
    if databases is not None:
        text = textwrap.dedent(databases)
        # db_pins now STATS every pinned path and hashes it under --verify, so a fixture that names a
        # file which was never created is a genuine FAIL. Materialise the pinned files and substitute
        # the real digest for the placeholder, by TEXT replacement so the header comment survives --
        # test_db_pins_declared_and_pinned_passes_comments_ignored exists to check that comment, and
        # re-serialising the YAML would delete it and make that test vacuous (lab rule 19).
        import hashlib
        for entry in (yaml.safe_load(text) or {}).get("databases", {}).values():
            if not isinstance(entry, dict):
                continue
            rel = str(entry.get("path") or "")
            if not rel.strip() or "FILL_ME" in rel:
                continue                       # deliberately unpinned: the field check FAILs first
            f = tmp_path / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"test-db-fixture")
            text = text.replace(f'sha256: "{entry.get("sha256")}"',
                                f'sha256: "{hashlib.sha256(b"test-db-fixture").hexdigest()}"')
        (tmp_path / "config" / "databases.yaml").write_text(text)
    return tmp_path


def _load(name):
    import importlib.util
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod                # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    return mod


PINNED = """\
    # Claude must ask the user rather than guess any FILL_ME value (lab rule 4).
    databases:
      agora2: {name: "AGORA2", version: "v2.0.1", path: "db/agora2.qza", sha256: "abc123"}
    """


def test_db_pins_this_project_has_no_fail():
    """This project's own pins: every declared database pinned, no undeclared database in use.

    Unused entries only WARN. (That a NEW project starts with `databases: {}` is checked by the kit's
    tests/test_new_project.sh, since a real project's file is not empty.)
    """
    findings = _load("db_pins").check(ROOT)
    fails = [str(f) for f in findings if f.level == "FAIL"]
    assert not fails, fails


def test_db_pins_declared_and_pinned_passes_comments_ignored(tmp_path):
    """Header comments mentioning FILL_ME must not trip the check (it reads parsed values)."""
    root = _db_project(tmp_path, PINNED, required=["agora2"])
    cr = _load("check_release")
    assert cr.databases_status(root) == ("PASS", "1 declared database(s) pinned")


@pytest.mark.parametrize("entry,field", [
    ('agora2: {name: "AGORA2", version: "FILL_ME", path: "p", sha256: "abc"}', "agora2.version"),
    ('agora2: {name: "AGORA2", version: "v2", path: "p"}', "agora2.sha256"),
    ('agora2: {name: "AGORA2", version: "v2", path: "", sha256: "abc"}', "agora2.path"),
])
def test_db_pins_declared_but_unpinned_fails_and_names_the_field(tmp_path, entry, field):
    root = _db_project(tmp_path, f"databases:\n  {entry}\n", required=["agora2"])
    status, detail = _load("check_release").databases_status(root)
    assert status == "FAIL" and field in detail, detail


def test_db_pins_declared_without_entry_fails(tmp_path):
    root = _db_project(tmp_path, "databases: {}\n", required=["silva"])
    status, detail = _load("check_release").databases_status(root)
    assert status == "FAIL" and "silva" in detail, detail


def test_db_pins_unused_entry_warns_not_fails(tmp_path):
    """An entry nobody declares, even an unfilled placeholder, cannot affect results: WARN, named."""
    root = _db_project(tmp_path, PINNED + '  eggnog: {name: "eggNOG", version: "FILL_ME", path: "FILL_ME", sha256: "FILL_ME"}\n',
                       required=["agora2"])
    status, detail = _load("check_release").databases_status(root)
    assert status == "WARN" and "eggnog" in detail, detail


def test_db_pins_config_use_of_undeclared_database_fails(tmp_path):
    """A step that names a pinned database in config but never declares it is using an unchecked DB."""
    root = _db_project(tmp_path, PINNED, required=[], config_extra={"micom": {"model_db": "agora2"}})
    status, detail = _load("check_release").databases_status(root)
    assert status == "FAIL" and "micom.model_db" in detail, detail


def test_db_pins_section_records_are_declared_like_databases(tmp_path):
    """A top-level record such as `solver` is pinned like a database when declared."""
    root = _db_project(tmp_path, PINNED + 'solver: {name: "cplex", version: "FILL_ME"}\n',
                       required=["agora2", "solver"])
    status, detail = _load("check_release").databases_status(root)
    assert status == "FAIL" and "solver.version" in detail, detail


def test_db_pins_missing_or_unparseable_file_fails(tmp_path):
    """No databases.yaml FAILs: a project with no databases commits `databases: {}`, which passes."""
    cr = _load("check_release")
    root = _db_project(tmp_path, None)
    status, detail = cr.databases_status(root)
    assert status == "FAIL" and "missing" in detail.lower(), detail
    (root / "config" / "databases.yaml").write_text("databases: [unclosed\n")
    assert cr.databases_status(root)[0] == "FAIL"
    (root / "config" / "databases.yaml").write_text("databases: {}\n")
    assert cr.databases_status(root)[0] == "PASS"


def test_db_pins_cli_exit_code(tmp_path):
    root = _db_project(tmp_path, "databases: {}\n", required=["silva"])
    r = subprocess.run([sys.executable, str(SCRIPTS / "db_pins.py"), "--root", str(root)],
                       capture_output=True, text=True)
    assert r.returncode == 1 and r.stdout.startswith("FAIL silva"), r.stdout


def _modern_annotations(tree) -> bool:
    """True if any annotation uses `X | Y` or a builtin generic like list[str] (Python >= 3.9/3.10)."""
    import ast
    nodes = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            nodes += [a.annotation for a in n.args.args + n.args.kwonlyargs + n.args.posonlyargs if a.annotation]
            nodes += [n.returns] if n.returns else []
        elif isinstance(n, ast.AnnAssign):
            nodes.append(n.annotation)
    for a in nodes:
        for m in ast.walk(a):
            if isinstance(m, ast.BinOp) and isinstance(m.op, ast.BitOr):
                return True
            if isinstance(m, ast.Subscript) and isinstance(m.value, ast.Name) and m.value.id in {"list", "dict", "tuple", "set", "type", "frozenset"}:
                return True
    return False


@pytest.mark.parametrize("path", sorted((ROOT / "scripts").glob("*.py")) + sorted((ROOT / "tests").glob("*.py")), ids=lambda p: p.name)
def test_python38_floor(path):
    """The kit supports Python 3.8: micom pins the lab's MICOM env (micom_old) to it, and a script or
    test that fails to import there means its checks silently never run in that env."""
    import ast
    src = path.read_text()
    tree = ast.parse(src, feature_version=(3, 8))          # walrus is fine; match / except* are not
    if _modern_annotations(tree):
        # A real import statement, not the text: a copy inside a docstring would pass a text search.
        has_future = any(isinstance(n, ast.ImportFrom) and n.module == "__future__"
                         and any(a.name == "annotations" for a in n.names) for n in tree.body)
        assert has_future, f"{path.name}: modern annotations need `from __future__ import annotations` on Python 3.8"


def test_db_pins_missing_file_fails_even_without_verify(tmp_path):
    """A pin naming a file that is not there is a FAIL, cheaply: a stat costs nothing, so the
    session hooks catch it too. This is the defect of 2026-12-22: db_pins reported `PASS ... pinned`
    for three non-empty strings, having never looked at the file."""
    root = _db_project(tmp_path, PINNED, required=["agora2"])
    (root / "db" / "agora2.qza").unlink()
    status, detail = _load("check_release").databases_status(root)
    assert status == "FAIL" and "path not found" in detail, detail


def test_db_pins_sha256_mismatch_fails_under_verify_only(tmp_path):
    """A corrupted or swapped file FAILs under --verify, and is reported as NOT VERIFIED without it.
    check_release uses verify=True, so a release cannot pass on an archive that has changed."""
    import db_pins as _dbp  # noqa: F401  (ensures the module path is importable)
    root = _db_project(tmp_path, PINNED, required=["agora2"])
    (root / "db" / "agora2.qza").write_bytes(b"swapped-out-from-under-us")
    dbp = _load("db_pins")
    verified = dbp.summary(dbp.check(root, verify=True))
    cheap = dbp.summary(dbp.check(root, verify=False))
    assert verified[0] == "FAIL" and "sha256 mismatch" in verified[1], verified
    assert cheap[0] == "PASS" and "NOT VERIFIED" in str(dbp.check(root)[0]), cheap


def test_db_pins_section_record_is_reported_as_not_content_verified(tmp_path):
    """`solver` and friends live outside the `databases:` mapping, so no file can be hashed. Say so
    explicitly rather than printing a bare PASS: validate_samples used to skip these in silence,
    under a comment asserting a FAIL that db_pins had never recorded."""
    root = _db_project(tmp_path, PINNED + 'solver: {name: "cplex", version: "20.1"}\n',
                       required=["agora2", "solver"])
    dbp = _load("db_pins")
    solver = [f for f in dbp.check(root, verify=True) if f.key == "solver"]
    assert solver and solver[0].level == "PASS" and "NOT VERIFIED" in solver[0].message, solver


# --- review rounds: every file of an agent counts, and the newest round decides (2026-12-31, VE303) --------------
def _plan_project(tmp_path, monkeypatch):
    sys.path.insert(0, str(SCRIPTS))
    import plan_hash as ph
    (tmp_path / "docs").mkdir(); (tmp_path / "reviews").mkdir()
    (tmp_path / "docs" / "analysis_plan.md").write_text("# Plan\nPrimary: X\n\n## Deviations\n")
    monkeypatch.chdir(tmp_path)
    return ph, ph.plan_hash(Path("docs/analysis_plan.md"))


def _rev(name, verdict, h):
    Path("reviews", name).write_text(f"Verdict: {verdict}\nCommit: abc\nplan_sha256: {h}\n")


@pytest.mark.parametrize("name,key", [
    ("2026-12-29-plan-reviewer.md", ("2026-12-29", 1)),
    ("2026-12-29-r5-plan-reviewer.md", ("2026-12-29", 5)),
    ("2026-12-29-plan-reviewer-round4.md", ("2026-12-29", 4)),
    ("2026-12-18-rev10-plan-reviewer.md", ("2026-12-18", 10)),
    ("2026-12-31-plan-reviewer-v3.md", ("2026-12-31", 3)),
    ("2026-12-30-plan-reviewer-pangenus-r3.md", ("2026-12-30", 3)),
    ("2026-12-29-plan-reviewer-deviations.md", ("2026-12-29", 1)),
])
def test_review_key_reads_every_lab_naming(name, key):
    sys.path.insert(0, str(SCRIPTS))
    import plan_hash as ph
    assert ph.review_key(Path(name), "plan-reviewer") == key


def test_later_round_approval_is_seen(tmp_path, monkeypatch):
    ph, h = _plan_project(tmp_path, monkeypatch)
    _rev("2026-12-31-plan-reviewer.md", "Revise plan", h)
    _rev("2026-12-31-plan-reviewer-v2.md", "Revise plan", h)
    _rev("2026-12-31-plan-reviewer-v3.md", "Approved with notes", h)
    f, why = ph.approved_review()
    assert f and f.endswith("-v3.md"), why


def test_older_approval_does_not_outweigh_newer_revise(tmp_path, monkeypatch):
    ph, h = _plan_project(tmp_path, monkeypatch)
    _rev("2026-12-31-plan-reviewer.md", "Approved", h)
    _rev("2026-12-31-plan-reviewer-v2.md", "Revise plan", h)          # same plan body, later round
    f, why = ph.approved_review()
    assert f is None and "v2" in why


def test_superseded_and_unorderable_files(tmp_path, monkeypatch):
    ph, h = _plan_project(tmp_path, monkeypatch)
    _rev("2026-12-31-plan-reviewer-round9-superseded.md", "Revise plan", h)
    _rev("2026-12-31-plan-reviewer.md", "Approved", h)
    assert ph.approved_review()[0]                                  # superseded file ignored
    _rev("2026-12-31-plan-reviewer-deviations.md", "Revise plan", h)  # same date and round: must agree
    f, why = ph.approved_review()
    assert f is None and "disagree" in why


def test_review_of_a_secondary_plan_is_not_a_main_plan_verdict(tmp_path, monkeypatch):
    # 2026_Tropini: pangenus-plan rounds carry the main plan_sha256 (template) plus pangenus_plan_sha256
    ph, h = _plan_project(tmp_path, monkeypatch)
    _rev("2026-12-29-plan-reviewer.md", "Approved with notes", h)
    Path("reviews", "2026-12-30-plan-reviewer-pangenus-r3.md").write_text(
        f"Verdict: Revise plan\nCommit: abc\nplan_sha256: {h}\npangenus_plan_sha256: {'1' * 64}\n")
    assert ph.approved_review()[0].endswith("2026-12-29-plan-reviewer.md")
    import check_release as cr
    assert [r["other_plan"] for r in cr.review("plan-reviewer")] == [True, False]


def test_check_release_uses_the_newest_round(tmp_path, monkeypatch):
    ph, h = _plan_project(tmp_path, monkeypatch)
    import check_release as cr
    _rev("2026-12-31-replicator.md", "Replicated", h)
    _rev("2026-12-31-r2-replicator.md", "Not replicated", h)
    rs = cr.review("replicator")
    assert [r["file"] for r in rs][0].endswith("r2-replicator.md")


# --- subject_label_column (r21_grant, 2026-12-31): a column checked against itself verifies nothing -------------
def _subject_project(tmp_path, extra, libs=("7101_a", "7109_b")):
    s = {"sample_id": ["7101", "7102"], "library_id": list(libs), "group": ["x", "y"], "batch": ["b1", "b1"]}
    p = make_project(tmp_path, s, ["7101_R1.fastq.gz", "7102_R1.fastq.gz"],
                     {"subject_column": "sample_id", "subject_label_regex": "^([0-9]{4})_", **extra})
    r = run("validate_samples.py", "--params", p / "params.json", "--project-root", p, cwd=p)
    v = pd.read_csv(p / "sample_validation.tsv", sep="\t")
    return dict(zip(v["check"], v["status"])), r


@pytest.mark.parametrize("extra,check,status", [
    ({}, "subject_label_column", "FAIL"),                                  # default sample_id == subject_column
    ({"subject_label_column": "library_id"}, "subject_id_vs_label", "FAIL"),  # 7109_b disagrees with 7102
    ({"subject_label_column": "nope"}, "subject_label_column", "FAIL"),
])
def test_subject_label_column(tmp_path, extra, check, status):
    got, r = _subject_project(tmp_path, extra)
    assert got.get(check) == status, (got, r.stdout[-400:], r.stderr[-400:])


def test_subject_label_column_agreeing_passes(tmp_path):
    got, r = _subject_project(tmp_path, {"subject_label_column": "library_id"}, libs=("7101_a", "7102_b"))
    assert got.get("subject_id_vs_label") == "PASS" and "subject_label_column" not in got, got


# --- check_config_ids (2026_VE303, 2026-12-31): configured ids must exist in the pinned database -------------------
def _ids_project(tmp_path, rules, models=None):
    import yaml, zipfile, hashlib
    (tmp_path / "config").mkdir(); (tmp_path / "db").mkdir()
    z = tmp_path / "db" / "models.qza"
    with zipfile.ZipFile(z, "w") as f:
        for i, m in enumerate(models or ['{"id": "EX_but(e)"}', '{"id": "EX_but(e)"}, {"id": "EX_isoval(e)"}',
                                          '{"id": "EX_succ(e)2"}']):
            f.writestr(f"u/data/m{i}.json", m)
        f.writestr("u/provenance/action.yaml", "EX_ivcoa(e)")           # bookkeeping: must not count
    sha = hashlib.sha256(z.read_bytes()).hexdigest()
    (tmp_path / "config" / "databases.yaml").write_text(yaml.safe_dump({"databases": {"agora": {
        "name": "m", "version": "1", "path": "db/models.qza", "sha256": sha}}}))
    (tmp_path / "config" / "config.yaml").write_text(yaml.safe_dump({"validation": {
        "required_databases": ["agora"], "config_ids": rules},
        "micom": {"pairs": [{"flux": "EX_but(e)"}, {"flux": "EX_isoval(e)"}], "bad": [{"flux": "EX_ivcoa(e)"}],
                  "scfa": {"butyrate": {"id": "but"}}, "succ": ["EX_succ(e)"]}}))
    return _load("check_config_ids").check(tmp_path)


def test_config_ids_counts_and_passes(tmp_path):
    f = _ids_project(tmp_path, [{"path": "micom.pairs", "field": "flux", "database": "agora"},
                                {"path": "micom.scfa", "field": "id", "template": "EX_{}(e)", "database": "agora"}])
    assert [x.level for x in f] == ["PASS", "PASS", "PASS"], [str(x) for x in f]
    assert "2 of 3" in f[0].message and "1 of 3" in f[1].message


@pytest.mark.parametrize("rule,needle", [
    ({"path": "micom.bad", "field": "flux", "database": "agora"}, "0 of 3"),          # the VE303 defect
    ({"path": "micom.succ", "database": "agora"}, "0 of 3"),                           # EX_succ(e)2 is another id
    ({"path": "micom.nothing", "database": "agora"}, "checks nothing"),
    ({"path": "micom.pairs", "field": "flux", "database": "other"}, "not declared"),
])
def test_config_ids_failures(tmp_path, rule, needle):
    f = _ids_project(tmp_path, [rule])
    assert any(x.level == "FAIL" and needle in x.message for x in f), [str(x) for x in f]


def test_config_ids_min_members_warns_and_empty_rules_pass(tmp_path):
    f = _ids_project(tmp_path, [{"path": "micom.pairs", "field": "flux", "database": "agora", "min_members": 2}])
    assert [x.level for x in f] == ["PASS", "WARN"], [str(x) for x in f]
    assert _load("check_config_ids").check(ROOT)[0].level in ("PASS", "WARN")   # the template: no rules, or all found


# --- db_pins end to end, as 2026_VE303's tests/test_db_pins_strict.py pinned it ---------------------------------
@pytest.mark.parametrize("present,args,code,needle", [
    (True, ["--verify"], 0, "sha256 matches"),
    (False, [], 1, "path not found"),
    (False, ["--verify"], 1, "path not found"),
])
def test_db_pins_cli_end_to_end(tmp_path, present, args, code, needle):
    import hashlib
    (tmp_path / "config").mkdir(); (tmp_path / "db").mkdir()
    if present:
        (tmp_path / "db" / "thing.qza").write_bytes(b"pinned contents")
    sha = hashlib.sha256(b"pinned contents").hexdigest()
    (tmp_path / "config" / "databases.yaml").write_text(
        f'databases:\n  thing:\n    name: "a"\n    version: "v1"\n    path: "db/thing.qza"\n    sha256: "{sha}"\n')
    (tmp_path / "config" / "config.yaml").write_text('validation:\n  required_databases: ["thing"]\n')
    r = subprocess.run([sys.executable, "-I", str(SCRIPTS / "db_pins.py"), *args], cwd=tmp_path,
                       capture_output=True, text=True)
    assert r.returncode == code and needle in r.stdout, r.stdout + r.stderr
