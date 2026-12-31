#!/usr/bin/env python3
"""Flag numbers typed into report prose (CLAUDE.md: numbers in reports come from inline code).

  python scripts/check_report_numbers.py reports/*.qmd reports/*.Rmd

Ignores the YAML header, fenced code chunks, inline code (`r x`, `{python} x`, `...`), HTML
comments, headings, and lines ending in '<!-- literal-ok -->' (for numbers that are not results,
e.g. "V4 region", "515F", sample sizes stated in the design). Flags p-values, percentages,
decimals and CI-like ranges. Exit 1 if anything is flagged.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

RESULT_LIKE = re.compile(
    r"\bp\s*[<=>≤]\s*0?\.\d"            # p = 0.03, p<.05
    r"|\b\d+(?:\.\d+)?\s?%"              # 12%, 12.5 %
    r"|(?<![\w.])\d*\.\d{2,}\b"          # 0.031, 1.25
    r"|\b\d+(?:\.\d+)?\s*[–-]\s*\d+(?:\.\d+)?\b(?=\s*\)|,|\])"  # CI-like ranges (1.2-3.4)
)


def scan(path: Path) -> list[str]:
    hits, in_chunk, in_yaml = [], False, False
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if n == 1 and line.strip() == "---":
            in_yaml = True
            continue
        if in_yaml:
            in_yaml = line.strip() != "---"
            continue
        if line.lstrip().startswith(("```", "~~~")):
            in_chunk = not in_chunk
            continue
        if in_chunk or line.lstrip().startswith("#") or "literal-ok" in line:
            continue
        prose = re.sub(r"`[^`]*`", "", line)
        prose = re.sub(r"<!--.*?-->", "", prose)
        prose = re.sub(r"\[[^\]]*\]\([^)]*\)", "", prose)   # links
        prose = re.sub(r"@\w[\w:-]*", "", prose)            # citations / cross-refs
        if RESULT_LIKE.search(prose):
            hits.append(f"{path}:{n}: {line.strip()[:120]}")
    return hits


def main() -> int:
    hits = [h for f in sys.argv[1:] if Path(f).suffix.lower() in {".qmd", ".rmd", ".md"} for h in scan(Path(f))]
    for h in hits:
        print(h)
    if hits:
        print("Typed numbers in report prose: compute them with inline code from results/ "
              "(or mark non-result numbers with <!-- literal-ok -->).", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
