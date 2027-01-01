#!/usr/bin/env python3
"""Fingerprint the pre-registered part of docs/analysis_plan.md (everything above '## Deviations').

  python scripts/plan_hash.py                 print sha256 of the plan body
  python scripts/plan_hash.py --check         exit 1 if the plan still has <placeholders>, is not
                                              committed, or has uncommitted edits
  python scripts/plan_hash.py --freeze-commit print the first commit whose plan body equals the current one
                                              (the commit the approved plan was frozen at)
  python scripts/plan_hash.py --require-approval
                                              exit 1 unless the NEWEST plan review carrying this
                                              plan_sha256 has a verdict starting 'Approved'
                                              ('Approved with notes' counts)

Review files and rounds. A reviewer writes reviews/YYYY-MM-DD-<agent>.md; a later round on the same day often
keeps the earlier record under another name (-r2, -round3, -rev10, -v2, -pangenus-r3, either side of the agent
name). Every such file counts, ordered by (date, round number; no number = round 1), newest first; files with
"superseded" in the name are skipped. Among reviews of the current plan body the newest decides: an older
approval never outweighs a newer "Revise plan". Two newest files that cannot be ordered (same date and round)
must agree, or the plan is not approved. A review of a SECONDARY plan (it declares that plan's hash on a
`<name>_plan_sha256:` line, e.g. `pangenus_plan_sha256:`) is not a verdict on docs/analysis_plan.md and is left
out, even though it also carries the main plan_sha256 as the review template asks.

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


ROUND = re.compile(r"(?:^|[-_.])(?:r|rev|round|v)(\d+)(?=$|[-_.])", re.I)


def review_key(path: Path, agent: str) -> tuple[str, int]:
    """(date, round) of a review file: the order in which its rounds were written."""
    stem = path.stem
    date = stem[:10] if re.match(r"\d{4}-\d{2}-\d{2}", stem) else ""
    rest = stem[10:].replace(agent, "")
    m = ROUND.findall(rest)
    return date, int(m[-1]) if m else 1


def review_files(agent: str, root: Path = Path(".")) -> list[Path]:
    """Every review by an agent, newest round first (see the module docstring)."""
    files = [p for p in (Path(root) / "reviews").glob(f"*{agent}*.md") if "superseded" not in p.name.lower()]
    return sorted(files, key=lambda p: (review_key(p, agent), p.name), reverse=True)


OTHER_PLAN = re.compile(r"(?mi)^\**\w+_plan_sha256\**:")


def newest(matches: list, key) -> list:
    """The leading group of an already newest-first list that shares the newest key: usually one item."""
    return [m for m in matches if key(m) == key(matches[0])] if matches else []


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
    matches = []
    for rev in review_files("plan-reviewer"):
        head = rev.read_text()[:4000]
        h = re.search(r"(?mi)^\**plan_sha256\**:\s*([0-9a-f]{64})", head)
        if h and h.group(1) == cur and not OTHER_PLAN.search(head):
            v = re.search(r"(?mi)^\**Verdict\**:\s*(.+)$", head)
            matches.append((rev, v.group(1).strip() if v else "no verdict line"))
    if not matches:
        return None, f"no plan-reviewer review for the current plan body (plan_sha256 {cur[:12]}...)"
    top = newest(matches, lambda m: review_key(m[0], "plan-reviewer"))
    bad = [f"{r}: {v}" for r, v in top if not v.lower().startswith("approved")]
    if bad:
        why = "; ".join(bad) + (" (files of the same date and round disagree: rename one or mark it superseded)"
                                if len(top) > 1 else "")
        return None, why
    return str(top[0][0]), top[0][1]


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
