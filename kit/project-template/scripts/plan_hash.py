#!/usr/bin/env python3
"""Fingerprint the pre-registered part of docs/analysis_plan.md (everything above '## Deviations').

  python scripts/plan_hash.py                 print sha256 of the plan body
  python scripts/plan_hash.py --check         exit 1 if the plan still has <placeholders>, is not
                                              committed, or has uncommitted edits
  python scripts/plan_hash.py --freeze-commit print the first commit whose plan body equals the current one
                                              (the commit the approved plan was frozen at)
  python scripts/plan_hash.py --require-approval
                                              exit 1 unless a reviews/*-plan-reviewer.md with
                                              'Verdict: Approved' carries this plan_sha256

Appending dated entries under '## Deviations' does not change the hash, so a plan review stays
valid; editing the plan body does, and needs a new plan review.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

PLAN = Path("docs/analysis_plan.md")


def body(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.split(r"(?m)^##\s+Deviations\b", text, maxsplit=1)[0]
    return "\n".join(line.rstrip() for line in text.strip().splitlines()) + "\n"


def plan_hash(path: Path = PLAN) -> str:
    return hashlib.sha256(body(path.read_text()).encode()).hexdigest()


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout.strip()


def freeze_commit(path: Path = PLAN) -> str:
    """Oldest commit at which the committed plan body equals the current body: the commit the approved plan was
    frozen at. Deviations appended later leave the body (and so this commit) unchanged. Not the commit that added
    the file: a scaffolded project adds the template plan long before the real one is written. '' if none."""
    cur = plan_hash(path)
    for c in reversed(git("log", "--format=%H", "--", str(path)).splitlines()):   # oldest first
        text = subprocess.run(["git", "show", f"{c}:{path.as_posix()}"], capture_output=True, text=True).stdout
        if text and hashlib.sha256(body(text).encode()).hexdigest() == cur:
            return c
    return ""


def problems(path: Path = PLAN) -> list[str]:
    if not path.exists():
        return [f"{path} does not exist"]
    out = []
    holes = re.findall(r"<[^<>\s][^<>\n]{0,80}[^<>\s]>", body(path.read_text()))  # <placeholder>, not "q < 0.05 ... >"
    if holes:
        out.append(f"{path} still has placeholders: {holes[:5]}")
    if not git("ls-files", str(path)):
        out.append(f"{path} is not committed")
    elif git("status", "--porcelain", "--", str(path)):
        out.append(f"{path} has uncommitted edits")
    return out


def approved_review(path: Path = PLAN) -> tuple[str | None, str]:
    """Newest plan review matching the current plan body: (file, verdict) or (None, reason)."""
    cur = plan_hash(path)
    for rev in sorted(Path("reviews").glob("*-plan-reviewer.md"), reverse=True):
        head = rev.read_text()[:4000]
        h = re.search(r"(?mi)^\**plan_sha256\**:\s*([0-9a-f]{64})", head)
        if h and h.group(1) == cur:
            v = re.search(r"(?mi)^\**Verdict\**:\s*(.+)$", head)
            verdict = v.group(1).strip() if v else "no verdict line"
            return (str(rev), verdict) if verdict.lower().startswith("approved") else (None, f"{rev}: {verdict}")
    return None, f"no plan-reviewer review for the current plan body (plan_sha256 {cur[:12]}...)"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--freeze-commit", action="store_true")
    ap.add_argument("--require-approval", action="store_true")
    ap.add_argument("--plan", default=str(PLAN))
    a = ap.parse_args()
    p = Path(a.plan)
    if a.check:
        probs = problems(p)
        for x in probs:
            print(x, file=sys.stderr)
        return 1 if probs else 0
    if a.require_approval:
        f, why = approved_review(p)
        print(f"plan approved: {f}" if f else f"plan not approved: {why}", file=sys.stderr)
        return 0 if f else 1
    if a.freeze_commit:
        print(freeze_commit(p))
        return 0
    print(plan_hash(p))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
