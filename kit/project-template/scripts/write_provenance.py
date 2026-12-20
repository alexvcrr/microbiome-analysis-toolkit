#!/usr/bin/env python3
"""Write results/PROVENANCE.json: git state, config hash, pinned databases, conda env exports,
tool versions, and checksums of every file under results/.

Usage: python scripts/write_provenance.py [--results results] [--max-hash-mb 500] [--launch-commit SHA]
       python scripts/write_provenance.py --code-diff A B   exit 1 if code differs between commits A and B
Files larger than --max-hash-mb are recorded with size + mtime instead of sha256.

--launch-commit: the commit the run was launched from (workflow/run_slurm.sh passes it). git.commit records it,
not HEAD at write time, because a long run can outlive later commits. git.changed_since_launch lists the files that
differ between the two, and git.code_changed_since_launch says whether any of them is code (anything outside
NON_CODE_PREFIXES): if so, the results do not map cleanly to either commit, and check_release.py fails.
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


def used_envs() -> dict[str, str]:
    """Existing conda envs the workflow uses: every ENVS entry in workflow/lib/Env.groovy ('project' may be
    overridden by $NXF_PROJECT_ENV) plus any env named in workflow/conf/envs.config. name -> path."""
    import os
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from project_envs import config_overrides, registry, resolve

    names = set()
    for key, e in registry().items():
        name = os.environ.get("NXF_PROJECT_ENV") if key == "project" and os.environ.get("NXF_PROJECT_ENV") else e["env"]
        if name and "FILL_ME" not in name:
            names.add(name)
    names.update(env for _, env, _ in config_overrides(Path(".")))
    return {Path(n).name: str(resolve(n)) for n in sorted(names)}


# Paths whose changes cannot alter results: write-ups, reviews, reports, run outputs and logs.
NON_CODE_PREFIXES = ("docs/", "reviews/", "reports/", "results/", "logs/", "README", "CLAUDE.md")


def changed_files(a: str, b: str) -> list[str] | None:
    """Files that differ between commits a and b (None if git cannot compare them)."""
    out = sh("git", "diff", "--name-only", a, b)
    return None if out is None else [x for x in out.splitlines() if x]


def code_diff(a: str, b: str) -> list[str] | None:
    """Changed files between a and b that are code (not under NON_CODE_PREFIXES); None if git cannot compare."""
    ch = changed_files(a, b)
    return None if ch is None else [x for x in ch if not x.startswith(NON_CODE_PREFIXES)]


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
    ap.add_argument("--launch-commit", default=None, help="commit the run was launched from (run_slurm.sh)")
    ap.add_argument("--code-diff", nargs=2, metavar=("A", "B"), help="exit 1 if code differs between A and B")
    args = ap.parse_args()
    if args.code_diff:
        d = code_diff(*args.code_diff)
        if d is None:
            print(f"cannot compare {args.code_diff}", file=sys.stderr)
            return 1
        print("\n".join(d))
        return 1 if d else 0

    results = Path(args.results)
    results.mkdir(parents=True, exist_ok=True)
    out = results / "PROVENANCE.json"

    status = sh("git", "status", "--porcelain", "--untracked-files=no")
    head = sh("git", "rev-parse", "HEAD")
    launch = sh("git", "rev-parse", args.launch_commit) if args.launch_commit else None
    if args.launch_commit and not launch:
        print(f"ERROR: --launch-commit {args.launch_commit} is not a commit", file=sys.stderr)
        return 1
    changed = changed_files(launch, head) if launch and launch != head else []
    code = code_diff(launch, head) if launch and launch != head else []
    record = {
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "host": platform.node(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "git": {
            "commit": launch or head,
            "head_at_write": head,
            "changed_since_launch": changed,
            "code_changed_since_launch": bool(code) if code is not None else None,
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

    # Existing conda envs used by path (Env.project() / Env.existing()): save an explicit export of each.
    record["conda_envs"] = {}
    envdir = results / "envs"
    for name, path in used_envs().items():
        if not Path(path).is_dir():
            record["conda_envs"][name] = {"path": path, "error": "env directory not found"}
            continue
        envdir.mkdir(parents=True, exist_ok=True)
        entry = {"path": path}
        for kind, cmd in {"explicit": ["conda", "list", "-p", path, "--explicit"],
                          "pip": [f"{path}/bin/python", "-m", "pip", "freeze", "--all"]}.items():
            text = sh(*cmd)
            if text is not None:
                f = envdir / f"{name}.{kind}.txt"
                f.write_text(text + "\n")
                entry[kind] = {"file": str(f), "sha256": sha256(f)}
        record["conda_envs"][name] = entry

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
    }.items():
        v = sh(*cmd)
        if v:
            # nextflow -version prints an ASCII banner first: keep the line that holds the version
            lines = [ln.strip() for ln in v.splitlines() if ln.strip()]
            record["tools"][name] = next((ln for ln in lines if "version" in ln.lower()), lines[0])
    # R as the pipeline uses it: the R of each registered env that has one, not whatever R is on PATH here
    for env, path in used_envs().items():
        r = Path(path) / "bin" / "R"
        if r.exists():
            v = sh(str(r), "--version")
            if v:
                record["tools"][f"R ({env})"] = v.splitlines()[0]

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
    if record["git"]["code_changed_since_launch"]:
        print(f"WARNING: code changed between the launch commit and HEAD: {code}; these results map to neither "
              "commit cleanly. Re-run before release.", file=sys.stderr)
    if record["git"]["dirty"]:
        print("WARNING: working tree has uncommitted changes; commit them so results map to a commit.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
