#!/usr/bin/env python3
"""Determinism check: compare outputs of two runs made with the same code, config and seed.

  python scripts/compare_outputs.py <run_a_dir> <run_b_dir> <out.tsv> rel/path1 [rel/path2 ...]

Gzip files are compared on their decompressed content (gzip headers embed timestamps).
Writes path / sha256_a / sha256_b / match, and exits 1 on any mismatch or missing file.
A mismatch means a stochastic step is not using the configured seed (or depends on thread
scheduling / hash ordering), so results cannot be regenerated exactly.
"""
import gzip
import hashlib
import sys
from pathlib import Path


def digest(p: Path) -> str:
    h = hashlib.sha256()
    opener = gzip.open if p.suffix == ".gz" else open
    with opener(p, "rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    if len(sys.argv) < 5:
        print(__doc__, file=sys.stderr)
        return 1
    a, b, out, *paths = sys.argv[1:]
    rows, ok = ["path\tsha256_a\tsha256_b\tmatch"], True
    for rel in paths:
        pa, pb = Path(a) / rel, Path(b) / rel
        da = digest(pa) if pa.exists() else "MISSING"
        db = digest(pb) if pb.exists() else "MISSING"
        match = da == db and da != "MISSING"
        ok &= match
        rows.append(f"{rel}\t{da}\t{db}\t{str(match).lower()}")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text("\n".join(rows) + "\n")
    print("\n".join(rows))
    print("DETERMINISTIC" if ok else "NOT DETERMINISTIC: see mismatches above", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
