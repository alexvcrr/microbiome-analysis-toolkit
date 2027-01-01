#!/usr/bin/env python3
"""Identifiers named in config must exist in the pinned database they refer to.

Why this exists (2026_VE303, 2026-12-31): a CONFIRMATORY comparison was configured on `EX_ivcoa(e)`,
isovaleryl-CoA, an intracellular thioester. It occurs in 0 of the 1,746 models of the pinned AGORA 2.01
database (the exchange is `EX_isoval(e)`, in 150), so the comparison could only ever return nothing. Nothing
in the project looked at identifiers; a reviewer reading config against the database caught it. This is the
same class as a required argument no process passes (tests/test_process_args.py) and a declared output no
script writes (tests/test_process_outputs.py): a declared dependency that only a real run exercises.

What is checked. Each rule in `validation.config_ids` names a config path, the databases.yaml key of the
artefact its identifiers must occur in, and optionally how to turn the config value into the form the
artefact uses:

  validation:
    config_ids:
      - path: micom.metabolites.validate_pairs   # dotted config path
        field: flux                              # for a list / mapping of records: take this field
        database: agora2_micom                   # databases.yaml key (declared and pinned: db_pins.py)
        template: "{}"                           # optional: "EX_{}(e)" turns "but" into "EX_but(e)"
        min_members: 50                          # optional: WARN when fewer members carry the id

A mapping of scalars gives its values (`take: keys` for its keys). Each identifier is searched as a whole
token (not inside a longer identifier) in every member of the artefact: each file of a .qza / .zip, each
file under a directory, or the single file (.gz read through). The count of members carrying it is printed,
because it changes interpretation: a community flux over 150 of 1,746 models is a sum over a minority.

  FAIL  an identifier occurs in no member; a rule whose path holds nothing (it checks nothing); a rule whose
        database is not declared, not in databases.yaml, or whose path is missing
  WARN  an identifier occurs in fewer than min_members members
  PASS  otherwise

The check is existence of the identifier string, not model semantics: it reads files directly, so it runs
in any environment. A project with no rules prints that and passes: add rules when config first names
identifiers from a database (MICOM reaction / metabolite ids, medium ids, taxon names, gene families).

Usage:
    python3 scripts/check_config_ids.py           # report; exit 1 if any FAIL
    python3 scripts/check_config_ids.py --quiet   # FAIL/WARN lines only
"""
from __future__ import annotations

import argparse
import gzip
import re
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db_pins import Finding, declared, load  # noqa: E402

TEXT_SUFFIXES = {".json", ".xml", ".sbml", ".csv", ".tsv", ".txt", ".tab", ".yaml", ".yml", ".gz", ".fasta",
                 ".fa", ".faa", ".fna", ".mat", ""}
SKIP_PARTS = {"provenance", "checksums.md5", "metadata.yaml", "VERSION"}   # qiime2 archive bookkeeping


def _get(cfg: dict, dotted: str):
    node = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def identifiers(value, field: str | None = None, take: str = "values") -> list[str]:
    """The identifier strings a config value holds (see the module docstring)."""
    if value is None:
        return []
    if isinstance(value, (str, int, float)):
        return [] if field else [str(value)]
    if isinstance(value, dict):
        if field:
            return identifiers(list(value.values()), field)
        if take == "keys":
            return [str(k) for k in value]
        return [x for v in value.values() for x in identifiers(v)]
    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            if field and isinstance(v, dict):
                if v.get(field) is not None:
                    out.append(str(v[field]))
            elif not field:
                out += identifiers(v)
        return out
    return []


def members(path: Path):
    """(name, text) for every text member of an artefact."""
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES and not SKIP_PARTS & set(p.parts):
                yield str(p.relative_to(path)), _read(p.read_bytes(), p.name)
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                parts = set(n.split("/"))
                if n.endswith("/") or SKIP_PARTS & parts or Path(n).suffix.lower() not in TEXT_SUFFIXES:
                    continue
                yield n, _read(z.read(n), n)
    else:
        yield path.name, _read(path.read_bytes(), path.name)


def _read(data: bytes, name: str) -> str:
    if name.endswith(".gz"):
        data = gzip.decompress(data)
    return data.decode("utf-8", errors="replace")


def token(ident: str) -> re.Pattern:
    """The identifier as a whole token: `EX_but(e)` must not match inside `EX_but(e)2` or `xEX_but(e)`."""
    return re.compile(rf"(?<![A-Za-z0-9_]){re.escape(ident)}(?![A-Za-z0-9_])")


def count(path: Path, idents: list[str]) -> tuple[dict, int]:
    """({identifier: members carrying it}, members read)."""
    pats = {i: token(i) for i in idents}
    counts = dict.fromkeys(idents, 0)
    n = 0
    for _, text in members(path):
        n += 1
        for i, pat in pats.items():
            if i in text and pat.search(text):       # cheap substring test first
                counts[i] += 1
    return counts, n


def check(root: Path = Path("."), config: dict | None = None) -> list[Finding]:
    db, config, fails = load(root, config)
    if fails:
        return fails
    rules = ((config.get("validation") or {}).get("config_ids")) or []
    if not rules:
        return [Finding("PASS", "config_ids", "no rules declared (validation.config_ids): nothing to check")]
    entries = db.get("databases") or {}
    decl = set(declared(config))
    out: list[Finding] = []
    cache: dict = {}
    for k, rule in enumerate(rules):
        where = str(rule.get("path", f"rule {k + 1}"))
        key = rule.get("database")
        ids = [str(rule.get("template", "{}")).format(i)
               for i in identifiers(_get(config, where), rule.get("field"), rule.get("take", "values"))]
        if not ids:
            out.append(Finding("FAIL", where, "holds no identifiers, so this rule checks nothing: fix the path "
                                              "or field, or remove the rule"))
            continue
        if key not in decl or key not in entries:
            out.append(Finding("FAIL", where, f"database {key!r} is not declared in validation.required_databases "
                                              "and pinned in databases.yaml (db_pins.py)"))
            continue
        p = Path(str(entries[key].get("path", "")))
        p = p if p.is_absolute() else root / p
        if not p.exists():
            out.append(Finding("FAIL", where, f"database {key} path not found: {p}"))
            continue
        todo = sorted(set(ids) - set(cache.get(key, ({}, 0))[0]))
        if todo:
            got, n = count(p, todo)
            prev = cache.get(key, ({}, n))[0]
            cache[key] = ({**prev, **got}, n)
        counts, n = cache[key]
        floor = rule.get("min_members")
        for i in ids:
            c = counts[i]
            if c == 0:
                out.append(Finding("FAIL", where, f"{i} occurs in 0 of {n} members of {key}: anything configured on "
                                                  "it can only return nothing. Check the identifier's form (an "
                                                  "exchange id, the artefact's naming) against the database."))
            elif floor and c < floor:
                out.append(Finding("WARN", where, f"{i} in only {c} of {n} members of {key} (min_members {floor})"))
            else:
                out.append(Finding("PASS", where, f"{i} in {c} of {n} members of {key}"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quiet", action="store_true", help="print only FAIL and WARN lines")
    ap.add_argument("--root", default=".")
    a = ap.parse_args()
    findings = check(Path(a.root))
    for f in findings:
        if not a.quiet or f.level != "PASS":
            print(f)
    return 1 if any(f.level == "FAIL" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
