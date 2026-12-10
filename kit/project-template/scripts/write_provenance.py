#!/usr/bin/env python3
"""Write results/PROVENANCE.json: git state, config hash, pinned databases, env locks,
tool versions, and checksums of every file under results/.

Usage: python scripts/write_provenance.py [--results results] [--max-hash-mb 500]
Files larger than --max-hash-mb are recorded with size + mtime instead of sha256.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path


def sh(*cmd: str) -> str | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=True).stdout.strip()
    except Exception:
        return None


def sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def load_yaml(path: Path):
    if not path.exists():
        return None
    try:
        import yaml  # type: ignore

        return yaml.safe_load(path.read_text())
    except ImportError:
        return {"_raw": path.read_text()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--results", default="results")
    ap.add_argument("--max-hash-mb", type=float, default=500)
    args = ap.parse_args()

    results = Path(args.results)
    results.mkdir(parents=True, exist_ok=True)
    out = results / "PROVENANCE.json"

    status = sh("git", "status", "--porcelain", "--untracked-files=no")
    record = {
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "host": platform.node(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "git": {
            "commit": sh("git", "rev-parse", "HEAD"),
            "branch": sh("git", "branch", "--show-current"),
            "dirty": bool(status) if status is not None else None,
            "dirty_files": status.splitlines() if status else [],
        },
        "config": {},
        "databases": load_yaml(Path("config/databases.yaml")),
        "env_locks": {},
        "workflow": {},
        "tools": {},
        "outputs": {},
    }

    for cfg in sorted(Path("config").glob("*")):
        if cfg.is_file():
            record["config"][str(cfg)] = sha256(cfg)

    for lock in sorted(Path("workflow/envs").glob("*.lock.txt")) + sorted(Path("workflow/envs").glob("*.lock.yml")) + [Path("renv.lock")]:
        if lock.exists():
            record["env_locks"][str(lock)] = sha256(lock)

    # Nextflow: last run from .nextflow/history (run name, status, session) + config hashes.
    hist = Path(".nextflow/history")
    if hist.exists() and (lines := hist.read_text().strip().splitlines()):
        cols = lines[-1].split("\t")
        keys = ["timestamp", "duration", "run_name", "status", "revision", "session_id", "command"]
        record["nextflow_last_run"] = dict(zip(keys, cols))
    plan = Path("docs/analysis_plan.md")
    if plan.exists():
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from plan_hash import freeze_commit, plan_hash

        record["analysis_plan"] = {"plan_sha256": plan_hash(plan), "freeze_commit": freeze_commit(plan),
                                   "file_sha256": sha256(plan)}
    for nf in sorted(Path("workflow").rglob("*")):
        if nf.is_file() and (nf.suffix in {".nf", ".config", ".sh", ".groovy"} or nf.name == "nextflow.config"):
            record["workflow"][str(nf)] = sha256(nf)

    for name, cmd in {
        "nextflow": ["nextflow", "-version"],
        "conda": ["conda", "--version"],
        "R": ["R", "--version"],
    }.items():
        v = sh(*cmd)
        if v:
            record["tools"][name] = v.splitlines()[0]

    limit = args.max_hash_mb * 1024 * 1024
    for f in sorted(p for p in results.rglob("*") if p.is_file()):
        if f == out or f.name == ".gitkeep" or ".nextflow" in f.parts:
            continue
        st = f.stat()
        entry = {"bytes": st.st_size}
        if st.st_size <= limit:
            entry["sha256"] = sha256(f)
        else:
            entry["mtime"] = dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc).isoformat(timespec="seconds")
        record["outputs"][str(f)] = entry

    out.write_text(json.dumps(record, indent=2, default=str) + "\n")
    print(f"wrote {out}: {len(record['outputs'])} outputs, commit {record['git']['commit']}, dirty={record['git']['dirty']}")
    if record["git"]["dirty"]:
        print("WARNING: working tree has uncommitted changes; commit them so results map to a commit.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
