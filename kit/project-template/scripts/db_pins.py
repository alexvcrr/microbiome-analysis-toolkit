#!/usr/bin/env python3
"""Database pinning, judged on the databases the project DECLARES it uses (lab rule 4).

Databases are pinned as they are introduced. A project starts with an empty `config/databases.yaml`
(`databases: {}`). When the analysis plan or the config first uses a database, three things happen
together, before any run that needs it:

  1. an entry is added to `config/databases.yaml`: name, version, path, sha256 (version asked of the
     user, never guessed; sha256 computed with `sha256sum`);
  2. its key is added to `validation.required_databases` in `config/config.yaml`;
  3. the analysis plan names it (Databases section) with what it is used for.

Every check reads this module, so "pinned" means the same thing everywhere:

  FAIL  config/databases.yaml missing or unparseable
  FAIL  a declared database (validation.required_databases) has no entry, or an entry with a missing or
        FILL_ME version / path / sha256
  FAIL  the config names a databases.yaml key as a value (e.g. `medium: "vmh_high_fiber"`) without
        declaring it: the step uses a database nothing checks
  WARN  an entry nobody declares: leftover or speculative. Remove it, or declare it once the analysis
        uses it. Not a failure: an unused database cannot affect results, and a placeholder for a
        database the project never adopted should not block a release forever.

Non-`databases` sections (e.g. `solver:`) are pinned records too: any FILL_ME in them is a WARN if the
section is not declared, a FAIL if its key is in required_databases.

Usage:
    python3 scripts/db_pins.py            # report; exit 1 if any FAIL
    python3 scripts/db_pins.py --quiet    # FAIL/WARN lines only
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
import hashlib
from pathlib import Path

PIN_FIELDS = ("version", "path", "sha256")
UNFILLED = "FILL_ME"


@dataclass
class Finding:
    level: str      # PASS | WARN | FAIL
    key: str
    message: str

    def __str__(self) -> str:
        return f"{self.level:4} {self.key}: {self.message}"


def _yaml():
    try:
        import yaml
        return yaml
    except ImportError:
        return None


def _unfilled(o, trail: list[str]):
    """Dotted path of every unfilled value (FILL_ME, empty or null), at any depth."""
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _unfilled(v, trail + [str(k)])
    elif isinstance(o, (list, tuple)):
        for i, v in enumerate(o):
            yield from _unfilled(v, trail + [str(i)])
    elif isinstance(o, str) and UNFILLED in o:
        yield ".".join(trail)


def _string_values(o, trail: list[str]):
    """(dotted path, value) for every string value in the config."""
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _string_values(v, trail + [str(k)])
    elif isinstance(o, (list, tuple)):
        for i, v in enumerate(o):
            yield from _string_values(v, trail + [str(i)])
    elif isinstance(o, str):
        yield ".".join(trail), o


def load(root: Path = Path("."), config: dict | None = None):
    """(databases.yaml mapping or None, config mapping, list of FAIL findings from loading)."""
    yaml = _yaml()
    if yaml is None:
        return None, {}, [Finding("FAIL", "databases", "PyYAML not available: cannot judge pins")]
    if config is None:
        cfg_path = root / "config" / "config.yaml"
        config = (yaml.safe_load(cfg_path.read_text()) or {}) if cfg_path.exists() else {}
    db_path = root / (config.get("databases_file") or "config/databases.yaml")
    if not db_path.exists():
        return None, config, [Finding("FAIL", "databases", f"{db_path} is missing. It records every pin "
                                      "(rule 4); a project that uses no database commits `databases: {}`.")]
    try:
        db = yaml.safe_load(db_path.read_text()) or {}
    except yaml.YAMLError as e:
        return None, config, [Finding("FAIL", "databases", f"{db_path} does not parse: {str(e)[:120]}")]
    if not isinstance(db, dict):
        return None, config, [Finding("FAIL", "databases", f"{db_path} is not a mapping")]
    return db, config, []


def declared(config: dict) -> list[str]:
    return list(((config.get("validation") or {}).get("required_databases")) or [])



def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _verify_entry(root: Path, key: str, entry: dict, is_db: bool, config: dict, verify: bool) -> Finding:
    """An entry is only 'pinned' once its file has been found, and hashed when asked.

    Three honest outcomes. The bare "pinned" this replaces was the defect as much as the missing
    hash: it said "pinned" when all it had established was three non-empty strings, which is what
    stopped anyone looking (lessons.md 2026-12-22).

      FAIL  path not found / sha256 mismatch
      PASS  "... NOT VERIFIED (<reason>)"   deliberately unhashable, or cheap mode
      PASS  "... sha256 matches"            found and hashed
    """
    version = str(entry.get("version", ""))
    tail = f" ({version})" if version else ""
    if not is_db:                 # a pinned record outside the `databases:` mapping, e.g. solver
        return Finding("PASS", key, f"pinned{tail}, not a file: contents NOT VERIFIED")
    p = Path(str(entry["path"]))
    p = p if p.is_absolute() else root / p
    if not p.exists():
        return Finding("FAIL", key, f"path not found: {p} (the pin names a file that is not there)")
    if p.is_dir():
        return Finding("PASS", key, f"pinned{tail}, path is a directory: contents NOT VERIFIED "
                                    "(sha256 should be of a tarball or index file)")
    limit = float((config.get("validation") or {}).get("max_db_hash_gb", 50)) * 1024 ** 3
    size_gb = p.stat().st_size / 1024 ** 3
    if p.stat().st_size > limit:
        return Finding("PASS", key, f"pinned{tail}, {size_gb:.1f} GB is over max_db_hash_gb: "
                                    "contents NOT VERIFIED")
    if not verify:
        return Finding("PASS", key, f"fields present{tail}, contents NOT VERIFIED "
                                    "(run with --verify to hash)")
    got = _sha256(p)
    if got != str(entry["sha256"]):
        return Finding("FAIL", key, f"sha256 mismatch: pinned {str(entry['sha256'])[:16]}..., "
                                    f"file is {got[:16]}... ({p})")
    return Finding("PASS", key, f"pinned{tail}, sha256 matches")


def check(root: Path = Path("."), config: dict | None = None,
          verify: bool = False) -> list[Finding]:
    db, config, findings = load(root, config)
    if db is None:
        return findings
    entries = db.get("databases") or {}
    sections = {k: v for k, v in db.items() if k != "databases" and isinstance(v, dict)}
    want = declared(config)

    for key in want:
        entry = entries.get(key, sections.get(key))
        if entry is None:
            findings.append(Finding("FAIL", key, "declared in validation.required_databases but has no "
                                    "entry in databases.yaml: add name, version, path, sha256"))
            continue
        fields = PIN_FIELDS if key in entries else tuple(entry)   # sections (e.g. solver) pin what they hold
        missing = [f for f in fields if not str(entry.get(f) or "").strip()]
        unfilled = sorted({p.split(".")[0] for p in _unfilled(entry, [])})
        bad = sorted(set(missing) | set(unfilled))
        if bad:
            findings.append(Finding("FAIL", key, f"declared but not pinned: {', '.join(f'{key}.{b}' for b in bad)} "
                                    "(ask the user for the version; compute sha256; never guess)"))
        else:
            findings.append(_verify_entry(root, key, entry, key in entries, config, verify))

    # A config value that names a database key: the step uses that database, so it must be declared.
    known = set(entries) | set(sections)
    for path, value in _string_values(config, []):
        if path.startswith("validation.required_databases") or value not in known or value in want:
            continue
        findings.append(Finding("FAIL", value, f"config `{path}` uses database `{value}` but it is not in "
                                "validation.required_databases, so nothing checks its pin"))
        want.append(value)                                   # report each key once

    for key in sorted(known - set(want)):
        entry = entries.get(key, sections.get(key)) or {}
        extra = " and is unpinned" if list(_unfilled(entry, [])) else ""
        findings.append(Finding("WARN", key, f"not used (not in validation.required_databases){extra}: "
                                "remove the entry, or declare it when the analysis introduces it"))
    return findings


def summary(findings: list[Finding]) -> tuple[str, str]:
    """(PASS|WARN|FAIL, one-line detail) for gates such as check_release."""
    fails = [f for f in findings if f.level == "FAIL"]
    warns = [f for f in findings if f.level == "WARN"]
    if fails:
        return "FAIL", "; ".join(f"{f.key}: {f.message}" for f in fails[:5]) + \
            (f" (+{len(fails) - 5} more)" if len(fails) > 5 else "")
    n = sum(f.level == "PASS" for f in findings)
    detail = f"{n} declared database(s) pinned" if n else "no databases declared"
    if warns:
        detail += f"; unused entries: {', '.join(f.key for f in warns)}"
    return ("WARN" if warns else "PASS"), detail


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quiet", action="store_true", help="print only FAIL and WARN lines")
    ap.add_argument("--root", default=".")
    ap.add_argument("--verify", action="store_true",
                    help="also hash every pinned file and FAIL on a mismatch (check_release does this)")
    a = ap.parse_args()
    findings = check(Path(a.root), verify=a.verify)
    for f in findings:
        if not a.quiet or f.level != "PASS":
            print(f)
    return 1 if any(f.level == "FAIL" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
