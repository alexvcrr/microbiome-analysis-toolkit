#!/usr/bin/env python3
"""Lint helper for config/config.yaml and docs/analysis_plan.md in kit projects (called by lint.sh).

  lint_science.py config <file>   new/changed config values need a '# why' comment (rule 3);
                                  author-year citations need a DOI/PMID (rule 17);
                                  analysis-choice changes after the plan was committed need a
                                  dated Deviations entry (rule 13)
  lint_science.py plan <file>     plan body edited after it was committed (needs new plan review /
                                  belongs under Deviations); citations need a DOI/PMID

Prints problems (one per line) and exits 0 either way; lint.sh decides what to do with them.
Run from the project root.
"""
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

CITE = re.compile(r"\b[A-Z][A-Za-z'\-]+(?: et al\.?| (?:and|&) [A-Z][A-Za-z'\-]+)?,? \(?(?:19|20)\d{2}[a-z]?\)?")
AUTHORISH = re.compile(r"et al|(?: and | & )[A-Z]|,\s*\(?(?:19|20)\d{2}|\((?:19|20)\d{2}\)")
HAS_ID = re.compile(r"doi|10\.\d{4,}/|pmid|pubmed", re.I)
PLAN = Path("docs/analysis_plan.md")


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def body(text):
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.split(r"(?m)^##\s+Deviations\b", text, maxsplit=1)[0]
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def citations(lines, comments_only):
    out = []
    for n, line in lines:
        text = line.split("#", 1)[1] if comments_only and "#" in line else ("" if comments_only else line)
        for m in CITE.finditer(text):
            if AUTHORISH.search(m.group(0)) and not HAS_ID.search(text):
                out.append(f"line {n}: citation '{m.group(0).strip()}' has no DOI/PMID; retrieve it (Asta/PubMed) and add the DOI (rule 17)")
                break
    return out


def config(path):
    probs = []
    lines = list(enumerate(Path(path).read_text().splitlines(), 1))
    probs += citations(lines, comments_only=True)
    if not git("ls-files", path):
        return probs
    diff = git("diff", "-U0", "HEAD", "--", path)
    added = []
    for line in diff.splitlines():
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and not line.startswith("+++"):
            added.append((n, line[1:]))
            n += 1
    for n, line in added:
        s = line.strip()
        if re.match(r"^[A-Za-z0-9_]+:\s*\S", s) and "#" not in s and not s.endswith(":"):
            probs.append(f"line {n}: changed value without a '# why' comment: {s[:80]} (rule 3)")
    if added and git("ls-files", str(PLAN)) and PLAN.exists():
        dev = re.split(r"(?m)^##\s+Deviations\b", PLAN.read_text(), maxsplit=1)
        today = dt.date.today().isoformat()
        if len(dev) < 2 or today not in dev[1]:
            probs.append(f"config changed after the analysis plan was committed: if this changes an analysis choice "
                         f"(method, covariate, filter, threshold, outcome), add '- {today}: <what, why, results seen?>' under "
                         f"## Deviations in {PLAN} (rule 13). Infrastructure-only changes need no entry.")
    return probs


def plan(path):
    probs = citations(list(enumerate(Path(path).read_text().splitlines(), 1)), comments_only=False)
    committed = git("show", f"HEAD:{path}")
    if committed and body(committed) != body(Path(path).read_text()):
        probs.append("the plan body (above ## Deviations) changed after it was committed: if results exist, revert and record "
                     "the change under ## Deviations instead; otherwise commit and re-run the plan-reviewer agent (rule 13)")
    return probs


if __name__ == "__main__":
    mode, f = sys.argv[1], sys.argv[2]
    for p in (config if mode == "config" else plan)(f):
        print(p)
