"""Unit tests for the kit's validation / QC / provenance scripts. Run: python -m pytest tests/ -q"""
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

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


def gate_setup(tmp, gates, max_drop=0.5):
    (tmp / "tables").mkdir()
    pd.DataFrame({"sample_id": ["S1", "S2", "S3", "S4"], "nonchim": [9000, 100, 8000, 7000]}).to_csv(tmp / "tables/read_tracking.tsv", sep="\t", index=False)
    pd.DataFrame({"sample_id": ["S1", "S2", "S3", "S4"]}).to_csv(tmp / "samples.tsv", sep="\t", index=False)
    (tmp / "params.json").write_text(json.dumps({"amplicon": {"min_reads": 5000}, "qc": {"max_drop_fraction": max_drop, "gates": gates}}))
    return run("qc_gates.py", "--params", tmp / "params.json", "--samples", tmp / "samples.tsv", "--tables", tmp / "tables", "--outdir", tmp)


def test_qc_gates_drop_and_fail(tmp_path):
    g = [{"name": "min_reads", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold_key": "amplicon.min_reads", "action": "drop"},
         {"name": "absent", "table": "nope.tsv", "column": "x", "op": ">=", "threshold": 1, "action": "fail"}]
    r = gate_setup(tmp_path, g)
    assert r.returncode == 0, r.stderr
    gates = pd.read_csv(tmp_path / "gates.tsv", sep="\t").set_index("gate")
    assert gates.loc["min_reads", "status"] == "dropped" and gates.loc["absent", "status"] == "not_run"
    assert pd.read_csv(tmp_path / "passing_samples.tsv", sep="\t")["sample_id"].tolist() == ["S1", "S3", "S4"]


def test_qc_gates_max_drop_fraction(tmp_path):
    g = [{"name": "min_reads", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold": 8500, "action": "drop"}]
    assert gate_setup(tmp_path, g, max_drop=0.5).returncode == 1     # 3/4 dropped


def test_qc_gates_aggregate_fail(tmp_path):
    g = [{"name": "median_reads", "table": "read_tracking.tsv", "column": "nonchim", "op": ">=", "threshold": 9000, "action": "fail", "aggregate": "median"}]
    assert gate_setup(tmp_path, g).returncode == 1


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
