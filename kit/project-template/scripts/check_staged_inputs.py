#!/usr/bin/env python3
"""Pre-flight: does every input a notebook requires actually get staged to it?

A notebook asks for its inputs by name -- `input("x.tsv")` in R Markdown, `find("x.tsv")` in Python --
and the kit resolves those names against the files Nextflow staged for that process. A name the
notebook requires but the workflow never wired into its input channel is not caught by the stub run,
which does not execute notebooks: the pipeline runs for as long as it takes to reach that process and
then dies there. Rendering the notebook by hand hides the bug, because a hand render usually points
at `results/`, which holds every published table, while the pipeline stages only what is wired.

This check closes that gap. Each notebook process has a work directory holding the notebook itself
and the files staged for it, so the work directory says both which notebook ran and what it was
given -- no parsing of main.nf required. Run it against the most recent REAL run: if a notebook now
asks for a name that was not staged to it then, the wiring is missing and the next launch will die.

A name is treated as required unless it is requested with `required=False`.

Projects that render no notebooks are unaffected: the check finds nothing and passes.

What it cannot do, and why it warns rather than fails:

* **It cannot use the stub run.** Stub blocks emit token outputs, so a process that publishes
  `out/*.tsv` stages none of the real table names downstream, and every notebook looks broken even
  when the wiring is right. Measured on a kit project: a correct pipeline reported 2 false
  positives against its stub trace and 0 against its real trace.
* **Newly wired inputs read as missing until the next run.** If you add both the `find()` and the
  channel, the last run predates both, so the name is reported. That is why this is a warning: it
  tells you to confirm the wiring, not that you are wrong.
* **A cancelled or failed run leaves partly staged work directories**, which add names that were
  never really missing. Prefer the trace of a run that completed.

Usage:
    check_staged_inputs.py                        # newest trace under logs/nextflow
    check_staged_inputs.py --trace logs/nextflow/trace_20260101-000000.tsv
    check_staged_inputs.py --work work            # scan work dirs directly
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

NOTEBOOK_SUFFIXES = {".rmd", ".ipynb", ".qmd"}
# input("x") / find("x"); a trailing required=False (any spacing) makes it optional.
CALL = re.compile(
    r"""\b(?:input|find)\(\s*["']([^"']+)["']\s*(?P<rest>[^)]*)\)""",
    re.VERBOSE,
)
OPTIONAL = re.compile(r"required\s*=\s*(False|FALSE|F)\b")


def required_inputs(nb: Path) -> set[str]:
    """Names the notebook asks for and does not mark optional."""
    try:
        text = nb.read_text(errors="replace")
    except OSError:
        return set()
    if nb.suffix.lower() == ".ipynb":
        # Read the source cells rather than the raw JSON, so output blobs cannot contribute names.
        try:
            cells = json.loads(text).get("cells", [])
            text = "\n".join("".join(c.get("source", [])) for c in cells if c.get("cell_type") == "code")
        except (json.JSONDecodeError, AttributeError):
            pass                                  # malformed notebook: fall back to the raw text
    out = set()
    for m in CALL.finditer(text):
        if not OPTIONAL.search(m.group("rest") or ""):
            out.add(m.group(1))
    return out


def staged_names(workdir: Path) -> set[str]:
    """Filenames available to the notebook: the work dir and one level of its subdirectories."""
    names: set[str] = set()
    try:
        entries = list(workdir.iterdir())
    except OSError:
        return names
    for p in entries:
        if p.name.startswith(".command") or p.name in {".exitcode", "out"}:
            continue
        if p.is_dir():
            try:
                names.update(c.name for c in p.iterdir())
            except OSError:
                pass
        else:
            names.add(p.name)
    return names


def workdirs_from_trace(trace: Path) -> list[Path]:
    with trace.open() as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    return [Path(r["workdir"]) for r in rows if r.get("workdir")]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--trace", help="Nextflow trace TSV (needs the workdir field)")
    ap.add_argument("--work", help="Nextflow work directory to scan instead of a trace")
    ap.add_argument("--results", default="results",
                    help="published outputs, used as the list of names the pipeline really produces "
                         "(default: results)")
    ap.add_argument("--quiet", action="store_true", help="print nothing when everything is staged")
    a = ap.parse_args()

    if not a.trace and not a.work:               # default: the newest trace from a real run
        found = sorted(Path("logs/nextflow").glob("trace_*.tsv"), key=lambda p: p.stat().st_mtime)
        if not found:
            print("check_staged_inputs: no trace under logs/nextflow yet; nothing checked")
            return 0
        a.trace = str(found[-1])

    if a.trace:
        traces = sorted(Path().glob(a.trace)) if any(c in a.trace for c in "*?[") else [Path(a.trace)]
        traces = [t for t in traces if t.is_file()]
        if not traces:
            print(f"check_staged_inputs: no trace matching {a.trace}; nothing checked")
            return 0
        dirs = workdirs_from_trace(max(traces, key=lambda p: p.stat().st_mtime))
    elif a.work:
        dirs = [p for p in Path(a.work).glob("*/*") if p.is_dir()]
    else:
        dirs = []

    dirs = [d for d in dirs if d.is_dir()]
    staged = {d: staged_names(d) for d in dirs}

    # Only a name the pipeline is known to produce can be judged. In a stub run the upstream processes
    # emit token outputs, so the run itself is not a reliable list of real table names -- judging
    # against it alone silently passes the very gap this check exists to find. results/ is that list:
    # it holds what the last real run published. A required name that the pipeline produces but that
    # is not staged to this notebook is a wiring gap. A name produced nowhere is left alone (it is
    # usually a notebook still being written, and a missing producer is a different error).
    everywhere: set[str] = set()
    for names in staged.values():
        everywhere |= names
    results = Path(a.results)
    if results.is_dir():
        everywhere |= {p.name for p in results.rglob("*") if p.is_file()}

    problems, checked, unprovable = [], 0, 0
    for d in dirs:
        for nb in (p for p in d.iterdir() if p.suffix.lower() in NOTEBOOK_SUFFIXES):
            need = required_inputs(nb)
            if not need:
                continue
            checked += 1
            missing = need - staged[d]
            provable = sorted(m for m in missing if m in everywhere)
            unprovable += len(missing) - len(provable)
            if provable:
                problems.append((nb.name, d, provable))

    if problems:
        print("check_staged_inputs: inputs a notebook requires are not staged to it\n", file=sys.stderr)
        for name, d, missing in problems:
            print(f"  {name}", file=sys.stderr)
            print(f"    work dir: {d}", file=sys.stderr)
            print(f"    missing : {', '.join(missing)}", file=sys.stderr)
        print(
            "\nWire each missing file into that notebook's input channel in workflow/main.nf, or ask for it\n"
            "with required=False if the notebook can genuinely run without it. Rendering the notebook against\n"
            "results/ will not reproduce this: results/ holds every published table, the pipeline stages only\n"
            "what is wired.",
            file=sys.stderr,
        )
        return 1

    if not a.quiet:
        extra = f"; {unprovable} name(s) the pipeline does not produce were not judged" if unprovable else ""
        print(f"check_staged_inputs: OK ({checked} notebook(s) checked{extra})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
