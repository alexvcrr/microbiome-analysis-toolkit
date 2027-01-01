#!/usr/bin/env python3
"""First pipeline step: validate sample metadata, raw files, checksums and study design.

Checks (each row of sample_validation.tsv is one check: PASS / WARN / FAIL):
  1. samples.tsv: required columns, unique non-empty sample_id matching validation.id_pattern,
     no IDs that differ only by case or whitespace.
  2. Raw files: every sample has every file in validation.raw_files; raw files with no sample
     row are reported (validation.orphan_raw_files: warn | fail).
  3. data/raw checksums against validation.raw_manifest (full | sample | off).
  4. Databases listed in validation.required_databases: pinned (scripts/db_pins.py), file sha256 matches;
     a config value naming an undeclared database fails; unused entries warn.
  5. Subject IDs (if validation.subject_label_regex): the ID embedded in validation.subject_label_column
     (default sample_id) must
     equal the subject column.
  6. Design: every pair of variables (interest x nuisance) cross-tabulated, Cramer's V from
     scipy (scipy.stats.contingency.association). V >= fail_cramers_v -> FAIL (design cannot
     separate them); V >= warn_cramers_v -> WARN. Repeated measures summarised per subject.

Writes samples.validated.tsv, sample_validation.tsv, design_report.md to the working directory,
prints the report, and exits 1 if any check FAILs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from itertools import product
from pathlib import Path

import pandas as pd
from scipy.stats.contingency import association

checks: list[dict] = []


def record(check: str, status: str, detail: str = "") -> None:
    checks.append({"check": check, "status": status, "detail": detail})


def md_table(df: pd.DataFrame, index: bool = True) -> str:
    """Markdown table without the optional 'tabulate' dependency."""
    d = df.reset_index() if index else df
    cols = [str(c) for c in d.columns]
    rows = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    rows += ["| " + " | ".join(str(x) for x in r) + " |" for r in d.itertuples(index=False)]
    return "\n".join(rows)


def get(params: dict, dotted: str, default=None):
    cur = params
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def fill_template(tmpl: str, params: dict, sample_id: str | None) -> str:
    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key == "sample_id":
            return sample_id if sample_id is not None else "{sample_id}"
        val = get(params, key)
        if val is None:
            raise KeyError(f"raw_files template refers to unknown param '{key}'")
        return str(val)

    return re.sub(r"\{([A-Za-z0-9_.]+)\}", sub, tmpl)


def sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def check_samples(df: pd.DataFrame, v: dict) -> pd.DataFrame:
    required = v.get("required_columns") or ["sample_id"]
    missing = [c for c in required if c not in df.columns]
    record("required_columns", "FAIL" if missing else "PASS", f"missing: {missing}" if missing else ", ".join(required))
    if "sample_id" not in df.columns:
        return df
    ids = df["sample_id"].astype(str)
    empty = df["sample_id"].isna() | (ids.str.strip() == "")
    record("sample_id_nonempty", "FAIL" if empty.any() else "PASS", f"{int(empty.sum())} empty")
    dup = ids[ids.duplicated(keep=False)].unique().tolist()
    record("sample_id_unique", "FAIL" if dup else "PASS", f"duplicates: {dup[:20]}" if dup else f"{len(ids)} unique")
    norm = ids.str.strip().str.lower()
    near = sorted(set(ids[norm.duplicated(keep=False)]) - set(dup))
    record("sample_id_case_whitespace", "FAIL" if near else "PASS", f"differ only by case/whitespace: {near[:20]}" if near else "")
    pat = v.get("id_pattern")
    if pat:
        bad = ids[~ids.str.fullmatch(pat)].tolist()
        record("sample_id_pattern", "FAIL" if bad else "PASS", f"not matching {pat}: {bad[:20]}" if bad else pat)
    return df


def check_raw_files(df: pd.DataFrame, params: dict, root: Path, v: dict) -> list[Path]:
    templates = v.get("raw_files") or []
    found: list[Path] = []
    if not templates:
        record("raw_files", "WARN", "validation.raw_files is empty: raw file presence not checked")
        return found
    ids = df["sample_id"].astype(str).tolist()
    missing = []
    for tmpl in templates:
        for s in ids:
            p = root / fill_template(tmpl, params, s)
            (found if p.exists() else missing).append(p if p.exists() else str(p.relative_to(root)))
    record("raw_files_present", "FAIL" if missing else "PASS",
           f"{len(missing)} missing, e.g. {missing[:10]}" if missing else f"{len(found)} files for {len(ids)} samples")
    # Orphans: files matching a template's pattern whose sample_id is not in samples.tsv
    orphans = []
    for tmpl in templates:
        filled = fill_template(tmpl, params, None)
        glob = filled.replace("{sample_id}", "*")
        rx = re.compile("^" + re.escape(filled).replace(re.escape("{sample_id}"), "(?P<sid>.+)") + "$")
        for p in root.glob(glob):
            m = rx.match(str(p.relative_to(root)))
            if m and m.group("sid") not in ids:
                orphans.append(str(p.relative_to(root)))
    action = (v.get("orphan_raw_files") or "warn").upper()
    record("raw_files_without_sample_row", action if orphans else "PASS",
           f"{len(orphans)} files, e.g. {sorted(orphans)[:10]}" if orphans else "")
    return found


def check_manifest(root: Path, v: dict, seed: int) -> None:
    mode = v.get("raw_checksums", "full")
    if mode in (False, None, "off", "none"):   # YAML 1.1 reads an unquoted 'off' as boolean false
        mode = "off"
    if mode not in ("full", "sample", "off"):
        record("raw_checksums", "FAIL", f"validation.raw_checksums must be full | sample | off, got {mode!r}")
        return
    if mode == "off":
        record("raw_checksums", "WARN", "raw_checksums: off")
        return
    manifest = root / v.get("raw_manifest", "data/meta/raw_manifest.sha256")
    if not manifest.exists():
        record("raw_checksums", "FAIL", f"{manifest.relative_to(root)} not found; create it (see project README / claude-new-project output)")
        return
    entries = []
    for line in manifest.read_text().splitlines():
        if line.strip():
            digest, rel = line.split(maxsplit=1)
            entries.append((digest, rel.lstrip("*")))
    if mode == "sample":
        n = int(v.get("raw_checksum_sample_n", 20))
        entries = random.Random(seed).sample(entries, min(n, len(entries)))
    raw = root / "data/raw"
    bad, gone = [], []
    for digest, rel in entries:
        p = raw / rel
        if not p.exists():
            gone.append(rel)
        elif sha256(p) != digest:
            bad.append(rel)
    status = "FAIL" if bad or gone else "PASS"
    record("raw_checksums", status,
           f"mode={mode}; checked {len(entries)}; mismatched {bad[:10]}; missing {gone[:10]}" if status == "FAIL"
           else f"mode={mode}; {len(entries)} files match")


def check_databases(root: Path, params: dict, v: dict) -> None:
    """Declared databases (validation.required_databases) must be pinned and match their sha256.

    The pin rules (declared but unpinned, used by the config but undeclared, unused entries) come from
    scripts/db_pins.py, shared with check_release and the session hooks. Here the declared, pinned
    entries are also hashed against their files.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import db_pins
    import yaml

    keys = db_pins.declared(params)
    for f in db_pins.check(root, params):
        if f.level == "PASS":
            continue
        # A run that declares no database uses none, so a missing databases.yaml cannot affect it: warn
        # here and leave the FAIL to check_release, which gates sharing on the file existing.
        level = "WARN" if (f.key == "databases" and not keys) else f.level
        record(f"database:{f.key}", level, f.message)
    if not keys:
        record("databases", "PASS", "no databases declared (validation.required_databases is empty)")
        return
    path = root / params.get("databases_file", "config/databases.yaml")
    if not path.exists():
        return                                    # db_pins reported it
    dbs = (yaml.safe_load(path.read_text()) or {}).get("databases") or {}
    limit = float(v.get("max_db_hash_gb", 50)) * 1024**3
    for key in keys:
        entry = dbs.get(key)
        if entry is None or any(not str(entry.get(f) or "").strip() or "FILL_ME" in str(entry.get(f))
                                for f in db_pins.PIN_FIELDS):
            continue                              # FAIL already recorded by db_pins
        p = Path(entry["path"])
        p = p if p.is_absolute() else root / p
        if not p.exists():
            record(f"database:{key}", "FAIL", f"path not found: {p}")
        elif p.is_dir():
            record(f"database:{key}", "WARN", "path is a directory; sha256 should be of a tarball or index file")
        elif p.stat().st_size > limit:
            record(f"database:{key}", "WARN", f"> max_db_hash_gb, not hashed (version {entry.get('version')})")
        elif sha256(p) != entry["sha256"]:
            record(f"database:{key}", "FAIL", "sha256 mismatch")
        else:
            record(f"database:{key}", "PASS", f"version {entry.get('version')}, sha256 matches")


def check_design(df: pd.DataFrame, v: dict) -> list[str]:
    md: list[str] = ["## Design", ""]
    interest = [c for c in (v.get("variables_of_interest") or []) if c in df.columns]
    nuisance = [c for c in (v.get("nuisance_variables") or []) if c in df.columns]
    absent = [c for c in (v.get("variables_of_interest") or []) + (v.get("nuisance_variables") or []) if c not in df.columns]
    if absent:
        record("design_variables_present", "FAIL", f"not in samples.tsv: {absent}")
    fail_v = v.get("fail_cramers_v")
    warn_v = v.get("warn_cramers_v")
    for a, b in product(interest, nuisance):
        sub = df[[a, b]].dropna()
        tab = pd.crosstab(sub[a], sub[b])
        md += [f"### {a} x {b}", "", md_table(tab), ""]
        if tab.shape[0] < 2 or tab.shape[1] < 2:
            record(f"confounding:{a}~{b}", "WARN", f"{b} or {a} has a single level here; effect of {b} not estimable")
            continue
        cv = float(association(tab.to_numpy(), method="cramer"))
        status = "FAIL" if fail_v is not None and cv >= fail_v else "WARN" if warn_v is not None and cv >= warn_v else "PASS"
        record(f"confounding:{a}~{b}", status, f"Cramer's V = {cv:.2f}")
        md += [f"Cramér's V = {cv:.2f} → {status}", ""]
    subj = v.get("subject_column")
    if subj:
        if subj not in df.columns:
            record("subject_column", "FAIL", f"{subj} not in samples.tsv")
        else:
            rx = v.get("subject_label_regex")
            # Which column carries the embedded ID; default sample_id, so existing configs are unchanged. When
            # sample_id IS the subject ID (one sample per subject, r21_grant), checking it against itself would
            # pass while verifying nothing, so that is a FAIL: point the check at a column that embeds the ID.
            lab_col = v.get("subject_label_column") or "sample_id"
            if rx and lab_col not in df.columns:
                record("subject_label_column", "FAIL", f"{lab_col} not in samples.tsv")
                rx = None
            if rx and lab_col == subj:
                record("subject_label_column", "FAIL",
                       f"subject_label_column == subject_column ({subj}): the check would compare {subj} with itself")
                rx = None
            if rx:   # subject ID embedded in the sample label must agree with the subject column
                lab = df[lab_col].astype(str).str.extract(rx, expand=False)
                nomatch = df.loc[lab.isna(), "sample_id"].tolist()
                diff = df.loc[lab.notna() & (lab != df[subj].astype(str)), ["sample_id", subj]]
                bad = [f"{r.sample_id}:{getattr(r, subj)}" for r in diff.itertuples()]
                record("subject_id_vs_label", "FAIL" if bad else "WARN" if nomatch else "PASS",
                       f"{len(bad)} rows where {subj} != ID in {lab_col}, e.g. {bad[:10]}" if bad
                       else f"regex did not match {len(nomatch)} {lab_col} values: {nomatch[:10]}" if nomatch
                       else f"{subj} agrees with the ID embedded in {lab_col} in all {len(df)} rows")
            per = df.groupby(subj).size()
            md += ["### Repeated measures", "", f"{per.size} subjects; samples per subject: min {per.min()}, median {per.median():g}, max {per.max()}", ""]
            record("repeated_measures", "WARN" if per.max() > 1 else "PASS",
                   f"{per.size} subjects, up to {per.max()} samples each: model {subj} as a random effect / permutation strata"
                   if per.max() > 1 else "one sample per subject")
            for a in interest:
                multi = df.groupby(subj)[a].nunique()
                crossed = multi[multi > 1].index.tolist()
                if crossed:
                    record(f"subject_crosses:{a}", "WARN", f"{len(crossed)} subjects appear in >1 level of {a} (crossover/longitudinal?): {crossed[:10]}")
    return md


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--params", required=True, help="JSON dump of Nextflow params (config/config.yaml)")
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--outdir", default=".")
    args = ap.parse_args()

    params = json.loads(Path(args.params).read_text())
    root = Path(args.project_root).resolve()
    out = Path(args.outdir)
    v = params.get("validation") or {}

    df = pd.read_csv(root / params["samples"], sep="\t", dtype=str, keep_default_na=False, na_values=[""])
    df = check_samples(df, v)
    design_md: list[str] = []
    if "sample_id" in df.columns:
        check_raw_files(df, params, root, v)
        design_md = check_design(df, v)
    check_manifest(root, v, int(params.get("seed", 0)))
    check_databases(root, params, v)

    table = pd.DataFrame(checks)
    table.to_csv(out / "sample_validation.tsv", sep="\t", index=False)
    df.to_csv(out / "samples.validated.tsv", sep="\t", index=False)
    n_fail = int((table["status"] == "FAIL").sum())
    n_warn = int((table["status"] == "WARN").sum())
    md = ["# Sample and design validation", "",
          f"{len(df)} samples; {n_fail} FAIL, {n_warn} WARN.", "",
          "## Checks", "", md_table(table, index=False), ""] + design_md
    (out / "design_report.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    if n_fail:
        print(f"\nVALIDATION FAILED: {n_fail} check(s). Fix samples.tsv / raw data / config before running the pipeline.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
