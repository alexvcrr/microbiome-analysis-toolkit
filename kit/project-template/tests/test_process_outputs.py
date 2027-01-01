"""Every file a process DECLARES must be produced by the real script, not only by its stub.

Why this exists: in a real project a process declared `path 'fiber_set.tsv'` while the script had
stopped writing it -- the `to_csv` was deleted together with an unrelated filter three lines above
it. The process stub DID write the file, so `pytest`, `-preview` and the `-stub-run` pre-flight were
all green, and the run aborted on its first task with "Missing output file(s)", taking every
downstream process with it.

That is the characteristic failure of a project where rule 1 mandates a `stub:` block and the
pre-flight is a stub run: the stub is part of the schema, so a stub that satisfies a declaration the
real code cannot makes every cheap check pass. Stub and real have to be checked AGAINST EACH OTHER;
running either alone never catches it.

The check is deliberately crude -- it matches literal filenames in `output:` blocks and looks for
each one in the `script:` block or in the CLI flags the script is invoked with. It cannot
understand globs, and it does not try: a glob is reported as unverifiable rather than passed, so
the count of what is actually covered stays honest.
"""
from __future__ import annotations

import re
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULES = sorted((ROOT / "workflow" / "modules" / "local").glob("*.nf"))

# A declared output we cannot resolve to a writer by text alone -- a directory a library call fills, a
# file written by a tool the check cannot read -- is listed by the PROJECT, not in this kit file, so kit
# updates merge cleanly: tests/process_output_exceptions.tsv, tab-separated, columns
# `process  output  reason`. The reason is required, so an exemption is a statement about the file and
# not a way to quiet the test; an exemption that no longer matches a declared output fails
# (test_exceptions_are_current).
#   process  the BARE process name (MICOM_BUILD). The test-id form `micom.nf:MICOM_BUILD` is accepted too.
#   output   the declared name exactly as written in `output:`, interpolation included
#            (`grow__${analysis}_production.tsv`).
# Lines starting with # are comments and a `process<TAB>output<TAB>reason` header may appear on any line.
EXCEPTIONS_FILE = ROOT / "tests" / "process_output_exceptions.tsv"


def _exceptions() -> dict[tuple[str, str], str]:
    if not EXCEPTIONS_FILE.exists():
        return {}
    out = {}
    for i, line in enumerate(EXCEPTIONS_FILE.read_text().splitlines()):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = line.split("\t")
        if [c.strip().lower() for c in cols[:2]] == ["process", "output"]:
            continue                      # the header row, wherever a comment block put it
        assert len(cols) >= 3 and cols[2].strip(), (
            f"{EXCEPTIONS_FILE.name} line {i + 1}: need process<TAB>output<TAB>reason, with a reason")
        proc = cols[0].strip().split(":")[-1]     # `micom.nf:MICOM_BUILD` -> `MICOM_BUILD`
        out[(proc, cols[1].strip())] = cols[2].strip()
    return out


# Where a module may keep the scripts it invokes: anywhere in the project. A reference is any path ending
# in a script suffix, with Nextflow's ${projectDir}/.., ${baseDir}/.. or ${moduleDir}/../.. prefixes
# resolved against the project root; Nextflow's own workflow/bin is searched for bare names.
SCRIPT_REF = re.compile(
    r"(?:\$\{?(?:projectDir|baseDir|moduleDir)\}?/(?:\.\./)*)?((?:[\w.-]+/)*[\w.-]+\.(?:py|R|r|sh))\b")


def _resolve_script(ref: str) -> Path | None:
    rel = ref.lstrip("./")
    for base in (ROOT, ROOT / "workflow", ROOT / "workflow" / "bin"):
        if (base / rel).exists():
            return base / rel
    return None


def _strip_comments(text: str) -> str:
    """Code only: Groovy /* */ blocks, whole-line // and doc-comment (*) lines, whole-line shell # lines
    (not #!), and trailing ` // ...` comments. A module header that MENTIONS another project's
    run_micom.py used to be reported as this project invoking a script that does not exist."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    keep = []
    for line in text.splitlines():
        s = line.lstrip()
        if s.startswith("//") or s.startswith("*") or (s.startswith("#") and not s.startswith("#!")):
            continue
        keep.append(re.sub(r"(^|\s)//\s.*$", "", line))
    return "\n".join(keep)


def _script_refs(text: str) -> list[str]:
    return sorted({m.group(1) for m in SCRIPT_REF.finditer(_strip_comments(text))})


def _call_args(text: str, start: int) -> str:
    """The argument text of the call whose '(' is at text[start], with nested brackets balanced."""
    depth, i = 0, start
    while i < len(text):
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    return text[start + 1:]


WRITER = re.compile(r"(?:[\w.]*(?:write|dump|save|sink|export)[\w.]*|open|to_[a-z_]+|cat)\s*\(")


def _dest_pattern(raw: str) -> str:
    """How a parsed CLI flag is read, whatever the project calls the parsed-arguments object.

    Python argparse: `<ns>.<dest>` (dashes become underscores) or `getattr(<ns>, "<dest>")`.
    R: `<obj>$<dest>`, `<obj>[["<flag>"]]` or `<obj>["<flag>"]` (optparse, argparse, docopt,
    hand-rolled commandArgs parsers). The object name is not assumed: `args`, `a`, `opt`, `p`...
    """
    dest = raw.replace("-", "_")
    names = {re.escape(dest), re.escape(raw)}
    alt = "|".join(sorted(names))
    return (rf"(?:\b\w+\.(?:{alt})\b|\b\w+\$(?:{alt})\b|\b\w+\[\[?\s*[\"'](?:{alt})[\"']\s*\]\]?"
            rf"|getattr\(\s*\w+\s*,\s*[\"'](?:{alt})[\"']\s*\))")


DIR_WRITER = re.compile(r"(?:[\w.]*(?:mkdir|makedirs)|dir\.create)\s*\(")


def _aliases(invoked: str, raw: str) -> list[str]:
    """Variables that hold the flag's value, or the value wrapped as a path: `out = Path(args.outdir)`,
    `out <- opt$out`. Only a direct assignment counts (the value itself, Path()/str()/normalizePath()
    of it, optionally joined with `/`), so `d = pd.read_csv(args.out)` does not make `d` the output."""
    dest = _dest_pattern(raw)
    rhs = rf"(?:(?:Path|str|os\.path\.abspath|normalizePath|file\.path)\s*\(\s*)?(?:{dest})"
    return sorted(set(re.findall(rf"^\s*(\w+)\s*(?:=|<-)\s*{rhs}", invoked, re.M)))


def _writes(invoked: str, raw: str, directory: bool = False) -> bool:
    """Does the invoked code hand the flag's value (or a variable holding it) to something that writes?

    `directory`: the declared output has no file extension, so creating it (mkdir/makedirs/dir.create)
    counts: a library call then fills it, and this check cannot read the library."""
    pats = [_dest_pattern(raw)] + [rf"\b{re.escape(v)}\b" for v in _aliases(invoked, raw)]
    arg = re.compile("|".join(f"(?:{p})" for p in pats))
    writers = [WRITER] + ([DIR_WRITER] if directory else [])
    for w in writers:
        for m in w.finditer(invoked):
            if arg.search(_call_args(invoked, m.end() - 1)):
                return True
    # The destination wrapped first, then written: Path(args.out).write_text(...), out.mkdir()
    verbs = "write|dump|save" + ("|mkdir" if directory else "")
    for p in pats:
        recv = rf"(?:(?:Path|open|file)\s*\(\s*(?:{p})[^)]*\)|{p})"
        if re.search(rf"{recv}\s*\.\s*\w*(?:{verbs})", invoked):
            return True
    return False


def _processes(text: str) -> list[tuple[str, str]]:
    """(name, body) for each `process NAME { ... }`, bodies not nested in this file's style."""
    out = []
    for m in re.finditer(r"^process\s+(\w+)\s*\{", text, re.M):
        start = m.end()
        depth = 1
        i = start
        while i < len(text) and depth:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        out.append((m.group(1), text[start:i - 1]))
    return out


def _section(body: str, head: str) -> str:
    """The text of an `output:` / `script:` / `stub:` section, to the next section keyword."""
    m = re.search(rf"^\s*{head}:\s*$", body, re.M)
    if not m:
        return ""
    rest = body[m.end():]
    nxt = re.search(r"^\s*(input|output|script|stub|exec|shell):\s*$", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


MIN_FRAGMENT = 4   # shorter literal pieces of an interpolated name ("_", ".tsv") match anything


def _declared_interpolated(output_block: str) -> list[str]:
    """Declared names built with ${...} (no glob): checked by their literal fragments."""
    names = []
    for m in re.finditer(r"""path\s+(['"])([^'"]+)\1""", output_block):
        name = m.group(2)
        if "$" in name and "*" not in name and "?" not in name and not re.search(r"\{[^}$]*,[^}]*\}", name):
            names.append(name)        # `{pdf,tsv}` is Nextflow brace alternation: a glob, not checked
    return names


def _fragments(name: str) -> list[tuple[str, str]]:
    """(raw, separator-stripped) literal pieces of an interpolated name long enough to prove anything.
    The stripped form matters: `grow__${a}_production.tsv` is written as f"{prefix}production.tsv"."""
    # a bare extension (".tsv") is in every script and proves nothing, so it is not a fragment
    raw = [f for f in re.split(r"\$\{[^}]*\}|\$\w+", name)
           if len(f) >= MIN_FRAGMENT and not re.fullmatch(r"\.\w{1,5}", f)]
    return [(f, f.strip("_-./")) for f in raw]


def _optional(output_block: str) -> set[str]:
    """Declared names marked `optional: true`: a stub need not produce them (the real check still applies)."""
    return {m.group(2) for line in output_block.splitlines() if re.search(r"optional\s*:\s*true", line)
            for m in re.finditer(r"""path\s+(['"])([^'"]+)\1""", line)}


def _def_aliases(script: str, name: str) -> list[str]:
    """`def n = file(member).name` in the script: block: the declaration `${file(member).name}` is also
    written as `${n}` in the command. Returns the declaration with each such expression replaced."""
    out = []
    for var, expr in re.findall(r"^\s*def\s+(\w+)\s*=\s*(.+?)\s*$", script, re.M):
        token = "${" + expr + "}"
        if token in name:
            out.append(name.replace(token, "${" + var + "}"))
    return out


def _declared_literals(output_block: str) -> list[str]:
    """Literal filenames declared with path '...' / path "..." -- globs excluded."""
    names = []
    for m in re.finditer(r"""path\s+(['"])([^'"]+)\1""", output_block):
        name = m.group(2)
        if "*" in name or "?" in name or "$" in name or re.search(r"\{[^}]*,[^}]*\}", name):
            continue                      # a glob: not a literal promise, cannot be text-checked
        names.append(name)
    return names


def _parity(proc, script, stub, invoked, declared, interpolated, exceptions, optional=frozenset()):
    """(missing_real, missing_stub) for one process: the core of the parity check, separated so the
    behaviour can be tested on synthetic processes (tests at the end of this file)."""
    missing_real, missing_stub = [], []
    for name in declared:
        if (proc, name) in exceptions:
            continue
        if name not in stub and name not in optional:
            missing_stub.append(name)

        # How the declared name reaches a writer decides what counts as evidence.
        #
        # The first version of this test accepted "the name appears in the script: block", and
        # PASSED with the B1 defect reinjected -- `--set-out fiber_set.tsv` mentions the file while
        # the script had stopped writing it. Mentioning a filename is not writing it. So a name
        # passed as a CLI flag is resolved through the flag: the script must hand the parsed value
        # (whatever the arguments object is called; see _dest_pattern) to a call that WRITES -- a
        # function named *write*/*dump*/*save*/*sink*/*export*/to_<fmt>, open() or cat(), with the value
        # anywhere among its arguments, nested calls included (_call_args balances brackets), or
        # wrapped first and then written (Path(args.out).write_text). read_csv(args.out) does not count.
        # Only when a project script is invoked can a flag be resolved to its writer. A process that runs
        # an external tool (fastp --json, kraken2 --report) has no source here to read: the name in its
        # command line is the evidence, as for the shell route below.
        flag = re.search(rf"--([\w-]+)\s+{re.escape(name)}(?:\s|\\|$)", script) if invoked.strip() else None
        if flag:
            writer = _writes(invoked, flag.group(1), directory=not Path(name).suffix)
            if not writer:
                missing_real.append(f"{name} (passed as --{flag.group(1)}; no write call receives "
                                    f"that argument)")
            continue

        # Not a CLI flag: either the shell writes it (redirect, tee, touch, cp) or the invoked
        # script holds the literal name itself.
        if name not in script and name not in invoked:
            missing_real.append(name)

    # Interpolated names (`grow__${analysis}_production.tsv`) used to skip the whole process, so the
    # process that emits every result was the one left unchecked. Every literal fragment must appear,
    # raw or separator-stripped, in the script: block or the invoked script; and in the stub. This
    # cannot prove the interpolated VALUE matches, only that something still writes each named part.
    for name in interpolated:
        if (proc, name) in exceptions:
            continue
        # The same two routes as a literal name, on the declaration exactly as written: passed as a flag
        # value (`--out da_${name}.tsv`) and resolved to a writer; or written by the shell (`tee ${name}.log`).
        forms = [name] + _def_aliases(script, name)
        in_stub = any(f in stub for f in forms + _def_aliases(stub, name)) or name in optional
        flag = next((m for f in forms if invoked.strip()
                     for m in [re.search(rf"--([\w-]+)\s+{re.escape(f)}(?:\s|\\|$)", script)] if m), None)
        if flag:
            if not _writes(invoked, flag.group(1), directory=not Path(name).suffix):
                missing_real.append(f"{name} (passed as --{flag.group(1)}; no write call receives that argument)")
            if not in_stub:
                missing_stub.append(name)
            continue
        if any(f in script for f in forms):
            if not in_stub:
                missing_stub.append(name)
            continue
        frags = _fragments(name)
        if not frags:
            missing_real.append(f"{name} (no literal fragment of >= {MIN_FRAGMENT} characters to check: "
                                f"give the name a stable literal part, or list it in {EXCEPTIONS_FILE.name})")
            continue
        absent = [r for r, s in frags if r not in script + invoked and s not in script + invoked]
        if absent:
            missing_real.append(f"{name} (fragments {absent} appear in neither the script: block nor "
                                f"the invoked script)")
        if [r for r, s in frags if r not in stub and s not in stub] and name not in optional:
            missing_stub.append(name)

    return missing_real, missing_stub


PROCESS_CASES = [
    (mod.name, name, body)
    for mod in MODULES
    for name, body in _processes(mod.read_text())
]


@pytest.mark.parametrize(
    "module,proc,body", PROCESS_CASES, ids=[f"{m}:{p}" for m, p, _ in PROCESS_CASES]
)
def test_declared_outputs_are_written_by_the_real_script(module, proc, body):
    declared = _declared_literals(_section(body, "output"))
    interpolated = _declared_interpolated(_section(body, "output"))
    if not declared and not interpolated:
        pytest.skip(f"{proc} declares only glob outputs, which cannot be text-checked")

    script = _section(body, "script")
    stub = _section(body, "stub")
    assert script.strip(), f"{proc} has no script: block"
    assert stub.strip(), f"{proc} has no stub: block (rule 1)"

    refs = _script_refs(script)
    referenced = [p for r in refs if (p := _resolve_script(r))]
    absent = [r for r in refs if not _resolve_script(r)]
    if absent:
        # Parity is unanswerable without the script. That this process references a script which
        # does not exist is a finding in its own right, and test_referenced_scripts_exist owns it.
        pytest.skip(f"{proc} invokes {absent}, which do not exist (see "
                    f"test_referenced_scripts_exist)")
    invoked = "\n".join(p.read_text() for p in referenced)

    missing_real, missing_stub = _parity(proc, script, stub, invoked, declared, interpolated, _exceptions(),
                                         _optional(_section(body, "output")))
    assert not missing_real, (
        f"{module}:{proc} declares {missing_real} as required output(s), but its script: block "
        f"never names them. The stub writes them, so a stub run stays green and a real run aborts "
        f"with 'Missing output file(s)'. Either the script stopped writing the file or the "
        f"declaration is wrong."
    )
    assert not missing_stub, (
        f"{module}:{proc} declares {missing_stub} but its stub: block does not produce them, so "
        f"`-stub-run` cannot resolve this process."
    )


def test_the_check_actually_covers_something():
    """Guard against the check silently covering nothing.

    A parametrised test that collects zero cases, or skips every one, passes. If the module style
    changes so the parser stops matching, this suite would go green without checking anything --
    which is the failure mode the whole file exists to prevent, turned on itself.
    """
    assert MODULES, "no workflow/modules/local/*.nf found: the parser has nothing to check"
    with_literals = [
        (m, p) for m, p, b in PROCESS_CASES if _declared_literals(_section(b, "output"))
    ]
    assert with_literals, (
        "no process was collected with a literal output declaration. Either every process declares "
        "only globs, or the parser has stopped matching this project's module style."
    )
    for _, _, body in PROCESS_CASES:
        assert _section(body, "stub").strip(), "a process has no stub: block (rule 1)"


def test_referenced_scripts_exist():
    """Every scripts/*.py or *.R a module invokes must exist -- blocking if its step is enabled.

    `workflow/modules/local/amplicon.nf` invokes `scripts/dada2_denoise.R`, which is not in the
    repository. It cannot affect this project's runs: `steps` is ["micom"] and amplicon is never
    included, which is why the stub run and every previous check passed. It would break the first
    real run of any project that enables amplicon, so it is recorded here rather than exempted, and
    it becomes a hard failure the moment that step is switched on.
    """
    import yaml

    steps = set((yaml.safe_load((ROOT / "config" / "config.yaml").read_text()) or {})
                .get("steps") or [])

    missing: dict[str, list[str]] = {}
    for mod in MODULES:
        # only what a process actually RUNS: its script: block, comments stripped (a header comment
        # naming another project's script is not an invocation)
        code = "\n".join(_section(b, "script") for _, b in _processes(mod.read_text()))
        for ref in _script_refs(code):
            if not _resolve_script(ref):
                missing.setdefault(mod.stem, []).append(Path(ref).name)

    missing = {k: sorted(set(v)) for k, v in missing.items()}
    enabled = {k: v for k, v in missing.items() if k in steps}

    # KNOWN_MISSING is PINNED: the template ships no scripts/dada2_denoise.R while DADA2_DENOISE is
    # wired into main.nf and "amplicon" is in the default steps, so a default fresh project fails on
    # its first real amplicon task. Fixing it means either shipping a DADA2 script or dropping
    # amplicon from the default steps -- a maintainer's decision, not this test's. Pinning keeps the
    # defect visible and still fails on any NEW one, which an open-ended exemption would not.
    KNOWN_MISSING = {"amplicon": ["dada2_denoise.R"]}
    unexpected = {k: v for k, v in enabled.items() if KNOWN_MISSING.get(k) != v}
    assert not unexpected, (
        f"these ENABLED modules invoke scripts that do not exist: {unexpected}. The first real task "
        f"of each will fail; a stub run cannot catch it because the stub block never runs the "
        f"script."
    )
    fixed = {k: v for k, v in KNOWN_MISSING.items() if missing.get(k) != v}
    assert not fixed, (
        f"a known-missing script now exists ({fixed}): remove it from KNOWN_MISSING in this test "
        f"so the check goes back to being strict."
    )
    if enabled:
        warnings.warn(
            f"KNOWN DEFECT, enabled in steps={sorted(steps)}: {enabled}. A default project built "
            f"from this template fails on its first real task of that stage.",
            stacklevel=2,
        )
    if missing:
        pytest.skip(
            f"modules not in steps={sorted(steps)} invoke missing scripts: "
            f"{ {k: sorted(set(v)) for k, v in missing.items()} }. Dormant, not harmless: enabling "
            f"any of those steps makes this test fail."
        )


def test_exceptions_are_current():
    """Every exemption in tests/process_output_exceptions.tsv must still match a declared output.

    A stale exemption is how a check quietly stops covering a file: the process is renamed or the
    output dropped, the line stays, and the next file with that name is waved through.
    """
    declared = {(p, n) for _, p, b in PROCESS_CASES
                for n in _declared_literals(_section(b, "output")) + _declared_interpolated(_section(b, "output"))}
    stale = sorted(set(_exceptions()) - declared)
    assert not stale, (f"{EXCEPTIONS_FILE.name} lists outputs no process declares: {stale}. The process "
                       f"column is the bare process name (MICOM_BUILD) and the output is the declared "
                       f"name exactly as written, interpolation included.")


@pytest.mark.parametrize("code,raw,expect", [
    ('df.to_csv(args.out, sep="\\t")', "out", True),                         # argparse, `args`
    ('summary.to_csv(a.choice_out, sep="\\t")', "choice-out", True),         # another namespace name
    ('write.table(res, a$out, sep = "\\t")', "out", True),                    # R $
    ('write.table(do.call(rbind, rows), a[["dispersion-out"]], sep = "\\t")', "dispersion-out", True),  # nested call
    ('saveRDS(fit, file = opt$out)', "out", True),
    ('Path(args.out).write_text(txt)', "out", True),
    ('json.dump(obj, open(getattr(ns, "out"), "w"))', "out", True),
    ('d = pd.read_csv(args.out)', "out", False),                              # reading is not writing
    ('print(a.out)', "out", False),
])
def test_writer_detection_is_convention_agnostic(code, raw, expect):
    assert _writes(code, raw) is expect


# --- the behaviours added after the VE303 and r21_grant reports (2026-12-31) ----------------------------
def test_brace_alternation_is_a_glob():
    block = "path 'lmm_${name}_diagnostics.{pdf,tsv}'\npath 'x.{a,b}'\npath 'keep_${n}.tsv'"
    assert _declared_interpolated(block) == ["keep_${n}.tsv"] and _declared_literals(block) == []


@pytest.mark.parametrize("code,raw,directory,expect", [
    ("out = Path(args.outdir)\nout.mkdir(parents=True)", "outdir", True, True),    # alias, then mkdir
    ("os.makedirs(a.out_dir, exist_ok=True)", "out-dir", True, True),
    ("out = Path(args.outdir)\nout.mkdir(parents=True)", "outdir", False, False),   # a FILE is not made by mkdir
    ("o = args.out\ndf.to_csv(o)", "out", False, True),                             # alias of a file
    ("d = pd.read_csv(args.out)\nd.to_csv(x)", "out", False, False),                # a read is not an alias
    ("dir.create(opt$outdir)", "outdir", True, True),
])
def test_writer_detection_aliases_and_directories(code, raw, directory, expect):
    assert _writes(code, raw, directory=directory) is expect


def test_comments_are_not_invocations():
    text = ("// calling conventions follow 2026_xanthan's micom.nf / run_micom.py\n"
            "/* see also scripts/old.py */\n"
            "    # python scripts/commented_out.py\n"
            "    python ${projectDir}/../scripts/real.py --out x  // trailing note about other.py\n")
    assert _script_refs(text) == ["scripts/real.py"]


def test_interpolated_outputs_are_checked():
    script = "python ${projectDir}/../scripts/grow.py --out-prefix grow__${analysis}_"
    stub = "touch grow__${analysis}_production.tsv"
    ok = "pd.DataFrame().to_csv(f'{a.out_prefix}production.tsv')"
    assert _parity("G", script, stub, ok, [], ["grow__${analysis}_production.tsv"], {}) == ([], [])
    real, _ = _parity("G", script, stub, "pass", [], ["grow__${analysis}_production.tsv"], {})
    assert real and "production" in real[0]                      # the script stopped writing it
    _, st = _parity("G", script, "touch other.tsv", ok, [], ["grow__${analysis}_production.tsv"], {})
    assert st == ["grow__${analysis}_production.tsv"]            # the stub cannot produce it
    real, _ = _parity("G", script, stub, ok, [], ["${a}_${b}.tsv"], {})
    assert real and "no literal fragment" in real[0]
    # the declaration exactly as written, handed to a writer through a flag, or produced by the shell
    s2 = "python ${projectDir}/../scripts/da.py --out da_${name}.tsv 2>&1 | tee da_${name}.log"
    st2 = "touch da_${name}.tsv da_${name}.log"
    assert _parity("D", s2, st2, "res.to_csv(args.out)", [], ["da_${name}.tsv", "da_${name}.log"], {}) == ([], [])
    real, _ = _parity("D", s2, st2, "print(args.out)", [], ["da_${name}.tsv"], {})
    assert real and "--out" in real[0]
    # an external tool: nothing to read, so the name on its command line is the evidence
    s3 = "fastp -i r1.fq --json ${id}_fastp.json --html ${id}.html"
    assert _parity("F", s3, "touch ${id}_fastp.json ${id}.html", "", [], ["${id}_fastp.json", "${id}.html"], {}) == ([], [])
    assert _parity("G", script, stub, "pass", [], ["grow__${analysis}_production.tsv"],
                   {("G", "grow__${analysis}_production.tsv"): "reason"}) == ([], [])


def test_def_alias_optional_and_subdirectory():
    # `def name = file(member).name`, then ${name} on the command line
    s = "    def name = file(member).name\n    python ${projectDir}/../scripts/f.py ${zip} ${member} ${name}\n"
    st = "    def name = file(member).name\n    touch ${name}\n"
    assert _parity("C", s, st, "pass", [], ["${file(member).name}"], {}) == ([], [])
    # an optional output need not come from the stub, but must still be written for real
    s2 = "python ${projectDir}/../scripts/n.py --suffix ${sfx}"
    inv = "df.to_csv(f'metabolomics_qc_cluster_corrected{a.suffix}.tsv')"
    d = ["metabolomics_qc_cluster_corrected${sfx}.tsv"]
    assert _parity("N", s2, "touch x", inv, [], d, {}, optional=set(d)) == ([], [])
    assert _parity("N", s2, "touch x", inv, [], d, {})[1] == d
    # an external tool writing <dir>/<sample> under -o <dir>
    s3 = "meteor strain -i ${mapped} -o strain -t 4"
    assert _parity("S", s3, "mkdir -p strain/${sample_id}", "", [], ["strain/${sample_id}"], {}) == ([], [])
    assert _optional("path 'a.tsv', optional: true\npath 'b.tsv'") == {"a.tsv"}


def test_directory_output_through_flag():
    script = "python ${projectDir}/../scripts/build.py --outdir models"
    invoked = "out = Path(args.outdir)\nout.mkdir(parents=True)\nbuild(tax, db, out)"
    assert _parity("B", script, "mkdir models", invoked, ["models"], [], {}) == ([], [])
    real, _ = _parity("B", script, "mkdir models", "build(tax, db, 'x')", ["models"], [], {})
    assert real


def test_exceptions_file_format(tmp_path, monkeypatch):
    f = tmp_path / "process_output_exceptions.tsv"
    f.write_text("# a comment block first\n# process<TAB>output<TAB>reason\n\n"
                 "process\toutput\treason\n"
                 "micom.nf:MICOM_BUILD\tmodels\tdirectory filled by build()\n"
                 "MICOM_GROW\tgrow__${analysis}_production.tsv\twritten via prefix\n")
    monkeypatch.setattr(sys.modules[__name__], "EXCEPTIONS_FILE", f)
    assert _exceptions() == {("MICOM_BUILD", "models"): "directory filled by build()",
                             ("MICOM_GROW", "grow__${analysis}_production.tsv"): "written via prefix"}
