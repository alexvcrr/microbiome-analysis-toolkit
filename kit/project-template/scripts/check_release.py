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
  qc             results/qc/design_report.md and gates.tsv exist; no FAIL gates
  databases      config/databases.yaml has no FILL_ME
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
from plan_hash import plan_hash, problems as plan_problems  # noqa: E402


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()


def review(agent: str) -> list[dict]:
    """All reviews by an agent, newest first, with parsed header fields."""
    out = []
    for p in sorted(Path("reviews").glob(f"*-{agent}.md"), reverse=True):
        head = p.read_text()[:4000]
        f = {k.lower(): m.group(1).strip() for k in ("Verdict", "Commit", "plan_sha256")
             if (m := re.search(rf"(?mi)^\**{k}\**:\s*(.+)$", head))}
        f["file"] = str(p)
        out.append(f)
    return out


def same(a: str | None, b: str | None) -> bool:
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def databases_status(db: Path) -> tuple[str, str]:
    """Is every database pinned? Reads parsed VALUES, never the file text.

    config/databases.yaml documents the convention in its header comments ("ask rather than guess
    any FILL_ME value"), and a raw substring test over the file matched that prose, reporting a
    fully pinned file as unpinned. A FILL_ME in a real value, at any depth, still fails; so does a
    file that will not parse.

    A MISSING databases.yaml fails. It used to pass, on the reading that a project with no
    databases has nothing to pin -- but rule 4 is about the file that records the pinning, and a
    release gate that goes green when that file is absent passes hardest exactly when a project has
    deleted, renamed or never written it. A project that genuinely uses no database says so with an
    empty mapping, which still passes.

    Offending keys are NAMED (`agora2_micom.sha256`, not "1 value"), so the report says what to go
    and fill rather than how many things are wrong.
    """
    if not db.exists():
        return "FAIL", (f"{db} is missing: every database is pinned there (rule 4). A project that "
                        "uses no database should commit the file with an empty mapping.")

    def unfilled(o, trail: list[str]):
        """Yield the dotted path of every FILL_ME value, at any depth."""
        if isinstance(o, dict):
            for k, v in o.items():
                yield from unfilled(v, trail + [str(k)])
        elif isinstance(o, (list, tuple)):
            for i, v in enumerate(o):
                yield from unfilled(v, trail + [str(i)])
        elif isinstance(o, str) and "FILL_ME" in o:
            yield ".".join(trail) or "(top level)"

    text = db.read_text()
    try:
        import yaml
    except ImportError:          # no hard dependency: fall back to scanning with comments stripped
        stripped = "\n".join(re.sub(r"(?<!['\"])#.*$", "", l) for l in text.splitlines())
        unpinned = ["FILL_ME"] if "FILL_ME" in stripped else []
        if unpinned:
            return "FAIL", "FILL_ME present (text scan; PyYAML not available)"
        return "PASS", "pinned (text scan; PyYAML not available)"
    try:
        loaded = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        return "FAIL", f"{db} does not parse: {str(e)[:120]}"
    keys = sorted(set(unfilled(loaded, [])))
    if keys:
        shown = ", ".join(keys[:5]) + (f" (+{len(keys) - 5} more)" if len(keys) > 5 else "")
        return "FAIL", f"FILL_ME in {len(keys)} value(s): {shown} (rule 4: ask, never guess)"
    return "PASS", "pinned"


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
        prov_commit = (prov.get("git") or {}).get("commit")
        ok = same(prov_commit, head) and not (prov.get("git") or {}).get("dirty")
        add("provenance", "PASS" if ok else "FAIL", f"commit {str(prov_commit)[:10]} dirty={prov.get('git', {}).get('dirty')} HEAD {head[:10]}")
    else:
        add("provenance", "FAIL", "results/PROVENANCE.json missing")

    probs = plan_problems()
    if probs:
        add("plan", "FAIL", "; ".join(probs))
    else:
        cur = plan_hash()
        approved = [r for r in review("plan-reviewer") if r.get("plan_sha256") == cur]
        if not approved:
            add("plan", "FAIL", "no plan-reviewer review matches the current plan body")
        elif not approved[0].get("verdict", "").lower().startswith("approved"):
            add("plan", "FAIL", f"{approved[0]['file']}: {approved[0].get('verdict')}")
        else:
            add("plan", "PASS", approved[0]["file"])

    def gate(name: str, agent: str, commit: str | None, good: str, partial: str | None = None) -> None:
        rs = [r for r in review(agent) if same(r.get("commit"), commit)]
        if not rs:
            add(name, "FAIL", f"no {agent} review for commit {str(commit)[:10]}")
            return
        v = rs[0].get("verdict", "")
        status = "PASS" if v.lower().startswith(good.lower()) else "WARN" if partial and v.lower().startswith(partial.lower()) else "FAIL"
        add(name, status, f"{rs[0]['file']}: {v}")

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

    gates = Path("results/qc/gates.tsv")
    design = Path("results/qc/design_report.md")
    if not gates.exists() or not design.exists():
        add("qc", "FAIL", "results/qc/gates.tsv or design_report.md missing")
    else:
        fails = [l.split("\t")[0] for l in gates.read_text().splitlines()[1:] if l.rstrip().endswith("\tFAIL")]
        add("qc", "FAIL" if fails else "PASS", f"failed gates: {fails}" if fails else "gates.tsv + design_report.md present")

    db = Path("config/databases.yaml")
    status, detail = databases_status(db)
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
