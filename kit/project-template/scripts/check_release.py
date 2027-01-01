#!/usr/bin/env python3
"""Pre-share gate: may these results leave the project (report, figure, manuscript, collaborator)?

  python scripts/check_release.py [--waive CHECK="reason"] ...

Checks, each PASS / WARN / FAIL:
  git            working tree clean (tracked files + untracked code/config/docs/reports)
  provenance     results/PROVENANCE.json exists, commit == HEAD, not dirty
  plan           docs/analysis_plan.md committed, no placeholders; plan-reviewer approved this plan body
  stats_review   reviews/*-stats-reviewer.md for the PROVENANCE commit: "Verdict: OK to report"
  replication    reviews/*-replicator.md for the PROVENANCE commit: "Verdict: Replicated" (Partially -> WARN)
  repro_audit    reviews/*-repro-auditor.md for HEAD: "Verdict: Reproducible"
  determinism    reviews/determinism-*.tsv for the PROVENANCE commit, all outputs match
  qc             results/qc/design_report.md and gates.tsv exist; no gate in any results/qc/*gates.tsv
                 has a FAIL status (FAIL, FAIL_TABLE_MISSING, ...); every sheet declared beside a gate
                 list (qc.sheets) is invoked as --sheet NAME somewhere in workflow/
  databases      every declared database (validation.required_databases) is pinned; unused entries WARN
                 (scripts/db_pins.py; databases are pinned as the analysis introduces them)
  report_numbers no typed result numbers in reports/*.qmd|Rmd
A waived check is reported as WAIVED with its reason (kept in the output so the waiver is visible).
Writes reviews/release-check-<date>.md and exits 1 if anything FAILs.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan_hash import OTHER_PLAN, newest, plan_hash, problems as plan_problems, review_files, review_key  # noqa: E402
import db_pins  # noqa: E402


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()


def review(agent: str) -> list[dict]:
    """All reviews by an agent, newest round first (plan_hash.review_files), with parsed header fields."""
    out = []
    for p in review_files(agent):
        head = p.read_text()[:4000]
        f = {k.lower(): m.group(1).strip() for k in ("Verdict", "Commit", "plan_sha256")
             if (m := re.search(rf"(?mi)^\**{k}\**:\s*(.+)$", head))}
        f["file"] = str(p)
        f["key"] = review_key(p, agent)
        f["other_plan"] = bool(OTHER_PLAN.search(head))      # reviews a secondary plan, not analysis_plan.md
        out.append(f)
    return out


def same(a: str | None, b: str | None) -> bool:
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def databases_status(root: Path = Path(".")) -> tuple[str, str]:
    """Rule 4 gate, judged by scripts/db_pins.py on the databases the project DECLARES.

    Databases are pinned as they are introduced: an entry in config/databases.yaml plus its key in
    validation.required_databases. A declared database that is not fully pinned FAILs, and so does a
    config value naming a database nobody declared; an entry nobody declares only WARNs (remove it or
    declare it). The file is read as data, so its header comments cannot trip the gate, and a missing or
    unparseable file FAILs: a project with no databases commits `databases: {}`.
    """
    return db_pins.summary(db_pins.check(Path(root), verify=True))


def _gate_lists(node, path=""):
    """Every mapping in the config holding a `gates` list, with its dotted path (qc, scfa, ...)."""
    if isinstance(node, dict):
        if isinstance(node.get("gates"), list):
            yield path, node
        for k, v in node.items():
            yield from _gate_lists(v, f"{path}.{k}" if path else str(k))


def qc_status(root: Path = Path(".")) -> tuple[str, str]:
    """Gate outcomes are read by column NAME: the old line-ending match ("\tFAIL") missed every
    FAIL_* status and broke as soon as a column was added after `status`."""
    import csv
    qcdir = root / "results" / "qc"
    if not (qcdir / "gates.tsv").exists() or not (qcdir / "design_report.md").exists():
        return "FAIL", "results/qc/gates.tsv or design_report.md missing"
    fails, problems = [], []
    for f in sorted(qcdir.glob("*gates.tsv")):
        with f.open(newline="") as fh:
            rd = csv.DictReader(fh, delimiter="\t")
            if "status" not in (rd.fieldnames or []):
                problems.append(f"{f.name} has no status column")
                continue
            fails += [f"{r['gate']} ({f.name}: {r['status']})" for r in rd if str(r["status"]).startswith("FAIL")]
    # A declared sheet that no workflow step invokes never runs its gates, and that cannot be seen
    # from inside one qc_gates.py call.
    cfg = root / "config" / "config.yaml"
    if cfg.exists():
        import yaml
        wf = " ".join(p.read_text(errors="replace") for p in (root / "workflow").rglob("*.nf")) \
            if (root / "workflow").exists() else ""
        for path, node in _gate_lists(yaml.safe_load(cfg.read_text()) or {}):
            for sheet in node.get("sheets") or []:
                if not re.search(rf"--sheet[ =]+['\"]?{re.escape(str(sheet))}\b", wf):
                    problems.append(f"{path}.sheets declares '{sheet}' but no workflow step runs --sheet {sheet}")
    if fails or problems:
        return "FAIL", "; ".join([f"failed gates: {fails}"] * bool(fails) + problems)
    return "PASS", "gates.tsv + design_report.md present"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--waive", action="append", default=[], metavar='CHECK="reason"')
    a = ap.parse_args()
    waived = dict(w.split("=", 1) for w in a.waive)
    res: list[tuple[str, str, str]] = []

    def add(name: str, status: str, detail: str) -> None:
        if status != "PASS" and name in waived:
            status, detail = "WAIVED", f"{detail} | waiver: {waived[name]}"
        res.append((name, status, detail))

    head = git("rev-parse", "HEAD")
    dirty = git("status", "--porcelain", "--untracked-files=no")
    untracked = git("ls-files", "--others", "--exclude-standard", "--", "workflow", "scripts", "config", "docs", "reports", "tests")
    add("git", "FAIL" if dirty or untracked else "PASS",
        f"uncommitted: {(dirty + ' ' + untracked).split()[:10]}" if dirty or untracked else f"clean at {head[:10]}")

    prov_commit = None
    pj = Path("results/PROVENANCE.json")
    if pj.exists():
        prov = json.loads(pj.read_text())
        pg = prov.get("git") or {}
        prov_commit = pg.get("commit")
        # results map to their launch commit; later commits are fine if they change no code (docs, reviews,
        # reports, results). Code that changed during the run, or since, fails.
        from write_provenance import code_diff
        diff = [] if same(prov_commit, head) else code_diff(str(prov_commit), head)
        ok = (diff == [] and not pg.get("dirty") and not pg.get("code_changed_since_launch"))
        why = (f"commit {str(prov_commit)[:10]} dirty={pg.get('dirty')} HEAD {head[:10]}"
               + (f"; code changed since: {diff[:5]}" if diff else "")
               + ("; code changed during the run" if pg.get("code_changed_since_launch") else "")
               + ("; cannot compare commits" if diff is None else ""))
        add("provenance", "PASS" if ok else "FAIL", why)
    else:
        add("provenance", "FAIL", "results/PROVENANCE.json missing")

    probs = plan_problems()
    if probs:
        add("plan", "FAIL", "; ".join(probs))
    else:
        cur = plan_hash()
        top = newest([r for r in review("plan-reviewer") if r.get("plan_sha256") == cur and not r["other_plan"]],
                     lambda r: r["key"])
        bad = [f"{r['file']}: {r.get('verdict')}" for r in top if not r.get("verdict", "").lower().startswith("approved")]
        if not top:
            add("plan", "FAIL", "no plan-reviewer review matches the current plan body")
        elif bad:
            add("plan", "FAIL", "; ".join(bad))
        else:
            add("plan", "PASS", top[0]["file"])

    def gate(name: str, agent: str, commit: str | None, good: str, partial: str | None = None) -> None:
        rs = [r for r in review(agent) if same(r.get("commit"), commit)]
        if not rs:
            add(name, "FAIL", f"no {agent} review for commit {str(commit)[:10]}")
            return
        def judge(v: str) -> str:
            return "PASS" if v.lower().startswith(good.lower()) else "WARN" if partial and v.lower().startswith(partial.lower()) else "FAIL"
        top = newest(rs, lambda r: r["key"])                 # newest round decides; same-round files must agree
        order = {"FAIL": 0, "WARN": 1, "PASS": 2}
        worst = min(top, key=lambda r: order[judge(r.get("verdict", ""))])
        add(name, judge(worst.get("verdict", "")), f"{worst['file']}: {worst.get('verdict', '')}")

    gate("stats_review", "stats-reviewer", prov_commit, "OK to report")
    gate("replication", "replicator", prov_commit, "Replicated", "Partially")
    gate("repro_audit", "repro-auditor", head, "Reproducible")

    dets = [p for p in sorted(Path("reviews").glob("determinism-*.tsv"), reverse=True)
            if prov_commit and prov_commit[:10] in p.name]
    if not dets:
        add("determinism", "FAIL", f"no reviews/determinism-*-{str(prov_commit)[:10]}.tsv (sbatch workflow/run_slurm.sh --determinism)")
    else:
        lines = dets[0].read_text().strip().splitlines()[1:]
        bad = [l.split("\t")[0] for l in lines if not l.endswith("\ttrue")]
        add("determinism", "FAIL" if bad or not lines else "PASS", f"{dets[0]}: mismatched {bad}" if bad else str(dets[0]))

    add("qc", *qc_status(Path(".")))

    status, detail = databases_status(Path("."))
    add("databases", status, detail)

    reports = [str(p) for p in Path("reports").rglob("*") if p.suffix.lower() in {".qmd", ".rmd"}]
    if reports:
        r = subprocess.run([sys.executable, str(Path(__file__).parent / "check_report_numbers.py"), *reports], capture_output=True, text=True)
        add("report_numbers", "PASS" if r.returncode == 0 else "FAIL", "no typed numbers" if r.returncode == 0 else r.stdout.strip()[:400])
    else:
        add("report_numbers", "WARN", "no .qmd/.Rmd reports found")

    width = max(len(n) for n, _, _ in res)
    lines = [f"{n:<{width}}  {s:<6}  {d}" for n, s, d in res]
    n_fail = sum(s == "FAIL" for _, s, _ in res)
    verdict = "Verdict: RELEASE OK" if not n_fail else f"Verdict: NOT READY ({n_fail} failing)"
    text = "\n".join([verdict, f"Commit: {head}", f"Date: {dt.date.today()}", "", *lines]) + "\n"
    print(text)
    Path("reviews").mkdir(exist_ok=True)
    Path(f"reviews/release-check-{dt.date.today()}.md").write_text("```\n" + text + "```\n")
    print("Before sharing, also run the asta-tools:check-claims skill on the report(s).")
    return 1 if n_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
