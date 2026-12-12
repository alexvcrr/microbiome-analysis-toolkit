#!/usr/bin/env python3
"""The project's conda envs: find existing ones that fit, and check the pipeline only uses registered ones.

Lab rule 2: every process runs in an EXISTING conda env, registered with its purpose in
workflow/lib/Env.groovy (ENVS). Nextflow never builds an env. Updating an env or creating a new one is
the user's decision, asked for first.

  python3 scripts/project_envs.py survey --needs pandas scipy pyyaml micom --r dada2 decontam
      Lists every existing conda env and which of the needed packages it has (conda, pip and R),
      best fit first. --from-scripts adds the third-party imports of scripts/*.py to --needs.
      Use it to PROPOSE env(s) to the user; never to justify installing or creating one.

  python3 scripts/project_envs.py check [--markdown]
      Verifies: every ENVS entry names an existing env (no FILL_ME); every process's conda directive is
      Env.project() / Env.of('<registered key>') (or a pinned container), or the process is pointed at a
      registered env in workflow/conf/envs.config (nf-core modules); no process can make Nextflow build an
      env. Prints the env -> used for -> processes table (--markdown: for CLAUDE.md "Environments").
      Exit 1 on any error. run_slurm.sh runs it before every launch.
"""
from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from pathlib import Path

# import name -> package name, where they differ (for --from-scripts)
IMPORT_TO_PKG = {"yaml": "pyyaml", "skbio": "scikit-bio", "sklearn": "scikit-learn", "Bio": "biopython",
                 "cv2": "opencv", "PIL": "pillow", "Levenshtein": "python-levenshtein"}


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def envs_root() -> Path:
    """Same lookup as Env.envsRoot(): $CONDA_ENVS_ROOT, else <conda install>/envs from $CONDA_EXE, else ~/anaconda3/envs."""
    if os.environ.get("CONDA_ENVS_ROOT"):
        return Path(os.environ["CONDA_ENVS_ROOT"])
    if os.environ.get("CONDA_EXE"):
        return Path(os.environ["CONDA_EXE"]).resolve().parent.parent / "envs"
    return Path.home() / "anaconda3" / "envs"


def resolve(name: str) -> Path:
    return Path(name) if name.startswith("/") else envs_root() / name


def existing_envs() -> dict[str, Path]:
    """name -> path for every env under the envs root (plus base). Reads the filesystem, no conda call."""
    out = {}
    base = envs_root().parent
    if (base / "conda-meta").is_dir():
        out["base"] = base
    if envs_root().is_dir():
        for p in sorted(envs_root().iterdir()):
            if (p / "conda-meta").is_dir():
                out[p.name] = p
    return out


def packages(env: Path) -> dict[str, tuple[str, str]]:
    """normalized name -> (version, source) for conda, pip and R packages in an env."""
    pkgs: dict[str, tuple[str, str]] = {}
    for f in (env / "conda-meta").glob("*.json"):
        parts = f.stem.rsplit("-", 2)   # name-version-build
        if len(parts) == 3:
            pkgs[norm(parts[0])] = (parts[1], "conda")
    for d in env.glob("lib/python3*/site-packages/*.dist-info"):
        name, _, ver = d.name[: -len(".dist-info")].partition("-")
        pkgs.setdefault(norm(name), (ver, "pip"))
    for d in env.glob("lib/R/library/*/DESCRIPTION"):
        m = re.search(r"^Version:\s*(\S+)", d.read_text(errors="ignore"), re.M)
        pkgs[f"r:{norm(d.parent.name)}"] = (m.group(1) if m else "?", "R")
    return pkgs


def script_imports(root: Path) -> set[str]:
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    local = {p.stem for p in (root / "scripts").glob("*.py")}
    found = set()
    for f in (root / "scripts").glob("*.py"):
        try:
            tree = ast.parse(f.read_text())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else []
            for n in names:
                top = n.split(".")[0]
                if top not in stdlib and top not in local and top != "__future__":
                    found.add(IMPORT_TO_PKG.get(top, top))
    return found


def survey(args) -> int:
    needs = list(dict.fromkeys(args.needs + (sorted(script_imports(Path("."))) if args.from_scripts else [])))
    wanted = [(n, norm(n)) for n in needs] + [(f"R:{n}", f"r:{norm(n)}") for n in args.r]
    if not wanted:
        print("Name what the analyses need: --needs <python/conda pkgs> --r <R pkgs> (or --from-scripts).")
        return 2
    envs = existing_envs()
    if args.envs:
        envs = {k: v for k, v in envs.items() if k in args.envs}
    rows = []
    for name, path in envs.items():
        pk = packages(path)
        have = {label: pk.get(key) for label, key in wanted}
        rows.append((sum(v is None for v in have.values()), name, path, have))
    rows.sort(key=lambda r: (r[0], r[1]))
    print(f"Existing envs under {envs_root()} vs {len(wanted)} needed package(s); best fit first.\n")
    for missing, name, path, have in rows:
        print(f"{name}  ({path})  missing {missing}/{len(wanted)}")
        print("    " + "  ".join(f"{k}={v[0]}" if v else f"{k}=MISSING" for k, v in have.items()))
    print("\nPropose the env(s) to the user: which env runs which analysis. Updating an env or creating a new"
          "\none is their decision: ask first. Then register them in workflow/lib/Env.groovy (ENVS).")
    return 0


# ---------------------------------------------------------------- check

def registry(root: Path = Path(".")) -> dict[str, dict[str, str]]:
    """ENVS entries from workflow/lib/Env.groovy: key -> {env, used_for}. Commented lines ignored."""
    f = root / "workflow" / "lib" / "Env.groovy"
    if not f.exists():
        return {}
    text = f.read_text()
    m = re.search(r"ENVS\s*=\s*\[(.*?)\n\s*\]", text, re.S)
    body = m.group(1) if m else ""
    out = {}
    for line in body.splitlines():
        if line.strip().startswith("//"):
            continue
        e = re.search(r"([A-Za-z_][\w]*)\s*:\s*\[\s*env\s*:\s*['\"]([^'\"]*)['\"]\s*,\s*used_for\s*:\s*['\"]([^'\"]*)['\"]", line)
        if e:
            out[e.group(1)] = {"env": e.group(2), "used_for": e.group(3)}
    return out


def config_overrides(root: Path) -> list[tuple[str, str, int]]:
    """(withName pattern, env name or path, line) from workflow/conf/envs.config."""
    f = root / "workflow" / "conf" / "envs.config"
    out = []
    if f.exists():
        for i, line in enumerate(f.read_text().splitlines(), 1):
            if line.strip().startswith("//"):
                continue
            m = re.search(r"withName\s*:\s*['\"]([^'\"]+)['\"]\s*\{\s*conda\s*=\s*['\"]([^'\"]+)['\"]", line)
            if m:
                out.append((m.group(1), re.sub(r"^\$\{?ENVS_ROOT\}?/", "", m.group(2)), i))
    return out


def processes(root: Path) -> list[tuple[str, Path, int, str | None, bool]]:
    """(name, file, line, conda expression or None, has container) for every process in workflow/**/*.nf."""
    out = []
    for f in sorted((root / "workflow").rglob("*.nf")):
        cur = None
        for i, line in enumerate(f.read_text().splitlines(), 1):
            m = re.match(r"\s*process\s+([A-Za-z0-9_]+)\s*\{", line)
            if m:
                if cur:
                    out.append(tuple(cur))
                cur = [m.group(1), f, i, None, False]
                continue
            if cur is None:
                continue
            if re.match(r"\s*(input|output|script|shell|exec|stub)\s*:", line) or re.match(r"\s*(workflow|def)\b", line):
                out.append(tuple(cur)); cur = None; continue
            c = re.match(r"\s*conda\s+(.+?)\s*$", line)
            if c:
                cur[3] = c.group(1)
            if re.match(r"\s*container\s+\S", line):
                cur[4] = True
        if cur:
            out.append(tuple(cur))
    return out


def matches(pattern: str, name: str) -> bool:
    return any(re.fullmatch(p, name) for p in (pattern, pattern.split(":")[-1]))


def check(args) -> int:
    root = Path(".")
    errors, warns = [], []
    reg = registry(root)
    if not reg:
        errors.append("no ENVS registry found in workflow/lib/Env.groovy")
    by_env = {}
    for key, e in reg.items():
        name = os.environ.get("NXF_PROJECT_ENV") if key == "project" and os.environ.get("NXF_PROJECT_ENV") else e["env"]
        if not name or "FILL_ME" in name:
            errors.append(f"ENVS['{key}'] is not set: ask the user which EXISTING env (survey: scripts/project_envs.py survey)")
        elif not (resolve(name) / "conda-meta").is_dir():
            errors.append(f"ENVS['{key}'] = '{name}': no conda env at {resolve(name)}")
        if not e["used_for"].strip() or "FILL_ME" in e["used_for"]:
            errors.append(f"ENVS['{key}'] has no used_for: say which analyses/processes it serves")
        by_env[name] = key
        by_env[e["env"]] = key

    used: dict[str, list[str]] = {k: [] for k in reg}
    overrides = config_overrides(root)
    for pat, env, line in overrides:
        if env not in by_env:
            errors.append(f"workflow/conf/envs.config:{line} points {pat} at '{env}', which is not in ENVS (register it with its purpose)")

    for name, f, line, conda, container in processes(root):
        where = f"{f}:{line} {name}"
        ov = [(p, e) for p, e, _ in overrides if matches(p, name)]
        if ov:
            key = by_env.get(ov[-1][1])
            if key:
                used[key].append(name)
            continue
        if conda is None:
            if container:
                used.setdefault("(container)", []).append(name)
            else:
                errors.append(f"{where}: no conda directive; use `conda Env.project()` or `conda Env.of('<key>')`")
            continue
        m = re.fullmatch(r"Env\.project\(\)", conda) and ("project",) or re.fullmatch(r"Env\.of\(\s*['\"]([^'\"]+)['\"]\s*\)", conda)
        if m:
            key = m[0] if isinstance(m, tuple) else m.group(1)
            if key in reg:
                used[key].append(name)
            else:
                errors.append(f"{where}: Env.of('{key}') but '{key}' is not in ENVS")
            continue
        m = re.fullmatch(r"Env\.existing\(\s*['\"]([^'\"]+)['\"]\s*\)", conda)
        if m:
            key = by_env.get(m.group(1))
            if key:
                used[key].append(name)
                warns.append(f"{where}: Env.existing() is deprecated; use Env.of('{key}')")
            else:
                errors.append(f"{where}: Env.existing('{m.group(1)}') names an env not in ENVS")
            continue
        errors.append(f"{where}: `conda {conda}` would make Nextflow build an env (or bypass the registry). "
                      "Use Env.project()/Env.of(key); for nf-core modules add a withName override in workflow/conf/envs.config")

    for spec in list((root / "workflow").rglob("envs/*.yml")) + list((root / "workflow").rglob("envs/*.yaml")):
        warns.append(f"{spec}: env spec file in the workflow; processes use registered existing envs, so it is not used to build anything")
    for key, procs in used.items():
        if key in reg and not procs:
            warns.append(f"ENVS['{key}'] is registered but no process uses it")

    if args.markdown:
        print("| Env key | Conda env | Used for | Processes |\n|---|---|---|---|")
    else:
        print("Project conda envs (workflow/lib/Env.groovy ENVS; existing envs only, none built):")
    for key, e in reg.items():
        procs = ", ".join(used.get(key, [])) or "-"
        if args.markdown:
            print(f"| {key} | `{e['env']}` | {e['used_for']} | {procs} |")
        else:
            print(f"  {key:10s} {e['env']:20s} {e['used_for']}\n  {'':10s} processes: {procs}")
    if used.get("(container)"):
        print(f"  (container) {', '.join(used['(container)'])}")
    for w in warns:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("survey", help="which existing envs have the needed packages")
    s.add_argument("--needs", nargs="*", default=[], help="conda/pip package names")
    s.add_argument("--r", nargs="*", default=[], help="R package names")
    s.add_argument("--from-scripts", action="store_true", help="add third-party imports of scripts/*.py")
    s.add_argument("--envs", nargs="*", help="only these env names")
    c = sub.add_parser("check", help="verify the registry and every process's env")
    c.add_argument("--markdown", action="store_true")
    a = ap.parse_args()
    return survey(a) if a.cmd == "survey" else check(a)


if __name__ == "__main__":
    sys.exit(main())
